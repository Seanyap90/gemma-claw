#!/usr/bin/env python3
"""DD-0-2: the sufficiency decision -- do the corpus-wide top-8 passages
contain what is needed? -- for items carrying a `sufficient` label
(off-topic probes = no by construction; selected real questions = yes,
basis "assumed-covered"). Long-prompt case (~1.5-2k tokens), as H1-async
would see it. Prints the first passage head per item so the assumed labels
can be eyeballed.

  python3 eval/diagnosis/sufficiency.py [--labels ...] [--run-dir DIR]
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
    run_dir = Path(args.run_dir) if args.run_dir else common.new_run_dir("sufficiency")
    items = [it for it in common.load_jsonl(args.labels) if it.get("sufficient") is not None]
    cache = {}

    def state(it):
        if it["id"] not in cache:
            ps = common.retrieve(it["text"], n=8)
            print(f"    [{it['id']}] top passage: {ps[0]['text'][:70]!r}" if ps else f"    [{it['id']}] no passages")
            block = "\n\n".join(f"[source_id: {p['source_id']} | chunk: {p['chunk_index']}]\n{p['text']}" for p in ps)
            cache[it["id"]] = f"Retrieved passages:\n\n{block}\n\nLearner question:\n{it['text']}"
        return cache[it["id"]]

    print(f"== sufficient ({len(items)} items)")
    run_question(items, Q.SUFFICIENCY, state, run_dir / "decisions.jsonl")
    common.write_json(run_dir / "meta_sufficiency.json", {"model_id": common.model_id(), "labels": args.labels})


if __name__ == "__main__":
    main()
