"""TR-3-5: drill generator (types A-C), grader and Leitner progress. Pure code (I-TR2): no model
generates a prompt or decides a grade. A drill id encodes everything needed to regrade it from the
stored rows, so the server keeps no session state and the client never holds the expected answer.

  A  read evidence   id "A|row|example_index|seed"
  B  first move      id "B|family|seed"
  C  contrast pair   id "C|row|other_row|seed"
"""
import json
import random
import secrets
import re
import time

import artifacts

from . import match, store, tidy

SEP = "|"
DAY = 86400
LEITNER_DAYS = (0, 1, 3, 7, 14)   # box 1..5 -> days until due
MAX_TIMES = 20


# ---- helpers --------------------------------------------------------------------------

def _active(pack):
    return [r for r in store.list_rows(pack, status="active")]


def _by_id(rows):
    return {r["id"]: r for r in rows}


def _rng(seed, *parts):
    return random.Random(f"{seed}{SEP}{SEP.join(map(str, parts))}")


def _norm_cmd(cmd, aliases):
    toks = (cmd or "").strip().split()
    if toks and toks[0] in aliases:
        toks[0] = aliases[toks[0]]
    return " ".join(toks)


MAX_QUOTE = 400


def _collapse(t):
    return " ".join(t.split())


def _quote_proves(row, quote):
    """The learner's quote is ONE line and satisfies at least one proves_it item of the expected row.
    Whole-paste quotes are refused (they would contain every signature)."""
    if "\n" in quote or len(quote) > MAX_QUOTE:
        return False
    q = quote.lower()
    for it in row["proves_it"]:
        k = it["kind"]
        if k == "contains" and it["text"].lower() in q:
            return True
        if k == "regex" and re.search(it["pattern"], quote):
            return True
        if k == "field" and re.search(re.escape(it["key"]) + r"\s*[:=]\s*" + re.escape(str(it["equals"])) + r"(?!\w)", quote, re.I):
            return True
        # absence is shown by the section's own line, not by quoting the bare header
        if k == "absent" and it["within"].lower() in q and len(_collapse(quote)) > len(_collapse(it["within"])):
            return True
    return False


def _clean_quote(answer, paste):
    quote = answer.get("quote")
    if not isinstance(quote, str):
        return ""
    quote = quote.replace("\r\n", "\n").strip()
    return quote if quote and _collapse(quote) in _collapse(paste) else ""


def _deciding_line(row, paste):
    res = match.match_row(row, paste, truncated=False)
    return res["quotes"][0] if res["quotes"] else None


# ---- generation -------------------------------------------------------------------------

def _item_label(p):
    if p["kind"] == "absent":
        return f"absent: {p['text']} (in {p['within']})"
    if p["kind"] == "field":
        return f"{p['key']} = {p['equals']}"
    return p.get("text") or p.get("pattern") or ""


def _family_card(rows):
    return [{"id": r["id"], "rank": r["rank"], "cause": r["cause"],
             "proves_it": [_item_label(p) for p in r["proves_it"]]}
            for r in sorted(rows, key=lambda x: x["rank"])]


def make_a(row, fam_rows, idx, seed, stage):
    ex = row["examples"][idx]
    d = {"id": SEP.join(["A", row["id"], str(idx), str(seed)]), "type": "A",
         "prompt": "Which cause does this evidence show, and which line proves it?",
         "paste": tidy.tidy(ex["text"]),
         "options": [{"id": r["id"], "cause": r["cause"]} for r in sorted(fam_rows, key=lambda x: _rng(seed, "A", x["id"]).random())]}
    if stage == 1:
        d["card"] = _family_card(fam_rows)
    return d


def _first_cmd_row(fam_rows):
    with_meta = [r for r in fam_rows if (r.get("family_meta") or {}).get("first_command")]
    return min(with_meta or fam_rows, key=lambda r: r["rank"])


def make_b(family, fam_rows, seed, stage):
    top = _first_cmd_row(fam_rows)
    d = {"id": SEP.join(["B", family, str(seed)]), "type": "B",
         "prompt": f"{top['symptom']}\nWhat is the first command you run?", "family": family}
    if stage == 1:
        d["card"] = _family_card(fam_rows)
    return d


