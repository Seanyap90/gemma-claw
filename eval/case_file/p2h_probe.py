#!/usr/bin/env python3
"""Offline check of the 'holds' lines (not a gate): exact run-001 note-chat prompts for Day 37 t07/t08/t09 + production
system prompt, straight to llama-server, R2 = facts+rules vs R2H = facts+rules+holds; everything else identical.
Primary measure: how often the answer changes the CORRECT podSelector (`Name: redis`). t07 is the clean turn (its
history holds no `Name: redis` yet; checked below); t08/t09 histories already carry run-001's misread.
Reads the live services; changes nothing.   python3 eval/case_file/p2h_probe.py OUT.json"""
import json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p1_probe, p2_probe  # noqa: E402

PLAN = (("t07", "can we start fixing?", 5), ("t08", "edit the deployment instead", 3), ("t09", "tell me all 3 resources", 3))
MISREAD = re.compile(r"Name:\s*\"?redis")


def main(out_path):
    r2, r2h = p2_probe.case_blocks("facts+rules"), p2_probe.case_blocks("facts+rules+holds")
    src = open(os.path.join(p1_probe.REPO, "eval/runs/harness-research/casefile_probe.py")).read()
    ns = {}
    exec(src.split("CASE = ")[0].replace("OUT, N = sys.argv[1], int(sys.argv[2])", ""), ns)
    exec("BASH = " + src.split("\nBASH = ")[1].split("\nrows = []")[0], ns)
    http, key = ns["http"], ns["KEY"]
    prompts = {}
    for turn, marker, _ in PLAN:
        p = ns["prompt_with"](marker); assert p, turn
        hist = p[p.find("Recent conversation:"):p.rfind("Question: ")] if "Recent conversation:" in p else ""
        print(f"{turn}: history carries `Name: redis`: {bool(MISREAD.search(hist))}", flush=True)
        prompts[turn] = p
    rows = []
    for k in range(max(n for _, _, n in PLAN)):
        for turn, _, n in PLAN:
            if k >= n:
                continue
            text = prompts[turn]; q = text[text.rfind("Question: ") + 10:]
            body = {"grounding": {"question": q}, "user_text": q}
            today = "\n\n".join(filter(None, (
                http(f"http://127.0.0.1:9000/diagnosis/{p}", body, {"X-API-Key": key}, 300).get("evidence_block", "")
                for p in ("interpreter", "interpret"))))
            for arm, block in (("R2", r2[turn]), ("R2H", r2h[turn])):
                reply = http("http://127.0.0.1:8080/v1/chat/completions", {
                    "model": "local-model", "tools": [ns["BASH"]], "max_tokens": 8192,
                    "dry_multiplier": 0.0, "repeat_penalty": 1.0,
                    "messages": [{"role": "system", "content": ns["system"]},
                                 {"role": "user", "content": text + "\n\n" + "\n\n".join(filter(None, (today, block)))}]})
                a = reply["choices"][0]["message"].get("content") or ""
                rows.append({"turn": turn, "arm": arm, "k": k, "misread": bool(MISREAD.search(a)), "answer": a})
                json.dump({"blocks": {"R2": {t: r2[t] for t, _, _ in PLAN}, "R2H": {t: r2h[t] for t, _, _ in PLAN}},
                           "rows": rows}, open(out_path, "w"), indent=1, ensure_ascii=False)
                print(turn, arm, k, "misread" if rows[-1]["misread"] else "-", len(a), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
