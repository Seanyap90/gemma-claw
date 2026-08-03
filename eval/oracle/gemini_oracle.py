#!/usr/bin/env python3
"""CKO Gemini watch-the-video oracle (request 1).

Unlike eval/run_gemini.py (which feeds Gemini our *frozen frames+transcript* to
isolate synthesis quality), this oracle gives Gemini the real YouTube URL so it
ingests actual audio+video (~1fps). That is the only configuration that can see
what OUR pipeline got wrong -- the precondition for feeding /correct.

Determinism note: the Gemini API is NOT deterministic even at temperature 0 with
a fixed seed (Google's own docs/forums confirm this). We do not fight it; we
sample K times and keep only what is stable across runs (the agreement gate).

Tasks:
  summary   -> grounded points, run_gemini.py schema {points:[{text,cited_ts,frame_seq}]}
  deepdive  -> same schema, more/deeper points
  audit     -> verbatim chunk-error corrections {corrections:[{content_type,
               wrong_span, correct_span, reason, locator}]}, verbatim factual
               errors ONLY (misheard word / misread on-screen label).

Usage:
  set -a; source .env; set +a
  python3 eval/oracle/gemini_oracle.py <video_id> <summary|deepdive|audit> [--k N]

Writes raw per-run JSON to eval/runs/oracle/<video_id>/<task>-run<k>.json (gitignored).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from _gemini_client import call_gemini_api

EVAL_ROOT = Path(__file__).resolve().parents[1]
RUNS_DIR = EVAL_ROOT / "runs" / "oracle"

# Pro is gated to "no new users" for gemini-2.5-pro on this key; the only Pro
# models available are -preview. gemini-3.1-pro-preview is newest/most capable.
# A preview id can drift, so reproducibility rests on the K-sample agreement
# gate, not on the model being frozen. Pinned by id (not -latest) all the same.
MODEL = os.environ.get("ORACLE_GEMINI_MODEL", "gemini-3.1-pro-preview")
KEY = os.environ["GEMINI_API_KEY"]
MW_API_KEY = os.environ.get("MEDIA_WORKER_API_KEY", "")
API = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
YT = "https://www.youtube.com/watch?v={vid}"

GROUNDING = (
    "Only claim what is actually shown or said in the video. If on-screen text "
    "is too small or blurry to read confidently, say so rather than guessing. "
    "Never infer a concept, label, or command that is not actually present."
)

SUMMARY_PROMPT = (
    "Watch this technical tutorial video and produce a SHORT summary: 3-5 key "
    "points a viewer needs. For each point cite the [mm:ss] timestamp it comes "
    "from. " + GROUNDING + "\n\nRespond with STRICT JSON only: "
    '{"points": [{"text": string, "cited_ts": "[mm:ss]"}]}'
)
DEEPDIVE_PROMPT = (
    "Watch this technical tutorial video and produce a DEEP DIVE: 5-8 detailed "
    "points covering the technical content section by section, in timeline order. "
    "Quote exact commands, code, config, and on-screen text verbatim. For each "
    "point cite the [mm:ss] timestamp. " + GROUNDING + "\n\nRespond with STRICT "
    'JSON only: {"points": [{"text": string, "cited_ts": "[mm:ss]"}]}'
)
AUDIT_PROMPT = (
    "You are auditing an automated pipeline's extraction of THIS video. Below is "
    "the pipeline's stored text for each chunk (transcript from ASR, visual from a "
    "vision model). Watch the real video and find places where a chunk's text is "
    "FACTUALLY WRONG about what the video actually says or shows -- a misheard "
    "word, a misread on-screen label, a wrong command/number. Report VERBATIM "
    "factual errors ONLY. Do NOT report: phrasing you would word differently, "
    "incompleteness, missing detail, or anything you cannot tie to a specific "
    "wrong span. It is correct and expected to return an empty list if the "
    "extraction is accurate.\n\n"
    "For each real error, copy `wrong_span` CHARACTER-FOR-CHARACTER from the chunk "
    "text exactly as given below (so it can be located by exact string match); "
    "give `correct_span` (what it should say) and a one-line `reason`; and give "
    "`locator` (the [mm:ss] nearest the error).\n\n"
    "Respond with STRICT JSON only: "
    '{"corrections": [{"content_type": "transcript"|"visual", "wrong_span": string, '
    '"correct_span": string, "reason": string, "locator": "[mm:ss]"}]}'
)
PROMPTS = {"summary": SUMMARY_PROMPT, "deepdive": DEEPDIVE_PROMPT, "audit": AUDIT_PROMPT}


def fetch_our_chunks(video_id):
    """Live CKO chunks for this source, as /correct will see them. We audit the
    CURRENT state, so no freeze -- the correction target is definitionally live."""
    out = subprocess.run(
        ["docker", "exec", "goclaw", "curl", "-s", "-X", "POST",
         "http://media-worker:9000/digest", "-H", "Content-Type: application/json",
         "-H", f"X-API-Key: {MW_API_KEY}",
         "-d", json.dumps({"source_id": video_id})],
        capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        raise RuntimeError(f"digest fetch failed: {out.stderr[:300]}")
    return json.loads(out.stdout).get("chunks", [])


def build_parts(video_id, task):
    parts = [{"text": PROMPTS[task]}]
    if task == "audit":
        chunks = fetch_our_chunks(video_id)
        lines = ["\n\nPIPELINE CHUNKS (audit these against the video):"]
        for c in chunks:
            lines.append(f"\n--- chunk (content_type={c['content_type']}, "
                         f"timestamp={c.get('timestamp')}) ---\n{c.get('text','')}")
        parts.append({"text": "\n".join(lines)})
    parts.append({"file_data": {"file_uri": YT.format(vid=video_id)}})
    return parts


def extract_json(text):
    """Tolerant: Pro occasionally emits a trailing brace under JSON mode. Take the
    first balanced {...} object. Tracks string/escape state while scanning so
    literal braces inside quoted values (e.g. a Dockerfile/YAML snippet in a
    correction's text) don't miscount depth and slice the JSON mid-string."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    depth = 0
    start = None
    in_string = False
    escape = False
    for i, ch in enumerate(text):
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start is not None:
                return json.loads(text[start:i + 1])
    return json.loads(text)  # let it raise with the original text


def call_gemini(parts):
    body = {"contents": [{"parts": parts}],
            "generationConfig": {"temperature": 0, "seed": 42, "maxOutputTokens": 49152,
                                 "thinkingConfig": {"thinkingBudget": 16384},
                                 "responseMimeType": "application/json"}}
    resp = call_gemini_api(API, body, KEY, timeout=900)
    cand = resp["candidates"][0]
    txt = cand["content"]["parts"][0].get("text", "")
    return extract_json(txt), resp.get("usageMetadata", {}), cand.get("finishReason")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video_id")
    ap.add_argument("task", choices=["summary", "deepdive", "audit"])
    ap.add_argument("--k", type=int, default=1)
    args = ap.parse_args()

    out_dir = RUNS_DIR / args.video_id
    out_dir.mkdir(parents=True, exist_ok=True)
    parts = build_parts(args.video_id, args.task)

    for k in range(1, args.k + 1):
        t0 = time.time()
        parsed, usage, finish = call_gemini(parts)
        payload = {"video_id": args.video_id, "task": args.task, "model": MODEL,
                   "run": k, "finish_reason": finish, "usage": usage,
                   "elapsed_s": round(time.time() - t0, 1), "result": parsed}
        p = out_dir / f"{args.task}-run{k}.json"
        p.write_text(json.dumps(payload, indent=2))
        if args.task == "audit":
            n = len(parsed.get("corrections", []))
            print(f"run {k}: {n} correction(s), {usage.get('totalTokenCount','?')} tok, "
                  f"{payload['elapsed_s']}s, finish={finish} -> {p.name}")
        else:
            n = len(parsed.get("points", []))
            print(f"run {k}: {n} point(s), {usage.get('totalTokenCount','?')} tok, "
                  f"{payload['elapsed_s']}s, finish={finish} -> {p.name}")


if __name__ == "__main__":
    main()