def make_c(row, other, rows_by_id, seed, stage):
    differs = next((c["differs"] for c in row.get("confused_with", []) if c["row"] == other["id"]), None)
    pool = sorted({c["differs"] for r in rows_by_id.values() for c in r.get("confused_with", [])} - {differs})
    rng = _rng(seed, "C", row["id"], other["id"])
    choices = [differs] + rng.sample(pool, min(2, len(pool)))
    rng.shuffle(choices)
    pastes = [{"slot": "first", "text": tidy.tidy(row["examples"][0]["text"])}, {"slot": "second", "text": tidy.tidy(other["examples"][0]["text"])}]
    rng.shuffle(pastes)
    fam = [r for r in rows_by_id.values() if r["family"] == row["family"]]
    d = {"id": SEP.join(["C", row["id"], other["id"], str(seed)]), "type": "C",
         "prompt": "Two pastes, two different causes. Name the cause behind each, then pick what tells them apart.",
         "pastes": [{"slot": i, "text": p["text"]} for i, p in enumerate(pastes)],
         "options": [{"id": r["id"], "cause": r["cause"]} for r in sorted(fam, key=lambda x: x["rank"])],
         "differences": choices}
    d["_order"] = [p["slot"] for p in pastes]  # stripped before returning; regenerated at grading
    if stage == 1:
        d["card"] = _family_card(fam)
    return d


def _progress_map(pack):
    conn = artifacts.connect()
    try:
        return {(r["row_id"], r["drill_type"]): r for r in
                conn.execute("SELECT * FROM triage_progress WHERE pack=?", (pack,)).fetchall()}
    finally:
        conn.close()


def generate(pack, family=None, stage=1, n=10, seed=None, types=("A", "B", "C")):
    """A deterministic set for (pack, family, seed). Rows never yet drilled or due come first."""
    seed = seed if seed not in (None, "") else secrets.token_hex(4)
    rows = _active(pack)
    if family:
        rows = [r for r in rows if r["family"] == family]
    byid = _by_id(_active(pack))
    prog = _progress_map(pack)
    now = int(time.time())
    cand = []
    for r in rows:
        fam_rows = [x for x in byid.values() if x["family"] == r["family"]]
        if "A" in types and r["examples"]:
            for i in range(len(r["examples"])):
                cand.append(("A", r["id"], lambda r=r, fam_rows=fam_rows, i=i: make_a(r, fam_rows, i, seed, stage)))
        if "C" in types and r["examples"]:
            for c in r.get("confused_with", []):
                o = byid.get(c["row"])
                if o and o["examples"]:
                    cand.append(("C", r["id"], lambda r=r, o=o: make_c(r, o, byid, seed, stage)))
    if "B" in types:
        for fam in sorted({r["family"] for r in rows}):
            fr = [x for x in byid.values() if x["family"] == fam]
            if any((x.get("family_meta") or {}).get("first_command") for x in fr):
                cand.append(("B", _first_cmd_row(fr)["id"], lambda fam=fam, fr=fr: make_b(fam, fr, seed, stage)))

    def due_key(c):
        p = prog.get((c[1], c[0]))
        return (0 if p is None else (1 if p["due_at"] <= now else 2), _rng(seed, c[0], c[1]).random())
    cand.sort(key=due_key)
    out = []
    for t, _rid, make in cand[:max(0, n)]:
        d = make()
        d.pop("_order", None)
        out.append(d)
    return {"seed": seed, "stage": stage, "drills": out}


# ---- grading ------------------------------------------------------------------------------

def grade(pack, drill_id, answer):
    """-> {correct, expected, deciding_line, explanation_ref} or raises ValueError for a bad id/answer."""
    parts = drill_id.split(SEP)
    kind = parts[0]
    byid = _by_id(_active(pack))
    if answer is None:
        answer = {}
    if not isinstance(answer, dict):
        raise ValueError("answer must be an object")
    if kind == "A" and len(parts) == 4:
        row = byid.get(parts[1])
        if not row or not parts[2].isdigit() or int(parts[2]) >= len(row["examples"]):
            raise ValueError("unknown drill")
        paste = row["examples"][int(parts[2])]["text"]
        quote = _clean_quote(answer, paste)
        ok = answer.get("row") == row["id"] and bool(quote) and _quote_proves(row, quote)
        chosen = answer.get("row") if isinstance(answer.get("row"), str) else None
        ref = ({"row": row["id"], "other": chosen} if chosen and chosen != row["id"] and chosen in byid else None)
        return {"correct": ok, "expected": {"row": row["id"], "cause": row["cause"]},
                "deciding_line": _deciding_line(row, paste), "explanation_ref": ref,
                "row_id": row["id"], "family": row["family"]}
    if kind == "B" and len(parts) == 3:
        rows = [r for r in byid.values() if r["family"] == parts[1]]
        if not rows:
            raise ValueError("unknown drill")
        top = _first_cmd_row(rows)
        aliases = store.pack_meta(pack).get("aliases", {})
        accepted = (top.get("family_meta") or {}).get("first_command", [])
        cmd = answer.get("command", "")
        got = _norm_cmd(cmd if isinstance(cmd, str) else "", aliases)
        ok = bool(got) and got in {_norm_cmd(a, aliases) for a in accepted}
        return {"correct": ok, "expected": {"command": accepted[0] if accepted else None}, "deciding_line": None,
                "explanation_ref": None, "row_id": top["id"], "family": top["family"]}
    if kind == "C" and len(parts) == 4:
        row, other = byid.get(parts[1]), byid.get(parts[2])
        if (not row or not other or not row["examples"] or not other["examples"]
                or not any(c["row"] == other["id"] for c in row.get("confused_with", []))):
            raise ValueError("unknown drill")
        d = make_c(row, other, byid, parts[3], 3)
        order = d["_order"]  # slot index -> "first"|"second"
        want = {i: (row if s == "first" else other)["id"] for i, s in enumerate(order)}
        got = answer.get("rows") or {}
        if not isinstance(got, dict):
            raise ValueError("rows must be an object")
        ids_ok = all(got.get(str(i)) == want[i] for i in want)
        differs = next(c["differs"] for c in row["confused_with"] if c["row"] == other["id"])
        ok = ids_ok and answer.get("differs") == differs
        return {"correct": ok, "expected": {"rows": {str(i): v for i, v in want.items()}, "differs": differs},
                "deciding_line": _deciding_line(row, row["examples"][0]["text"]),
                "explanation_ref": {"row": row["id"], "other": other["id"]}, "row_id": row["id"], "family": row["family"]}
    raise ValueError("unknown drill")


