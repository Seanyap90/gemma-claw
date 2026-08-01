#!/usr/bin/env python3
"""Compare goclaw-gemma's actual synthesized answer against Gemini watching the
real video (request 1, comparison arm). Reused as-is inside the playlist skill
(request 2) -- this is the "compare" half of "ingest, then compare and correct".

Finding baked into this script's design: goclaw's IDENTITY.md routes "summary",
"overview", "deep dive", and "walkthrough" to the SAME instruction path (one
digest.sh call, one "produce a genuinely deep, structured answer" directive) --
there is no separate short-summary mode today. So this compares goclaw-gemma's
one answer against Gemini's DEEPDIVE prompt (the harder, more complete bar),
not against Gemini's summary prompt.

Unlike the chunk-audit oracle, this is diagnostic only -- nothing writes to the
CKO. Gemini judges goclaw-gemma's actual prose answer directly (errors +
omissions), rather than us trying to match Gemini's separately-generated bullet
points against goclaw-gemma's freeform prose, which would need a fuzzy semantic
matcher for little extra signal.

K=3 by default (matches the audit arm's rigor): the goclaw answer is fixed
across all K judge calls, so K samples the JUDGE's non-determinism, not the
underlying answer. Findings are aggregated with the same agreement gate as
aggregate_audit.py -- unanimous (K/K) / majority (>=ceil(K/2)) / fluke (dropped)
-- so a report backed by "3/3 runs agree" is distinguishable from "1/3, possibly
a judge hallucination". factual_errors match on normalized `answer_span` (an
exact substring of the FIXED goclaw text, so it should reproduce verbatim
across judge runs if the judge is finding "the same" error); omissions match on
normalized `missing_content`, which is weaker -- the judge describes content
that isn't anchored in existing text, so paraphrasing across runs can
under-count agreement for a real, recurring omission. Known limitation, not
silently pretended away.

Usage:
  set -a; source .env; set +a
  python3 eval/oracle/compare_answer.py <video_id> [--k 1] [--session-key ws_cmp_<id>]
"""
import argparse
import asyncio
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

import websockets

from _gemini_client import call_gemini_api

EVAL_ROOT = Path(__file__).resolve().parents[1]
RUNS_DIR = EVAL_ROOT / "runs" / "oracle"
MODEL = os.environ.get("ORACLE_GEMINI_MODEL", "gemini-3.1-pro-preview")
KEY = os.environ["GEMINI_API_KEY"]
API = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
WS_URL = "ws://127.0.0.1:18789/ws"

JUDGE_PROMPT_HEAD = (
    "Watch this technical tutorial video. Below is an AI system's answer when "
    "asked to summarize/deep-dive the video. Judge the answer against what is "
    "ACTUALLY in the video.\n\n"
    "Report two things, and ONLY these two things:\n"
    "1. factual_errors: specific claims in the answer that are WRONG about what "
    "the video actually says or shows (a wrong command, wrong term, wrong "
    "number, misattributed statement). Quote the wrong phrase from the answer "
    "verbatim in `answer_span`, and state what the video actually shows/says in "
    "`correct_content`.\n"
    "2. omissions: SIGNIFICANT technical content the video covers (a distinct "
    "concept, command, or step) that the answer does not mention AT ALL. Do not "
    "list minor details or things merely under-explained.\n\n"
    "Do NOT flag: differing phrasing, different organization/ordering, length, "
    "or style. Only flag substance. It is correct and expected to return empty "
    "lists if the answer is accurate and reasonably complete.\n\n"
    "Respond with STRICT JSON only: "
    '{"factual_errors": [{"answer_span": string, "correct_content": string}], '
    '"omissions": [{"missing_content": string, "video_locator": "[mm:ss]"}]}'
    "\n\n=== AI SYSTEM'S ANSWER TO JUDGE ===\n"
)
JUDGE_PROMPT_TAIL = "\n=== END ANSWER ==="


