#!/usr/bin/env python3
"""Tiny transcription API for the agent stack.

POST /ingest {"url": "..."}  ->  {"metadata": {...}, "transcript": "...", "source": "captions|whisper"}

Strategy (deterministic, CPU-only):
  1. yt-dlp --dump-json for metadata.
  2. Try YouTube captions first (fast).
  3. Fall back to whisper.cpp on the extracted 16 kHz mono audio.

Both paths emit WebVTT, normalized to plain text with [mm:ss] anchors, so the
downstream chunker and answer citations look identical regardless of source.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import tempfile

from flask import Flask, jsonify, request

WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "small")
MODELS_DIR = os.environ.get("WHISPER_MODELS_DIR", "/models")
WHISPER_BIN = os.environ.get("WHISPER_BIN", "/opt/whisper.cpp/build/bin/whisper-cli")
SPOOL_DIR = os.environ.get("SPOOL_DIR", "/spool")

app = Flask(__name__)

TS_RE = re.compile(r"(\d{2}):(\d{2}):(\d{2})[.,]\d{3}\s*-->")
TAG_RE = re.compile(r"<[^>]+>")
SKIP_PREFIXES = ("WEBVTT", "Kind:", "Language:", "NOTE", "STYLE")


def model_path() -> str:
    return os.path.join(MODELS_DIR, f"ggml-{WHISPER_MODEL}.bin")


def ensure_model() -> None:
    p = model_path()
    if os.path.exists(p) and os.path.getsize(p) > 1_000_000:
        return
    os.makedirs(MODELS_DIR, exist_ok=True)
    url = f"https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-{WHISPER_MODEL}.bin"
    subprocess.run(["curl", "-fSL", "-o", p, url], check=True, timeout=3600)


def vtt_to_text(path: str) -> str:
    """Flatten a WebVTT cue file to '[mm:ss] text' lines, de-duplicating the
    rolling repeated lines that YouTube auto-captions produce."""
    out, last, cur_ts = [], None, None
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for raw in fh:
            line = raw.rstrip("\n")
            m = TS_RE.match(line.strip())
            if m:
                total_min = int(m.group(1)) * 60 + int(m.group(2))
                cur_ts = f"[{total_min:02d}:{m.group(3)}]"
                continue
            stripped = line.strip()
            if not stripped or stripped.startswith(SKIP_PREFIXES) or stripped.isdigit():
                continue
            text = TAG_RE.sub("", stripped).strip()
            if not text or text == last:
                continue
            out.append(f"{cur_ts} {text}" if cur_ts else text)
            cur_ts = None
            last = text
    return "\n".join(out)


def fetch_metadata(url: str) -> dict:
    r = subprocess.run(
        ["yt-dlp", "--dump-json", "--skip-download", "--no-playlist", url],
        capture_output=True, text=True, timeout=180,
    )
    if r.returncode != 0:
        raise RuntimeError(f"yt-dlp metadata failed: {r.stderr[-400:]}")
    j = json.loads(r.stdout)
    return {
        "video_id": j.get("id"),
        "title": j.get("title"),
        "channel": j.get("channel") or j.get("uploader"),
        "url": j.get("webpage_url") or url,
        "upload_date": j.get("upload_date"),
    }


def try_captions(url: str, workdir: str) -> str | None:
    out_tpl = os.path.join(workdir, "%(id)s.%(ext)s")
    subprocess.run(
        ["yt-dlp", "--write-auto-subs", "--write-subs", "--sub-langs", "en.*",
         "--sub-format", "vtt", "--skip-download", "--no-playlist", "-o", out_tpl, url],
        capture_output=True, text=True, timeout=300,
    )
    vtts = sorted(glob.glob(os.path.join(workdir, "*.vtt")))
    if not vtts:
        return None
    # Prefer a manually-authored track (….en.vtt) over auto (…en-orig/auto).
    text = vtt_to_text(vtts[0])
    return text or None


def whisper_transcribe(url: str, workdir: str) -> str:
    audio_tpl = os.path.join(workdir, "audio.%(ext)s")
    r = subprocess.run(
        ["yt-dlp", "-x", "--audio-format", "wav", "--no-playlist",
         "--postprocessor-args", "ExtractAudio:-ar 16000 -ac 1",
         "-o", audio_tpl, url],
        capture_output=True, text=True, timeout=1800,
    )
    wavs = glob.glob(os.path.join(workdir, "*.wav"))
    if not wavs:
        raise RuntimeError(f"audio extraction failed: {r.stderr[-400:]}")
    ensure_model()
    out_base = os.path.join(workdir, "out")
    subprocess.run(
        [WHISPER_BIN, "-m", model_path(), "-f", wavs[0],
         "-l", "en", "-ovtt", "-of", out_base],
        check=True, capture_output=True, text=True, timeout=7200,
    )
    return vtt_to_text(out_base + ".vtt")


@app.get("/health")
def health():
    return jsonify(status="ok", whisper_model=WHISPER_MODEL)


@app.post("/ingest")
def ingest():
    body = request.get_json(force=True, silent=True) or {}
    url = (body.get("url") or "").strip()
    if not url:
        return jsonify(error="missing url"), 400

    os.makedirs(SPOOL_DIR, exist_ok=True)
    workdir = tempfile.mkdtemp(dir=SPOOL_DIR)
    try:
        meta = fetch_metadata(url)
        transcript = try_captions(url, workdir)
        source = "captions"
        if not transcript or len(transcript.strip()) < 20:
            transcript = whisper_transcribe(url, workdir)
            source = "whisper"
        if not transcript or not transcript.strip():
            return jsonify(error="no transcript could be produced"), 502
        return jsonify(metadata=meta, transcript=transcript, source=source)
    except subprocess.TimeoutExpired:
        return jsonify(error="transcription timed out"), 504
    except Exception as exc:  # noqa: BLE001 - surface the reason to the caller
        return jsonify(error=str(exc)), 502
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    # threaded so /health stays responsive during a long transcription.
    app.run(host="0.0.0.0", port=9000, threaded=True)