# ---- Leitner progress ------------------------------------------------------------------------

def record(pack, drill_type, row_id, family, correct, ms=None, now=None):
    now = int(now if now is not None else time.time())
    store.ensure_tables()
    conn = artifacts.connect()
    try:
        with conn:
            cur = conn.execute("SELECT * FROM triage_progress WHERE pack=? AND row_id=? AND drill_type=?",
                               (pack, row_id, drill_type)).fetchone()
            box = cur["box"] if cur else 1
            box = min(5, box + 1) if correct else 1
            times = json.loads(cur["times_json"]) if cur else []
            if isinstance(ms, (int, float)) and not isinstance(ms, bool) and 0 <= ms <= 3_600_000:
                times = (times + [int(ms)])[-MAX_TIMES:]
            conn.execute(
                "INSERT INTO triage_progress (pack,row_id,drill_type,family,box,due_at,attempts,correct,times_json,updated_at)"
                " VALUES (?,?,?,?,?,?,1,?,?,?)"
                " ON CONFLICT(pack,row_id,drill_type) DO UPDATE SET box=excluded.box, due_at=excluded.due_at,"
                " attempts=attempts+1, correct=correct+excluded.correct, times_json=excluded.times_json, updated_at=excluded.updated_at",
                (pack, row_id, drill_type, family, box, now + LEITNER_DAYS[box - 1] * DAY, 1 if correct else 0,
                 json.dumps(times), now))
    finally:
        conn.close()
    return {"box": box}


def stats(pack, now=None):
    """Per family: accuracy, median time (ms), due count. Numbers come straight from triage_progress."""
    now = int(now if now is not None else time.time())
    store.ensure_tables()
    conn = artifacts.connect()
    try:
        rows = conn.execute("SELECT * FROM triage_progress WHERE pack=?", (pack,)).fetchall()
    finally:
        conn.close()
    fams = {}
    for r in rows:
        f = fams.setdefault(r["family"], {"family": r["family"], "attempts": 0, "correct": 0, "due": 0, "_t": []})
        f["attempts"] += r["attempts"]
        f["correct"] += r["correct"]
        f["due"] += 1 if r["due_at"] <= now else 0
        f["_t"] += json.loads(r["times_json"])
    out = []
    for f in sorted(fams.values(), key=lambda x: x["family"]):
        t = sorted(f.pop("_t"))
        f["accuracy"] = f["correct"] / f["attempts"] if f["attempts"] else None
        f["median_ms"] = (t[len(t) // 2] if len(t) % 2 else (t[len(t) // 2 - 1] + t[len(t) // 2]) / 2) if t else None
        out.append(f)
    return out


# ---- issued drills: opaque tokens, graded once --------------------------------------------
# The structured id (which names the expected row) never leaves the server: the client gets a random
# token. In memory on purpose: a restart just means "reload the drills". One grade per token, so a
# learner cannot replay an id to climb Leitner boxes.
_ISSUED = {}
MAX_ISSUED = 5000


def issue(pack, result):
    out = dict(result)
    out["drills"] = []
    for d in result["drills"]:
        token = secrets.token_hex(8)
        if len(_ISSUED) >= MAX_ISSUED:
            _ISSUED.pop(next(iter(_ISSUED)))
        _ISSUED[token] = (pack, d["id"])
        out["drills"].append(dict(d, id=token))
    return out


def redeem(pack, token):
    """-> structured id, consuming the token; ValueError if unknown/expired, KeyError if already graded."""
    entry = _ISSUED.get(token)
    if entry is None:
        raise ValueError("unknown or expired drill; reload the drills")
    if entry[0] != pack:
        raise ValueError("unknown drill")
    if entry[1] is None:
        raise KeyError("already graded")
    _ISSUED[token] = (entry[0], None)
    return entry[1]
