#!/usr/bin/env python3
"""Parity check: run the PRODUCTION interpret_paste capability (media-worker, trial run) on the
interpreter cases, with the same user-message layout interpret.py used, and write a raw file
interp_score.py can score next to the replay's own interpreter outputs.

  python3 eval/replay/prod_interpret.py --suite day26-netpol --suite day33-ingress --suite lab-holdout \
      --cases-file eval/replay/interpreter_cases.txt --out facts/prod-interpret-paste.raw.json
  python3 eval/replay/interp_score.py facts/interp-A-ledger.raw.json facts/prod-interpret-paste.raw.json

Trial runs are recorded in capability_runs; a succeeded one is the promotion evidence. Shares the GPU.
"""
import argparse
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from interpret import recent_history  # noqa: E402  -- the replay's own history window

MW = os.environ.get("MEDIA_WORKER_URL", "http://127.0.0.1:9000")
KEY = os.environ.get("MEDIA_WORKER_API_KEY", "")


def mw(method, path, body=None):
    req = urllib.request.Request(MW + path, data=json.dumps(body).encode() if body is not None else None,
                                 method=method, headers={"Content-Type": "application/json", "X-API-Key": KEY})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", action="append", required=True)
    ap.add_argument("--cases-file", required=True)
    ap.add_argument("--out", required=True, help="raw file path, relative to eval/replay/")
    args = ap.parse_args()
    want = [l.strip() for l in open(args.cases_file) if l.strip() and not l.startswith("#")]
    fixtures = {}
    for s in args.suite:
        for line in open(HERE / "fixtures" / f"{s}.jsonl"):
            f = json.loads(line)
            fixtures[f["case_id"]] = f
    raw = {}
    for cid in want:
        f = fixtures[cid]
        hist = recent_history(f["text"])
        user = (f"Recent conversation (for context only):\n{hist}\n\n---\n\n" if hist else "") + \
               f"Learner's latest message:\n{f['question']}"
        t0 = time.monotonic()
        run = mw("POST", "/capabilities/interpret_paste/run", {"trial": True, "question": user})
        while True:
            r = mw("GET", f"/capabilities/runs/{run['run_id']}")
            if r.get("state") not in ("queued", "running"):
                break
            time.sleep(2)
        out = r.get("output") or {}
        samples = out.get("_samples") or []
        if not samples:
            print(f"{cid}: run {r.get('state')} {r.get('error')}", flush=True)
            continue
        raw[cid] = {"run_id": run["run_id"], "state": r.get("state"),
                    "vote": {"verdict": out.get("verdict"), "agreement": (out.get("_vote") or {}).get("agreement"),
                             "observations": out.get("observations"), "quotes_dropped": out.get("_quotes_dropped")},
                    "samples": samples}
        print(f"{cid}: {r.get('state')} verdict {out.get('verdict')} {(out.get('_vote') or {}).get('counts')} "
              f"obs={len(out.get('observations') or [])} dropped={out.get('_quotes_dropped')} "
              f"({time.monotonic() - t0:.0f}s)", flush=True)
    (HERE / args.out).write_text(json.dumps(raw, indent=2, ensure_ascii=False))
    print("wrote", HERE / args.out)


if __name__ == "__main__":
    main()
