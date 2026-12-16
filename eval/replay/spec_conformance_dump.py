"""Dump a spec-conformance sim run for scoring by reading.

  python3 eval/replay/spec_conformance_dump.py eval/runs/spec-conformance/run-001 [--turn d01-k8s-rbac-role]

Prints, per turn and sample:
  - the frozen spec, must and must_not items;
  - the main answer;
  - every side card (general_reference, synthesized).
The labels are written by hand into SCORES.md: this script reads only and never scores. It touches no topic logic.
"""
import argparse
import json
import os

SUITE = os.path.join(os.path.dirname(__file__), "sim", "spec-conformance.json")


def card_text(row):
    out = []
    gr = row.get("general_reference")
    if gr:
        out.append(("general_reference (confidence %s)" % gr.get("confidence"), gr.get("answer") or ""))
    sy = row.get("synthesized")
    if sy:
        notes = "\n".join("- %s [%s]" % (n.get("point"), n.get("source")) for n in sy.get("from_notes") or [])
        body = "FROM NOTES:\n%s\nGENERAL: %s\nRECOMMENDATION: %s" % (
            notes, sy.get("from_general_knowledge") or "", sy.get("recommendation") or "")
        out.append(("synthesized (confidence %s)" % sy.get("confidence"), body))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--turn")
    a = ap.parse_args()
    suite = {t["id"]: t for t in json.load(open(SUITE))["turns"]}
    rows = [json.loads(l) for l in open(os.path.join(a.run, "answers.jsonl"))]
    for tid, t in suite.items():
        if a.turn and tid != a.turn:
            continue
        print("#" * 100)
        print("TURN %s [%s, %s, %s]" % (tid, t["split"], t["topic"], t["shape"]))
        print("SPEC:", json.dumps(t["spec"]))
        print("MUST:", *("\n  + " + m for m in t["must"]))
        print("MUST_NOT:", *("\n  - " + m for m in t["must_not"]))
        for r in sorted((r for r in rows if r["turn"] == tid), key=lambda r: r["sample"]):
            print("=" * 100)
            print("sample s%d  %ss  passages=%s  degraded=%s  claims=%s  error=%s" % (
                r["sample"], r["secs"], r["passages"], r["degraded"], r["claim_verify"], r["error"]))
            print("--- MAIN ANSWER ---")
            print(r["answer"])
            for title, body in card_text(r):
                print("--- CARD: %s ---" % title)
                print(body)


if __name__ == "__main__":
    main()
