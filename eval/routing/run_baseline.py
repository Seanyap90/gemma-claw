#!/usr/bin/env python3
"""P7-1 (NITRO-CKO-BACKLOG.md): record the existing five-way router's
(goclaw/workspace-default/IDENTITY.md) routing-accuracy baseline against
`queries.py`, before P7-2/P7-3 touch anything. Read-only against the router
(the Do-not-modify): this only sends chat messages and, for the ingest cases,
re-triggers an already-ingested URL (I-NC1 idempotent ingest).

Talks to the SAME goclaw /ws surface eval/oracle/compare_answer.py's arms use
(frontend/docs/chat-ws-contract.md), one session per case, sessionKey
"routing-eval-<case id>". Setup turns run to `done`; the scored (last) turn
is aborted right after its routing decision is observable, so a full deep
dive / full generation never has to complete just to see WHICH tool fired.

Usage:
  python3 eval/routing/run_baseline.py [--case ID ...]
"""
import argparse
import asyncio
import functools
import json
import sys
import time
from pathlib import Path

import websockets

sys.path.insert(0, str(Path(__file__).resolve().parent))
from queries import CASES

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# DE2E-C5 (DE2E-BACKLOG.md): extracted into eval/ws_driver.py so this file
# and DE2E's Layer B agent tests share one WS-driving implementation.
# Behavior here is unchanged -- WS_URL/cleanup_session/send_and_wait_done are
# the module's own defaults; NEGATIVE_GRACE_SEC still lives here and is
# passed through explicitly, exactly as before the extraction.
from ws_driver import DEFAULT_WS_URL as WS_URL
from ws_driver import cleanup_session, send_and_wait_done
from ws_driver import send_and_wait_routing as _send_and_wait_routing

EVAL_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = EVAL_ROOT / "runs" / "routing"

# Grace period for negative cases: long enough for a text-only reply to
# clearly be underway with no tool call, short enough not to wait out a full
# generation. Tool calls in this deployment start within a couple seconds of
# chat.send if they're going to happen at all (server.go dispatches the tool
# turn before any streamed prose in every observed case).
NEGATIVE_GRACE_SEC = 12

send_and_wait_routing = functools.partial(_send_and_wait_routing, grace_sec=NEGATIVE_GRACE_SEC)


async def run_case(case):
    # Each case must start from a clean session — a prior run's leftover
    # history (e.g. this same question already answered) can make the model
    # shortcut off in-context history instead of issuing a fresh tool call,
    # silently corrupting the very thing being measured. Clean up both
    # before (crash-recovery, since a raised exception below skips the
    # normal post-run cleanup) and after.
    session_key = f"routing-eval-{case['id']}"
    cleanup_session(session_key)
    try:
        async with websockets.connect(WS_URL, max_size=None) as ws:
            setup_calls = []
            for i, text in enumerate(case["turns"][:-1]):
                calls, _ = await send_and_wait_done(ws, session_key, text, f"setup{i}")
                setup_calls.append(calls)

            scored_text = case["turns"][-1]
            expect_none = case["expect"] is None
            tool_calls, terminal = await send_and_wait_routing(
                ws, session_key, scored_text, "scored", expect_none)
    finally:
        cleanup_session(session_key)

    actual = tool_calls[0] if tool_calls else None
    if expect_none:
        passed = actual is None
    else:
        passed = actual is not None and case["expect"] in actual
    return {
        "id": case["id"], "category": case["category"], "expect": case["expect"],
        "actual_first_tool_call": actual, "all_tool_calls": tool_calls,
        "setup_calls": setup_calls, "terminal": terminal, "pass": passed,
    }


async def main_async(case_ids):
    cases = [c for c in CASES if not case_ids or c["id"] in case_ids]
    results = []
    for c in cases:
        print(f"[{c['id']}] ({c['category']}) ...", end=" ", flush=True)
        try:
            r = await run_case(c)
        except Exception as e:  # noqa: BLE001 — record and keep going
            r = {"id": c["id"], "category": c["category"], "expect": c["expect"],
                 "actual_first_tool_call": None, "error": str(e), "pass": False}
        print("PASS" if r.get("pass") else f"FAIL (got {r.get('actual_first_tool_call')!r})")
        results.append(r)
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", action="append", default=[], help="run only these case ids (repeatable)")
    args = ap.parse_args()

    results = asyncio.run(main_async(args.case))

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H%M%SZ", time.gmtime())
    out_path = OUT_DIR / f"baseline-{stamp}.json"

    n = len(results)
    n_pass = sum(1 for r in results if r.get("pass"))
    by_cat = {}
    for r in results:
        c = r["category"]
        by_cat.setdefault(c, [0, 0])
        by_cat[c][1] += 1
        if r.get("pass"):
            by_cat[c][0] += 1

    summary = {
        "timestamp": stamp,
        "n_cases": n,
        "n_pass": n_pass,
        "accuracy": n_pass / n if n else None,
        "by_category": {c: {"pass": p, "total": t, "accuracy": p / t} for c, (p, t) in by_cat.items()},
        "results": results,
    }
    out_path.write_text(json.dumps(summary, indent=2))
    print(f"\n{n_pass}/{n} = {summary['accuracy']:.1%} overall")
    for c, (p, t) in sorted(by_cat.items()):
        print(f"  {c:12s} {p}/{t}")
    print(f"\nwritten to {out_path}")


if __name__ == "__main__":
    main()
