#!/usr/bin/env python3
"""VA-4 deterministic scorer (SPEC §4, BACKLOG VA-4/VA-5).

Scores one method's answer for one (video_id, mode) against the frozen ground
truth in eval/groundtruth/{video_id}/{mode}.json. Faithfulness and frame<->point
timestamp checks are fully deterministic (VA-I7) — no LLM judge on this path.

Input answer shape (what run_local.py / run_claude.md / run_gemini.py all emit):
  {"video_id": str, "mode": "summary"|"deepdive", "method": str,
   "points": [{"text": str, "cited_ts": str|null, "frame_seq": int|null}]}

Usage:
  python3 score.py eval/runs/<method>/<arm>/<video_id>-<mode>.json
"""
import json
import re
import sys
from pathlib import Path

EVAL_ROOT = Path(__file__).parent
FRAME_TOL_SEC = 15  # eval/README.md


def parse_ts(ts):
    if not ts:
        return None
    m = re.match(r"^\[?(\d{1,2}):(\d{2})\]?$", ts.strip())
    if not m:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def load_ground_truth(video_id, mode):
    path = EVAL_ROOT / "groundtruth" / video_id / f"{mode}.json"
    if not path.exists():
        raise FileNotFoundError(f"no frozen ground truth at {path}")
    return json.loads(path.read_text())


def score_point_against_gt(point_text, gt_point):
    """Deterministic faithfulness + frame<->point checks for one gt key_point
    against the best-matching point in the candidate answer (by must_not_claim
    / key_facts substring presence). Returns a verdict dict."""
    text_l = point_text.lower()
    hallucinated_terms = [t for t in gt_point.get("must_not_claim", [])
                           if t.lower() in text_l]
    facts_present = [f for f in gt_point.get("key_facts", [])
                      if f.lower() in text_l]
    facts_total = len(gt_point.get("key_facts", []))
    return {
        "hallucinated": len(hallucinated_terms) > 0,
        "hallucinated_terms": hallucinated_terms,
        "key_facts_present": facts_present,
        "key_facts_total": facts_total,
        "coverage_ratio": (len(facts_present) / facts_total) if facts_total else None,
    }


def score_frame_pairing(candidate_point, gt_point):
    """Deterministic timestamp check; frame_seq equality is a stronger signal
    when both are non-null, else timestamp proximity is the fallback per
    eval/README.md's FRAME_TOL_SEC."""
    gt_ts = parse_ts(gt_point.get("cited_ts"))
    cand_ts = parse_ts(candidate_point.get("cited_ts"))
    gt_seq = gt_point.get("frame_seq")
    cand_seq = candidate_point.get("frame_seq")

    if gt_seq is None:
        # Ground truth deliberately has no fixed frame_seq for this point
        # (e.g. oe2zjRb51F0's kubectl-scale point, post frame-reshuffle —
        # see eval/README.md). Timestamp proximity is all that can be checked.
        if gt_ts is None or cand_ts is None:
            return {"verdict": "unscored", "reason": "no timestamp to compare"}
        delta = abs(gt_ts - cand_ts)
        return {"verdict": "ok" if delta <= FRAME_TOL_SEC else "frame_mismatch",
                "delta_sec": delta, "reason": "timestamp-only (gt frame_seq is null)"}

    if cand_seq is not None and cand_seq == gt_seq:
        return {"verdict": "ok", "reason": "frame_seq exact match"}

    if gt_ts is not None and cand_ts is not None:
        delta = abs(gt_ts - cand_ts)
        if delta <= FRAME_TOL_SEC:
            return {"verdict": "ok", "delta_sec": delta,
                    "reason": "within timestamp tolerance despite seq mismatch"}
        return {"verdict": "frame_mismatch", "delta_sec": delta,
                "reason": f"expected frame_seq {gt_seq}, got {cand_seq}"}

    return {"verdict": "frame_mismatch",
            "reason": f"expected frame_seq {gt_seq}, got {cand_seq}; no timestamp fallback"}


def score_answer(answer, ground_truth):
    results = []
    candidate_points = answer.get("points", [])
    combined_text = " ".join(p.get("text", "") for p in candidate_points).lower()

    for gt_point in ground_truth["key_points"]:
        gt_ts_sec = parse_ts(gt_point.get("cited_ts"))
        best_match, best_delta = None, None
        for cp in candidate_points:
            cp_ts_sec = parse_ts(cp.get("cited_ts"))
            if gt_ts_sec is not None and cp_ts_sec is not None:
                delta = abs(gt_ts_sec - cp_ts_sec)
                if best_delta is None or delta < best_delta:
                    best_match, best_delta = cp, delta

        faith = score_point_against_gt(combined_text, gt_point)
        covered = (gt_point.get("expect_no_content") or
                   faith["coverage_ratio"] is None or faith["coverage_ratio"] > 0 or
                   any(faith["hallucinated_terms"]))
        pairing = (score_frame_pairing(best_match, gt_point) if best_match
                   else {"verdict": "missed", "reason": "no candidate point near this timestamp"})

        # Faithfulness is checked against the WHOLE answer (a hallucinated term
        # anywhere counts), independent of pairing — a must_not_claim term is a
        # failure regardless of which point it's attached to.
        point_hallucinated = any(t.lower() in combined_text
                                  for t in gt_point.get("must_not_claim", []))

        results.append({
            "gt_point": gt_point["point"][:80],
            "cited_ts": gt_point.get("cited_ts"),
            "hallucinated": point_hallucinated,
            "hallucinated_terms": [t for t in gt_point.get("must_not_claim", [])
                                    if t.lower() in combined_text],
            "covered": covered if not point_hallucinated else False,
            "coverage_ratio": faith["coverage_ratio"],
            "frame_pairing": pairing,
        })
    return results


def summarize(results):
    n = len(results)
    hallucinated = sum(1 for r in results if r["hallucinated"])
    covered = sum(1 for r in results if r["covered"])
    frame_ok = sum(1 for r in results if r["frame_pairing"]["verdict"] == "ok")
    frame_mismatch = sum(1 for r in results if r["frame_pairing"]["verdict"] == "frame_mismatch")
    frame_unscored = n - frame_ok - frame_mismatch
    return {
        "n_points": n,
        "hallucination_rate": hallucinated / n if n else None,
        "coverage_rate": covered / n if n else None,
        "frame_match_rate": frame_ok / n if n else None,
        "frame_mismatch_rate": frame_mismatch / n if n else None,
        "frame_unscored": frame_unscored,
    }


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)
    answer_path = Path(sys.argv[1])
    answer = json.loads(answer_path.read_text())
    gt = load_ground_truth(answer["video_id"], answer["mode"])
    results = score_answer(answer, gt)
    summary = summarize(results)
    out = {"video_id": answer["video_id"], "mode": answer["mode"],
           "method": answer.get("method", "unknown"),
           "summary": summary, "per_point": results}
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
