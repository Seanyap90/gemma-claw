"""Freeze the labelled set for the `same_tech` decision (one-off glue; the fitting script is generic).

  MEDIA_WORKER_API_KEY=... python3 -I eval/decisions/build_set_same_tech.py

Rows: {id, origin, split, gold, state}. gold = "same" for on-corpus turns, "different" for off-corpus questions.
fit  = relevance probe run-001 (valid rows only: the 9 note-chat fixtures with no stored passages are excluded,
       ambiguous turns excluded); test = the confirmation set (frozen 2026-12-16, used once).
Fixture rows reuse their frozen passages; all other rows retrieve live now (n=12, frames false) and the passages are
frozen into the state here. Writes sets/same_tech.jsonl and its .lock.
"""
import hashlib, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "eval/replay"))
import relevance_probe as rp  # noqa: E402

probe = json.load(open(os.path.join(ROOT, "eval/replay/probes/relevance-probe.json")))
confirm = json.load(open(os.path.join(ROOT, "eval/replay/probes/relevance-confirm.json")))
suite = {t["id"]: t["message"] for t in json.load(open(os.path.join(ROOT, "eval/replay/sim/spec-conformance.json")))["turns"]}
rows = []


def live(q):
    return rp.post("/retrieve", {"q": q, "n": rp.N_PASSAGES, "frames": False})["results"]


for f in probe["stay_fixtures"]:
    for l in open(os.path.join(ROOT, "eval/replay/fixtures", f + ".jsonl")):
        r = json.loads(l)
        if r["passages"]:
            rows.append({"id": r["case_id"], "origin": "lab-fixture", "split": "fit", "gold": "same", "question": r["question"], "passages": r["passages"]})
for tid in probe["stay_suite_turns"]:
    rows.append({"id": tid, "origin": "spec-conformance", "split": "fit", "gold": "same", "question": suite[tid], "passages": None})
for tid in probe["away_suite_turns"]:
    rows.append({"id": tid, "origin": "spec-conformance", "split": "fit", "gold": "different", "question": suite[tid], "passages": None})
for i, q in enumerate(probe["away_new"]):
    rows.append({"id": f"probe-new{i + 1:02d}", "origin": "probe-new", "split": "fit", "gold": "different", "question": q, "passages": None})
for label, gold in (("stay", "same"), ("away", "different")):
    for i, q in enumerate(confirm[label]):
        rows.append({"id": f"confirm-{label}{i + 1:02d}", "origin": "confirm", "split": "test", "gold": gold, "question": q, "passages": None})

out = os.path.join(HERE, "sets/same_tech.jsonl")
with open(out, "w") as f:
    for r in rows:
        ps = r.pop("passages") or live(r["question"])
        r["state"] = rp.state(r.pop("question"), ps)
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
h = hashlib.sha256(open(out, "rb").read()).hexdigest()
open(out.replace(".jsonl", ".lock"), "w").write(h + "\n")
from collections import Counter
print(Counter((r["split"], r["gold"]) for r in rows), h)
