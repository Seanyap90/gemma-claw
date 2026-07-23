#!/usr/bin/env python3
"""QV-2 follow-up diagnostic (2026-07-23): does --image-min-tokens 1024 change
Qwen3-VL-2B's confabulation rate on the bad4 subset?

Not a formal gate re-run - the SPEC qwen3vl-adaptation-SPEC.md Sec5.2 verdict from
QV-D1 (REJECT) stands regardless of this result; this tests one hypothesis raised in
qwen3vl-QV2-test-report-2026-07-23.md Sec3.2 (sub-floor image tokens as a plausible
confabulation mechanism) in isolation, on the cheapest possible subset (the 4
confirmed-historically-confabulated frames, n=12) rather than a full 168-sample re-gate.

Reuses run_hd_ab.py's describe()/classify_outcome()/score_sample()/resolve_frame_path()
for exact methodological parity with the QV-D1 baseline it's compared against - only the
server invocation differs (adds --image-min-tokens 1024, single-variable change).

Usage (inside media-worker, with /eval mounted and GPU access):
  python3 qv_mintok_diagnostic.py
"""
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import run_hd_ab as base_harness

GROUNDTRUTH = Path("/eval/groundtruth")
HAND_SET = GROUNDTRUTH / "hand_set.json"
QV_RAW = Path("/eval/runs/qv/raw_results.json")
OUT_DIR = Path("/eval/runs/qv-mintok")

QWEN_MODEL = base_harness.MODELS["qwen3vl"]
BAD4_KEYS = {("oe2zjRb51F0", "004-ORIGINAL"), ("oe2zjRb51F0", 5),
             ("oe2zjRb51F0", 9), ("kvITrySpy_k", 2)}
MIN_SUBSTANTIVE_LEN = 25  # must match eval/rescore_hd2.py exactly


def start_server_with_min_tokens(port, image_min_tokens):
    cmd = ["llama-server", "-m", QWEN_MODEL["gguf"], "--mmproj", QWEN_MODEL["mmproj"],
           "-ngl", "999", "--host", "127.0.0.1", "--port", str(port),
           "--ctx-size", "4096", "-t", "4", "--parallel", "2",
           "--image-min-tokens", str(image_min_tokens), "--no-warmup"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    url = f"http://127.0.0.1:{port}/health"
    deadline = time.time() + 120
    startup_log = []
    while time.time() < deadline:
        if proc.poll() is not None:
            out = proc.stdout.read()
            raise RuntimeError(f"server died on startup:\n{out[-3000:]}")
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return proc, startup_log
        except Exception:
            pass
        time.sleep(1)
    proc.kill()
    raise RuntimeError("server not healthy within 120s")


def classify_broad(r, entry):
    """Same logic as eval/rescore_hd2.py, applied inline (frozen scoring, not reimported
    to avoid coupling this diagnostic's correctness to that module's CLI parsing)."""
    is_substantive = r["outcome"] == "description" and len(r["text"]) >= MIN_SUBSTANTIVE_LEN
    over_generated = (entry.get("legible_text_present") is False) and is_substantive
    zero_coverage_confab = (
        entry.get("legible_text_present") is True
        and r["key_facts_total"] > 0 and r["key_facts_present"] == 0 and is_substantive
    )
    return r["hallucinated"] or over_generated or zero_coverage_confab


def main():
    hand_set = json.loads(HAND_SET.read_text())
    entries = {(e["video_id"], e["seq"]): e for e in hand_set["entries"]}
    bad4_entries = [entries[k] for k in BAD4_KEYS]

    port = 8094  # distinct from QV-D1's 8093 and production's 8081 (SPEC I-QV8)
    print(f"Starting qwen3vl with --image-min-tokens 1024 on port {port}")
    proc, _ = start_server_with_min_tokens(port, 1024)
    results = []
    try:
        for entry in bad4_entries:
            fp = base_harness.resolve_frame_path(entry)
            if not fp.exists():
                print(f"WARN missing frame {fp}", file=sys.stderr)
                continue
            for i in range(3):
                text = base_harness.describe(port, fp, base_harness.PRODUCTION_PROMPT,
                                              None, {"temperature": 0.3, "frequency_penalty": 0.4})
                outcome = base_harness.classify_outcome(text)
                score = base_harness.score_sample(text, entry)
                row = {"model": "qwen3vl", "arm": "prod_prompt_mintok1024",
                       "video_id": entry["video_id"], "seq": entry["seq"],
                       "is_bad4": True, "sample": i, "outcome": outcome, "text": text, **score}
                row["confabulated_broad"] = classify_broad(row, entry)
                results.append(row)
                print(f"[qwen3vl/mintok1024] {entry['video_id']}#{entry['seq']} s{i}: "
                      f"{outcome} confab_broad={row['confabulated_broad']}")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "raw_results.json").write_text(json.dumps(results, indent=2))

    # --- baseline: the already-recorded qwen3vl/prod_prompt bad4 rows from QV-D1, rescored
    # with the identical classify_broad() to guarantee apples-to-apples comparison ---
    qv_raw = json.loads(QV_RAW.read_text())
    baseline_rows = [r for r in qv_raw
                      if r["model"] == "qwen3vl" and r["arm"] == "prod_prompt" and r["is_bad4"]]
    for r in baseline_rows:
        entry = entries[(r["video_id"], r["seq"])]
        r["confabulated_broad"] = classify_broad(r, entry)

    def rate(rows):
        return sum(1 for r in rows if r["confabulated_broad"]) / len(rows) if rows else None

    baseline_rate = rate(baseline_rows)
    treatment_rate = rate(results)
    reduction = (1 - treatment_rate / baseline_rate) if baseline_rate else None

    summary = {
        "baseline_qwen3vl_prod_prompt_bad4": {
            "n": len(baseline_rows), "broad_confab_rate": baseline_rate,
            "confabulated_ids": [f"{r['video_id']}#{r['seq']}s{r['sample']}"
                                  for r in baseline_rows if r["confabulated_broad"]],
        },
        "treatment_qwen3vl_prod_prompt_mintok1024_bad4": {
            "n": len(results), "broad_confab_rate": treatment_rate,
            "confabulated_ids": [f"{r['video_id']}#{r['seq']}s{r['sample']}"
                                  for r in results if r["confabulated_broad"]],
        },
        "broad_confab_reduction_vs_baseline": reduction,
        "note": ("Diagnostic only (n=12 per arm) - not a formal SPEC Sec5.2 gate re-run. "
                 "Tests the sub-floor-image-token hypothesis in isolation on the bad4 subset."),
    }
    (OUT_DIR / "summary.json").write_text(json.dumps(summary, indent=2))
    print("\n" + "=" * 70)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
