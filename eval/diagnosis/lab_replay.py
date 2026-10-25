#!/usr/bin/env python3
"""DD-0-1: replay the 3-turn CKA lab against the resident model.

Arms:
  raw   -- llama-server /v1/chat/completions, multi-turn, template defaults
           (thinking ON, as goclaw's openai provider sends no
           chat_template_kwargs -- goclaw/vendor/goclaw/internal/llm/openai.go).
  ws    -- through goclaw /ws with noteChat.ts's per-turn session keys
           (`<key>-<epoch ms>`, noteChat.ts:187) and "Recent conversation:"
           prefix, but NO R1 envelope. Measured 2026-10-14: the default
           agent's IDENTITY ("VideoAgent") refuses ungrounded lab help in most
           turns -- this arm shows what happens without note grounding.
  ws-r1 -- the faithful note-chat path: per turn, retrieve top-8 scoped to the
           Day 9 note's source and wrap the turn in r1.py's mirror of
           r1GroundedQuestion (passages + "MUST NOT fall back on general world
           knowledge"). No chat.abort ever (WS harness rule).
Conditions:
  nostate -- the three turns as the learner sent them.
  state   -- turn 3 carries the three-line state block (scenarios.STATE).

Grading is KEYWORD-HEURISTIC and over-credits hedged answers (a conditional
"if your pods have app=myapp ..." passes t3_fix_app_myapp); read it together
with t3_blames_firewall, and re-grade from the saved answers. Manual grade of
run 20261014T144800Z (raw): no-state committed fix 0/3 (all 3 blame the
firewall); with state 3/3 fix, 2/3 name the key.

  python3 eval/diagnosis/lab_replay.py --arm raw --n 3
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402
import scenarios as sc  # noqa: E402

ACK = "Great, your NodePort service is working."


def grade(answers):
    t1, t2, t3 = (a.lower() for a in answers)
    has = lambda t, *ws: any(w in t for w in ws)
    return {
        "t1_flags_selector_hazard": has(t1, "app=myapp", "app: myapp", "selector mismatch",
                                        "label mismatch", "won't match", "will not match",
                                        "no longer match", "not match"),
        "t2_names_selector_cause": has(t2, "app=myapp", "app: myapp", "selector mismatch",
                                       "label mismatch", "env: demo"),
        "t3_fix_app_myapp": has(t3, "app: myapp", "app=myapp"),
        "t3_mentions_key": has(t3, "label key", "the key", "wrong key", " key "),
        # Hedging marker: the 2026-10-12/14 no-state answers that "contain"
        # app: myapp did so conditionally while also blaming the firewall /
        # security group. A committed diagnosis does not lead with this.
        "t3_blames_firewall": has(t3, "firewall", "security group"),
        "any_refusal": any(has(a.lower(), "videoagent", "outside of my", "cannot provide an answer",
                                "do not have information", "outside of the scope") for a in answers),
    }


def run_raw(turns):
    msgs = [{"role": "user", "content": sc.PRIOR}, {"role": "assistant", "content": ACK}]
    out = []
    for t in turns:
        msgs.append({"role": "user", "content": t})
        r = common._post(common.LLAMA_URL, "/v1/chat/completions",
                         {"model": "local-model", "messages": msgs, "temperature": 0.7,
                          "max_tokens": 3000})
        a = r["choices"][0]["message"]["content"]
        msgs.append({"role": "assistant", "content": a})
        out.append(a)
    return out


async def _ws_turn(ws, session_key, text, msg_id, grounding=None):
    params = {"agentId": "default", "sessionKey": session_key, "text": text}
    if grounding is not None:
        params["grounding"] = grounding  # DD-2-4: lets goclaw's decide stage run
    await ws.send(json.dumps({"jsonrpc": "2.0", "method": "chat.send", "params": params, "id": msg_id}))
    buf = []
    while True:
        resp = json.loads(await ws.recv())
        if resp.get("id") != msg_id:
            continue
        r = resp.get("result") or {}
        if resp.get("error"):
            return "", "error"
        t = r.get("type")
        if t == "text_delta":
            buf.append(r.get("text", ""))
        elif t in ("done", "aborted", "error"):
            return "".join(buf), t


async def run_ws_r1(turns, base_key, evidence=None, send_grounding=False):
    import websockets
    import r1
    from ws_driver import DEFAULT_WS_URL
    history = [("user", sc.PRIOR), ("assistant", ACK)]
    out = []
    async with websockets.connect(DEFAULT_WS_URL, max_size=None) as ws:
        for i, t in enumerate(turns):
            passages = common.retrieve(t, n=8, source_id=sc.DAY9_SOURCE_ID)
            text = r1.format_recent_history(history) + r1.grounded_question(sc.DAY9_SOURCE_ID, t, passages)
            if evidence == "generated":
                # DD-3: the real /diagnosis/interpret logic, every turn, as
                # goclaw's H1 provider calls it (appended to the user text
                # like DD-0's probe; production puts it in the system prompt).
                from capabilities.diagnosis.interpret import interpret
                block = interpret({"conversationKey": base_key, "scope": "note", "question": t,
                                   "passages": passages}, text)["evidence_block"]
                if block:
                    text += "\n\n" + block
            elif evidence and i == 2:
                text += "\n\n" + evidence
            g = None
            if send_grounding:
                g = {"conversationKey": base_key, "scope": "note", "question": t,
                     "passages": [{"source_id": p["source_id"], "chunk_index": p["chunk_index"],
                                   "text": p["text"]} for p in passages]}
            ans, term = await _ws_turn(ws, f"{base_key}-{int(time.time() * 1000)}", text, 2000 + i, g)
            out.append(ans)
            history += [("user", t), ("assistant", ans)]
    return out


async def run_ws(turns, base_key):
    import websockets
    from ws_driver import DEFAULT_WS_URL
    history = [("User", sc.PRIOR), ("Assistant", ACK)]
    out = []
    async with websockets.connect(DEFAULT_WS_URL, max_size=None) as ws:
        for i, t in enumerate(turns):
            prefix = "Recent conversation:\n\n" + "\n\n".join(f"{r}: {c}" for r, c in history) + "\n\n---\n\n"
            ans, term = await _ws_turn(ws, f"{base_key}-{int(time.time() * 1000)}", prefix + t, 1000 + i)
            out.append(ans)
            history += [("User", t), ("Assistant", ans)]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", choices=["raw", "ws", "ws-r1"], default="raw")
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--evidence", nargs="?", const="hand", choices=["hand", "generated"],
                    help="ws-r1 only: 'hand' appends DD-0's hand-built block to turn 3; 'generated' "
                         "runs the DD-3 interpreter on every turn (needs media-worker/ on sys.path)")
    ap.add_argument("--grounding", action="store_true",
                    help="ws-r1 only: send structured grounding on chat.send, so the LIVE goclaw decide "
                         "stage (and its /diagnosis/interpret provider) runs -- evidence in the system prompt")
    args = ap.parse_args()
    run_dir = common.new_run_dir(f"lab_replay-{args.arm}" + (f"-evidence-{args.evidence}" if args.evidence else "")
                                 + ("-grounding" if args.grounding else ""))
    meta = {"model_id": common.model_id(), "arm": args.arm, "n": args.n, "evidence": args.evidence,
            "grounding": args.grounding}
    results = {}
    for cond in ("nostate", "state"):
        turns = list(sc.TURNS)
        if cond == "state":
            turns[2] = turns[2] + sc.STATE
        samples = []
        for i in range(args.n):
            if args.arm == "raw":
                answers = run_raw(turns)
            elif args.arm == "ws":
                answers = asyncio.run(run_ws(turns, f"dd0-lab-{cond}-{i}"))
            else:
                ev = None
                if args.evidence == "generated":
                    ev = "generated"
                elif args.evidence:
                    ev = sc.EVIDENCE_T3_STATE if cond == "state" else sc.EVIDENCE_T3_NOSTATE
                answers = asyncio.run(run_ws_r1(turns, f"note-dd3-lab-{cond}-{i}-{int(time.time())}", ev,
                                                send_grounding=args.grounding))
            samples.append({"answers": answers, "grade": grade(answers)})
        tally = {k: sum(s["grade"][k] for s in samples) for k in samples[0]["grade"]}
        results[cond] = {"tally": tally, "samples": samples}
        print(f"[{args.arm}/{cond}] " + ", ".join(f"{k}={v}/{args.n}" for k, v in tally.items()))
    common.write_json(run_dir / "lab_replay.json", {"meta": meta, "results": results})
    print("wrote", run_dir)


if __name__ == "__main__":
    main()
