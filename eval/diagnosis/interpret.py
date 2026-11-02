#!/usr/bin/env python3
"""DD-0-1/DD-0-2: intent and has_observation decisions over the labelled set,
readout (both orders) vs production-shaped generation, identical option text.

The state is the learner's message alone -- the short-prompt case ADR-DD8's
H1-sync intent decision sees (`grounding.question`).

  python3 eval/diagnosis/interpret.py [--labels eval/diagnosis/labels/k8s.jsonl] [--run-dir DIR]
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
import questions as Q  # noqa: E402
from decisions import run_question  # noqa: E402

DEFAULT_LABELS = Path(__file__).resolve().parent / "labels" / "k8s.jsonl"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--labels", default=str(DEFAULT_LABELS))
    ap.add_argument("--run-dir")
    args = ap.parse_args()
    run_dir = Path(args.run_dir) if args.run_dir else common.new_run_dir("interpret")
    items = [it for it in common.load_jsonl(args.labels) if it["topic"] != "offtopic"]
    out = run_dir / "decisions.jsonl"
    state = lambda it: f"Learner message:\n{it['text']}"
    for q in (Q.INTENT, Q.HAS_OBSERVATION):
        print(f"== {q[0]} ({sum(1 for it in items if it.get(q[0]) is not None)} items)")
        run_question(items, q, state, out)
    common.write_json(run_dir / "meta_interpret.json", {"model_id": common.model_id(), "labels": args.labels})
    print("wrote", out)


if __name__ == "__main__":
    main()
