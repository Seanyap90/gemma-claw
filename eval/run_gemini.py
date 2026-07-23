#!/usr/bin/env python3
"""VA-4 M-gemini oracle arm (SPEC §3, BACKLOG VA-4). Un-gated 2026-07-22
(eval/smoke/gemini-smoke-2026-07-22.md) — GEMINI_API_KEY / GEMINI_MODEL from .env.

Reads the frozen frame set for a video, asks Gemini to produce a summary or
deep-dive answer as a list of grounded points, and writes the shared answer
schema score.py consumes.

Usage:
  set -a; source .env; set +a
  python3 eval/run_gemini.py <video_id> <summary|deepdive>
"""
import base64
import glob
import json
import os
import sys
import urllib.request
from pathlib import Path

EVAL_ROOT = Path(__file__).parent
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash")
KEY = os.environ["GEMINI_API_KEY"]
URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"

SYSTEM_PROMPTS = {
    "summary": (
        "You are analyzing a technical tutorial video from its extracted frames and "
        "transcript. Produce a SHORT summary: 3-5 key points a viewer needs. For each "
        "point, cite the [mm:ss] timestamp it comes from and, if a specific frame "
        "supports it, the frame's sequence number (as given in the frame filenames, "
        "e.g. frame 4 for '...-visual-004.jpg'). Only claim what is actually visible "
        "in a frame or stated in the transcript — if text in a frame is too small or "
        "blurry to read confidently, say so rather than guessing. Never infer a "
        "concept, label, or topic that is not actually shown.\n\n"
        "Respond with STRICT JSON only: "
        '{"points": [{"text": str, "cited_ts": "[mm:ss]", "frame_seq": int|null}]}'
    ),
    "deepdive": (
        "You are analyzing a technical tutorial video from its extracted frames and "
        "transcript. Produce a DEEP DIVE: 4-7 detailed points covering the video's "
        "technical content section by section. For each point, cite the [mm:ss] "
        "timestamp and, if a specific frame supports it, its sequence number. Only "
        "claim what is actually visible in a frame or stated in the transcript — if "
        "text in a frame is too small or blurry to read confidently, say so rather "
        "than guessing. Never infer a concept, label, or topic that is not actually "
        "shown.\n\n"
        "Respond with STRICT JSON only: "
        '{"points": [{"text": str, "cited_ts": "[mm:ss]", "frame_seq": int|null}]}'
    ),
}


def load_transcript_excerpt(video_id, max_chars=12000):
    """Read from the frozen eval/groundtruth/transcripts/{video_id}/ copy (VA-3) —
    NOT a live container path. This script runs on the host; a live-container
    path here would silently glob to nothing and produce ungrounded, frame-only
    answers with fabricated timestamps (discovered 2026-07-22, see eval/README.md)."""
    frozen_dir = EVAL_ROOT / "groundtruth" / "transcripts" / video_id
    paths = sorted(frozen_dir.glob(f"{video_id}-0*.md"))
    if not paths:
        raise FileNotFoundError(
            f"no frozen transcript chunks at {frozen_dir} — run the VA-3 transcript "
            f"freeze before calling an oracle, or the answer will be ungrounded")
    text = []
    for p in paths:
        body = p.read_text(errors="ignore")
        parts = body.split("---\n", 2)
        text.append(parts[2] if len(parts) > 2 else body)
    return "\n".join(text)[:max_chars]


def build_request(video_id, mode):
    frame_dir = EVAL_ROOT / "groundtruth" / "frames" / video_id
    frame_paths = sorted(frame_dir.glob(f"{video_id}-visual-*.jpg"))
    if not frame_paths:
        raise FileNotFoundError(f"no frozen frames for {video_id} in {frame_dir}")

    parts = [{"text": SYSTEM_PROMPTS[mode] + f"\n\nVideo: {video_id}"}]
    transcript = load_transcript_excerpt(video_id)
    if transcript:
        parts.append({"text": f"\n\nTRANSCRIPT EXCERPT:\n{transcript}"})
    for fp in frame_paths:
        seq = int(fp.stem.rsplit("-", 1)[-1])
        b64 = base64.b64encode(fp.read_bytes()).decode()
        parts.append({"text": f"\n\n[frame {seq}]"})
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64}})

    return {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.2, "maxOutputTokens": 4096,
            "thinkingConfig": {"thinkingBudget": 0},
            "responseMimeType": "application/json",
        },
    }


def call_gemini(body):
    req = urllib.request.Request(
        URL, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": KEY})
    with urllib.request.urlopen(req, timeout=300) as r:
        resp = json.load(r)
    text = resp["candidates"][0]["content"]["parts"][0]["text"]
    usage = resp.get("usageMetadata", {})
    return json.loads(text), usage


def main():
    if len(sys.argv) != 3 or sys.argv[2] not in ("summary", "deepdive"):
        print(__doc__)
        sys.exit(1)
    video_id, mode = sys.argv[1], sys.argv[2]

    body = build_request(video_id, mode)
    parsed, usage = call_gemini(body)

    out_dir = EVAL_ROOT / "runs" / "gemini" / "frames"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{video_id}-{mode}.json"
    answer = {"video_id": video_id, "mode": mode, "method": "M-gemini",
              "model": MODEL, "points": parsed.get("points", []), "usage": usage}
    out_path.write_text(json.dumps(answer, indent=2))
    print(f"wrote {out_path}  ({len(answer['points'])} points, {usage.get('totalTokenCount', '?')} tokens)")


if __name__ == "__main__":
    main()
