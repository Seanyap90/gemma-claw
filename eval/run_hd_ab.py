#!/usr/bin/env python3
"""HD-2 GATE: base-vs-defense A/B on the frozen eval (SPEC smolvlm2-hallucination-defense
Section 2 HD-D6/D7, BACKLOG HD-2).

Runs INSIDE media-worker (needs GPU, frame files, llama-server binary). Launches one
SmolVLM2 llama-server at a time on an internal test port (production server untouched),
runs both models x three prompt variants x the selected frames x N samples, scores
deterministically against hand_set.json's must_not_claim/key_facts, and writes the
pre-committed verdict per HD-D7's thresholds.

Usage (inside media-worker):
  python3 run_hd_ab.py [--samples 3] [--port 8093]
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


def describe(port, frame_path, prompt_text, system_text=None):
    b64 = base64.b64encode(frame_path.read_bytes()).decode()
    messages = []
    if system_text:
        messages.append({"role": "system", "content": system_text})
    messages.append({"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
        {"type": "text", "text": prompt_text}]})
    payload = {"model": "smolvlm2", "max_tokens": 256, **SAMPLING, "messages": messages}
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


ARMS = [
    ("prod_prompt", PRODUCTION_PROMPT, None),
    ("user_abstain", USER_ABSTAIN_PROMPT, None),
    ("system_abstain", "Describe what is visible on screen.", SYSTEM_ABSTAIN_PROMPT),
]


def run_model(model_key, port, frames, samples, bad4_keys):
    proc = start_server(model_key, port)
    results = []
    try:
        for arm_name, user_prompt, system_prompt in ARMS:
            for entry in frames:
                fp = resolve_frame_path(entry)
                if not fp.exists():
                    print(f"WARN missing frame {fp}", file=sys.stderr)
                    continue
                is_bad4 = (entry["video_id"], entry["seq"]) in bad4_keys
                for i in range(samples):
                    text = describe(port, fp, user_prompt, system_prompt)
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", type=int, default=3)
    ap.add_argument("--port", type=int, default=8093)
    args = ap.parse_args()

    hand_set = json.loads(HAND_SET.read_text())
    frames, bad4_keys = select_frames(hand_set)
    print(f"Selected {len(frames)} frames "
          f"({sum(1 for f in frames if (f['video_id'],f['seq']) in bad4_keys)} confirmed-bad, "
          f"{len(frames) - sum(1 for f in frames if (f['video_id'],f['seq']) in bad4_keys)} others)")

    RUNS_OUT.mkdir(parents=True, exist_ok=True)
    all_results = []
    for model_key in ["base", "defense"]:
        print(f"\n=== Running model: {model_key} ===")
        all_results += run_model(model_key, args.port, frames, args.samples, bad4_keys)

    (RUNS_OUT / "raw_results.json").write_text(json.dumps(all_results, indent=2))
    summary = summarize(all_results)
    verdict = apply_verdict(summary)
    out = {"summary": summary, "verdict": verdict}
    (RUNS_OUT / "hd2_summary.json").write_text(json.dumps(out, indent=2))
    print("\n" + "=" * 70)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
