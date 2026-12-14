"""TR-4-7: re-resolve every source anchor of a pack (I-TR7). An anchor is (source_id, t_sec, quote) and is never
trusted by chunk index. Read-only (I-TR1): the source text comes from the existing /digest read path, which
already applies corrections. A missing quote is reported, never repaired; a row is never auto-retired.

  ok        quote found, at about the recorded time
  moved     quote found, but at a different time (re-ingest shifted it)
  changed   source present, quote gone (a correction or re-ingest edited the text)
  detached  source has no chunks (removed) or cannot be read
  authored  no course source behind it (typed or pasted by hand)
"""
import re
import sys

from . import store

MOVE_TOLERANCE_S = 30
_TS = re.compile(r"\[(\d{1,3}):(\d{2})\]")
LOCAL_SOURCES = ("authored", "pasted")


def _norm(s):
    return re.sub(r"\s+", " ", s or "").strip().lower()


def digest_chunks(source_id):
    """Chunks of one source via the app's own /digest route (corrections applied). [] when unreadable."""
    srv = sys.modules.get("server")
    if srv is None:
        return []
    try:
        resp = srv.app.test_client().post("/digest", json={"source_id": source_id}, headers={"X-API-Key": srv.API_KEY})
        return (resp.get_json() or {}).get("chunks") or [] if resp.status_code == 200 else []
    except Exception:  # noqa: BLE001
        return []


def _t(ts):
    m = _TS.search(ts or "")
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def resolve(source, chunks):
    if source["source_id"] in LOCAL_SOURCES:
        return "authored", None
    if not chunks:
        return "detached", None
    needle = _norm(source["quote"])
    for c in chunks:
        if needle and needle in _norm(c.get("text")):
            t = _t(c.get("timestamp"))
            if t is None or abs(t - int(source.get("t_sec") or 0)) <= MOVE_TOLERANCE_S:
                return "ok", t
            return "moved", t
    return "changed", None


def check_pack(pack, fetch=digest_chunks):
    cache, out = {}, []
    for row in store.list_rows(pack, include_retired=False):
        for s in row["sources"]:
            if s["source_id"] not in cache:
                cache[s["source_id"]] = [] if s["source_id"] in LOCAL_SOURCES else fetch(s["source_id"])
            state, found_t = resolve(s, cache[s["source_id"]])
            out.append({"row": row["id"], "source_id": s["source_id"], "recorded_t_sec": s["t_sec"],
                        "found_t_sec": found_t, "state": state})
    return out
