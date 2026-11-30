#!/usr/bin/env python3
"""Interpreter test: E4B reads the learner's paste on its own, with no course passages, and its voted output
is written as a facts file that run.py can inject (variant op "case_facts"). Measurement only.

  python3 eval/replay/interpret.py --suite day26-netpol --suite day33-ingress --suite lab-holdout \
      --cases-file eval/replay/interpreter_cases.txt --samples 3 --out facts/interpreter-v1.json

Calls llama-server the way media-worker capabilities do: system + user messages, JSON schema output, thinking
off, DRY off. Standard library only. Shares the production GPU.
"""
import argparse
import collections
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
LLAMA_URL = os.environ.get("LLAMA_URL", "http://localhost:8080")
SCHEMA = {
    "type": "object",
    "properties": {
        "reasoning": {"type": "string"},
        "observations": {"type": "array", "maxItems": 8, "items": {
            "type": "object",
            "properties": {"quote": {"type": "string"}, "meaning": {"type": "string"},
                           "certainty": {"type": "string", "enum": ["proves", "suggests"]}},
            "required": ["quote", "meaning", "certainty"]}},
        "verdict": {"type": "string", "enum": ["works", "fails", "partly", "unknown"]},
        "reason": {"type": "string"},
        "uncertain": {"type": "array", "maxItems": 3, "items": {
            "type": "object",
            "properties": {"point": {"type": "string"}, "command_to_check": {"type": "string"}},
            "required": ["point", "command_to_check"]}},
    },
    "required": ["observations", "verdict", "reason", "uncertain"],
}
SCHEMA_V1 = {**SCHEMA, "properties": {k: v for k, v in SCHEMA["properties"].items() if k != "reasoning"}}


def recent_history(text, messages=4, max_chars=1500):
    if not text.startswith("Recent conversation:"):
        return ""
    block = text[len("Recent conversation:\n\n"):text.find("\n\n---\n\n")]
    parts = re.split(r"\n\n(?=(?:User|Assistant): )", block)
    return "\n\n".join(p[:max_chars] for p in parts[-messages:])


