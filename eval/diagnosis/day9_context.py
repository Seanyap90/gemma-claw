#!/usr/bin/env python3
"""DD-0-1: the copied-from-example fixture (DD-SPEC ADR-DD5, DD-3-4's
generic check). Deterministic, no model: asserts the CORPUS still holds the
Day 9 example whose `ENV: demo` selector the learner copied, and that those
tokens are absent from the lab's observed pod labels. If the corpus is
re-ingested and this passage disappears, DD-3-4's test data must be refreshed.

  python3 eval/diagnosis/day9_context.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
import scenarios as sc  # noqa: E402


def main():
    ps = common.retrieve("service selector env demo nodePort labels", n=8, source_id=sc.DAY9_SOURCE_ID)
    hit = next((p for p in ps if all(t.lower() in p["text"].lower() for t in sc.COPIED_TOKENS)
                and "selector" in p["text"].lower()), None)
    observed = {t for kv in sc.LAB_POD_LABELS.items() for t in kv}
    copied = [t for t in sc.COPIED_TOKENS if t in sc.T1 and t not in observed]
    ok = hit is not None and copied == list(sc.COPIED_TOKENS)
    print(f"Day 9 example passage found: {hit is not None}"
          + (f" (chunk {hit['chunk_index']})" if hit else ""))
    print(f"tokens in learner YAML, in example, absent from observed state: {copied}")
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
