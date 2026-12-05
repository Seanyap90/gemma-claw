#!/usr/bin/env python3
"""Factor ablation for one replay turn, sent straight to llama-server: which difference between the
goclaw path and the direct arm decides the outcome?

Factors (each 0 = direct arm as measured offline, 1 = what goclaw sends):
  S  system prompt: IDENTITY.md alone | IDENTITY.md + goclaw's suffix (agent identity, config path,
     configured-agents summary; goclaw/vendor/goclaw/internal/agent/context.go)
  T  tool definition: the replay's bash stub | goclaw's own bash tool definition
  F  facts block: the replay's frozen interpreter-A facts | the live /diagnosis/interpreter block

Everything else is held fixed: the prod-current user text, the /diagnosis/interpret evidence block
(conversationKey '' so no episode store is read or written), server-default sampling with DRY off
and repeat_penalty 1.0 (goclaw llama_grounded). No tool is executed: a tool call ends the sample
as 'tool_call'. Scored with the suite's locked criteria (scorer v2).

  python3 eval/replay/ablate_turn.py --suite day26-netpol --case d26-c17-curl-73-bytes-timeout --n 5
"""
import argparse
import collections
import itertools
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run  # noqa: E402
from checks import evaluate  # noqa: E402

GOCLAW_BASH = {"type": "function", "function": {
    "name": "bash",
    "description": "Execute a bash command and return its output. The command runs in a shell with a "
                   "configurable timeout (default 120 seconds).",
    "parameters": {"type": "object", "properties": {
        "command": {"type": "string", "description": "The bash command to execute"},
        "timeout": {"type": "integer", "description": "Timeout in seconds (default: 120)"}},
        "required": ["command"]}}}

# What assembleSystemPrompt appends after IDENTITY.md for the learner agent (context.go), with this
# deployment's goclaw.json5 (two agents, no channels).
GOCLAW_SUFFIX = (
    '\n\nYou are the "VideoAgent" agent (id: default).'
    "\n\nYour configuration file is at /home/goclaw/.goclaw/goclaw.json5 and your data directory is "
    "/home/goclaw/.goclaw."
    "\n\nConfigured agents:"
    "\n- VideoAgent (id: default, model: llama_grounded/local-model, tools: bash)"
    "\n- OperatorAgent (id: operator, model: llama/local-model, tools: bash, propose_capability, "
    "request_capability)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", required=True)
    ap.add_argument("--case", required=True)
    ap.add_argument("--variant", default="prod-current")
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--replay-facts", default="facts/interp-A-ledger.json")
    ap.add_argument("--out", help="raw answers file, relative to eval/replay/")
    ap.add_argument("--evidence-file", help="JSON with an 'evidence' block to use instead of a fresh one "
                                           "(e.g. the episode-store block the turn had in its conversation)")
    ap.add_argument("--cells", help="comma list of SFT cells to run, e.g. 111 (default: all 8)")
    args = ap.parse_args()

    fixtures = run.load_fixtures([args.suite], set(), None)
    ops = json.loads((HERE / "variants.json").read_text())[args.variant]
    for op in ops:
        if "refresh_passages" in op:
            run.refresh_passages(fixtures, op)
    fx = next(f for f in fixtures if f["case_id"] == args.case)
    text = run.apply_variant(fx["text"], ops, fx["case_id"])
    g = run.grounding(fx, "")
    evidence = (json.loads((HERE / args.evidence_file).read_text())["evidence"] if args.evidence_file else
                run.mw("POST", "/diagnosis/interpret", {"grounding": g, "user_text": text}).get("evidence_block", ""))
    live = run.mw("POST", "/diagnosis/interpreter", {"grounding": g, "user_text": fx["text"]},
                  timeout=300).get("evidence_block", "")
    frozen = run.facts_block(fx["case_id"], {"case_facts": args.replay_facts, "include": ["fields", "meanings"]})
    identity = (run.REPO / "goclaw" / "workspace-default" / "IDENTITY.md").read_text()
    criteria = next(c for c in json.loads((HERE / "suites" / f"{args.suite}.json").read_text())["cases"]
                    if c["id"] == args.case)["criteria"]

    raw, table = [], collections.defaultdict(collections.Counter)
    cells = [tuple(int(c) for c in x) for x in args.cells.split(",")] if args.cells else None
    for s, t, f in itertools.product((0, 1), repeat=3):
        if cells and (s, t, f) not in cells:
            continue
        system = identity + (GOCLAW_SUFFIX if s else "")
        facts = live if f else frozen
        # goclaw: provider blocks joined in config order (interpreter, then interpret), appended once
        user = text + "\n\n" + "\n\n".join(b for b in (facts.strip(), evidence.strip()) if b)
        for k in range(args.n):
            body = {"model": "local-model", "messages": [{"role": "system", "content": system},
                                                          {"role": "user", "content": user}],
                    "tools": [GOCLAW_BASH if t else run.BASH_TOOL], "max_tokens": 8192,
                    "dry_multiplier": 0.0, "repeat_penalty": 1.0}
            m = run.http("POST", run.LLAMA_URL + "/v1/chat/completions", body, timeout=600)["choices"][0]["message"]
            ans = m.get("content") or ""
            outcome = "tool_call" if m.get("tool_calls") else evaluate(criteria, ans, fx["question"])["outcome"]
            table[(s, t, f)][outcome] += 1
            raw.append({"S": s, "T": t, "F": f, "k": k, "outcome": outcome, "answer": ans,
                        "tool_calls": m.get("tool_calls")})
            print(f"S{s} T{t} F{f} #{k}: {outcome}", flush=True)
    print("\nfactor  S T F   outcomes")
    for key in sorted(table):
        print(f"        {key[0]} {key[1]} {key[2]}   {dict(table[key])}")
    if args.out:
        (HERE / args.out).write_text(json.dumps({"case": args.case, "evidence": evidence, "live_facts": live,
                                                 "frozen_facts": frozen, "rows": raw}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
