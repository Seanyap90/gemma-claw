#!/usr/bin/env python3
"""Coding-agent test: E4B writes a parser program for the learner's paste; the program runs in a throwaway
sandbox container; its validated facts are written as a facts file for run.py (variant op "case_facts").
Measurement only.

  python3 eval/replay/codegen.py --suite day26-netpol --suite day33-ingress --suite lab-holdout \
      --cases-file eval/replay/interpreter_cases.txt --programs 3 --out facts/coder-v1.json

Sandbox: docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges
--user 65534 --memory 256m --pids-limit 64, python:3.12-slim, 10 s; program + paste via stdin, JSON on stdout.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from interpret import recent_history  # noqa: E402

LLAMA_URL = os.environ.get("LLAMA_URL", "http://localhost:8080")
SCHEMA = {"type": "object", "properties": {"code": {"type": "string"}, "explanation": {"type": "string"}},
          "required": ["code", "explanation"]}
HARNESS = r'''
import json, sys
payload = json.loads(sys.stdin.read())
ns = {}
exec(compile(payload["code"], "<generated>", "exec"), ns)
out = ns["parse"](payload["text"])
print(json.dumps(out, default=str))
'''
SANDBOX = ["docker", "run", "--rm", "-i", "--network", "none", "--read-only", "--cap-drop", "ALL",
           "--security-opt", "no-new-privileges", "--user", "65534:65534", "--memory", "256m",
           "--pids-limit", "64", "python:3.12-slim", "python", "-I", "-c", HARNESS]


def llm(messages, seed):
    body = {"model": "local-model", "temperature": 0.7, "seed": seed, "max_tokens": 2500, "messages": messages,
            "response_format": {"type": "json_schema", "json_schema": {"name": "program", "strict": True,
                                                                       "schema": SCHEMA}},
            "chat_template_kwargs": {"enable_thinking": False}, "dry_multiplier": 0.0, "repeat_penalty": 1.0}
    req = urllib.request.Request(LLAMA_URL + "/v1/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(json.load(r)["choices"][0]["message"]["content"])


def sandbox_run(code, text):
    try:
        p = subprocess.run(SANDBOX, input=json.dumps({"code": code, "text": text}), capture_output=True,
                           text=True, timeout=20)
    except subprocess.TimeoutExpired:
        return None, "timeout"
    if p.returncode != 0:
        return None, (p.stderr or "").strip().splitlines()[-1][:400] if p.stderr else f"exit {p.returncode}"
    try:
        return json.loads(p.stdout), None
    except json.JSONDecodeError:
        return None, "output was not JSON: " + p.stdout[:200]


def norm(s):
    return re.sub(r"\s+", " ", str(s)).strip().lower()


def validate(out, paste):
    """Keep facts whose source_line is in the paste and whose value is in that line; keep conclusions whose
    based_on names all survived."""
    if not isinstance(out, dict):
        return None
    p = norm(paste)
    facts = [f for f in out.get("facts", []) if isinstance(f, dict) and f.get("source_line")
             and norm(f["source_line"]) in p and norm(f.get("value", "")) in norm(f["source_line"])]
    names = {f.get("name") for f in facts}
    raw_concl = out.get("conclusions", []) or [
        {"statement": f"{c.get('statement')} -> {c.get('result')}", "based_on": c.get("based_on")}
        for c in out.get("checks", []) if isinstance(c, dict)]
    concl = [c for c in raw_concl if isinstance(c, dict) and c.get("statement")
             and all(b in names for b in (c.get("based_on") or []))]
    return {"facts": facts, "conclusions": concl,
            "dropped_facts": len(out.get("facts", [])) - len(facts),
            "dropped_conclusions": len(raw_concl) - len(concl)}


def to_facts(v):
    fields = [f"{f['name']} = {f['value']}  (line: \"{f['source_line'].strip()[:160]}\")" for f in v["facts"]]
    meanings = [c["statement"] for c in v["conclusions"]]
    return {"fields": fields or ["(no validated facts)"], "meanings": meanings or ["(no validated conclusions)"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", action="append", required=True)
    ap.add_argument("--cases-file", required=True)
    ap.add_argument("--programs", type=int, default=3, help="programs generated per case (different seeds)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--prompt", default="prompts/coder.md")
    ap.add_argument("--vote", action="store_true",
                    help="keep a fact/check only if >=2 programs produce it (same name+value / same statement result)")
    args = ap.parse_args()
    want = [l.strip() for l in open(args.cases_file) if l.strip() and not l.startswith("#")]
    fixtures = {}
    for s in args.suite:
        for line in open(HERE / "fixtures" / f"{s}.jsonl"):
            f = json.loads(line)
            fixtures[f["case_id"]] = f
    system = (HERE / args.prompt).read_text()
    facts, raw = {}, {}
    for cid in want:
        f = fixtures[cid]
        hist = recent_history(f["text"])
        user = (f"Recent conversation (for context only):\n{hist}\n\n---\n\n" if hist else "") + \
               f"Learner's latest message:\n{f['question']}"
        attempts, chosen, t0 = [], None, time.monotonic()
        for k in range(args.programs):
            msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
            rec = {"seed": 21 + k}
            try:
                prog = llm(msgs, 21 + k)
                out, err = sandbox_run(prog["code"], f["question"])
                if err:  # one repair round: show the error, ask for a fixed program
                    rec["first_error"] = err
                    msgs += [{"role": "assistant", "content": json.dumps(prog)},
                             {"role": "user", "content": f"Running parse(text) failed: {err}\nReturn a fixed program."}]
                    prog = llm(msgs, 121 + k)
                    out, err = sandbox_run(prog["code"], f["question"])
                rec.update({"code": prog["code"], "explanation": prog.get("explanation"), "error": err})
                if not err:
                    v = validate(out, f["question"])
                    rec["validated"] = v
                    if v and (v["facts"] or v["conclusions"]) and chosen is None:
                        chosen = v
            except Exception as e:  # noqa: BLE001
                rec["error"] = f"{type(e).__name__}: {e}"
            attempts.append(rec)
        ran = sum(1 for a in attempts if not a.get("error"))
        if args.vote:
            from collections import Counter
            valid = [a["validated"] for a in attempts if a.get("validated")]
            def fkey(x):  # programs name facts differently; match on what was extracted, from where
                return (norm(x.get("value", "")), norm(x.get("source_line", "")))
            def ckey(c, v):
                vals = {x["name"]: norm(x.get("value", "")) for x in v["facts"]}
                res = "fail" if c["statement"].rstrip().endswith("-> fail") else "pass"
                return (frozenset(vals.get(b, b) for b in (c.get("based_on") or [])), res)
            fc = Counter(k for v in valid for k in {fkey(x) for x in v["facts"]})
            cc = Counter(k for v in valid for k in {ckey(c, v) for c in v["conclusions"]})
            vfacts, vconcl, seen, seenc = [], [], set(), set()
            for v in valid:
                for x in v["facts"]:
                    k = fkey(x)
                    if fc[k] >= 2 and k[0] and k not in seen:
                        seen.add(k); vfacts.append(x)
                for c in v["conclusions"]:
                    k = ckey(c, v)
                    if cc[k] >= 2 and k not in seenc:
                        seenc.add(k); vconcl.append(c)
            chosen = {"facts": vfacts, "conclusions": vconcl} if (vfacts or vconcl) else None
        if chosen:
            facts[cid] = to_facts(chosen)
        raw[cid] = {"attempts": attempts, "programs_ran": ran}
        print(f"{cid}: ran {ran}/{len(attempts)}, chosen={'yes' if chosen else 'no'}"
              f"{' facts=' + str(len(chosen['facts'])) + ' concl=' + str(len(chosen['conclusions'])) if chosen else ''}"
              f" ({time.monotonic() - t0:.0f}s)", flush=True)
    out = HERE / args.out
    out.write_text(json.dumps({"_comment": "Coding-agent facts (E4B-written parser, sandbox-run, validated). "
                               "Measurement only.", **facts}, indent=2, ensure_ascii=False))
    out.with_suffix(".raw.json").write_text(json.dumps(raw, indent=2, ensure_ascii=False))
    print("wrote", out)


if __name__ == "__main__":
    main()
