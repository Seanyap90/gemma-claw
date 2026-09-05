#!/usr/bin/env python3
"""Temporary dispatcher oracle: same contract as gemini_oracle.py, choice of backend.

  --backend gemini  (default): delegates to eval/oracle/gemini_oracle.py unchanged.
  --backend claude          : samples keyframes locally with ffmpeg, packages the
                              CKO chunks (for audit) or a bare prompt (for summary/
                              deepdive), and shells out to `claude -p` -- your Pro
                              seat, no Anthropic API bill.

The claude path cannot literally watch the video (Pro CLI has no video-file
input like Gemini does). It gets sampled frames + the existing ASR transcript
from CKO chunks. That's a weaker oracle than gemini_oracle.py by design; treat
its output as a *second opinion* from a different model family, not a drop-in
replacement.

Usage:
  set -a; source .env; set +a
  python3 eval/oracle/scratch/local_oracle.py <video_id> <task> [--k N] [--backend claude|gemini]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ORACLE_DIR = HERE.parent
EVAL_ROOT = ORACLE_DIR.parent
RUNS_DIR = EVAL_ROOT / "runs" / "oracle"
sys.path.insert(0, str(ORACLE_DIR))
from gemini_oracle import PROMPTS, fetch_our_chunks, extract_json  # noqa: E402


def run_gemini(video_id, task, k):
    cmd = [sys.executable, str(ORACLE_DIR / "gemini_oracle.py"),
           video_id, task, "--k", str(k)]
    subprocess.run(cmd, check=True)


def need(bin_):
    if not shutil.which(bin_):
        sys.exit(f"missing binary: {bin_}")


def yt_download(video_id, dest_dir):
    need("yt-dlp")
    out = dest_dir / f"{video_id}.mp4"
    if out.exists():
        return out
    url = f"https://www.youtube.com/watch?v={video_id}"
    subprocess.run(["yt-dlp", "-f", "bv*[height<=480]+ba/b[height<=480]",
                    "--merge-output-format", "mp4", "-o", str(out), url], check=True)
    return out


def sample_frames(video_path, dest_dir, every_s=20):
    """Sample one frame every `every_s` seconds. Matches bsisduck's long-video tier."""
    need("ffmpeg")
    dest_dir.mkdir(parents=True, exist_ok=True)
    for f in dest_dir.glob("frame_*.jpg"):
        f.unlink()
    subprocess.run(["ffmpeg", "-y", "-i", str(video_path), "-vf",
                    f"fps=1/{every_s}", "-qscale:v", "3",
                    str(dest_dir / "frame_%04d.jpg")],
                   check=True, capture_output=True)
    return sorted(dest_dir.glob("frame_*.jpg"))


def call_claude_cli(prompt_text, frame_paths, cwd):
    """Invoke `claude -p` non-interactive. Frames are referenced via @path so
    Claude Code attaches them. We ask for STRICT JSON only, matching the Gemini
    oracle's schemas so downstream apply_corrections.py can consume either."""
    need("claude")
    refs = " ".join(f"@{p}" for p in frame_paths)
    full = f"{prompt_text}\n\nATTACHED KEYFRAMES (sampled 1/20s):\n{refs}\n\nReturn STRICT JSON only, no prose."
    res = subprocess.run(["claude", "-p", full], cwd=cwd,
                         capture_output=True, text=True, timeout=1800)
    if res.returncode != 0:
        raise RuntimeError(f"claude -p failed rc={res.returncode}: {res.stderr[:400]}")
    return res.stdout


def run_claude(video_id, task, k):
    out_dir = RUNS_DIR / video_id
    out_dir.mkdir(parents=True, exist_ok=True)
    work = Path("/tmp") / f"local_oracle_{video_id}"
    work.mkdir(parents=True, exist_ok=True)

    video = yt_download(video_id, work)
    frames = sample_frames(video, work / "frames")
    if not frames:
        sys.exit("no frames extracted")

    prompt = PROMPTS[task]
    if task == "audit":
        chunks = fetch_our_chunks(video_id)
        lines = ["\n\nPIPELINE CHUNKS (audit these against the frames+transcript):"]
        for c in chunks:
            lines.append(f"\n--- chunk (content_type={c['content_type']}, "
                         f"timestamp={c.get('timestamp')}) ---\n{c.get('text','')}")
        prompt = prompt + "".join(lines)

    for run in range(1, k + 1):
        t0 = time.time()
        raw = call_claude_cli(prompt, frames, cwd=EVAL_ROOT.parent)
        try:
            parsed = extract_json(raw)
        except Exception as e:
            parsed = {"_parse_error": str(e), "_raw": raw[:2000]}
        payload = {"video_id": video_id, "task": task, "backend": "claude-cli",
                   "run": run, "frames_sampled": len(frames),
                   "elapsed_s": round(time.time() - t0, 1), "result": parsed}
        p = out_dir / f"{task}-run{run}-claude.json"
        p.write_text(json.dumps(payload, indent=2))
        n = (len(parsed.get("corrections", [])) if task == "audit"
             else len(parsed.get("points", [])))
        print(f"run {run}: {n} item(s), {payload['elapsed_s']}s -> {p.name}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video_id")
    ap.add_argument("task", choices=["summary", "deepdive", "audit"])
    ap.add_argument("--k", type=int, default=1)
    ap.add_argument("--backend", choices=["claude", "gemini"], default="gemini")
    args = ap.parse_args()

    if args.backend == "gemini":
        run_gemini(args.video_id, args.task, args.k)
    else:
        run_claude(args.video_id, args.task, args.k)


if __name__ == "__main__":
    main()
