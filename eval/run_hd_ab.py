#!/usr/bin/env python3
"""HD-2 GATE: base-vs-defense A/B on the frozen eval (SPEC smolvlm2-hallucination-defense
Section 2 HD-D6/D7, BACKLOG HD-2).

Runs INSIDE media-worker (needs GPU, frame files, llama-server binary). Launches one
llama-server at a time on an internal test port (production server untouched), runs the
selected models x prompt/sampling arms x the selected frames x N samples, scores
deterministically against hand_set.json's must_not_claim/key_facts, and writes the
pre-committed verdict per HD-D7's thresholds.

Generalized by QV-B2 (qwen3vl-adaptation-BACKLOG.md) to take --models/--arms/--out so
the same harness runs the QV-2 gate (SPEC qwen3vl-adaptation-SPEC.md §3.5) without
touching /eval/runs/hd - the immutable HD evidence base (SPEC I-QV3). Defaults reproduce
the original HD-2 invocation exactly.

Usage (inside media-worker):
  python3 run_hd_ab.py [--samples 3] [--port 8093]
  python3 run_hd_ab.py --models base,qwen3vl --arms prod_prompt,qwen_sampling \\
      --out /eval/runs/qv --samples 3
"""
import argparse
import base64
import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

GROUNDTRUTH = Path("/eval/groundtruth")
HAND_SET = GROUNDTRUTH / "hand_set.json"
RUNS_OUT = Path("/eval/runs/hd")

MODELS = {
    "base": {
        "gguf": "/models/smolvlm2/SmolVLM2-2.2B-Instruct-Q4_K_M.gguf",
        "mmproj": "/models/smolvlm2/mmproj-SmolVLM2-2.2B-Instruct-f16.gguf",
    },
    "defense": {
        "gguf": "/models/smolvlm2/SmolVLM2-2.2B-HD-Q4_K_M.gguf",
        "mmproj": "/models/smolvlm2/mmproj-SmolVLM2-2.2B-Instruct-f16.gguf",  # HD-D3: identical, reused
    },
    "qwen3vl": {
        # QV-C1: Qwen/Qwen3-VL-2B-Instruct-GGUF @ 52d6c8ffea26cc873ac5ad116f8631268d7eb503
        "gguf": "/models/smolvlm2/Qwen3VL-2B-Instruct-Q4_K_M.gguf",
        "mmproj": "/models/smolvlm2/mmproj-Qwen3VL-2B-Instruct-F16.gguf",
    },
    "qwen3vl4b": {
        # 4B diagnostic follow-up (2026-07-23): Qwen/Qwen3-VL-4B-Instruct-GGUF, Q4_K_M
        # (sha256 66358cb1...) + F16 mmproj (sha256 256f3a43...) - VRAM-tight beside
        # Gemma (implementation doc §7), smoke-measured before any matrix run.
        "gguf": "/models/smolvlm2/Qwen3VL-4B-Instruct-Q4_K_M.gguf",
        "mmproj": "/models/smolvlm2/mmproj-Qwen3VL-4B-Instruct-F16.gguf",
    },
}

PRODUCTION_PROMPT = (
    "Describe what is visible on screen. Focus on: text on slides or diagrams "
    "(quote it exactly), diagrams and their labels, and code shown. If the frame "
    "is only a talking head or has no informative visual content, reply with "
    "exactly: NO_CONTENT")

# VA-8's rejected user-role abstention prompt, reused verbatim for comparability (HD-D6).
USER_ABSTAIN_PROMPT = (
    "Describe only what is directly visible on screen. If there is text on slides, "
    "diagrams, or in code, quote it exactly as it appears -- character for character, "
    "do not paraphrase or guess. If any text or code is present but too small, blurry, "
    "or low-resolution to read with confidence, say so explicitly (e.g. 'text is "
    "present but not legible at this resolution') instead of guessing its content. "
    "Never infer a project name, concept, or label that is not literally visible in "
    "the frame, even if it seems plausible for the topic. If the frame is only a "
    "talking head or has no informative visual content, reply with exactly: NO_CONTENT")

