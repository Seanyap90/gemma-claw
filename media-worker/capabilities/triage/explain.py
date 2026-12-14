"""TR-5: "why is this row, not that one" explanations. A local model WRITES them (explain_triage); code decides
everything else (I-TR2): which pair, whether it is cached, whether a run may start. Nothing here blocks grading.

Cache key (§8.3): (pack, row id, row version, other id, manifest version, model id). Any part changing is a miss.
One capability run in flight at a time (I-TR10): `request` goes through runs.start; the precompute worker
starts the next pair only after the previous run finished.
"""
import json
import logging
import queue
import sys
import threading
import time

import artifacts

from . import runs, store

log = logging.getLogger(__name__)
CAPABILITY = "explain_triage"
LABEL = "Explanation by the local model, written from the two rows only. The rows are the authority."
_inflight = {}          # cache key -> run_id (this process only; a restart just means "ask again")
_lock = threading.Lock()


def _srv():
    return sys.modules.get("server")


def manifest_version():
    srv = _srv()
    return str(srv.load_manifest(CAPABILITY)["version"]) if srv else "0"


def is_active():
    srv = _srv()
    try:
        return bool(srv) and srv.effective_status(srv.load_manifest(CAPABILITY)) == "active"
    except Exception:  # noqa: BLE001
        return False


def model_id():
    srv = _srv()
    return (srv._current_model_id() if srv else None) or "unknown"


def _line(label, row):
    proof = " + ".join(p["text"] if p.get("text") else
                       ("a line matching a pattern (the pattern is not shown; rely on the cause and the check)" if p.get("pattern")
                        else f"{p.get('key')} = {p.get('equals')}") for p in row["proves_it"])
    return (f"{label}: cause = {row['cause']}\n  proof phrase = {proof}\n  check = {', '.join(row['next_command']) or 'none'}\n"
            f"  fix = {row['fix'] or 'none'}")


def build_question(row, other, differs):
    return "\n".join([_line("FIRST (the right cause)", row), _line("SECOND (the cause the learner confused it with)", other),
                      f"STATED DIFFERENCE: {differs}" if differs else "STATED DIFFERENCE: none given"])


def _key(pack, row, other, mv=None, mid=None):
    return (pack, row["id"], row["version"], other["id"], mv or manifest_version(), mid or model_id())


def get_cached(key):
    conn = artifacts.connect()
    try:
        r = conn.execute("SELECT explanation, cites_json FROM triage_explanations WHERE pack=? AND row_id=? AND row_version=?"
                         " AND other_id=? AND manifest_version=? AND model_id=?", key).fetchone()
    finally:
        conn.close()
    return None if r is None else {"explanation": r["explanation"], "cites": json.loads(r["cites_json"])}


def put_cached(key, explanation, cites):
    conn = artifacts.connect()
    try:
        with conn:
            conn.execute("INSERT OR REPLACE INTO triage_explanations (pack,row_id,row_version,other_id,manifest_version,model_id,"
                         "explanation,cites_json,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                         (*key, explanation, json.dumps(cites), int(time.time())))
    finally:
        conn.close()


def _pair(pack, row_id, other_id):
    row, other = store.get_row(pack, row_id), store.get_row(pack, other_id)
    if not row or not other or row["status"] != "active" or other["status"] != "active":
        return None
    differs = next((c["differs"] for c in row.get("confused_with", []) if c["row"] == other_id), None)
    return (row, other, differs) if differs else None


def request(pack, row_id, other_id, start=None, get_run=None):
    """-> {"state": "ready"|"pending"|"busy"|"failed"|"none", ...}. Never raises for an ordinary miss."""
    store.ensure_tables()
    pair = _pair(pack, row_id, other_id)
    if not pair:
        return {"state": "none", "reason": "no stored difference between these two active rows"}
    row, other, differs = pair
    key = _key(pack, row, other)
    hit = get_cached(key)
    if hit:
        return {"state": "ready", "label": LABEL, **hit}
    get_run = get_run or artifacts.get_run
    with _lock:
        run_id = _inflight.get(key)
    if run_id:
        rec = get_run(run_id) or {}
        if rec.get("state") == "succeeded":
            out = rec.get("output") or {}
            text = (out.get("explanation") or "").strip()
            with _lock:
                _inflight.pop(key, None)
            if not text:
                return {"state": "failed", "reason": "the model returned no explanation"}
            cites = [c["quote"] for c in out.get("cites", []) if isinstance(c, dict) and c.get("quote")]
            put_cached(key, text, cites)
            return {"state": "ready", "label": LABEL, "explanation": text, "cites": cites}
        if rec.get("state") == "failed" or not rec:
            with _lock:
                _inflight.pop(key, None)
            return {"state": "failed", "reason": rec.get("error") or "the run did not finish"}
        return {"state": "pending", "run_id": run_id}
    status, data = (start or runs.start)(CAPABILITY, ("question",), {"question": build_question(row, other, differs)})
    if status == 202 and data.get("run_id"):
        with _lock:
            _inflight[key] = data["run_id"]
        return {"state": "pending", "run_id": data["run_id"]}
    if status == 409:
        return {"state": "busy", "reason": data.get("error", "another triage run is in progress")}
    return {"state": "failed", "reason": data.get("error") or f"could not start ({status})"}


# ---- precompute: one pair at a time, started from the Pack tab's Accept -----------------------------

_work = queue.Queue()
_progress = {"queued": 0, "done": 0, "failed": 0}
_worker = None


def pairs_for(pack, row_id):
    row = store.get_row(pack, row_id)
    if not row or row["status"] != "active":
        return []
    out = [(row_id, c["row"]) for c in row.get("confused_with", [])]
    for other in store.list_rows(pack, status="active"):   # the reverse direction: others that name this row
        if any(c["row"] == row_id for c in other.get("confused_with", [])):
            out.append((other["id"], row_id))
    return [p for p in dict.fromkeys(out) if _pair(pack, *p)]


def schedule(pack, row_id):
    """Queue this row's pairs for precompute (no-op until explain_triage is promoted)."""
    if not is_active():
        return 0
    n = 0
    for a, b in pairs_for(pack, row_id):
        _work.put((pack, a, b))
        n += 1
    with _lock:
        _progress["queued"] += n
    _ensure_worker()
    return n


def _ensure_worker():
    global _worker
    if _worker is None or not _worker.is_alive():
        _worker = threading.Thread(target=_loop, name="triage-explain", daemon=True)
        _worker.start()


def _loop(poll=3.0, give_up_s=600):
    while True:
        try:
            pack, a, b = _work.get(timeout=30)
        except queue.Empty:
            return
        deadline = time.time() + give_up_s
        state = "pending"
        while time.time() < deadline:
            try:
                state = request(pack, a, b)["state"]
            except Exception:  # noqa: BLE001
                log.exception("triage explain precompute")
                state = "failed"
            if state in ("ready", "failed", "none"):
                break
            time.sleep(poll)       # pending or busy: wait for the run in flight to finish before the next one
        with _lock:
            _progress["done" if state in ("ready", "none") else "failed"] += 1


def progress(pack):
    rows = store.list_rows(pack, status="active")
    total = ready = 0
    mv, mid = manifest_version(), model_id()
    for r in rows:
        for c in r.get("confused_with", []):
            pair = _pair(pack, r["id"], c["row"])
            if pair:
                total += 1
                ready += 1 if get_cached(_key(pack, pair[0], pair[1], mv, mid)) else 0
    with _lock:
        return {"total": total, "ready": ready, "queued": _work.qsize(), **_progress}
