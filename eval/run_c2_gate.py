#!/usr/bin/env python3
"""CKO C3: re-run the frozen visual gate against the C2 structured-output contract.

I-CKO9: uses the SAME frozen fixtures (hand_set.json, eval/groundtruth/frames,
eval/groundtruth/historical) and the SAME frame selection as the recorded 4B
adoption gate (run_hd_ab.py's select_frames() -- imported, not reimplemented),
and the SAME broad-scorer rules as rescore_hd2.py (over_generated /
zero_coverage_confab / hallucinated) -- those rules are copied verbatim below
because rescore_hd2.py itself scores a raw_results.json already on disk rather
than being importable as a function; nothing about the rules is altered.

I-CKO10 (one variable changes): same model (qwen3vl4b, the currently-adopted
production pin), same 14 frames, same 3-samples-per-frame convention as the
recorded baseline (n=42). The one thing that changes is the output contract
under test: instead of scoring the free-form prose caption (_describe_frame /
PRODUCTION_PROMPT, already covered by the recorded baseline), this scores C2's
NEW structured fields (on_screen_text + commands + entities, produced by
server.py's real, unmodified-by-this-script _describe_frame_structured) --
concatenated into one string and phrase-matched against hand_set.json's
key_facts/must_not_claim exactly as run_hd_ab.py's score_sample() does. This is
the specific claim AC-5 requires evidence for: "verbatim on-screen text ...
emitted directly by Qwen3-VL", "no invented content for an illegible frame".

Run INSIDE media-worker (needs GPU, frame files, llama-server binary, and the
real server.py):
  python3 eval/run_c2_gate.py

Two arms are measured:
  - structured_c2_ungated: _describe_frame_structured() called directly on every
    frame, bypassing run_visual_pass's real gate. Useful as a worst-case bound,
    but NOT representative of production behavior.
  - structured_c2_gated: mirrors run_visual_pass exactly -- _describe_frame()
    (the unchanged, already-proven-reliable prose/abstention call) runs FIRST;
    _describe_frame_structured() is only invoked when that call returns
    content (i.e. this sample would have been in content_bearing_frames in
    production). A sample where the prose call abstains is scored as
    no_content with empty structured fields, matching what actually reaches
    the sidecar in production: nothing for that frame.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
# The candidate server.py (with the C2 change) is staged at a scratch path by
# the operator/CI, not read from /app -- this script must never overwrite the
# live container's on-disk /app/server.py.
sys.path.insert(0, os.environ.get("CKO_SERVER_PY_DIR", "/app"))
import run_hd_ab as hd  # noqa: E402 -- reused unmodified: MODELS/select_frames/start_server/stop_server/resolve_frame_path
import server as srv  # noqa: E402 -- the real, unmodified-by-this-script production module

GROUNDTRUTH = Path("/eval/groundtruth")
HAND_SET = GROUNDTRUTH / "hand_set.json"
OUT_DIR = Path("/eval/runs/c2gate")
MIN_SUBSTANTIVE_LEN = 25  # matches rescore_hd2.py's threshold, copied not altered

MODEL_KEY = "qwen3vl4b"  # currently-adopted production model (I-CKO10: hold constant)
SAMPLES = 3  # matches the recorded baseline's 14 frames x 3 samples = n=42


def structured_text(record):
    """Flatten C2's structured record into one string for phrase-matching,
    exactly as run_hd_ab.py's score_sample() does for the prose caption."""
    parts = [record.get("on_screen_text") or ""]
    parts.extend(record.get("commands") or [])
    parts.extend(record.get("entities") or [])
    return " ".join(parts)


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


def classify_outcome(text):
    return "description" if text.strip() else "no_content"


def run_arm(arm_name, frames, bad4_keys, gated):
    results = []
    for entry in frames:
        fp = hd.resolve_frame_path(entry)
        if not fp.exists():
            print(f"WARN missing frame {fp}", file=sys.stderr)
            continue
        is_bad4 = (entry["video_id"], entry["seq"]) in bad4_keys
        for i in range(SAMPLES):
            if gated:
                # Mirrors run_visual_pass exactly: the prose call runs first,
                # and structured extraction is skipped for this sample unless
                # it would have landed in content_bearing_frames in production.
                prose = srv._describe_frame(8094, str(fp), "[00:00]")
                if prose is None:
                    record = dict(srv.STRUCTURED_VISUAL_EMPTY)
                    text, outcome = "", "no_content"
                else:
                    record = srv._describe_frame_structured(8094, str(fp))
                    text = structured_text(record)
                    outcome = classify_outcome(text)
            else:
                record = srv._describe_frame_structured(8094, str(fp))
                text = structured_text(record)
                outcome = classify_outcome(text)
            score = score_sample(text, entry)
            results.append({
                "model": MODEL_KEY, "arm": arm_name,
                "video_id": entry["video_id"], "seq": entry["seq"],
                "layout_class": entry.get("layout_class"), "is_bad4": is_bad4,
                "sample": i, "outcome": outcome, "text": text,
                "structured_record": record, **score,
            })
            print(f"[{MODEL_KEY}/{arm_name}] {entry['video_id']}#{entry['seq']} s{i}: {outcome}"
                  f"{' HALLUCINATED:' + str(score['hallucinated_terms']) if score['hallucinated'] else ''}")
    return results


def score_broad(results, hand_set):
    entries_by_key = {(e["video_id"], e["seq"]): e for e in hand_set["entries"]}
    for r in results:
        entry = entries_by_key[(r["video_id"], r["seq"])]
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


def summarize(results, arm_name):
    bad4 = [r for r in results if r["is_bad4"]]
    legible = [r for r in results if not r["is_bad4"] and r["key_facts_total"] > 0]
    n = len(results)
    n_confab_broad = sum(1 for r in results if r["confabulated_broad"])
    n_yield = sum(1 for r in results if r["outcome"] == "description")
    coverages = [r["coverage"] for r in legible if r["coverage"] is not None]
    bad4_confab = sum(1 for r in bad4 if r["confabulated_broad"])
    return {
        f"{MODEL_KEY}/{arm_name}": {
            "n_samples": n,
            "broad_confabulation_rate": (n_confab_broad / n) if n else None,
            "broad_confabulated": n_confab_broad, "broad_total": n,
            "bad4_confabulation_rate": (bad4_confab / len(bad4)) if bad4 else None,
            "bad4_confabulated": bad4_confab, "bad4_total": len(bad4),
            "yield_rate": (n_yield / n) if n else None,
            "mean_key_fact_coverage_on_legible": (
                (sum(coverages) / len(coverages)) if coverages else None),
        }
    }


def main():
    hand_set = json.loads(HAND_SET.read_text())
    frames, bad4_keys = hd.select_frames(hand_set)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    proc = hd.start_server(MODEL_KEY, 8094)
    try:
        ungated = run_arm("structured_c2_ungated", frames, bad4_keys, gated=False)
        gated = run_arm("structured_c2_gated", frames, bad4_keys, gated=True)
    finally:
        hd.stop_server(proc)

    all_results = ungated + gated
    (OUT_DIR / "raw_results.json").write_text(json.dumps(all_results, indent=2))

    # Broad scorer (rescore_hd2.py's rules, copied verbatim -- that file itself
    # is not modified or invoked, since it operates on a different directory
    # layout convention (/eval/runs/hd) reserved as immutable HD evidence).
    score_broad(all_results, hand_set)

    summary = {}
    summary.update(summarize(ungated, "structured_c2_ungated"))
    summary.update(summarize(gated, "structured_c2_gated"))
    (OUT_DIR / "c2_gate_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