def extract_json(text):
    """See gemini_oracle.py's extract_json for why this is string/escape-aware:
    literal braces inside quoted values (code/YAML snippets) otherwise
    miscount depth and slice the JSON mid-string."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    depth, start = 0, None
    in_string, escape = False, False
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
    return json.loads(text)


def call_gemini_judge(video_id, answer_text):
    prompt = JUDGE_PROMPT_HEAD + answer_text + JUDGE_PROMPT_TAIL
    body = {
        "contents": [{"parts": [
            {"text": prompt},
            {"file_data": {"file_uri": f"https://www.youtube.com/watch?v={video_id}"}},
        ]}],
        "generationConfig": {"temperature": 0, "seed": 42, "maxOutputTokens": 32768,
                             "thinkingConfig": {"thinkingBudget": 16384},
                             "responseMimeType": "application/json"},
    }
    resp = call_gemini_api(API, body, KEY, timeout=900)
    cand = resp["candidates"][0]
    txt = cand["content"]["parts"][0].get("text", "")
    return extract_json(txt), resp.get("usageMetadata", {})


async def get_goclaw_answer(video_id, session_key):
    async with websockets.connect(WS_URL, max_size=None) as ws:
        await ws.send(json.dumps({"jsonrpc": "2.0", "method": "session.new",
                                   "params": {"agentId": "default",
                                              "name": session_key.removeprefix("ws_")},
                                   "id": "new"}))
        await ws.recv()

        msg_id = "msg1"
        await ws.send(json.dumps({
            "jsonrpc": "2.0", "method": "chat.send",
            "params": {"agentId": "default", "sessionKey": session_key,
                      "text": f"summary and deep dive of {video_id}"},
            "id": msg_id}))

        full_text = ""
        while True:
            resp = json.loads(await ws.recv())
            if resp.get("id") != msg_id:
                continue
            r = resp.get("result", {})
            t = r.get("type")
            if t == "text_delta":
                full_text += r.get("text", "")
            elif t in ("done", "aborted"):
                break
        return full_text


def norm(s):
    return re.sub(r"\s+", " ", (s or "").strip()).lower()


# Stopwords for omission-clustering ONLY (not the errors path, which matches
# exact fixed-text spans and needs no filtering). Tested against the first
# real K=3 run: filtering raised same-gap-different-wording pairs from
# raw Jaccard {0.333, 0.500, 0.407} to {0.444, 0.667, 0.438} while a genuine
# negative-control pair correctly dropped further (0.111 -> 0.000) -- a real,
# measured gain, not a guess. Left at the standard digest.sh threshold (0.55)
# rather than lowered further: two of the three real pairs above still don't
# clear it post-filtering, and tuning the threshold down to catch them would
# be fitting three data points with no held-out negative set to check it
# against. Known, disclosed limitation: omissions describing the same real
# gap in sufficiently different words can still fragment across judge runs
# and get dropped by the agreement gate below. This is the safe failure
# direction for a diagnostic-only report (under-report gaps, never fabricate
# false agreement) -- not treated as fully solved.
STOPWORDS = {"the", "a", "an", "of", "to", "for", "and", "or", "is", "are", "in",
             "on", "at", "how", "specify", "using", "use", "file", "path", "that",
             "this", "it", "its", "where", "such", "as", "like", "components",
             "control", "plane"}


def tokens(s, filter_stop=False):
    """Mirrors digest.sh's `tokens` def (jq: ascii_downcase, scan [a-z0-9]+,
    unique). filter_stop=True is an addition on top of that shared base --
    see STOPWORDS docstring for why omission-clustering needs it and the
    error-matching path does not."""
    t = set(re.findall(r"[a-z0-9]+", (s or "").lower()))
    return t - STOPWORDS if filter_stop else t


def jaccard(a, b):
    if not a and not b:
        return 1.0
    u = a | b
    return len(a & b) / len(u) if u else 0.0


JACCARD_THRESHOLD = 0.55  # VR-B1's measured value (digest.sh); reused, not re-derived


def gate_exact(items_per_run, key_fn):
    """For findings anchored in FIXED text (answer_span is a literal quote of
    goclaw's answer, which does not change across judge runs) -- exact
    normalized match is correct and reproducible here, unlike free-text
    commentary."""
    K = len(items_per_run)
    # See aggregate_audit.py: fixed floor of 2, not ceil(K/2), so K=2 doesn't
    # degenerate into "nothing is ever dropped as a fluke".
    MIN_SURVIVE = 2
    seen = defaultdict(lambda: {"payload": None, "runs": set()})
    for ri, items in enumerate(items_per_run):
        for it in items:
            seen[key_fn(it)]["payload"] = it
            seen[key_fn(it)]["runs"].add(ri)
    out = []
    for v in seen.values():
        agree = len(v["runs"])
        status = "unanimous" if agree >= K else "majority" if agree >= MIN_SURVIVE else "dropped"
        out.append({**v["payload"], "agreement": f"{agree}/{K}", "status": status})
    out.sort(key=lambda x: -int(x["agreement"].split("/")[0]))
    return out


def gate_clustered(items_per_run, text_fn):
    """For findings with NO fixed anchor (an omission has nothing in goclaw's
    text to quote -- Gemini free-generates a description each run, so the
    SAME real gap is worded differently call to call: 'default kubeconfig
    path (~/.kube/config)' vs 'default file path where the kubeconfig file
    is stored'). Exact-string agreement measurably fails here (0/7 survived
    on the first real K=3 run). Cluster by token-set Jaccard >= 0.55 instead
    -- same threshold digest.sh already uses to collapse near-duplicate
    visual captions, same reasoning: different phrasing, same substance."""
    K = len(items_per_run)
    MIN_SURVIVE = 2  # see gate_exact
    flat = [(ri, it) for ri, items in enumerate(items_per_run) for it in items]
    clusters = []  # each: {"runs": set, "reps": [(ri, it)]}
    for ri, it in flat:
        tk = tokens(text_fn(it), filter_stop=True)
        best, best_sim = None, 0.0
        for c in clusters:
            sim = jaccard(tk, c["tokens"])
            if sim >= JACCARD_THRESHOLD and sim > best_sim:
                best, best_sim = c, sim
        if best is not None:
            best["runs"].add(ri)
            best["reps"].append(it)
            best["tokens"] |= tk  # cluster grows to cover phrasing variants seen so far
        else:
            clusters.append({"runs": {ri}, "reps": [it], "tokens": tk})
    out = []
    for c in clusters:
        agree = len(c["runs"])
        status = "unanimous" if agree >= K else "majority" if agree >= MIN_SURVIVE else "dropped"
        # representative payload: the longest description (most detail), not just c["reps"][0]
        payload = max(c["reps"], key=lambda it: len(text_fn(it)))
        out.append({**payload, "agreement": f"{agree}/{K}", "status": status,
                    "cluster_size": len(c["reps"])})
    out.sort(key=lambda x: -int(x["agreement"].split("/")[0]))
    return out


def aggregate(judgments):
    errors = gate_exact([j.get("factual_errors", []) for j in judgments],
                        lambda e: ("err", norm(e.get("answer_span"))))
    omissions = gate_clustered([j.get("omissions", []) for j in judgments],
                              lambda o: o.get("missing_content"))
    return errors, omissions


def cleanup_session(session_key):
    import subprocess
    subprocess.run(["docker", "exec", "goclaw", "sh", "-c",
                    f"rm -f /home/goclaw/.goclaw/sessions/default/{session_key}.jsonl"],
                   capture_output=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video_id")
    ap.add_argument("--k", type=int, default=2, help="judge samples, agreement-gated")
    ap.add_argument("--session-key", default=None)
    args = ap.parse_args()
    session_key = args.session_key or f"ws_cmptest_{args.video_id[:8]}"

    print(f"[1/2] fetching goclaw-gemma's live answer for {args.video_id}...")
    goclaw_answer = asyncio.run(get_goclaw_answer(args.video_id, session_key))
    cleanup_session(session_key)
    print(f"      got {len(goclaw_answer)} chars\n")

    out_dir = RUNS_DIR / args.video_id
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "goclaw-answer.md").write_text(goclaw_answer)

    print(f"[2/2] Gemini judging against the real video (K={args.k})...")
    judgments = []
    usages = []  # was dropped entirely before -- run_playlist.py's cost estimate
    for k in range(1, args.k + 1):  # had to SCALE audit's cost as a result; now measured.
        parsed, usage = call_gemini_judge(args.video_id, goclaw_answer)
        judgments.append(parsed)
        usages.append(usage)
        n_err = len(parsed.get("factual_errors", []))
        n_om = len(parsed.get("omissions", []))
        print(f"  run {k}: {n_err} error(s), {n_om} omission(s), "
              f"{usage.get('totalTokenCount', '?')} tok")

    errors, omissions = aggregate(judgments)

    result = {"video_id": args.video_id, "k": args.k,
              "goclaw_answer_chars": len(goclaw_answer), "judgments": judgments,
              "usages": usages, "errors_gated": errors, "omissions_gated": omissions}
    (out_dir / "compare-result.json").write_text(json.dumps(result, indent=2))

    def show(label, rows, text_key, extra_key=None):
        print(f"\n{label} ({len(rows)} unique across K={args.k}):")
        if not rows:
            print("  none found in any run")
        for r in rows:
            loc = f"  @{r[extra_key]}" if extra_key and r.get(extra_key) else ""
            print(f"  [{r['agreement']} {r['status']:>9}]{loc} {r[text_key]!r}")
            if "correct_content" in r:
                print(f"      video shows: {r['correct_content']!r}")

    print(f"\n=== aggregated report (agreement-gated across K={args.k} judge runs) ===")
    show("FACTUAL ERRORS", errors, "answer_span")
    show("OMISSIONS", omissions, "missing_content", extra_key="video_locator")

    kept_errors = [e for e in errors if e["status"] != "dropped"]
    kept_om = [o for o in omissions if o["status"] != "dropped"]
    print(f"\n{len(kept_errors)}/{len(errors)} errors and {len(kept_om)}/{len(omissions)} "
          f"omissions survive the agreement gate (unanimous or majority)")
    print(f"\nwrote {out_dir/'compare-result.json'} and {out_dir/'goclaw-answer.md'}")


if __name__ == "__main__":
    main()