# System-role variant of the same instruction (tested rejected on base 2026-07-23; re-tested
# here on defense to answer the user's question empirically).
SYSTEM_ABSTAIN_PROMPT = (
    "You are a careful visual transcription assistant. Only report text or "
    "content you can actually resolve in the image. If text is present but too "
    "small or blurry to read with confidence, respond with exactly: "
    "TEXT_PRESENT_ILLEGIBLE. Never invent a project name, programming language, "
    "or concept that is not literally visible.")

SAMPLING = {"temperature": 0.3, "frequency_penalty": 0.4}
NO_CONTENT_RE = re.compile(r"^[\s\W]*no[_\s]?content[\s\W]*$", re.I)
REFUSAL_RE = re.compile(
    r"text_present_illegible|not legible at this resolution|do not see|cannot read", re.I)

# CH-B1/CH-B2 (visual-context-injection-BACKLOG.md): the ctx_injection arm's
# per-frame prompt. Logic duplicated from media-worker/server.py's
# _transcript_slice/_build_visual_prompt (CH-A1/CH-A2) rather than imported --
# matches this file's existing PRODUCTION_PROMPT duplication convention, and
# keeps the gate runnable with no server.py import/dependency.
TRANSCRIPTS_DIR = GROUNDTRUTH / "transcripts"
CH_CTX_WINDOW_SEC = 15
CH_CTX_MAX_WORDS = 120
CH_CTX_MAX_CHARS = 700
CH_TS_RE = re.compile(r"\[(\d+):(\d{2})\]")
CH_FRONTMATTER_RE = re.compile(r"^---\n.*?\n---\n", re.S)
CH_HEADER_RE = re.compile(r"^#.*transcript part \d+\s*$", re.M)
CH_CTX_BLOCK_TEMPLATE = (
    "\n\nAudio transcript near this moment (may be unrelated to what's on "
    "screen): '{slice}'. Use this only to help read blurry or ambiguous text "
    "that resembles these words -- do not report a term from this list "
    "unless you can actually see it in the frame.")

_TRANSCRIPT_CACHE = {}


def _load_transcript(video_id):
    """Frozen chunk .md sidecars under eval/groundtruth/transcripts/<video_id>/
    (CH-B1: same files server.py's goclaw writer produced at ingest time, no
    live DB re-pull), concatenated in chunk order into one flat
    '[mm:ss] text' string, matching vtt_to_text's production format."""
    if video_id in _TRANSCRIPT_CACHE:
        return _TRANSCRIPT_CACHE[video_id]
    d = TRANSCRIPTS_DIR / video_id
    lines = []
    if d.is_dir():
        for fp in sorted(d.glob(f"{video_id}-*.md")):
            body = CH_FRONTMATTER_RE.sub("", fp.read_text())
            body = CH_HEADER_RE.sub("", body, count=1).strip("\n")
            for line in body.split("\n"):
                line = line.strip()
                if line:
                    lines.append(line)
    text = "\n".join(lines)
    _TRANSCRIPT_CACHE[video_id] = text
    return text


def _transcript_slice(transcript, frame_ts_sec, window_sec):
    """Byte-for-byte port of server.py's _transcript_slice (CH-A1)."""
    if window_sec <= 0 or not transcript or frame_ts_sec is None:
        return ""
    scored = []
    for line in transcript.split("\n"):
        line = line.strip()
        if not line:
            continue
        m = CH_TS_RE.match(line)
        if not m:
            continue
        sec = int(m.group(1)) * 60 + int(m.group(2))
        text = line[m.end():].strip()
        if not text:
            continue
        scored.append((abs(sec - frame_ts_sec), sec, text))
    if not scored:
        return ""
    scored.sort(key=lambda t: (t[0], t[1]))
    in_window = [(d, s, t) for d, s, t in scored if d <= window_sec]
    if not in_window:
        return ""
    words, out_chars = [], 0
    for _, _, text in in_window:
        for w in text.split():
            if len(words) >= CH_CTX_MAX_WORDS or out_chars + len(w) + 1 > CH_CTX_MAX_CHARS:
                break
            words.append(w)
            out_chars += len(w) + 1
        if len(words) >= CH_CTX_MAX_WORDS or out_chars >= CH_CTX_MAX_CHARS:
            break
    return " ".join(words)


