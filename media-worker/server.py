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
import sqlite3
import struct
import subprocess
import tempfile

import sqlite_vec
from flask import Flask, jsonify, request
from sentence_transformers import SentenceTransformer

WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "small")
MODELS_DIR = os.environ.get("WHISPER_MODELS_DIR", "/models")
WHISPER_BIN = os.environ.get("WHISPER_BIN", "/opt/whisper.cpp/build/bin/whisper-cli")
SPOOL_DIR = os.environ.get("SPOOL_DIR", "/spool")

app = Flask(__name__)

TS_RE = re.compile(r"(\d{2}):(\d{2}):(\d{2})[.,]\d{3}\s*-->")
TAG_RE = re.compile(r"<[^>]+>")
SKIP_PREFIXES = ("WEBVTT", "Kind:", "Language:", "NOTE", "STYLE")

# Retrieval-related constants
ENTRIES = "/home/goclaw/.goclaw/memory/entries"
DB_PATH = "/home/goclaw/.goclaw/memory/retrieval.db"
model   = SentenceTransformer("all-MiniLM-L6-v2")   # baked into the image at build

TS_RETRIEVAL_RE = re.compile(r"\[(\d{1,2}):(\d{2})\]")
SRC_RE = re.compile(r"^(.+?)-(?:visual-)?\d{3}\.md$")   # filename -> source_id

SCHEMA = """
CREATE TABLE IF NOT EXISTS chunks (
  id INTEGER PRIMARY KEY, source_id TEXT NOT NULL, source_type TEXT NOT NULL,
  chunk_index INTEGER NOT NULL, timestamp TEXT, content_type TEXT NOT NULL,
  text TEXT NOT NULL, md_path TEXT NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  text, source_id, content_type, content='chunks', content_rowid='id');
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_vec USING vec0(embedding float[384]);
CREATE TRIGGER IF NOT EXISTS chunks_fts_ins AFTER INSERT ON chunks BEGIN
  INSERT INTO chunks_fts(rowid,text,source_id,content_type)
  VALUES (new.id,new.text,new.source_id,new.content_type); END;
CREATE TRIGGER IF NOT EXISTS chunks_fts_del AFTER DELETE ON chunks BEGIN
  INSERT INTO chunks_fts(chunks_fts,rowid,text,source_id,content_type)
  VALUES ('delete',old.id,old.text,old.source_id,old.content_type); END;
"""

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn

def init_db():
    db = get_db(); db.executescript(SCHEMA); db.commit(); db.close()

init_db()   # idempotent (IF NOT EXISTS); safe to call on every boot

def serialize_vec(v):
    return struct.pack(f"{len(v)}f", *v)

def parse_md(path):
    """Return (frontmatter_dict, body_after_frontmatter)."""
    with open(path, encoding="utf-8", errors="ignore") as fh:
        content = fh.read()
    fm, body = {}, content
    if content.startswith("---"):
        end = content.find("\n---", 3)
        if end != -1:
            for line in content[3:end].splitlines():
                if ":" in line:
                    k, _, val = line.partition(":")
                    fm[k.strip()] = val.strip().strip('"')
            body = content[end + 4:].lstrip("\n")
    return fm, body

def first_timestamp(body):
    m = TS_RETRIEVAL_RE.search(body)
    return f"[{int(m.group(1)):02d}:{m.group(2)}]" if m else None

def content_type_for(path):
    return "visual" if "-visual-" in os.path.basename(path) else "transcript"

def source_id_of(path):
    m = SRC_RE.match(os.path.basename(path))
    return m.group(1) if m else None

def rrf_fuse(bm25_rows, vec_rows, k=60, top_n=5):
    scores = {}
    for rank, (rowid, _) in enumerate(bm25_rows):
        scores[rowid] = scores.get(rowid, 0.0) + 1.0 / (k + rank + 1)
    for rank, (rowid, _) in enumerate(vec_rows):
        scores[rowid] = scores.get(rowid, 0.0) + 1.0 / (k + rank + 1)
    return sorted(scores, key=scores.get, reverse=True)[:top_n]

def index_source(sid, db):
    """Delete rows for sid, re-embed every ${sid}-*.md (transcript + visual). Count."""
    for i in [r[0] for r in db.execute("SELECT id FROM chunks WHERE source_id=?", (sid,))]:
        db.execute("DELETE FROM chunks_vec WHERE rowid=?", (i,))
    db.execute("DELETE FROM chunks WHERE source_id=?", (sid,))
    n = 0
    for path in sorted(glob.glob(f"{ENTRIES}/{sid}-*.md")):
        fm, body = parse_md(path)
        try:
            chunk_index = int(fm.get("chunk", "0"))
        except ValueError:
            chunk_index = 0
        cur = db.execute(
            "INSERT INTO chunks(source_id,source_type,chunk_index,timestamp,"
            "content_type,text,md_path) VALUES (?,?,?,?,?,?,?)",
            (sid, fm.get("source_type", "youtube_video"), chunk_index,
             first_timestamp(body), content_type_for(path), body, path))
        db.execute("INSERT INTO chunks_vec(rowid,embedding) VALUES (?,?)",
                   (cur.lastrowid, serialize_vec(model.encode(body).tolist())))
        n += 1
    return n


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


@app.post("/index")
def index_endpoint():
    sid = (request.get_json(force=True, silent=True) or {}).get("source_id")
    if not sid:
        return jsonify(error="missing source_id"), 400
    db = get_db()
    n = index_source(sid, db)
    db.commit(); db.close()
    return jsonify(indexed=n)

@app.post("/reindex_all")
def reindex_all_endpoint():
    db = get_db()
    sids = sorted({s for p in glob.glob(f"{ENTRIES}/*.md") if (s := source_id_of(p))})
    total = sum(index_source(s, db) for s in sids)
    db.commit(); db.close()
    return jsonify(sources=len(sids), chunks=total)

@app.post("/retrieve")
def retrieve_endpoint():
    body = request.get_json(force=True, silent=True) or {}
    q = (body.get("q") or "").strip()
    if not q:
        return jsonify(query=q, results=[])
    sid = body.get("source_id")
    n   = int(body.get("n", 5))
    db  = get_db()
    qv  = model.encode(q).tolist()
    try:
        bm = db.execute("SELECT rowid, rank FROM chunks_fts WHERE text MATCH ? "
                        "ORDER BY rank LIMIT 20", (q,)).fetchall()
    except sqlite3.OperationalError:
        bm = []
    vec = db.execute("SELECT rowid, distance FROM chunks_vec "
                     "WHERE embedding MATCH ? AND k = 20 ORDER BY distance",
                     (serialize_vec(qv),)).fetchall()
    results = []
    for rowid in rrf_fuse(bm, vec, top_n=max(n * 4, 20)):
        row = db.execute("SELECT source_id, timestamp, content_type, text, md_path "
                         "FROM chunks WHERE id=?", (rowid,)).fetchone()
        if not row or (sid and row[0] != sid):
            continue
        results.append({"source_id": row[0], "timestamp": row[1],
                        "content_type": row[2], "text": row[3], "md_path": row[4]})
        if len(results) >= n:
            break
    db.close()
    return jsonify(query=q, results=results)

if __name__ == "__main__":
    # threaded so /health stays responsive during a long transcription.
    app.run(host="0.0.0.0", port=9000, threaded=True)