def call(system, user, seed, temperature, schema=None):
    schema = schema or SCHEMA_V1
    body = {"model": "local-model", "temperature": temperature, "seed": seed, "max_tokens": 3000,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "interpretation", "strict": True,
                                                                       "schema": schema}},
            "chat_template_kwargs": {"enable_thinking": False}, "dry_multiplier": 0.0, "repeat_penalty": 1.0}
    req = urllib.request.Request(LLAMA_URL + "/v1/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(json.load(r)["choices"][0]["message"]["content"])


def man_page(tool):
    import subprocess
    try:
        out = subprocess.run(["man", tool], capture_output=True, text=True, timeout=20,
                             env={**os.environ, "MANWIDTH": "100", "MANPAGER": "cat"}).stdout
    except Exception:  # noqa: BLE001
        return ""
    return re.sub(r".\x08", "", out)


def doc_snippets(paste, max_chars=2500):
    """Topic-agnostic doc lookup (a stand-in for the reference shelf): for each tool the learner ran, take its
    local man page and pick (a) EXIT CODES entries for codes printed in the paste, (b) the 2 paragraphs sharing
    the most distinctive words with the paste."""
    tools = set()
    for line in paste.splitlines():
        for m in re.finditer(r"(?:^|[#$>]\s|--\s+)([a-z][\w.-]{1,20})\s", line):
            tools.add(m.group(1))
    codes = set(re.findall(r"\((\d{1,3})\)", paste)) | set(re.findall(r"exit code (\d{1,3})", paste))
    words = {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z-]{3,}", paste)}
    out = []
    for tool in sorted(tools):
        page = man_page(tool)
        if not page:
            continue
        lines = page.splitlines()
        ec = [i for i, l in enumerate(lines) if l.strip().upper() == "EXIT CODES"]
        if ec and codes:
            sect = lines[ec[0]:ec[0] + 400]
            for c in sorted(codes):
                for i, l in enumerate(sect):
                    if re.match(rf"^\s+{c}\s+\S", l):
                        out.append(f"[{tool} man page, EXIT CODES] {c}: " + " ".join(x.strip() for x in sect[i:i + 3]))
                        break
        paras = [p.strip() for p in re.split(r"\n\s*\n", page) if 80 < len(p.strip()) < 1500]
        scored = sorted(paras, key=lambda p: -len(words & {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z-]{3,}", p)}))
        for p in scored[:2]:
            out.append(f"[{tool} man page] " + re.sub(r"\s+", " ", p))
    text = "\n".join(out)
    return text[:max_chars]


def norm(s):
    return re.sub(r"\s+", " ", s).strip().lower()


def vote(samples, paste):
    """Majority verdict; observations from the first sample that holds it, dropping any quote that is not
    verbatim in the paste. No majority -> verdict 'unknown' (uncertain)."""
    verdicts = collections.Counter(s["verdict"] for s in samples)
    top, n = verdicts.most_common(1)[0]
    agreed = n >= 2 if len(samples) >= 3 else True
    pick = next(s for s in samples if s["verdict"] == top)
    p = norm(paste)
    obs = [o for o in pick["observations"] if o["quote"].strip() and norm(o["quote"]) in p]
    dropped = len(pick["observations"]) - len(obs)
    return {"verdict": top if agreed else "unknown", "agreement": f"{n}/{len(samples)}",
            "verdicts": dict(verdicts), "reason": pick["reason"], "observations": obs,
            "uncertain": pick["uncertain"], "quotes_dropped": dropped}


def to_facts(v):
    fields = [f"\"{o['quote'].strip()[:200]}\"" for o in v["observations"]]
    meanings = [f"{o['meaning']} ({o['certainty']})" for o in v["observations"]]
    meanings.append(f"Interpreter verdict: {v['verdict']} (agreement {v['agreement']}). {v['reason']}")
    meanings += [f"Uncertain: {u['point']} Check with: {u['command_to_check']}" for u in v["uncertain"]]
    return {"fields": fields or ["(no verbatim observations)"], "meanings": meanings}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", action="append", required=True)
    ap.add_argument("--cases-file", required=True, help="one case id per line")
    ap.add_argument("--samples", type=int, default=3)
    ap.add_argument("--temperature", type=float, default=0.7)
    ap.add_argument("--out", required=True, help="facts file path, relative to eval/replay/")
    ap.add_argument("--prompt", default="prompts/interpreter.md")
    ap.add_argument("--docs", action="store_true", help="add local man-page snippets for tools in the paste")
    ap.add_argument("--schema", help="JSON schema file (relative to eval/replay/); must include observations/reason/verdict/uncertain")
    ap.add_argument("--reasoning-first", action="store_true",
                    help="schema starts with a free-text 'reasoning' field (reason before committing to JSON fields)")
    args = ap.parse_args()
    want = [l.strip() for l in open(args.cases_file) if l.strip() and not l.startswith("#")]
    fixtures = {}
    for s in args.suite:
        for line in open(HERE / "fixtures" / f"{s}.jsonl"):
            f = json.loads(line)
            fixtures[f["case_id"]] = f
    system = (HERE / args.prompt).read_text()
    schema = SCHEMA if args.reasoning_first else SCHEMA_V1
    if args.schema:
        schema = json.loads((HERE / args.schema).read_text())
    facts, raw = {}, {}
    for cid in want:
        f = fixtures[cid]
        hist = recent_history(f["text"])
        user = (f"Recent conversation (for context only):\n{hist}\n\n---\n\n" if hist else "") + \
               f"Learner's latest message:\n{f['question']}"
        if args.docs:
            d = doc_snippets(f["question"])
            if d:
                user += ("\n\n---\n\nDocumentation for the tools involved (official manual text; trust it over "
                         "memory):\n" + d)
        samples, t0 = [], time.monotonic()
        for k in range(args.samples):
            try:
                samples.append(call(system, user, seed=11 + k, temperature=args.temperature, schema=schema))
            except Exception as e:  # noqa: BLE001
                print(f"  {cid} sample {k}: {type(e).__name__}: {e}", file=sys.stderr)
        if not samples:
            continue
        v = vote(samples, f["question"])
        facts[cid] = to_facts(v)
        raw[cid] = {"vote": v, "samples": samples}
        print(f"{cid}: verdict {v['verdict']} {v['verdicts']} obs={len(v['observations'])} "
              f"dropped={v['quotes_dropped']} ({time.monotonic() - t0:.0f}s)", flush=True)
    out = HERE / args.out
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"_comment": "Interpreter facts (E4B, no course passages, voted). Measurement only.",
                               **facts}, indent=2, ensure_ascii=False))
    out.with_suffix(".raw.json").write_text(json.dumps(raw, indent=2, ensure_ascii=False))
    print("wrote", out)


if __name__ == "__main__":
    main()
