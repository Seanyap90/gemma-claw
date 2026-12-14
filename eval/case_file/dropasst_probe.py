#!/usr/bin/env python3
"""Does the model's own earlier answer in the history cause Day 37 t09's failure? (Reset-is-not-recovery hypothesis.)
Same setup as p1_probe.py (exact run-001 t09 prompt, production system prompt, today's evidence blocks, llama-server
direct); the ONLY change in a "-drop" arm is that the Assistant turns are deleted from the "Recent conversation"
block. User turns, budget, source, question and facts are untouched (refilling the freed budget with older user
pastes would add learner facts and confound the test).

  F0-full  today's evidence, history as sent          (control; 0/3 on 2026-12-08)
  F0-drop  today's evidence, Assistant turns removed
  R1-full  + P1 case-file render (v3), history as sent
  R1-drop  + P1 case-file render (v3), Assistant turns removed

Reads the live services; changes nothing.   python3 eval/case_file/dropasst_probe.py OUT.json [N]"""
import json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p1_probe  # noqa: E402

REPO = p1_probe.REPO
HEAD, TAIL = "Recent conversation:\n\n", "\n\n---\n\nQuestion: "


def drop_assistant(text):
    """Remove Assistant turns from the history block; return (new_text, removed_text)."""
    s, e = text.index(HEAD) + len(HEAD), text.rindex(TAIL)
    turns = re.split(r"\n\n(?=(?:User|Assistant): )", text[s:e])
    keep = [t for t in turns if t.startswith("User: ")]
    gone = [t for t in turns if t.startswith("Assistant: ")]
    assert len(keep) + len(gone) == len(turns), "unparsed history entry"
    if not keep:  # no user turns left -> drop the whole section, as formatRecentHistory does for an empty window
        return text[:text.index(HEAD)] + text[e + len("\n\n---\n\n"):], "\n\n".join(gone)
    return text[:s] + "\n\n".join(keep) + text[e:], "\n\n".join(gone)


def main(out_path, n=3):
    src = open(os.path.join(REPO, "eval/runs/harness-research/casefile_probe.py")).read()
    ns = {}
    exec(src.split("CASE = ")[0].replace("OUT, N = sys.argv[1], int(sys.argv[2])", ""), ns)
    exec("BASH = " + src.split("\nBASH = ")[1].split("\nrows = []")[0], ns)
    http, key = ns["http"], ns["KEY"]
    full = ns["prompt_with"]("tell me all 3 resources")
    dropped, removed = drop_assistant(full)
    assert len(full) - len(dropped) >= len(removed) > 0
    print(f"history: removed {len(removed)} chars of Assistant text; 'Name: redis' in removed: "
          f"{'Name: redis' in removed}; in kept prompt: {'Name: redis' in dropped}", flush=True)
    render = p1_probe.case_blocks()["t09"]
    q = full[full.rfind("Question: ") + 10:]
    body = {"grounding": {"question": q}, "user_text": q}
    today = "\n\n".join(filter(None, (
        http(f"http://127.0.0.1:9000/diagnosis/{p}", body, {"X-API-Key": key}, 300).get("evidence_block", "")
        for p in ("interpreter", "interpret"))))
    arms = {"F0-full": (full, ""), "F0-drop": (dropped, ""), "R1-full": (full, render), "R1-drop": (dropped, render)}
    rows = []
    for k in range(n):  # interleaved, so server drift hits every arm alike
        for arm, (text, extra) in arms.items():
            facts = "\n\n".join(filter(None, (today, extra)))
            reply = http("http://127.0.0.1:8080/v1/chat/completions", {
                "model": "local-model", "tools": [ns["BASH"]], "max_tokens": 8192,
                "dry_multiplier": 0.0, "repeat_penalty": 1.0,
                "messages": [{"role": "system", "content": ns["system"]},
                             {"role": "user", "content": text + ("\n\n" + facts if facts else "")}]})
            msg = reply["choices"][0]["message"]
            answer = msg.get("content") or ""
            rows.append({"turn": "t09", "arm": arm, "k": k, "prompt_tokens": reply.get("usage", {}).get("prompt_tokens"),
                         "case_chars": len(extra), "tool_calls": len(msg.get("tool_calls") or []), "answer": answer})
            json.dump({"removed_history": removed, "today_block": today, "render": render, "rows": rows},
                      open(out_path, "w"), indent=1, ensure_ascii=False)
            print(arm, k, "prompt_tokens", rows[-1]["prompt_tokens"], "chars", len(answer),
                  "tool_calls", rows[-1]["tool_calls"], flush=True)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 3)
