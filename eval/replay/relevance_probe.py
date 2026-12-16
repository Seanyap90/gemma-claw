"""Relevance-before-framing probe: does a topic-free 'same system?' decide question separate on-corpus turns
(keep passages) from off-corpus questions (route to general knowledge)?

  MEDIA_WORKER_API_KEY=... python3 -I eval/replay/relevance_probe.py --out eval/runs/relevance-probe/run-001

Reads eval/replay/probes/relevance-probe.json (frozen; refuses to run if the .lock does not match). Stay turns from the
lab-replay fixtures use their frozen passages; suite and new questions use live /retrieve (n=12, frames false -- what
library chat sends). Each turn is asked both pre-registered wordings via POST /v1/systemone (logprob readout). Writes
rows.jsonl and prints the gate. Read-only against production apart from decision_log rows (caller=eval-relevance-probe).
"""
import argparse
import hashlib
import json
import os
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROBE = os.path.join(ROOT, "eval/replay/probes/relevance-probe.json")
SUITE = os.path.join(ROOT, "eval/replay/sim/spec-conformance.json")
FIXTURES = os.path.join(ROOT, "eval/replay/fixtures")
MW = "http://127.0.0.1:9000"
KEY = os.environ.get("MEDIA_WORKER_API_KEY", "")
Q_CAP, P_CAP, N_PASSAGES = 2000, 300, 12


def post(path, body):
    req = urllib.request.Request(MW + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-API-Key": KEY})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def state(question, passages):
    lines = [f"[{i + 1}] {(p.get('text') or '')[:P_CAP]}".replace("\n", " ") for i, p in enumerate(passages[:N_PASSAGES])]
    return f"Learner's latest message:\n{question[:Q_CAP]}\n\nRetrieved passages (title and opening):\n" + "\n".join(lines)


def p_same(question, passages, q):
    d = post("/v1/systemone", {"state": state(question, passages), "questions": [q],
                               "caller": "eval-relevance-probe"})["decisions"][0]
    probs = d.get("probabilities") or {}
    return probs.get("same"), d.get("abstained")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    raw = open(PROBE, "rb").read()
    lock = open(PROBE.replace(".json", ".lock")).read().strip()
    if hashlib.sha256(raw).hexdigest() != lock:
        raise SystemExit("probe file changed after freezing")
    cfg = json.loads(raw)
    suite = {t["id"]: t for t in json.load(open(SUITE))["turns"]}
    cases = []
    for f in cfg["stay_fixtures"]:
        for l in open(os.path.join(FIXTURES, f + ".jsonl")):
            r = json.loads(l)
            cases.append(("stay", r["case_id"], r["question"], r["passages"]))
    for label, key in (("stay", "stay_suite_turns"), ("away", "away_suite_turns"), ("ambiguous", "ambiguous_suite_turns")):
        for tid in cfg[key]:
            cases.append((label, tid, suite[tid]["message"], None))
    for i, q in enumerate(cfg["away_new"]):
        cases.append(("away", f"new{i + 1:02d}", q, None))
    os.makedirs(a.out, exist_ok=True)
    out = open(os.path.join(a.out, "rows.jsonl"), "w")
    rows = []
    for label, cid, question, passages in cases:
        if passages is None:
            passages = post("/retrieve", {"q": question, "n": N_PASSAGES, "frames": False})["results"]
        row = {"label": label, "id": cid, "n_passages": len(passages),
               "first_titles": [(p.get("text") or "").split("\n", 1)[0][:90] for p in passages[:3]]}
        for name, q in cfg["questions"].items():
            row[name], row[name + "_abstained"] = p_same(question, passages, q)
        rows.append(row)
        out.write(json.dumps(row) + "\n")
        out.flush()
        print(f"{label:9s} {cid:40s} primary={row['primary']:.3f} alternate={row['alternate']:.3f}", flush=True)
    t = cfg["threshold"]
    for name in cfg["questions"]:
        stay = [r for r in rows if r["label"] == "stay"]
        away = [r for r in rows if r["label"] == "away"]
        false_route = [r["id"] for r in stay if r[name] is None or r[name] < t]
        caught = [r for r in away if r[name] is not None and r[name] < t]
        ok = len(false_route) <= 1 and len(caught) >= 0.8 * len(away)
        print(f"\n[{name}] stay falsely routed: {len(false_route)}/{len(stay)} {false_route}")
        print(f"[{name}] away caught: {len(caught)}/{len(away)}  -> gate {'PASS' if ok else 'FAIL'}")


if __name__ == "__main__":
    main()