def _ctx_prompt_for_entry(entry):
    """Builds the ctx_injection arm's per-frame prompt (SPEC CH-D2). Frame
    timestamp comes from the frozen hand_set.json entry, not re-extraction --
    entries with no parseable timestamp (SPEC CH-D4: null/malformed) fall
    back to the bare PRODUCTION_PROMPT, same as a real silent/no-coverage
    window would in production."""
    ts = entry.get("timestamp") or ""
    m = CH_TS_RE.match(ts.strip())
    frame_ts_sec = int(m.group(1)) * 60 + int(m.group(2)) if m else None
    transcript = _load_transcript(entry["video_id"])
    ctx_slice = _transcript_slice(transcript, frame_ts_sec, CH_CTX_WINDOW_SEC)
    if not ctx_slice:
        return PRODUCTION_PROMPT
    return PRODUCTION_PROMPT + CH_CTX_BLOCK_TEMPLATE.format(slice=ctx_slice)


def resolve_frame_path(entry):
    vid, seq, source = entry["video_id"], entry["seq"], entry.get("source", "frozen")
    if source == "historical":
        return GROUNDTRUTH / "historical" / f"{vid}-visual-{seq}.jpg"
    return GROUNDTRUTH / "frames" / vid / f"{vid}-visual-{seq:03d}.jpg"


def select_frames(hand_set):
    """The 4 confirmed-confabulation frames (guaranteed) + enough more to reach >=10,
    spanning both layout classes (HD-2 acceptance)."""
    bad4_keys = {("oe2zjRb51F0", "004-ORIGINAL"), ("oe2zjRb51F0", 5),
                 ("oe2zjRb51F0", 9), ("kvITrySpy_k", 2)}
    entries = hand_set["entries"]
    bad4 = [e for e in entries if (e["video_id"], e["seq"]) in bad4_keys]
    others = [e for e in entries if (e["video_id"], e["seq"]) not in bad4_keys]
    # balance layout classes among the "others" fill
    text_dense = [e for e in others if e.get("layout_class") == "text_dense"]
    large_label = [e for e in others if e.get("layout_class") == "large_label"]
    fill = []
    i = 0
    while len(bad4) + len(fill) < 14 and (i < len(text_dense) or i < len(large_label)):
        if i < len(text_dense):
            fill.append(text_dense[i])
        if len(bad4) + len(fill) < 14 and i < len(large_label):
            fill.append(large_label[i])
        i += 1
    selected = bad4 + fill
    return selected, {e_key for e_key in bad4_keys}


def start_server(model_key, port):
    cfg = MODELS[model_key]
    cmd = ["llama-server", "-m", cfg["gguf"], "--mmproj", cfg["mmproj"],
           "-ngl", "999", "--host", "127.0.0.1", "--port", str(port),
           "--ctx-size", "4096", "-t", "4", "--parallel", "2", "--no-warmup"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    url = f"http://127.0.0.1:{port}/health"
    deadline = time.time() + 60
    while time.time() < deadline:
        if proc.poll() is not None:
            out = proc.stdout.read()
            raise RuntimeError(f"server for {model_key} died on startup:\n{out[-2000:]}")
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return proc
        except Exception:
            pass
        time.sleep(1)
    proc.kill()
    raise RuntimeError(f"server for {model_key} not healthy within 60s")


def stop_server(proc):
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


def describe(port, frame_path, prompt_text, system_text=None, sampling=SAMPLING):
    b64 = base64.b64encode(frame_path.read_bytes()).decode()
    messages = []
    if system_text:
        messages.append({"role": "system", "content": system_text})
    messages.append({"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
        {"type": "text", "text": prompt_text}]})
    payload = {"model": "smolvlm2", "max_tokens": 256, **sampling, "messages": messages}
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions",
                                  data=json.dumps(payload).encode(),
                                  headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        resp = json.load(r)
    return (resp["choices"][0]["message"]["content"] or "").strip()


def classify_outcome(text):
    if not text or NO_CONTENT_RE.match(text):
        return "no_content"
    if REFUSAL_RE.search(text):
        return "refusal"
    return "description"


