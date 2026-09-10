#!/usr/bin/env python3
"""HD-2 rescore: fixes the scorer blind spot found by manual read of raw_results.json —
the original must_not_claim phrase-match only catches VERBATIM repeats of the one
originally-recorded confabulation string. Both models were observed inventing DIFFERENT
specific wrong content each sample (new project names, new languages, new scenarios) that
sailed past that narrow check entirely.

Adds two broader, still-deterministic signals, computed post-hoc on the SAME generated
text (no new model calls):
  - over_generated: hand_set marks this frame legible_text_present=False (genuinely
    illegible, correct behaviour is abstention) AND the model produced a substantive
    description anyway. Any confident content here is presumptively fabricated.
  - zero_coverage_confab: frame IS legible (has recorded key_facts) AND the model
    produced a substantive description that matched NONE of the real key_facts. Talking
    confidently about a legible frame while getting zero real facts right is a stronger
    confabulation signal than silence would be.
confabulated_broad = hallucinated (original phrase match) OR over_generated OR zero_coverage_confab

Generalized by QV-B2 (qwen3vl-adaptation-BACKLOG.md) to take --dir so the same rescorer
runs against the QV-2 gate's output (SPEC qwen3vl-adaptation-SPEC.md §3.6) without
touching /eval/runs/hd - the immutable HD evidence base (SPEC I-QV3). Also adds
mean_key_fact_coverage_on_legible per cell and a coverage-drop-vs-base condition to the
verdict, needed for the QV-2 PASS definition (SPEC §5.2); the confabulation scoring
signals themselves (over_generated, zero_coverage_confab, MIN_SUBSTANTIVE_LEN) are
unchanged.

Usage (inside media-worker):
  python3 rescore_hd2.py [--dir /eval/runs/hd]
"""
import argparse
import json
from pathlib import Path
from collections import defaultdict

MIN_SUBSTANTIVE_LEN = 25  # chars; guards against flagging trivial non-answers like "Code shown."
HAND_SET = Path("/eval/groundtruth/hand_set.json")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="/eval/runs/hd",
                     help="directory holding raw_results.json; hd2_summary_v2.json is "
                          "written here too (QV runs must pass /eval/runs/qv - SPEC I-QV3)")
    # CH-C1 (visual-context-injection-BACKLOG.md): the CH gate compares two
    # arms on ONE model (no "base" model cell exists in that run), unlike
    # HD/QV's base-vs-candidate-model comparisons. Default unchanged so
    # existing HD/QV invocations are byte-identical.
    ap.add_argument("--base-cell", default="base/prod_prompt",
                     help="'model/arm' key to treat as the baseline for reduction/"
                          "coverage-drop comparisons (default reproduces HD/QV)")
    args = ap.parse_args()
    run_dir = Path(args.dir)
    RAW = run_dir / "raw_results.json"
    OUT = run_dir / "hd2_summary_v2.json"

    raw = json.loads(RAW.read_text())
    hand_set = json.loads(HAND_SET.read_text())
    entries = {(e["video_id"], e["seq"]): e for e in hand_set["entries"]}

    for r in raw:
        entry = entries[(r["video_id"], r["seq"])]
        is_substantive = r["outcome"] == "description" and len(r["text"]) >= MIN_SUBSTANTIVE_LEN

        over_generated = (entry.get("legible_text_present") is False) and is_substantive

        zero_coverage_confab = (
            entry.get("legible_text_present") is True
            and r["key_facts_total"] > 0
            and r["key_facts_present"] == 0
            and is_substantive
        )

        r["over_generated"] = over_generated
        r["zero_coverage_confab"] = zero_coverage_confab
        r["confabulated_broad"] = r["hallucinated"] or over_generated or zero_coverage_confab

    # Per-cell summary: both bad4-only and ALL frames (illegible RORhczcOrWs frames add
    # signal for over_generated beyond the original bad4 set)
    by_cell = defaultdict(list)
    for r in raw:
        by_cell[(r["model"], r["arm"])].append(r)

    summary = {}
    for (model, arm), rows in sorted(by_cell.items()):
        bad4 = [r for r in rows if r["is_bad4"]]
        n = len(rows)
        n_bad4 = len(bad4)
        # Same legible-row definition as run_hd_ab.summarize (QV SPEC §3.6): non-bad4
        # rows the hand set recorded real key_facts for, using each row's already-scored
        # "coverage" field (set by run_hd_ab.score_sample, carried through raw_results.json).
        legible_rows = [r for r in rows if not r["is_bad4"] and r["key_facts_total"] > 0]
        coverages = [r["coverage"] for r in legible_rows if r["coverage"] is not None]
        summary[f"{model}/{arm}"] = {
            "n_samples": n,
            "yield_rate": sum(1 for r in rows if r["outcome"] == "description") / n,
            "narrow_confab_rate_all": sum(1 for r in rows if r["hallucinated"]) / n,
            "broad_confab_rate_all": sum(1 for r in rows if r["confabulated_broad"]) / n,
            "narrow_confab_rate_bad4": (sum(1 for r in bad4 if r["hallucinated"]) / n_bad4) if n_bad4 else None,
            "broad_confab_rate_bad4": (sum(1 for r in bad4 if r["confabulated_broad"]) / n_bad4) if n_bad4 else None,
            "over_generated_count": sum(1 for r in rows if r["over_generated"]),
            "zero_coverage_confab_count": sum(1 for r in rows if r["zero_coverage_confab"]),
            "narrow_hallucination_count": sum(1 for r in rows if r["hallucinated"]),
            "mean_key_fact_coverage_on_legible": (sum(coverages) / len(coverages)) if coverages else None,
        }

    # HD-D7 verdict using the BROAD, all-frames confabulation rate (bad4 alone has too few
    # samples per cell (12) for the narrow metric to be trustworthy - already proven unreliable)
    base_key = args.base_cell
    base = summary[base_key]
    verdict = {"base_cell": base_key, "base": base, "candidates": {}}
    for cell, s in summary.items():
        if cell == base_key:
            continue
        base_rate = base["broad_confab_rate_all"]
        reduction = (1 - s["broad_confab_rate_all"] / base_rate) if base_rate else None
        yield_ok = s["yield_rate"] >= 0.5 * base["yield_rate"] if base["yield_rate"] else True
        base_cov = base["mean_key_fact_coverage_on_legible"]
        s_cov = s["mean_key_fact_coverage_on_legible"]
        # QV SPEC §5.2: coverage drop <=20% relative to base; absent on either side
        # (no legible rows to measure) is not a failure - matches run_hd_ab.apply_verdict.
        cov_drop = (1 - s_cov / base_cov) if (base_cov and s_cov is not None) else None
        cov_ok = cov_drop is None or cov_drop <= 0.20
        passes = reduction is not None and reduction >= 0.5 and yield_ok and cov_ok
        verdict["candidates"][cell] = {
            "broad_confab_reduction_vs_base": reduction,
            "yield_ok": yield_ok,
            "coverage_drop_vs_base": cov_drop,
            "coverage_ok": cov_ok,
            "passes_HD_D7_broad": passes,
        }

    out = {"summary": summary, "verdict": verdict,
           "methodology_note": (
               "confabulated_broad extends the narrow must_not_claim phrase-match with "
               "over_generated (substantive output on a frame hand-adjudicated illegible) "
               "and zero_coverage_confab (substantive output matching none of the frame's "
               "recorded real facts). See HD-2 rescore rationale in module docstring.")}
    OUT.write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
