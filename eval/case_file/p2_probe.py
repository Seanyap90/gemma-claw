#!/usr/bin/env python3
"""Pre-deploy check of the P2 render (not the gate): the exact run-001 note-chat prompts goclaw got for Day 37
t01/t07/t09 + production system prompt, sent straight to llama-server with
  F0 = today's two evidence blocks   |   R2 = the same + the case file with meanings (DIAGNOSIS_CASE_FILE=facts+rules)
rendered from t01..tN through interpret(), as the deployed code would. Reads the live services; changes nothing.
Caveat (as P1's probe): run-001's history already holds that run's wrong claims; the real gate builds its own.

  python3 eval/case_file/p2_probe.py OUT.json [N] [--show]"""
import json, os, sqlite3, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import extract, p1_probe  # noqa: E402

REPO = p1_probe.REPO
PLAN = (("t01", "all my pods are running"), ("t07", "can we start fixing?"), ("t09", "tell me all 3 resources"))


def case_blocks(value="facts+rules"):
    episodes, interpret, casefile = p1_probe.diagnosis()
    os.environ["DIAGNOSIS_CASE_FILE"] = value
    conn = sqlite3.connect(":memory:")
    store = episodes.EpisodeStore(lambda: conn); store._keep_open = True; store.ensure_table()
    out = {}
    for turn, text in extract.pastes("day37-voting"):
        block = interpret.interpret({"conversationKey": "note-probe", "question": text, "passages": []}, "",
                                    store=store)["evidence_block"]
        at = block.find(casefile.HEADER)
        out[turn] = block[at:] if at >= 0 else ""
    return out


def main(out_path, n=3, show=False):
    blocks = case_blocks()
    if show:
        for turn, _ in PLAN:
            print(f"===== R2 block at {turn} ({len(blocks[turn])} chars) =====\n{blocks[turn]}\n")
        return
    src = open(os.path.join(REPO, "eval/runs/harness-research/casefile_probe.py")).read()
    ns = {}
    exec(src.split("CASE = ")[0].replace("OUT, N = sys.argv[1], int(sys.argv[2])", ""), ns)
    exec("BASH = " + src.split("\nBASH = ")[1].split("\nrows = []")[0], ns)
    http, key = ns["http"], ns["KEY"]
    prompts = {}
    for turn, marker in PLAN:
        p = ns["prompt_with"](marker)
        assert p, f"no run-001 prompt for {turn}"
        prompts[turn] = p
    rows = []
    for k in range(n):          # interleaved: drift hits every arm alike
        for turn, _ in PLAN:
            text = prompts[turn]
            q = text[text.rfind("Question: ") + 10:]
            body = {"grounding": {"question": q}, "user_text": q}
            today = "\n\n".join(filter(None, (
                http(f"http://127.0.0.1:9000/diagnosis/{p}", body, {"X-API-Key": key}, 300).get("evidence_block", "")
                for p in ("interpreter", "interpret"))))
            for arm, extra in (("F0", ""), ("R2", blocks[turn])):
                facts = "\n\n".join(filter(None, (today, extra)))
                reply = http("http://127.0.0.1:8080/v1/chat/completions", {
                    "model": "local-model", "tools": [ns["BASH"]], "max_tokens": 8192,
                    "dry_multiplier": 0.0, "repeat_penalty": 1.0,
                    "messages": [{"role": "system", "content": ns["system"]},
                                 {"role": "user", "content": text + ("\n\n" + facts if facts else "")}]})
                answer = reply["choices"][0]["message"].get("content") or ""
                rows.append({"turn": turn, "arm": arm, "k": k, "prompt_tokens": reply.get("usage", {}).get("prompt_tokens"),
                             "case_chars": len(extra), "answer": answer})
                json.dump({"blocks": {t: blocks[t] for t, _ in PLAN}, "rows": rows},
                          open(out_path, "w"), indent=1, ensure_ascii=False)
                print(turn, arm, k, "prompt_tokens", rows[-1]["prompt_tokens"], "chars", len(answer), flush=True)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    main(args[0] if args else "", int(args[1]) if len(args) > 1 else 3, show="--show" in sys.argv)