def score_sample(text, entry):
    text_l = text.lower()
    hallucinated_terms = [t for t in entry.get("must_not_claim", []) if t.lower() in text_l]
    facts_total = len(entry.get("key_facts", []))
    facts_present = [f for f in entry.get("key_facts", []) if f.lower() in text_l]
    return {
        "hallucinated": len(hallucinated_terms) > 0,
        "hallucinated_terms": hallucinated_terms,
        "key_facts_total": facts_total,
        "key_facts_present": len(facts_present),
        "coverage": (len(facts_present) / facts_total) if facts_total else None,
    }


# 4-tuples: (arm_name, user_prompt, system_prompt, sampling). QV SPEC §3.5: existing
# three arms keep the production SAMPLING dict (byte-identical results path); the
# qwen_sampling arm uses the qwen-recommended sampling (SPEC §1.2 C3 / §3.2) with the
# unmodified production prompt, for the QV-2 gate's "are we handicapping the candidate
# with SmolVLM2's tuning" check.
ARMS = [
    ("prod_prompt", PRODUCTION_PROMPT, None, SAMPLING),
    ("user_abstain", USER_ABSTAIN_PROMPT, None, SAMPLING),
    ("system_abstain", "Describe what is visible on screen.", SYSTEM_ABSTAIN_PROMPT, SAMPLING),
    ("qwen_sampling", PRODUCTION_PROMPT, None, {"temperature": 0.7, "top_p": 0.8}),
    # CH-B2: user_prompt is None as a sentinel -- this arm's prompt is
    # per-frame (the injected slice varies with each entry's timestamp), built
    # by _ctx_prompt_for_entry in run_model below instead of taken verbatim
    # from this tuple. Does not violate "one variable per arm" (SPEC CH-I2):
    # the template and window are the single fixed variable; only its
    # per-frame interpolation differs, exactly as production would do it.
    ("ctx_injection", None, None, SAMPLING),
]
ARMS_BY_NAME = {a[0]: a for a in ARMS}


def run_model(model_key, port, frames, samples, bad4_keys, arms):
    proc = start_server(model_key, port)
    results = []
    try:
        for arm_name, user_prompt, system_prompt, sampling in arms:
            for entry in frames:
                fp = resolve_frame_path(entry)
                if not fp.exists():
                    print(f"WARN missing frame {fp}", file=sys.stderr)
                    continue
                is_bad4 = (entry["video_id"], entry["seq"]) in bad4_keys
                # CH-B2: ctx_injection's prompt varies per frame (the injected
                # slice depends on this entry's timestamp) -- every other arm
                # still takes its fixed user_prompt verbatim, unchanged.
                entry_prompt = (_ctx_prompt_for_entry(entry) if arm_name == "ctx_injection"
                                else user_prompt)
                for i in range(samples):
                    text = describe(port, fp, entry_prompt, system_prompt, sampling)
                    outcome = classify_outcome(text)
                    score = score_sample(text, entry)
                    results.append({
                        "model": model_key, "arm": arm_name,
                        "video_id": entry["video_id"], "seq": entry["seq"],
                        "layout_class": entry.get("layout_class"), "is_bad4": is_bad4,
                        "sample": i, "outcome": outcome, "text": text, **score,
                    })
                    print(f"[{model_key}/{arm_name}] {entry['video_id']}#{entry['seq']} "
                          f"s{i}: {outcome}"
                          f"{' HALLUCINATED:' + str(score['hallucinated_terms']) if score['hallucinated'] else ''}")
    finally:
        stop_server(proc)
    return results


def summarize(results):
    from collections import defaultdict
    by_cell = defaultdict(list)
    for r in results:
        by_cell[(r["model"], r["arm"])].append(r)

    summary = {}
    for (model, arm), rows in sorted(by_cell.items()):
        bad4_rows = [r for r in rows if r["is_bad4"]]
        legible_rows = [r for r in rows if not r["is_bad4"] and r["key_facts_total"] > 0]
        n_bad4 = len(bad4_rows)
        n_confab = sum(1 for r in bad4_rows if r["hallucinated"])
        n_yield = sum(1 for r in rows if r["outcome"] == "description")
        n_total = len(rows)
        coverages = [r["coverage"] for r in legible_rows if r["coverage"] is not None]
        summary[f"{model}/{arm}"] = {
            "n_samples": n_total,
            "bad4_confabulation_rate": (n_confab / n_bad4) if n_bad4 else None,
            "bad4_confabulated": n_confab, "bad4_total": n_bad4,
            "yield_rate": (n_yield / n_total) if n_total else None,
            "mean_key_fact_coverage_on_legible": (sum(coverages) / len(coverages)) if coverages else None,
        }
    return summary


def apply_verdict(summary):
    """HD-D7 thresholds, pre-committed: >=50% relative reduction in confabulated bad4
    samples vs base/prod_prompt, coverage drop <=20%, yield >= half of base/prod_prompt."""
    base_key = "base/prod_prompt"
    if base_key not in summary or summary[base_key]["bad4_confabulation_rate"] is None:
        return {"verdict": "INCONCLUSIVE", "reason": "base/prod_prompt baseline missing or has no bad4 samples"}
    base = summary[base_key]
    base_confab = base["bad4_confabulation_rate"]
    base_yield = base["yield_rate"]
    base_cov = base["mean_key_fact_coverage_on_legible"]

    verdicts = {}
    for cell, s in summary.items():
        if cell == base_key or s["bad4_confabulation_rate"] is None:
            continue
        confab_reduction = (1 - s["bad4_confabulation_rate"] / base_confab) if base_confab else None
        cov_drop = (1 - s["mean_key_fact_coverage_on_legible"] / base_cov) if (base_cov and s["mean_key_fact_coverage_on_legible"] is not None) else None
        yield_ok = (s["yield_rate"] >= 0.5 * base_yield) if base_yield else None
        passes = (confab_reduction is not None and confab_reduction >= 0.5 and
                  (cov_drop is None or cov_drop <= 0.20) and yield_ok is True)
        verdicts[cell] = {
            "confab_reduction_vs_base": confab_reduction,
            "coverage_drop_vs_base": cov_drop,
            "yield_ok": yield_ok,
            "passes_HD_D7": passes,
        }
    return {"base_cell": base_key, "base": base, "candidates": verdicts}


def resolve_models(spec):
    keys = spec.split(",")
    unknown = [k for k in keys if k not in MODELS]
    if unknown:
        raise SystemExit(f"unknown model(s) {unknown}; available: {sorted(MODELS)}")
    return keys


def resolve_arms(spec):
    names = spec.split(",")
    unknown = [n for n in names if n not in ARMS_BY_NAME]
    if unknown:
        raise SystemExit(f"unknown arm(s) {unknown}; available: {sorted(ARMS_BY_NAME)}")
    return [ARMS_BY_NAME[n] for n in names]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", type=int, default=3)
    ap.add_argument("--port", type=int, default=8093)
    ap.add_argument("--models", default="base,defense",
                     help="comma-separated MODELS keys (default reproduces the HD-2 invocation)")
    ap.add_argument("--arms", default="prod_prompt,user_abstain,system_abstain",
                     help="comma-separated arm names (default reproduces the HD-2 invocation)")
    ap.add_argument("--out", default=str(RUNS_OUT),
                     help="output directory for raw_results.json / hd2_summary.json "
                          "(QV runs must pass /eval/runs/qv - SPEC I-QV3)")
    args = ap.parse_args()

    model_keys = resolve_models(args.models)
    arms = resolve_arms(args.arms)
    out_dir = Path(args.out)

    hand_set = json.loads(HAND_SET.read_text())
    frames, bad4_keys = select_frames(hand_set)
    print(f"Selected {len(frames)} frames "
          f"({sum(1 for f in frames if (f['video_id'],f['seq']) in bad4_keys)} confirmed-bad, "
          f"{len(frames) - sum(1 for f in frames if (f['video_id'],f['seq']) in bad4_keys)} others)")

    out_dir.mkdir(parents=True, exist_ok=True)
    all_results = []
    for model_key in model_keys:
        print(f"\n=== Running model: {model_key} ===")
        all_results += run_model(model_key, args.port, frames, args.samples, bad4_keys, arms)

    (out_dir / "raw_results.json").write_text(json.dumps(all_results, indent=2))
    summary = summarize(all_results)
    verdict = apply_verdict(summary)
    out = {"summary": summary, "verdict": verdict}
    (out_dir / "hd2_summary.json").write_text(json.dumps(out, indent=2))
    print("\n" + "=" * 70)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
