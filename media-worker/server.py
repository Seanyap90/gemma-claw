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
import base64
import collections
import concurrent.futures
import contextlib
import fcntl
import glob
import hashlib
import hmac
import json
import os
import queue
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid

# Run as `python server.py`, this module is `__main__`. The learning vertical's
# bootstrap (`import capabilities.learning`, far below) registers its
# deterministic fn via `import server; server.register_deterministic_fn(...)`.
# Under `__main__` execution that `import server` would bind a SECOND copy of
# this module and register into ITS dict -- leaving the running app's
# DETERMINISTIC_FNS empty and every deterministic stage failing with
# "unregistered deterministic fn". Aliasing `server` to the running module
# makes the vertical register into the one dict the executor actually reads.
if __name__ == "__main__":
    sys.modules["server"] = sys.modules["__main__"]

import requests
import sentence_transformers
import sqlite_vec
import numpy as np
from flask import Flask, Response, jsonify, request, send_file
from sentence_transformers import SentenceTransformer

# P3-1 (ADR-4, I-NC29): the view/user-class artifact store. A separate module
# on a separate volume -- nothing in this file's CKO indexing path imports it,
# and it imports nothing from here, so /reindex_all structurally cannot reach
# it (I-NC29's "never touched by reindex").
import artifacts
# IV2-0-1 (INGESTION-V2-BACKLOG.md): the locator ladder's canonical parser.
# Pure module, no side effects, no imports from server.py.
import locator
# DD-1 (DD-BACKLOG.md): the `decide` substrate core. Stdlib-only, no imports
# from server.py; served synchronously by POST /v1/systemone below.
import decide
# CKO_CORRECTION_ANCHORS: pure resolver that re-attaches corrections to the
# chunk holding their text after a re-ingest renumbers chunk_index. Imports
# only `locator`; nothing here imports it except through the helpers below.
import correction_anchors
# IV2-0-3 (INGESTION-V2-BACKLOG.md): the fetcher registry. server.py
# registers into it (below); it does not import from server.py (avoids a
# circular import).
import fetchers
# IV2-2-3: fetchers.article/extractors.article are called DIRECTLY here,
# NOT through the fetchers.py/extractors.py registry -- that registry has
# never been exercised by any real caller (IV2-0-3's own finding: routing a
# live code path through untested dispatch machinery for a registry with
# one entry is risk for no benefit). Registering article properly into the
# registry is deferred until a second real fetcher (Phase 3+) exists to
# validate the abstraction against, same discipline as everywhere else in
# this program.
import fetchers.article
import extractors.article
# IV2-3-2: same direct-call discipline as article above -- pdf_born/docx/ppt
# share ONE fetcher (fetchers.pdf_born) and ONE source_type ("pdf_born" is
# the request contract's only doc-upload enum value, INGESTION-V2-SPEC.md
# §2.1) but THREE extractor modules, selected by file extension at the
# /ingest wiring layer (_PDF_BORN_EXTRACTORS below).
import fetchers.pdf_born
import extractors.pdf_born
import extractors.docx
import extractors.ppt

WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "small")
MODELS_DIR = os.environ.get("WHISPER_MODELS_DIR", "/models")
WHISPER_BIN = os.environ.get("WHISPER_BIN", "/opt/whisper.cpp/build/bin/whisper-cli")
SPOOL_DIR = os.environ.get("SPOOL_DIR", "/spool")
LOCK_PATH = "/spool/ingest.lock"

# P1-1 (NITRO-CKO-BACKLOG.md, ADR-1): the text-LLM client _model_metadata.sh
# used for enrichment, now needed here too. Same defaults goclaw is given.
LLAMA_URL = os.environ.get("LLAMA_URL", "http://llama-server:8080")
LLAMA_MODEL_NAME = os.environ.get("LLAMA_MODEL_NAME", "local-model")

app = Flask(__name__)

# P0-6 (NITRO-CKO-BACKLOG.md, I-NC34, SPEC §7.5): media-worker is a root
# process with the GPU, subprocess and the corpus volume, and this program
# exposes it through a shared origin. Every route except /health requires
# this shared secret via X-API-Key. No CORS headers are set anywhere in this
# app, so a cross-origin page cannot complete a request carrying this header
# even if it knew the value: browsers require a CORS preflight for a custom
# header, and with no Access-Control-Allow-Origin response the browser blocks
# the real request -- the same header that authenticates also satisfies the
# CSRF requirement, and no separate CSRF token is used.
API_KEY = os.environ.get("MEDIA_WORKER_API_KEY", "")

# Dev-only auth bypass, requested during P2-5 follow-up work (NITRO-CKO-
# BACKLOG.md): default "1" = P0-6's behavior unchanged (every non-/health,
# non-OPTIONS request needs a matching X-API-Key). "0" disables the check
# entirely, for every route -- there is exactly one enforcement point
# (_require_api_key below), so this is a single, uniform toggle, not a
# per-route patchwork. Never flip this in a deployment reachable by anyone
# but the operator; it removes P0-6's entire trust boundary, not just the
# frontend's need to paste a key.
REQUIRE_AUTH = os.environ.get("MEDIA_WORKER_REQUIRE_AUTH", "1") not in ("0", "", None)

# P2-2 (NITRO-CKO-BACKLOG.md): dev-only CORS bridge. Empty by default -- the
# route stays byte-identical to P0-6's no-CORS design (I-NC34) unless a
# developer opts in, because the reverse proxy (P0-5) isn't built yet and the
# frontend dev server currently has no other same-origin path to media-worker.
# X-API-Key is still required on every non-/health request either way; this
# only widens WHICH origins are allowed to complete the browser's CORS
# preflight for a request that still has to carry a correct key.
#
# Accepts a comma-separated list: the dev server is reachable both as
# http://localhost:5173 and over Tailscale as http://<ts-ip>:5173, and browser
# storage is origin-scoped, so the same work has to be done from each one.
# Each entry is still matched EXACTLY and echoed back individually -- never a
# wildcard, and never the request's own Origin unless it is on this list.
DEV_CORS_ORIGINS = tuple(
    o.strip() for o in os.environ.get("MEDIA_WORKER_DEV_CORS_ORIGIN", "").split(",") if o.strip()
)


@app.before_request
def _require_api_key():
    if not REQUIRE_AUTH:
        return None
    if request.path == "/health":
        return None
    if request.method == "OPTIONS":
        # CORS preflight: browsers never attach custom headers (X-API-Key) or
        # credentials to this request, so it can't carry the key -- handled
        # entirely by _apply_dev_cors below, never authenticated.
        return None
    if not API_KEY or not hmac.compare_digest(
            request.headers.get("X-API-Key", ""), API_KEY):
        return jsonify(error="unauthorized"), 401
    return None


@app.after_request
def _apply_dev_cors(response):
    if not DEV_CORS_ORIGINS:
        return response
    origin = request.headers.get("Origin", "")
    if origin not in DEV_CORS_ORIGINS:
        return response
    response.headers["Access-Control-Allow-Origin"] = origin
    response.headers["Access-Control-Allow-Headers"] = "X-API-Key, Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Vary"] = "Origin"
    return response


TS_RE = re.compile(r"(\d{2}):(\d{2}):(\d{2})[.,]\d{3}\s*-->")
TAG_RE = re.compile(r"<[^>]+>")
SKIP_PREFIXES = ("WEBVTT", "Kind:", "Language:", "NOTE", "STYLE")

# Retrieval-related constants
MEMORY_ROOT = "/home/goclaw/.goclaw/memory"
ENTRIES = f"{MEMORY_ROOT}/entries"
DB_PATH = f"{MEMORY_ROOT}/retrieval.db"
EMBEDDING_MODEL_NAME = "all-MiniLM-L6-v2"
model   = SentenceTransformer(EMBEDDING_MODEL_NAME)   # baked into the image at build

# P1-14 (NITRO-CKO-BACKLOG.md, I-NC40): recorded on every chunk row at index
# time (mirrors I-CKO7's extraction_method) so a future embedder swap is
# DETECTABLE without a full reindex -- a row whose embedding_method differs
# from this value was embedded by something else. Replacing the model itself
# is out of scope for this constant; it only names whichever one is pinned.
EMBEDDING_METHOD = (
    f"sentence-transformers:{EMBEDDING_MODEL_NAME}"
    f"@{sentence_transformers.__version__}")

TS_RETRIEVAL_RE = re.compile(r"\[(\d+):(\d{2})\]")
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
CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
  value, field UNINDEXED, source_id UNINDEXED, content_type UNINDEXED,
  chunk_index UNINDEXED, frame_path UNINDEXED, evidence UNINDEXED,
  extraction_method UNINDEXED);
CREATE TABLE IF NOT EXISTS projection_generation (
  source_id TEXT PRIMARY KEY, generation INTEGER NOT NULL DEFAULT 0);
"""

def get_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn

def init_db():
    db = get_db()
    db.executescript(SCHEMA)
    try:
        db.execute("ALTER TABLE chunks ADD COLUMN frame_path TEXT;")
    except sqlite3.OperationalError as e:
        if "duplicate column" not in str(e).lower():
            raise
    try:
        # P1-14 (I-NC40): same idiom as frame_path above -- additive column,
        # NULL for any row indexed before this landed (an absent value is
        # "unknown provenance", never fabricated as a match).
        db.execute("ALTER TABLE chunks ADD COLUMN embedding_method TEXT;")
    except sqlite3.OperationalError as e:
        if "duplicate column" not in str(e).lower():
            raise
    db.commit()
    db.close()

init_db()   # idempotent (IF NOT EXISTS); safe to call on every boot
artifacts.init_db()   # P3-1: same contract, separate database and volume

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

def content_type_for_entry(fm, path):
    """P1-10 (revised): CKO_TYPE_MAP=legacy (default) delegates to
    content_type_for()'s filename heuristic, unchanged. CKO_TYPE_MAP=table
    instead maps the entry's declared `type` frontmatter key through
    TYPE_MAP, raising when it is absent or unlisted -- the same
    surface-the-failure contract CKO_LOCATOR already established for a
    missing source_type, rather than a new source type silently falling
    through the binary transcript/visual filename guess."""
    if CKO_TYPE_MAP == "legacy":
        return content_type_for(path)
    entry_type = fm.get("type")
    if entry_type not in TYPE_MAP:
        raise RuntimeError(
            f"{path}: unrecognized type {entry_type!r} in frontmatter "
            f"(CKO_TYPE_MAP=table requires a value in TYPE_MAP)")
    return TYPE_MAP[entry_type]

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


def facts_for_source(sid):
    """CKO C4 / SPEC §4.2: load the Level 1a sidecar for a source, keyed by the
    same stable (source_id, content_type, chunk_index) the .md entries use --
    never chunks.id (I-CKO2). Absence (flag off, or no structured content) is
    valid and returns [] rather than failing (I-CKO3)."""
    path = f"{ENTRIES}/{sid}-sidecar.json"
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data.get("records") or []
    except (OSError, ValueError):
        return []


def _normalize_correction_text(s):
    """P4-5 (I-NC22, ADR-5, §6.5): the ONE normalization declaration §6.5
    requires, applied identically by both sides of the promotion match key
    (content_type, chunk_index, normalize(original_text),
    normalize(corrected_text)). eval/oracle/aggregate_audit.py's `norm()` is
    the same rule (strip, then collapse internal whitespace runs to one
    space) -- kept as two implementations because the aggregator is a
    separate host-side process with no import path into this module, not
    because the algorithm differs; per P4-1's own precedent (`_write_correction.sh`
    and `_write_correction_record` share a schema, not a module), the SCHEMA
    (here, the algorithm) is the contract, not the code. If this ever
    changes, `aggregate_audit.py`'s `norm()` must change with it -- F-7 found
    these two definitions drifting apart once already."""
    return re.sub(r"\s+", " ", (s or "").strip())


def corrections_for_source(sid):
    """CKO Phase E / E3: load the corrections overlay for a source, keyed by
    the same stable (source_id, content_type, chunk_index) as facts (I-CKO2).
    Written by media-worker's own /correct endpoint (E2) and, potentially,
    goclaw's _write_correction.sh (E1) -- both write the same shared-volume
    path/schema. Absence is valid and returns [] (I-CKO3-style degrade)."""
    path = f"{ENTRIES}/{sid}-corrections.json"
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data.get("records") or []
    except (OSError, ValueError):
        return []


def anchors_for_source(sid):
    """CKO_CORRECTION_ANCHORS: the per-source anchors sidecar, keyed by
    correction_anchors.record_key. A sidecar rather than a field on each
    correction record, so the corrections file -- append-only history shared
    by two writers in two containers -- is never rewritten (ADR-5, I-CKO2).
    Absent or unreadable degrades to {} (every record unanchored = legacy)."""
    path = f"{ENTRIES}/{sid}-anchors.json"
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh).get("anchors") or {}
    except (OSError, ValueError):
        return {}


def _anchor_chunks(rows):
    """rows of (locator, content_type, text, chunk_index, source_type) -> the
    chunk dicts correction_anchors consumes."""
    return [{"locator": r[0], "content_type": r[1], "text": r[2] or "",
             "chunk_index": r[3], "source_type": r[4]} for r in rows]


def _source_anchor_chunks(db, sid):
    return _anchor_chunks(db.execute(
        "SELECT timestamp, content_type, text, chunk_index, source_type "
        "FROM chunks WHERE source_id=?", (sid,)).fetchall())


def _corrections_by_key(sid, chunks_fn):
    """The (content_type, chunk_index) -> [records] map _apply_corrections
    reads. Flag off: built exactly as /retrieve and /digest always built it.
    Flag on: correction_anchors.resolve re-keys each record onto the chunk
    that holds its text now. chunks_fn is only called when the flag is on and
    the source has corrections, so the off path issues no extra query."""
    records = corrections_for_source(sid)
    if not CKO_CORRECTION_ANCHORS or not records:
        by_key = {}
        for c in records:
            key = (c.get("content_type"), c.get("chunk_index"))
            by_key.setdefault(key, []).append(c)
        return by_key
    by_key, _ = correction_anchors.resolve(records, chunks_fn(), anchors_for_source(sid))
    return by_key


def _anchor_corrections_before_reindex(sid, db):
    """CKO_CORRECTION_ANCHORS: called by index_source BEFORE it deletes the
    source's chunks, while the text every correction was written against is
    still in the db -- so every re-ingest path (/index, /reindex_all, the
    ingest pipeline) anchors first, whichever writer created the record.
    Holds the SAME per-source flock as _write_correction_record and
    goclaw's _write_correction.sh (P4-1, AC-25), so it cannot interleave
    with an append. Only unanchored records gain an anchor; an existing
    anchor is never rewritten; nothing is written when nothing changed."""
    if not os.path.exists(f"{ENTRIES}/{sid}-corrections.json"):
        return
    path = f"{ENTRIES}/{sid}-anchors.json"
    lock_path = f"{ENTRIES}/.{sid}-corrections.lock"
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            records = corrections_for_source(sid)
            if not records:
                return
            anchors, added, lost = correction_anchors.anchor_records(
                records, _source_anchor_chunks(db, sid), anchors_for_source(sid),
                time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
            if not (added or lost):
                return
            payload = {"source_id": sid, "schema": correction_anchors.SCHEMA_VERSION,
                       "anchors": anchors}
            fd, tmp_path = tempfile.mkstemp(dir=ENTRIES, prefix=f".stage-anchors-{sid}-")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, ensure_ascii=False)
                # Same 0644 house convention as the corrections file: the
                # goclaw container (uid 1000) must be able to read it.
                os.chmod(tmp_path, 0o644)
                os.replace(tmp_path, path)
            except Exception:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
                raise
            app.logger.info("correction anchors: %s anchored %d, lost %d", sid, added, lost)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _already_reads_as_corrected(text, start, end, corrected):
    """FF-0.2: original_text can be a literal substring of corrected_text --
    'push' inside 'pushed', 'CK' inside 'CKA', 'a.crt' inside 'krishna.crt' --
    so a chunk that already has the word right in one place and wrong in
    another has original_text matching BOTH. Blindly replacing the already-
    correct occurrence doubles it ('pusheded', 'CKAA', 'krishnkrishna.crt') --
    measured live in three real chunks (ul96dslvVwY#21, lXs1VCWqIH4#1,
    uGcDt7iNFkE#22) via retrieval.db's stored pre-correction text. Guard: if
    corrected_text already appears in the text overlapping this match, that
    occurrence is already correct -- skip it. Same self-invalidation
    philosophy this function already applies per-correction (original_text
    must still be present), scoped down to one occurrence."""
    if not corrected:
        return False
    lo = max(0, start - len(corrected))
    hi = min(len(text), end + len(corrected))
    window = text[lo:hi]
    for m in re.finditer(re.escape(corrected), window):
        m_start, m_end = lo + m.start(), lo + m.end()
        if m_start < end and start < m_end:  # overlaps this match
            return True
    return False


def _is_user_authored(author):
    """P4-2 (I-NC28): the one classification a `user:*` author gets, shared
    rather than re-expressed -- /correct's write-time enforcement and
    _apply_corrections' read-time tier ordering (P4-3) must agree on exactly
    which records count as 'unverified opinion' vs 'agreement-gated', or the
    two could disagree about the same record."""
    return bool(author) and author.startswith("user:")


def _correction_tier(c):
    """P4-3 (I-NC21 clauses 2/4): 0 (oracle-or-unattributed) outranks 1
    (user:*) in the read-path overlay. Everything that is not `user:*` --
    an oracle version string, or no author at all (goclaw's correction.sh
    chat path, which sends none) -- is the agreement-gated/pre-existing tier;
    P4-2 already drew this exact line for write-time status, reused here
    rather than inventing a third tier the SPEC never names."""
    return 1 if _is_user_authored(c.get("author")) else 0


def _apply_corrections(content_type, chunk_index, text, corrections_by_key):
    """CKO Phase E / E3: overlay ACTIVE corrections onto TEXT FOR THE RESPONSE
    ONLY -- never mutates chunks.text, BM25, dense, or facts_fts (I-CKO7).
    Applies a correction only when its original_text is STILL literally
    present in the given text; this is what makes a correction
    self-invalidating after a re-ingest shifts chunk content (rather than
    silently reattaching to unrelated text -- FINDINGS §1), and is also why a
    `proposed` (whole-chunk) correction is never auto-applied here (only
    `status == "active"` records are even considered). Returns
    (possibly-corrected text, list of applied-correction attribution dicts);
    the caller only adds response fields when the list is non-empty, so an
    uncorrected chunk's response shape is completely unchanged (AC-9).

    FF-0.1: all candidates are matched against the ORIGINAL text simultaneously,
    with non-overlapping span reservation -- never against text a prior
    correction already rewrote. Without this, corrections were applied
    sequentially to accumulating text, so a shorter rule could fire first and
    strand part of a longer rule's match (measured: 'demon setes' ->
    'daemonsets' applied after 'demon set' -> 'daemonset' had already consumed
    the prefix, yielding the corrupted 'daemonsetes'). A per-character claim
    map makes the result independent of dict iteration order and immune to
    one correction's output feeding another's input.

    P4-3 (I-NC21 clauses 3/4, SPEC 6.3.1): candidate order is tier first
    (oracle/unattributed beats user:*, _correction_tier), then `created`
    ascending (first writer wins a within-tier tie), then span length
    descending -- span length is now the FINAL tiebreak, not the sort's only
    key, which is what makes this enforceable rather than inverted the
    moment any user:* record goes active (F-8: longest-first alone lets a
    longer, weaker user span beat a shorter, agreement-gated oracle one).
    Sorting ascending on `(tier, created, -len(original_text))` keeps FF-0.1's
    original longest-first behavior as the tiebreak within one tier/instant,
    so the stranded-prefix fix above still holds when two records share both
    a tier and a `created` timestamp (e.g. a batch oracle run).

    FF-0.2: a single correction can ALSO match more than one occurrence of
    original_text within its own chunk, and "correct every occurrence" is
    only right when every occurrence was actually wrong (measured true for
    genuinely repeated ASR errors, e.g. 'OM killer'/'push' said wrong
    consistently). It is wrong when original_text is a substring of
    corrected_text and one occurrence was already right --
    _already_reads_as_corrected guards exactly that case, per-occurrence."""
    candidates = [c for c in corrections_by_key.get((content_type, chunk_index), [])
                 if c.get("status") == "active" and (c.get("original_text") or "")]
    candidates.sort(key=lambda c: (
        _correction_tier(c), c.get("created") or "", -len(c["original_text"])))

    claimed = bytearray(len(text))
    spans = []
    for c in candidates:
        orig = c["original_text"]
        corrected = c.get("corrected_text") or ""
        n = len(orig)
        start = text.find(orig)
        while start != -1:
            end = start + n
            if not any(claimed[start:end]) and not _already_reads_as_corrected(text, start, end, corrected):
                claimed[start:end] = b"\x01" * n
                spans.append((start, end, corrected, c))
            start = text.find(orig, start + 1)

    if not spans:
        return text, []

    spans.sort(key=lambda s: s[0])
    out, applied, pos = [], [], 0
    for start, end, corrected, c in spans:
        out.append(text[pos:start])
        out.append(corrected)
        applied.append({"original_text": c["original_text"], "corrected_text": c.get("corrected_text"),
                        "reason": c.get("reason")})
        pos = end
    out.append(text[pos:])
    return "".join(out), applied


def _index_fact_fields(db, sid, content_type, chunk_index, frame_path, rec):
    """CKO C4/D1 / SPEC §4.3: project one sidecar record's fields into
    facts_fts for exact-match search. One row per non-empty field/item so
    verbatim on-screen text, and each command/entity/code_block/keyword, is
    independently phrase-matchable. Covers both Level 1a (visual:
    on_screen_text/commands/entities) and Level 1b (transcript:
    entities/commands/code_blocks/keywords) schemas -- a record simply lacks
    whichever fields don't apply to its content_type, and .get(...) or []
    degrades those to no-op."""
    evidence = rec.get("evidence") or ""
    extraction_method = rec.get("extraction_method") or ""

    def _ins(field, value):
        v = (value or "").strip()
        if not v:
            return
        db.execute(
            "INSERT INTO facts_fts(value,field,source_id,content_type,chunk_index,"
            "frame_path,evidence,extraction_method) VALUES (?,?,?,?,?,?,?,?)",
            (v, field, sid, content_type, chunk_index, frame_path, evidence,
             extraction_method))

    _ins("on_screen_text", rec.get("on_screen_text"))
    for c in rec.get("commands") or []:
        _ins("commands", c)
    for e in rec.get("entities") or []:
        _ins("entities", e)
    for cb in rec.get("code_blocks") or []:
        _ins("code_blocks", cb)
    for k in rec.get("keywords") or []:
        _ins("keywords", k)


def index_source(sid, db):
    """Delete rows for sid, re-embed every ${sid}-*.md (transcript + visual). Count.

    CKO C4: also rebuilds facts_fts from the Level 1a sidecar (if any) on every
    call, so the fact projection is always re-derived from the sidecar (I-CKO1)
    rather than accumulating stale rows. When the sidecar is absent (flag off,
    or no structured content), this is a no-op deletion + empty rebuild."""
    if CKO_CORRECTION_ANCHORS:
        # Before the DELETE: the old text is still here to anchor against.
        # A failure is logged loudly but never blocks the reindex itself;
        # records it could not anchor stay on the legacy key and are reported
        # as `unanchored` by GET /correct/<sid>/resolution.
        try:
            _anchor_corrections_before_reindex(sid, db)
        except Exception:
            app.logger.exception("correction anchors: anchoring failed for %s; reindexing anyway", sid)
    for i in [r[0] for r in db.execute("SELECT id FROM chunks WHERE source_id=?", (sid,))]:
        db.execute("DELETE FROM chunks_vec WHERE rowid=?", (i,))
    db.execute("DELETE FROM chunks WHERE source_id=?", (sid,))
    db.execute("DELETE FROM facts_fts WHERE source_id=?", (sid,))
    # Keyed by (content_type, chunk_index): visual and transcript chunks each
    # have their own independent chunk_index sequence starting at 1 (D1), so
    # keying on chunk_index alone would collide and silently drop one
    # content_type's records.
    records_by_chunk = {(r.get("content_type"), r.get("chunk_index")): r
                        for r in facts_for_source(sid)}
    n = 0
    for path in sorted(glob.glob(f"{ENTRIES}/{sid}-*.md")):
        fm, body = parse_md(path)
        try:
            chunk_index = int(fm.get("chunk", "0"))
        except ValueError:
            chunk_index = 0
        content_type = content_type_for_entry(fm, path)
        frame_path = None
        if content_type == "visual":
            basename = os.path.basename(path)
            stem = os.path.splitext(basename)[0]
            frame_name = stem + '.jpg'
            frame_relative = f"frames/{sid}/{frame_name}"
            frame_abs = os.path.join(MEMORY_ROOT, frame_relative)
            if os.path.exists(frame_abs):
                frame_path = frame_relative
        # DE2E-E1 / ADR-26: CKO_LOCATOR off keeps the historical silent
        # default (F-39); on, a missing declaration is a real indexing
        # failure (CKO-SPEC.md §5 "an indexing failure must be surfaced to
        # the user rather than swallowed") -- raising here aborts this
        # index_source call so /index and /reindex_all's existing
        # uncaught-exception handling (500 / job "failed" state) surfaces it,
        # rather than writing an unqueryable-but-silently-mislabeled chunk.
        if CKO_LOCATOR:
            entry_source_type = fm.get("source_type")
            if not entry_source_type:
                raise RuntimeError(
                    f"{path}: missing source_type in frontmatter "
                    f"(CKO_LOCATOR=1 requires an explicit declaration)")
        else:
            entry_source_type = fm.get("source_type", "youtube_video")
        # IV2-1-2 finding: first_timestamp(body) extracts a [mm:ss]-shaped
        # substring from the BODY TEXT -- correct for youtube_video (whose
        # chunk bodies always contain an inline timestamp from vtt_to_text)
        # but structurally unable to represent any other locator form
        # (e.g. an article's "§Intro"): no [mm:ss] substring exists in that
        # body at all, so first_timestamp silently returns None for every
        # non-video entry. A `locator:` frontmatter key -- written by
        # _render_text_mode_entry, never by _render_entry (verified against
        # the live corpus: zero of 2882 entries carry one) -- takes priority
        # when present; the fallback keeps this byte-identical for the
        # entire existing corpus, which never has one.
        cur = db.execute(
            "INSERT INTO chunks(source_id,source_type,chunk_index,timestamp,"
            "content_type,text,md_path,frame_path,embedding_method) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (sid, entry_source_type, chunk_index,
             fm.get("locator") or first_timestamp(body), content_type, body,
             path, frame_path, EMBEDDING_METHOD))
        db.execute("INSERT INTO chunks_vec(rowid,embedding) VALUES (?,?)",
                   (cur.lastrowid, serialize_vec(model.encode(body).tolist())))
        n += 1

        rec = records_by_chunk.get((content_type, chunk_index))
        if rec:
            _index_fact_fields(db, sid, content_type, chunk_index, frame_path, rec)

    # P1-6 (I-NC20, §6.3.2): the projection generation counter. frame_path is
    # DERIVED here from disk state (line 319), never stored in the manifest,
    # corrections file or sidecar -- so a reindex-driven frame_path change has
    # no content-file hash to show up in. Every call to index_source (from
    # /index, /reindex_all, and the write path's own post-write index) bumps
    # this source's counter, which the ETag folds in alongside the three
    # content digests. Per-source: indexing a DIFFERENT source never touches
    # this row.
    db.execute(
        "INSERT INTO projection_generation(source_id, generation) VALUES (?, 1) "
        "ON CONFLICT(source_id) DO UPDATE SET generation = generation + 1", (sid,))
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


# Ordered domain -> whisper.cpp `--prompt` glossary registry. First-match
# precedence, substring-checked (lowercased) against yt-dlp's title +
# description. An unrelated source matches nothing and gets no prompt --
# byte-identical to the pre-registry behavior. Prompts stay under ~224
# tokens; whisper.cpp weights the tail more strongly, so highest-value rare
# tokens go last. Add new entries as new content classes appear in the
# corpus (Python, JS, AWS, etc); keep keywords specific enough that a
# generic tech video doesn't trip a domain by accident.
WHISPER_DOMAIN_GLOSSARIES = (
    {"name": "kubernetes",
     "keywords": ("kubernetes", "kubectl", "kubelet", "k8s", "kube-",
                  "openshift", "helm chart"),
     "prompt": ("Kubernetes video: kubectl kube-apiserver kube-proxy "
                "calico etcd nodes namespaces conflist kubeconfig ABAC "
                "PVC ReadWriteOnce ReadWriteMany systemctl RBAC tigera "
                "journalctl kubelet")},
)


def derive_whisper_prompt(metadata) -> str:
    """First-match on title+description; empty string when no domain fires."""
    if not metadata:
        return ""
    hay = " ".join([(metadata.get("title") or ""),
                    (metadata.get("description") or "")]).lower()
    for entry in WHISPER_DOMAIN_GLOSSARIES:
        if any(kw in hay for kw in entry["keywords"]):
            return entry["prompt"]
    return ""


def whisper_transcribe(url: str, workdir: str, prompt: str = "") -> str:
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
    # Precedence: caller-supplied prompt > env override > empty (no --prompt).
    # Empty = byte-identical to the pre-primer behavior.
    if not prompt:
        prompt = os.environ.get("WHISPER_INITIAL_PROMPT", "").strip()
    cmd = [WHISPER_BIN, "-m", model_path(), "-f", wavs[0],
           "-l", "en", "-ovtt", "-of", out_base]
    if prompt:
        cmd += ["--prompt", prompt]
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=7200)
    return vtt_to_text(out_base + ".vtt")


@app.get("/health")
def health():
    return jsonify(status="ok", whisper_model=WHISPER_MODEL,
                    smolvlm=smolvlm_gguf_present())


FRAMES_ROOT = os.path.abspath(f"{MEMORY_ROOT}/frames")


@app.get("/frames/<path:rel>")
def frames(rel):
    """Read-only frame delivery from the shared memory volume (P0-4,
    NITRO-CKO-BACKLOG.md). Mirrors goclaw's existing /frames/* route
    (patch 0004) guard-for-guard: only .jpg/.jpeg, rooted and clamped
    against FRAMES_ROOT before any filesystem access, 404 on anything
    that would read outside it, missing, or a directory."""
    ext = os.path.splitext(rel)[1].lower()
    if ext not in (".jpg", ".jpeg"):
        return "", 404

    # Root the relative path before joining, the same way Go's
    # filepath.Clean("/"+rel) does, so a leading ".." cannot climb past
    # FRAMES_ROOT no matter how the segment was encoded.
    cleaned = os.path.normpath("/" + rel).lstrip("/")
    full = os.path.abspath(os.path.join(FRAMES_ROOT, cleaned))
    if full != FRAMES_ROOT and not full.startswith(FRAMES_ROOT + os.sep):
        return "", 404

    if not os.path.isfile(full):
        return "", 404

    resp = send_file(full, mimetype="image/jpeg", conditional=True)
    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return resp


def download_video(url, workdir, max_height=480):
    """Download a <=max_height mp4 for frame extraction. Returns the file path.

    Default preserves today's behaviour exactly (VA-I4). VA-6: raising this to
    1080 makes the VA-D3 target geometry (1152x768) reachable — you cannot
    recover 1152px of horizontal detail from an 854x480 source (SPEC S0/VA-D4).
    """
    out = os.path.join(workdir, "video.mp4")
    fmt = f"bv*[height<={max_height}]+ba/b[height<={max_height}]/b"
    subprocess.run(
        ["yt-dlp", "-f", fmt,
         "--no-playlist", "--merge-output-format", "mp4", "-o", out, url],
        check=True, capture_output=True, text=True, timeout=1800)
    return out


def _probe_duration(video):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nk=1:nw=1", video],
        capture_output=True, text=True, check=True, timeout=60)
    return float(r.stdout.strip())


def _extract_frames(video, workdir, max_frames, width=448, height=448, pad=True):
    """Return [(path, '[mm:ss]'), ...] spread across the whole video.

    Defaults are byte-identical to today's behaviour (VA-I4). VA-6: width/height
    multiples of the idefics3 encoder's native 384px tile
    (clip.vision.image_size=384, projector_type=idefics3) avoid an unrequested
    resize; pad=False drops the letterbox so the encoder isn't spending budget
    on black bars (SPEC S0 - 448x448 padded wastes ~44% of the canvas).
    """
    dur = _probe_duration(video)
    stride = max(dur / max_frames, 1.0)
    if pad:
        vf = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
              f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2")
    else:
        vf = f"scale={width}:{height}:force_original_aspect_ratio=decrease"
    out, t, i = [], 0.0, 0
    while t < dur and i < max_frames:
        fp = os.path.join(workdir, f"frame_{i:04d}.jpg")
        try:
            subprocess.run(
                ["ffmpeg", "-nostdin", "-ss", f"{t:.2f}", "-i", video, "-frames:v", "1",
                 "-vf", vf, "-q:v", "3", "-y", "-loglevel", "error", fp],
                check=True, timeout=120)
        except subprocess.CalledProcessError as e:
            # near-EOF seeks can leave the mjpeg encoder with no frame to init on
            app.logger.warning("frame extraction at t=%.2f failed: %s", t, e)
            t += stride; i += 1
            continue
        mm, ss = divmod(int(round(t)), 60)
        out.append((fp, f"[{mm:02d}:{ss:02d}]"))
        t += stride; i += 1
    return out


VISUAL_PROMPT = (
    "Describe what is visible on screen. Focus on: text on slides or diagrams "
    "(quote it exactly), diagrams and their labels, and code shown. If the frame "
    "is only a talking head or has no informative visual content, reply with "
    "exactly: NO_CONTENT")
NO_CONTENT_RE = re.compile(r"^[\s\W]*no[_\s]?content[\s\W]*$", re.I)

# Second-pass prompt, tried ONLY on a frame VISUAL_PROMPT abstained on.
#
# VISUAL_PROMPT's abstention clause is load-bearing against confabulation on
# talking-head frames, but it also fires on dense screen-shares: the model
# treats a terminal or editor pane as "no informative visual content" and
# returns the sentinel. Measured corpus-wide on 20 sources: 538 of 1048
# sampled frames came back NO_CONTENT. Day 19 (Q9fHJLSyd7Q) is the extreme --
# 49 of 50 frames abstained, the one survivor being a "Thank You" outro, while
# frame 28 is a fully legible VS Code window showing pod.yaml and a kubectl
# command. Replaying the same model and server on that frame: VISUAL_PROMPT
# returns NO_CONTENT, this prompt transcribes it correctly. The silence is a
# prompt decision, not an inability to read.
#
# Pre-registered out-of-sample test (PREREG frozen before any call, Days
# 15/16/17, 91 frames, 51 hand-labelled facts): key recall 0.80 (gate 0.60),
# yield 0.77 (gate 0.70), fabricated command lines 0 (gate 0). Abstention was
# preserved on intro/outro frames in all three sources, so the second pass
# does not destroy the margin the first pass is there to protect.
#
# Running it only on abstained frames is what keeps that property: a frame the
# production prompt already read is never re-read, so this can add content but
# never overwrite it.
VISUAL_PROMPT_FALLBACK = (
    "This frame is a captured screen. Transcribe what is on it, region by region: "
    "the heading or title bar, each line of body text or list item in the order it "
    "appears, every label in a diagram, and the contents of any terminal or editor "
    "pane word for word, including punctuation, symbols, and version or identifier "
    "strings exactly as written. Preserve the line structure you see. If the frame "
    "shows only a person, a camera view, or no informative screen content, reply with "
    "exactly: NO_CONTENT")

# CH-D1: 0/off by default (VA-I4 inertness discipline) -- ±15s activates.
VISUAL_CTX_WINDOW_SEC = int(os.environ.get("VISUAL_CTX_WINDOW_SEC", "0"))

# CH-D3: hard cap on the injected slice. Truncation keeps words nearest the
# frame timestamp first (trims from the window edges inward), bounding the
# worst case for a high-WPM speaker without an uncapped hit to the per-slot
# context budget (_safe_parallel's margin is not free -- SPEC CH-D3).
VISUAL_CTX_MAX_WORDS = 120
VISUAL_CTX_MAX_CHARS = 700


def _transcript_slice(transcript, frame_ts_sec, window_sec):
    """Pure function (SPEC CH interfaces §3): slice `transcript` (flat
    '[mm:ss] text' lines, vtt_to_text's format) to the lines whose timestamp
    falls within `frame_ts_sec +/- window_sec`, nearest-first, capped at
    VISUAL_CTX_MAX_WORDS/CHARS. Returns "" (never a placeholder -- CH-D4) when
    window_sec<=0, transcript is empty, frame_ts_sec is unparseable, or no
    line falls in the window."""
    if window_sec <= 0 or not transcript or frame_ts_sec is None:
        return ""
    lines = []
    for line in transcript.split("\n"):
        line = line.strip()
        if not line:
            continue
        m = TS_RETRIEVAL_RE.match(line)
        if not m:
            continue
        sec = int(m.group(1)) * 60 + int(m.group(2))
        text = line[m.end():].strip()
        if not text:
            continue
        lines.append((abs(sec - frame_ts_sec), sec, text))
    if not lines:
        return ""
    lines.sort(key=lambda t: (t[0], t[1]))
    in_window = [(delta, sec, text) for delta, sec, text in lines if delta <= window_sec]
    if not in_window:
        return ""
    words, out_words, out_chars = [], [], 0
    for _, _, text in in_window:
        for w in text.split():
            if len(words) >= VISUAL_CTX_MAX_WORDS or out_chars + len(w) + 1 > VISUAL_CTX_MAX_CHARS:
                break
            words.append(w)
            out_chars += len(w) + 1
        if len(words) >= VISUAL_CTX_MAX_WORDS or out_chars >= VISUAL_CTX_MAX_CHARS:
            break
    return " ".join(words)


VISUAL_CTX_BLOCK_TEMPLATE = (
    "\n\nAudio transcript near this moment (may be unrelated to what's on "
    "screen): '{slice}'. Use this only to help read blurry or ambiguous text "
    "that resembles these words -- do not report a term from this list "
    "unless you can actually see it in the frame.")


def _build_visual_prompt(ctx_slice="", base=None):
    """CH-D2/CH-I1: byte-identical to the bare VISUAL_PROMPT when ctx_slice
    is empty; appends the fallible-context block otherwise. `base` swaps the
    prompt for the second-pass fallback below, keeping the context block
    handling identical for both."""
    base = VISUAL_PROMPT if base is None else base
    if not ctx_slice:
        return base
    return base + VISUAL_CTX_BLOCK_TEMPLATE.format(slice=ctx_slice)

# VR-A1: NO_CONTENT_RE only catches a frame whose *entire* output is the
# sentinel. The model sometimes appends the marker after otherwise-valid
# content (measured: 11 NO_CONTENT + 1 NO_CODE_SHOWN leaked into stored
# captions on afUL5jGoLx0). This strips a trailing sentinel once a caption has
# already passed the whole-string abstention check above; it never changes
# that abstention decision.
TRAILING_SENTINEL_RE = re.compile(
    r"\s*(?:no[_\s]?content|no[_\s]?code[_\s]?shown)[\s\W]*$", re.I)


def strip_trailing_sentinel(text):
    return TRAILING_SENTINEL_RE.sub("", text)

# Small VLMs at temperature=0.0 can lock into a degenerate repetition loop on
# frames with repeated visual elements (e.g. several near-identical boxes in a
# diagram). A little sampling noise plus a frequency penalty gives the model a
# way out of that loop without materially hurting factual accuracy at this
# task's short max_tokens. Shared by the ingest-time pass and /reinspect so
# both see the same behaviour.
#
# QV SPEC §3.1: overridable via SMOLVLM_TEMPERATURE / SMOLVLM_FREQ_PENALTY /
# SMOLVLM_TOP_P for models tuned differently than SmolVLM2 (e.g. Qwen3-VL).
# SMOLVLM_TOP_P is unset by default and omitted from the payload entirely when
# unset - top_p is not part of SmolVLM2's tuning and must not silently appear.
# Checked for truthiness, not `is not None`: docker-compose's `${VAR:-}` list
# syntax always injects the var (as "", not absent) when the host leaves it
# unset, so "" must be treated the same as "not provided" here.
def smolvlm_sampling():
    sampling = {
        "temperature": float(os.environ.get("SMOLVLM_TEMPERATURE", "0.3")),
        "frequency_penalty": float(os.environ.get("SMOLVLM_FREQ_PENALTY", "0.4")),
    }
    top_p = os.environ.get("SMOLVLM_TOP_P")
    if top_p:
        sampling["top_p"] = float(top_p)
    return sampling


def _describe_frame(port, fp, ts, ctx_slice="", prompt_base=None):
    with open(fp, "rb") as fh:
        b64 = base64.b64encode(fh.read()).decode()
    payload = {"model": "smolvlm2", "max_tokens": 256, **smolvlm_sampling(),
        "messages": [{"role": "user", "content": [
            {"type": "image_url",
             "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
            {"type": "text", "text": _build_visual_prompt(ctx_slice, prompt_base)}]}]}
    r = requests.post(f"http://127.0.0.1:{port}/v1/chat/completions",
                      json=payload, timeout=120)
    r.raise_for_status()
    text = (r.json()["choices"][0]["message"]["content"] or "").strip()
    if not text or NO_CONTENT_RE.match(text):
        return None
    text = strip_trailing_sentinel(text)
    return f"{ts} {text}"


# CKO Phase C / I-CKO5: single flag for all of Level 1a. server.py owns
# compile-time visual extraction directly (goclaw's _write_memory_entries.sh
# reads the SAME env var name for its sidecar-writing half), so this is read
# here rather than threaded through as a call argument. "0"/""/unset is off,
# matching every other CKO_LEVEL1A / SMOLVLM_* boolean flag in this codebase.
CKO_LEVEL1A = os.environ.get("CKO_LEVEL1A", "0") not in ("0", "", None)

# CKO Phase D1: server.py does no transcript extraction itself (that runs in
# goclaw's _write_memory_entries.sh) but /retrieve still needs to know whether
# Level 1b facts may be present in the sidecar/facts_fts, independent of
# CKO_LEVEL1A -- a source can have one flag on without the other.
CKO_LEVEL1B = os.environ.get("CKO_LEVEL1B", "0") not in ("0", "", None)

# CKO Phase E / I-CKO5: single flag for the whole corrections overlay (E1-E3),
# independent of CKO_LEVEL1A/1B -- corrections apply to chunk text regardless
# of whether Level 1 structured extraction is on for this source. Off ⇒
# retrieve/digest are byte-identical to pre-Phase-E (AC-6-equivalent for E).
CKO_CORRECTIONS = os.environ.get("CKO_CORRECTIONS", "0") not in ("0", "", None)
# CKO_CORRECTION_ANCHORS (correction_anchors.py): a correction's chunk_index is
# positional, so a re-ingest that changes which frames survive renumbers later
# chunks and the correction stops applying with nothing logged (2026-11-03 dry
# run: 164 of 168 visual corrections on 20 sources). On: index_source anchors
# every correction (locator + quoted context) just before it replaces a
# source's chunks, and reads resolve each correction onto the chunk that holds
# its text now; unplaceable ones are reported by GET /correct/<sid>/resolution.
# Off (default): the (content_type, chunk_index) overlay exactly as before --
# byte-identical, and the {sid}-anchors.json sidecar is neither read nor
# written. Only meaningful with CKO_CORRECTIONS on.
CKO_CORRECTION_ANCHORS = os.environ.get("CKO_CORRECTION_ANCHORS", "0") not in ("0", "", None)

# P2-1/P3-1b (I-NC45, Q-6 resolved: media-worker). digest.sh does its OWN
# windowing client-side in jq and is untouched -- these flags gate an
# ADDITIVE field on /digest's response ("windowed"), never a change to the
# existing `chunks`/`n_chunks` shape digest.sh (and any other consumer) reads
# today. DIGEST_WINDOW_SEC and DIGEST_COLLAPSE_VISUAL are the SAME env var
# names digest.sh already reads, reused rather than reinvented, so a
# deployment tuning one tunes both renderers identically.
DIGEST_WINDOWED = os.environ.get("DIGEST_WINDOWED", "0") not in ("0", "", None)
DIGEST_WINDOW_SEC = int(os.environ.get("DIGEST_WINDOW_SEC", "180"))
DIGEST_COLLAPSE_VISUAL = os.environ.get("DIGEST_COLLAPSE_VISUAL", "0") not in ("0", "", None)

# P1-0b/ADR-1/I-NC47: which writer owns the CKO write path. "goclaw" (default)
# is today's behavior, byte-unchanged -- /ingest performs no write and the
# bash path (_write_memory_entries.sh, invoked from goclaw) is still the sole
# writer. "media-worker" makes /ingest itself the complete ingestion
# transaction (write_cko_entries below). Both writers coexist for the whole
# AC-23 differential window; the bash path is not deleted until it passes on
# >=3 sources including a degenerate-visual one. Fails closed on typos rather
# than silently falling back to a default, matching I-NC37/I-NC43's pattern.
CKO_WRITER = os.environ.get("CKO_WRITER", "goclaw")
if CKO_WRITER not in ("goclaw", "media-worker"):
    raise RuntimeError(
        f"CKO_WRITER must be 'goclaw' or 'media-worker', got {CKO_WRITER!r}")

# DE2E-E1 / ADR-26 / NITRO-CKO-SPEC.md §5.2: source-type-neutral `locator` in
# /retrieve and /digest, `md_path` out of /retrieve, and the three
# source_type hardcodes replaced with an explicit index-time rejection.
# Defaulted on 2026-08-17: DE2E-E1's off-path was proven byte-identical and
# the on-path was fully characterized (47 tests) before this flip -- see
# DE2E-BACKLOG.md's DE2E-E1 result and NITRO-CKO-SPEC.md ADR-26. Verified
# safe against the live corpus first: all 2882 real entries already declare
# source_type (youtube_video, the only value present), so the index-time
# fail-closed check this flag also gates introduces no failures. One env
# var back to "0" reverts to today's timestamp-only/md_path-present
# behavior, byte-unchanged, per the rollback contract (§5.2).
CKO_LOCATOR = os.environ.get("CKO_LOCATOR", "1") not in ("0", "", None)

# P1-10 (revised) (NITRO-CKO-BACKLOG.md, I-NC43): "legacy" (default) keeps
# content_type_for()'s filename-derived `-visual-` heuristic untouched --
# byte-identical for the whole existing corpus. "table" instead reads the
# entry's declared `type` frontmatter key through TYPE_MAP below and FAILS
# indexing (surfaced by /index and /reindex_all's existing uncaught-exception
# handling, same pattern CKO_LOCATOR already established) on a `type` not in
# the table, rather than letting a new source type (e.g. "article") silently
# fall through the binary transcript/visual filename guess. Fails closed on
# typos rather than silently falling back to a default, matching
# CKO_WRITER/CKO_LOCATOR's own pattern.
CKO_TYPE_MAP = os.environ.get("CKO_TYPE_MAP", "legacy")
if CKO_TYPE_MAP not in ("legacy", "table"):
    raise RuntimeError(
        f"CKO_TYPE_MAP must be 'legacy' or 'table', got {CKO_TYPE_MAP!r}")

# IV2-1-2 (INGESTION-V2-BACKLOG.md, INGESTION-V2-SPEC.md §2.2): default "0"
# -- /index accepts only {source_id} (today's sole behavior, Path A),
# byte-unchanged. "1" additionally accepts a text-mode payload (Path B:
# {source_id, source_type, manifest, entries, sidecar_records}), detected by
# the presence of `entries` in the request body. Path A is untouched either
# way; this flag only widens what /index additionally accepts.
INDEX_TEXT_MODE = os.environ.get("INDEX_TEXT_MODE", "0") not in ("0", "", None)

# IV2-2-3 (INGESTION-V2-BACKLOG.md, INGESTION-V2-SPEC.md §2.1): default "0"
# -- /ingest rejects a non-youtube_video source_type outright (see
# _infer_source_type below), byte-unchanged for the existing youtube-only
# path. "1" additionally routes source_type=article (explicit or inferred)
# to the article fetcher/extractor via the job queue. Requires
# CKO_WRITER=media-worker AND INDEX_TEXT_MODE=1 regardless of this flag --
# article ingestion writes through write_and_index_from_payload (IV2-1-2),
# which itself requires CKO_TYPE_MAP=table (checked there, not duplicated
# here).
INGEST_ARTICLE = os.environ.get("INGEST_ARTICLE", "0") not in ("0", "", None)

# IV2-3-2 (INGESTION-V2-BACKLOG.md, INGESTION-V2-SPEC.md §4.2): same
# default-off/rollback shape as INGEST_ARTICLE, gating source_type=pdf_born
# (PDF/DOCX/PPTX uploads). Same CKO_WRITER=media-worker + INDEX_TEXT_MODE=1
# + CKO_TYPE_MAP=table preconditions apply, enforced at the same call site
# (write_and_index_from_payload), not duplicated here.
INGEST_PDF_BORN = os.environ.get("INGEST_PDF_BORN", "0") not in ("0", "", None)

# Admission-time cap on an uploaded file's decoded size (multipart part or
# content_b64), enforced in the /ingest handler before any bytes are hashed
# into a source_id or queued (INGESTION-V2-BACKLOG.md's IV2-3-2 acceptance,
# V-15).
INGEST_UPLOAD_MAX_MB = int(os.environ.get("INGEST_UPLOAD_MAX_MB", "32"))

# Extension -> extractor module for an uploaded pdf_born source. All three
# formats share source_type=pdf_born (there is no separate docx/ppt value in
# the request contract's enum); this table is the only place that decides
# WHICH extractor a given upload's bytes go through.
_PDF_BORN_EXTRACTORS = {
    ".pdf": extractors.pdf_born,
    ".docx": extractors.docx,
    ".pptx": extractors.ppt,
}

# type -> content_type. Deliberately narrow to the two values the corpus
# carries today (AC-42): a new source type's `type` value is added here
# explicitly as that type is built, never inferred from its name.
#
# IV2-1-2 finding: "text" is added here now because text-mode /index (any
# non-video source_type) HARD-REQUIRES CKO_TYPE_MAP=table to index
# correctly -- content_type_for()'s legacy filename heuristic is binary
# (transcript/visual via "-visual-" in the filename) and has no way to
# represent "text"; every text-mode chunk would silently resolve to
# "transcript" under legacy mode. write_and_index_from_payload enforces
# this precondition explicitly (fails loudly, not silently) rather than
# letting a misconfigured deployment write CKO entries that then
# misclassify at every future /reindex_all.
TYPE_MAP = {
    "video_transcript": "transcript",
    "video_visual": "visual",
    "text": "text",
}

# CKO C2 / I-CKO6: structured fields must be emitted by Qwen3-VL directly, in
# a call separate from _describe_frame's prose caption -- never post-processed
# out of that prose by a second model (that would reopen the confabulation
# surface I-CKO6 exists to close). The partial-legibility instruction below
# is carried over from the C3 gate measurement (eval/runs/c2gate/VERDICT.md
# v2): reporting only the confidently-legible part of a frame and abstaining
# on the rest measurably reduced confabulation (7.1% -> 4.8% broad, on the
# same frozen fixtures) versus asking for the whole frame unconditionally.
STRUCTURED_VISUAL_PROMPT = (
    "Extract structured information from this frame. Report ONLY what is "
    "confidently legible. If only part of the frame is confidently legible "
    "(for example a title, with the rest too small or blurry to read "
    "confidently), report that part and leave the rest empty -- never guess, "
    "expand, or fill in illegible text.\n"
    "Fields:\n"
    "- on_screen_text: all legible text exactly as displayed, verbatim, with "
    "no correction, expansion, or normalization.\n"
    "- commands: any shell/terminal/code commands shown on screen, verbatim, "
    "one per array item.\n"
    "- entities: named technical entities visible (product names, API "
    "objects, identifiers), verbatim, one per array item.\n"
    "If nothing on the frame is legible, return an empty string and empty "
    "arrays for all fields.")

STRUCTURED_VISUAL_SCHEMA = {
    "type": "object",
    "properties": {
        "on_screen_text": {"type": "string"},
        "commands": {"type": "array", "items": {"type": "string"}},
        "entities": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["on_screen_text", "commands", "entities"],
    "additionalProperties": False,
}

# The degrade-to-empty value on any failure (I-CKO3: never blocks ingest) and
# the value used when the prose call abstained, so nothing reaches the
# sidecar for a frame the gate already treats as content-free.
STRUCTURED_VISUAL_EMPTY = {"on_screen_text": "", "commands": [], "entities": []}


# CH-A6 / SPEC §7 Q2, resolved: the shared CH-D2 block alone could read as
# license to expand on_screen_text beyond what's visible, which directly
# conflicts with this prompt's existing "verbatim" instruction. One line
# pins the block's effect to legibility-assistance only, never content
# addition, for this prompt specifically.
STRUCTURED_VISUAL_CTX_SUFFIX = (
    " This applies to every field above; on_screen_text must still be "
    "transcribed verbatim from what you actually see -- the audio context "
    "may help you read illegible glyphs, never add words absent from the "
    "frame.")


def _build_structured_visual_prompt(ctx_slice=""):
    """CH-D2/CH-I1: byte-identical to the bare STRUCTURED_VISUAL_PROMPT when
    ctx_slice is empty; appends the shared context block plus this prompt's
    Q2 clarifying suffix otherwise."""
    if not ctx_slice:
        return STRUCTURED_VISUAL_PROMPT
    return (STRUCTURED_VISUAL_PROMPT
            + VISUAL_CTX_BLOCK_TEMPLATE.format(slice=ctx_slice)
            + STRUCTURED_VISUAL_CTX_SUFFIX)


def _describe_frame_structured(port, fp, ctx_slice=""):
    """A SEPARATE model call from _describe_frame, same frame, same model,
    asking for schema-constrained structured fields instead of prose. Never
    routed through Gemma (I-CKO6). Degrades to STRUCTURED_VISUAL_EMPTY on any
    failure rather than raising -- this must never block ingest (I-CKO3)."""
    try:
        with open(fp, "rb") as fh:
            b64 = base64.b64encode(fh.read()).decode()
        # 768, not 384: measured truncation on frames whose commands/entities
        # lists run long (e.g. several near-duplicate kubectl lines from the
        # same repetition tendency smolvlm_sampling()'s frequency_penalty
        # exists to dampen) cut the JSON off mid-string, which is a parse
        # failure (silently degrades to STRUCTURED_VISUAL_EMPTY below), not a
        # legibility judgment -- 384 was measured insufficient headroom.
        payload = {"model": "smolvlm2", "max_tokens": 768, **smolvlm_sampling(),
            "response_format": {"type": "json_schema", "json_schema": {
                "name": "structured_visual", "strict": True,
                "schema": STRUCTURED_VISUAL_SCHEMA}},
            "messages": [{"role": "user", "content": [
                {"type": "image_url",
                 "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                {"type": "text", "text": _build_structured_visual_prompt(ctx_slice)}]}]}
        r = requests.post(f"http://127.0.0.1:{port}/v1/chat/completions",
                          json=payload, timeout=120)
        r.raise_for_status()
        choice = r.json()["choices"][0]
        if choice.get("finish_reason") == "length":
            app.logger.warning("structured extraction truncated (max_tokens) for %s", fp)
        raw = (choice["message"]["content"] or "").strip()
        parsed = json.loads(raw) if raw else {}
        return {
            "on_screen_text": str(parsed.get("on_screen_text") or ""),
            "commands": [str(c) for c in (parsed.get("commands") or []) if str(c).strip()],
            "entities": [str(e) for e in (parsed.get("entities") or []) if str(e).strip()],
        }
    except Exception as e:
        app.logger.warning("structured extraction failed for %s: %s", fp, e)
        return dict(STRUCTURED_VISUAL_EMPTY)


SMOLVLM_PORT = 8081
SMOLVLM_CTX_SIZE = int(os.environ.get("SMOLVLM_CTX_SIZE", "4096"))


def smolvlm_vision_arch():
    """QV SPEC §3.1: SMOLVLM_VISION_ARCH selects the image-token formula in
    _safe_parallel. Unrecognized values fail fast rather than silently falling
    back to a formula that may under-count tokens (QV SPEC §3.1 error policy)."""
    arch = os.environ.get("SMOLVLM_VISION_ARCH", "idefics3")
    if arch not in ("idefics3", "qwen3vl"):
        raise RuntimeError(
            f"SMOLVLM_VISION_ARCH={arch!r} is not a supported vision architecture; "
            f"expected one of: idefics3, qwen3vl")
    return arch


def _safe_parallel(width, height, requested, ctx_size=SMOLVLM_CTX_SIZE, max_tokens=256):
    """VA-7 / VA-D9: resolution-aware replacement for VP-I6's fixed '>=512 tokens/slot'.

    Image tokens scale with tile count, not a constant: one idefics3 tile is
    27x27 patches (patch_size=14) -> 729, pixel-shuffle scale_factor=3 compresses
    by 9 -> 81 tokens/tile; +1 tile for the downscaled global view. At 1152x768
    (the VA-D3 target) parallel=4 leaves ~24 tokens of margin against a fixed
    512-token assumption and truncates silently rather than erroring (SPEC S5) -
    this computes the real per-request ceiling and clamps to what ctx_size can
    actually hold, logging when it has to clamp below what was requested.

    QV SPEC §1.3: qwen3vl's dynamic-resolution encoder has no tile grid - it
    patchifies at 16px with a 2x2 merge, giving ceil(w/32)*ceil(h/32) tokens
    directly, no +1 global-view tile. Selected by SMOLVLM_VISION_ARCH; the
    +146 prompt-overhead and SAFETY_MARGIN constants below are shared across
    both architectures (QV SPEC §1.3).
    """
    arch = smolvlm_vision_arch()
    if arch == "qwen3vl":
        image_tokens = -(-width // 32) * -(-height // 32)  # ceil(w/32)*ceil(h/32)
    else:
        tiles = -(-width // 384) * -(-height // 384) + 1  # ceil(w/384)*ceil(h/384)+1
        image_tokens = tiles * 81
    # +146 prompt overhead (SPEC S5) + a fixed safety margin: idefics3 adds
    # row/column separator tokens between tiles that this formula doesn't model
    # exactly, and per-frame prompt/output length varies. Without a margin, the
    # bare arithmetic ceiling passes 1152x768 at parallel=4 by only ~24 tokens -
    # too thin to trust (SPEC S5 calls this out explicitly; VA-7 requires it
    # clamp to parallel=2 here, not skate through on a razor-thin pass).
    SAFETY_MARGIN = 150
    ceiling = image_tokens + 146 + max_tokens + SAFETY_MARGIN
    max_safe = max(1, ctx_size // ceiling)
    safe = max(1, min(requested, max_safe))
    if safe < requested:
        app.logger.warning(
            "SMOLVLM_PARALLEL clamped %d -> %d: geometry %dx%d needs ~%d tokens/slot, "
            "ctx_size=%d only fits %d slot(s)",
            requested, safe, width, height, ceiling, ctx_size, max_safe)
    return safe


# Bounded concurrency at the DEFAULT geometry (448x448); run_visual_pass recomputes
# this per-call against the actual configured geometry (VA-7). Kept as a module-level
# default for callers (e.g. /reinspect) that don't run in parallel and just need a
# sane single value.
SMOLVLM_PARALLEL = _safe_parallel(448, 448, int(os.environ.get("SMOLVLM_PARALLEL", "2")))


def smolvlm_model_dir():
    return os.environ.get("SMOLVLM_MODEL_DIR", "/models/smolvlm2")


def smolvlm_model_file():
    return os.environ.get("SMOLVLM_MODEL_FILE", "SmolVLM2-2.2B-Instruct-Q4_K_M.gguf")


def smolvlm_mmproj_file():
    return os.environ.get("SMOLVLM_MMPROJ_FILE", "mmproj-SmolVLM2-2.2B-Instruct-f16.gguf")


def smolvlm_model_name():
    """Truthful provenance (SPEC I-QV7): the served model's identity, derived from
    the configured filename, not hardcoded."""
    f = smolvlm_model_file()
    return f[:-5] if f.endswith(".gguf") else f


def smolvlm_gguf_present():
    d = smolvlm_model_dir()
    return (os.path.exists(f"{d}/{smolvlm_model_file()}") and
            os.path.exists(f"{d}/{smolvlm_mmproj_file()}"))


@contextlib.contextmanager
def smolvlm_server(port=SMOLVLM_PORT, parallel=None):
    """Start SmolVLM2's llama-server, block until healthy, guarantee terminate/kill
    on exit. Shared by the ingest visual pass and /reinspect (Spec D11) — both bind
    the same port, so only one may run at a time (I13, enforced by the caller's
    /spool/ingest.lock, not by this helper).

    parallel defaults to the module-level (448x448-geometry) safe value; callers
    with a different configured geometry (run_visual_pass) pass their own
    _safe_parallel()-derived value (VA-7)."""
    if parallel is None:
        parallel = SMOLVLM_PARALLEL
    model_dir = smolvlm_model_dir()
    cmd = ["llama-server",
        "-m", f"{model_dir}/{smolvlm_model_file()}",
        "--mmproj", f"{model_dir}/{smolvlm_mmproj_file()}",
        "-ngl", os.environ.get("SMOLVLM_NGL", "0"),
        "--host", "127.0.0.1", "--port", str(port),
        "--ctx-size", str(SMOLVLM_CTX_SIZE), "-t", os.environ.get("SMOLVLM_THREADS", "4"),
        "--parallel", str(parallel),
        "--no-warmup"]
    if os.environ.get("SMOLVLM_MMPROJ_CPU"):
        cmd.append("--no-mmproj-offload")
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, bufsize=1)
    server_output = []
    try:
        deadline, healthy = time.time() + 120, False
        while time.time() < deadline:
            if proc.poll() is not None:
                # Drain any remaining output
                if proc.stdout:
                    server_output.extend(proc.stdout.readlines())
                output_tail = ''.join(server_output[-20:]) if server_output else "(no output captured)"
                raise RuntimeError(f"SmolVLM server exited during startup.\nLast output:\n{output_tail}")
            # Non-blocking read of available output
            try:
                line = proc.stdout.readline()
                if line:
                    server_output.append(line)
                    app.logger.debug("smolvlm: %s", line.rstrip())
            except Exception:
                pass
            try:
                if requests.get(f"http://127.0.0.1:{port}/health",
                                timeout=2).status_code == 200:
                    healthy = True; break
            except requests.RequestException:
                pass
            time.sleep(1)
        if not healthy:
            output_tail = ''.join(server_output[-20:]) if server_output else "(no output captured)"
            raise RuntimeError(f"SmolVLM server not healthy within 120s.\nLast output:\n{output_tail}")
        yield port
    finally:
        proc.terminate()
        try: proc.wait(timeout=10)
        except subprocess.TimeoutExpired: proc.kill()


def run_visual_pass(video, workdir, source_id=None, transcript=None):
    max_frames = int(os.environ.get("SMOLVLM_MAX_FRAMES", "50"))
    frame_width = int(os.environ.get("SMOLVLM_FRAME_WIDTH", "448"))
    frame_height = int(os.environ.get("SMOLVLM_FRAME_HEIGHT", "448"))
    frame_pad = os.environ.get("SMOLVLM_FRAME_PAD", "1") == "1"
    # VA-7: derive safe parallelism from the CONFIGURED geometry, not a fixed
    # constant - at 448x448 this reproduces today's clamp exactly (VA-I4); at
    # larger geometries it clamps below the requested SMOLVLM_PARALLEL rather
    # than silently truncating (VA-I5).
    requested_parallel = int(os.environ.get("SMOLVLM_PARALLEL", "2"))
    parallel = _safe_parallel(frame_width, frame_height, requested_parallel)
    with smolvlm_server(parallel=parallel) as port:
        frames = _extract_frames(video, workdir, max_frames,
                                  width=frame_width, height=frame_height, pad=frame_pad)
        descs, content_bearing_frames, no_c, err = [], [], 0, 0
        # CH-A4: per-frame slice computed ahead of dispatch -- cheap (no I/O),
        # and _transcript_slice short-circuits to "" when VISUAL_CTX_WINDOW_SEC
        # is 0 (CH-I1 default), so this is a no-op on the byte-identical path.
        ctx_slices = [_transcript_slice(transcript, parse_ts_seconds(ts), VISUAL_CTX_WINDOW_SEC)
                      for _, ts in frames]
        # Pass 1, the production prompt. Bounded parallel dispatch: submit up
        # to `parallel` concurrent requests.
        with concurrent.futures.ThreadPoolExecutor(max_workers=parallel) as executor:
            futures = [executor.submit(_describe_frame, port, fp, ts, ctx)
                       for (fp, ts), ctx in zip(frames, ctx_slices)]
        # Results are held by frame index, not appended as they are reduced, so
        # pass 2 can fill gaps without disturbing timestamp ordering or seq
        # monotonicity (VP-I2).
        reads = [None] * len(frames)
        errored = [False] * len(frames)
        for i, (fp, ts) in enumerate(frames):
            try:
                reads[i] = futures[i].result()
            except Exception as e:
                errored[i] = True
                err += 1
                app.logger.warning("frame %s failed: %s", fp, e)

        # Pass 2 (VISUAL_PROMPT_FALLBACK): re-read ONLY the frames pass 1
        # abstained on. A frame pass 1 read is never re-read, so this can add
        # content and never overwrite it. A frame that ERRORED is not retried
        # either -- the failure was transport, not a reading decision, and
        # retrying it here would quietly change what `frames_errored` counts.
        retry = [i for i in range(len(frames)) if reads[i] is None and not errored[i]]
        recovered = 0
        if retry:
            with concurrent.futures.ThreadPoolExecutor(max_workers=parallel) as executor:
                retries = {i: executor.submit(
                    _describe_frame, port, frames[i][0], frames[i][1], ctx_slices[i],
                    VISUAL_PROMPT_FALLBACK) for i in retry}
            for i in retry:
                try:
                    d = retries[i].result()
                except Exception as e:
                    errored[i] = True
                    err += 1
                    app.logger.warning("fallback frame %s failed: %s", frames[i][0], e)
                    continue
                if d is not None:
                    reads[i] = d
                    recovered += 1
            app.logger.info("visual fallback: re-read %d abstained frame(s), recovered %d",
                            len(retry), recovered)

        for i, (fp, ts) in enumerate(frames):
            d = reads[i]
            if d is None:
                if not errored[i]:
                    no_c += 1
                continue
            descs.append(d)
            text_only = d[len(ts)+1:] if d.startswith(ts) else d
            text_line = ' '.join(text_only.split())
            content_bearing_frames.append((fp, ts, text_line))

        # CKO C2 / I-CKO6: structured extraction runs ONLY when the prose call
        # above returned content (mirrors production exactly for the frozen
        # gate: eval/run_c2_gate.py's "gated" arm), and ONLY when the flag is
        # on -- when off, no extra model call happens and frames_array below
        # is built with the exact same keys as before this change (AC-1/AC-6).
        structured_records = {}
        if CKO_LEVEL1A and content_bearing_frames:
            with concurrent.futures.ThreadPoolExecutor(max_workers=parallel) as executor:
                struct_futures = {
                    fp: executor.submit(
                        _describe_frame_structured, port, fp,
                        _transcript_slice(transcript, parse_ts_seconds(ts), VISUAL_CTX_WINDOW_SEC))
                    for fp, ts, _ in content_bearing_frames}
            for fp, _, _ in content_bearing_frames:
                try:
                    structured_records[fp] = struct_futures[fp].result()
                except Exception as e:
                    app.logger.warning("structured extraction failed for %s: %s", fp, e)
                    structured_records[fp] = dict(STRUCTURED_VISUAL_EMPTY)

        def _frame_record(seq, ts, text, fp):
            rec = {"seq": seq, "timestamp": ts, "text": text}
            if CKO_LEVEL1A and fp in structured_records:
                sr = structured_records[fp]
                rec.update(on_screen_text=sr["on_screen_text"], commands=sr["commands"],
                           entities=sr["entities"], extraction_method=smolvlm_model_name(),
                           evidence=ts)
            return rec

        with_c = 0
        frames_array = []
        if source_id and content_bearing_frames:
            frames_root = f"{MEMORY_ROOT}/frames"
            os.makedirs(frames_root, exist_ok=True)
            temp_dir = tempfile.mkdtemp(dir=frames_root, prefix=f"{source_id}-tmp-")
            try:
                successfully_persisted = []
                for fp, ts, text in content_bearing_frames:
                    try:
                        seq = len(successfully_persisted) + 1
                        frame_name = f"{source_id}-visual-{seq:03d}.jpg"
                        dest = os.path.join(temp_dir, frame_name)
                        shutil.copy2(fp, dest)
                        os.chmod(dest, 0o644)
                        successfully_persisted.append((seq, ts, text, fp))
                    except Exception as e:
                        app.logger.warning("frame copy failed for %s: %s", fp, e)
                        err += 1
                        continue
                os.chmod(temp_dir, 0o755)
                target_dir = f"{frames_root}/{source_id}"
                if os.path.exists(target_dir):
                    shutil.rmtree(target_dir)
                os.rename(temp_dir, target_dir)
                with_c = len(successfully_persisted)
                descs = [f"{ts} {text}" for _, ts, text, _ in successfully_persisted]
                frames_array = [_frame_record(seq, ts, text, fp)
                                for seq, ts, text, fp in successfully_persisted]
                app.logger.info("persisted %d frames for %s", with_c, source_id)
            except Exception as e:
                app.logger.warning("frame persistence failed: %s", e)
                shutil.rmtree(temp_dir, ignore_errors=True)
        else:
            with_c = len(descs)
            frames_array = [_frame_record(i, ts, text, fp)
                            for i, (fp, ts, text) in enumerate(content_bearing_frames, 1)]
        return {"descriptions": "\n".join(descs),
                "frames_processed": len(frames), "frames_with_content": with_c,
                "frames_no_content": no_c, "frames_errored": err,
                # How much of frames_with_content came from the second pass.
                # In the manifest so a thin visual layer is attributable
                # without re-running anything: 0 recovered on a source with a
                # high no_content count means the frames really are empty,
                # while a large number means pass 1 is abstaining on readable
                # screens (see VISUAL_PROMPT_FALLBACK).
                "frames_recovered_by_fallback": recovered,
                "frames": frames_array,
                "model": smolvlm_model_name(), "sampling": "uniform"}


def call_text_llm(system, user, schema_name, schema, max_tokens=400,
                   temperature=0.3, valid=None, timeout=120, seed=None, sampler=None):
    """P5-1 (ADR-7, AC-2, I-CKO3): general schema-constrained text-LLM client
    against LLAMA_URL's OpenAI-compatible surface, on the pattern P0-8's spike
    established (response_format: json_schema, strict=True) and
    _describe_frame_structured already uses for the vision server -- same
    mechanism, different model server. Generalized out of generate_enrichment
    below (P1-1), which now calls this instead of duplicating it; the
    validate -> retry once -> degrade contract is unchanged, not reinvented.

    `valid`, if given, is an extra check beyond shape (llama.cpp's strict
    grammar already guarantees the response has the schema's keys and JSON
    types; `valid` is for content constraints the grammar can't express, e.g.
    "summary must be non-empty" was folded into generate_enrichment's own
    isinstance checks before this refactor and is preserved as its `valid`
    callback below). Returns the parsed dict on success, or None if both
    attempts fail -- degrading to a *value* is the caller's job (I-CKO3
    applies to the caller's use of the result, not to this client, since what
    "degraded" means is call-site-specific: generate_enrichment's is
    {"summary": "", "tags": []}, a future capability's may differ).

    Retry is a blind second attempt with the identical request -- no feedback
    from attempt 1 is fed into attempt 2, matching generate_enrichment's
    original contract exactly (a stateless retry, not a repair loop).

    Do-not-modify (P5-1): shares LLAMA_URL's single generation slot with
    ingest enrichment -- this function fires one synchronous request at a
    time, like every existing caller of this model server, and introduces no
    new concurrency assumption."""
    req = {
        "model": LLAMA_MODEL_NAME,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": schema_name, "strict": True, "schema": schema},
        },
    }
    # Optional, additive (interpret_paste, LAB-GAP-PROGRAM.md 11.2): a fixed seed and
    # sampler overrides (e.g. dry_multiplier 0 / repeat_penalty 1, the settings the
    # replay measured). Absent -> the request above is byte-identical to before.
    if seed is not None:
        req["seed"] = seed
    if sampler:
        req.update(sampler)

    def _attempt():
        try:
            r = requests.post(f"{LLAMA_URL}/v1/chat/completions", json=req, timeout=timeout)
            r.raise_for_status()
            content = r.json()["choices"][0]["message"]["content"]
            parsed = json.loads(content)
            if valid is None or valid(parsed):
                return parsed
        except Exception:
            return None
        return None

    return _attempt() or _attempt()


_ENRICHMENT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "summary": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "tags"],
}


def generate_enrichment(raw: str) -> dict:
    """P1-1 port of goclaw/tools/_model_metadata.sh. Same prompt, schema,
    temperature, max_tokens and one-retry-then-empty contract. `summary` and
    `tags` are in AC-23's exempt set (model-generated, non-deterministic) --
    this reproduces the *contract*, never the same bytes as a given bash run.
    Now implemented via call_text_llm (P5-1) rather than its own inline
    request/retry logic -- byte-identical request shape and behavior,
    de-duplicated rather than reimplemented a second time for P5."""
    excerpt = raw.encode("utf-8")[:8000].decode("utf-8", errors="ignore")
    gen = call_text_llm(
        system="You label video transcripts. Respond with JSON only, no prose.",
        user=("Read this transcript excerpt. Return a JSON object with a 2-3 "
              "sentence \"summary\" of the whole video and 3-6 short lowercase "
              f"topic \"tags\".\n\nTRANSCRIPT:\n{excerpt}"),
        schema_name="video_meta", schema=_ENRICHMENT_SCHEMA,
        max_tokens=400, temperature=0.3,
        valid=lambda gen: isinstance(gen.get("summary"), str) and isinstance(gen.get("tags"), list),
    )
    return gen or {"summary": "", "tags": []}


# P5-2 (SPEC 6.9, I-NC31): the capability manifest schema and registry.
# Scoped deliberately to items 1 (registry/trust), 2 (versioning/status) and
# 3 (scope) of 6.9's six required-and-unspecified items, plus the ordered
# stage list and per-stage failure-policy structure -- items 4 (budgets,
# cancellation) and 5 (run records) belong to P5-3 (the executor, which
# actually runs stages and needs a wall clock) and P5-4 (which exposes run
# history), not to schema validation, so they are not built here. Item 6
# (determinism means routing/planning only, never worker output) is a
# constraint on how this schema's `version` is INTERPRETED elsewhere, not a
# field this validator checks.
CAPABILITY_REGISTRY_ROOT = os.environ.get("CAPABILITY_REGISTRY_ROOT",
                                          os.path.join(os.path.dirname(__file__), "capabilities"))

# From P5-3's own row ("the stage vocabulary (retrieve, llm, deterministic,
# render)") -- defined here because P5-2 is what constrains "ordered stage
# list" structurally, and leaving `kind` unconstrained would just push this
# same fixed vocabulary onto P5-3 as an equally-arbitrary decision later.
STAGE_KINDS = ("retrieve", "llm", "deterministic", "render")

# C-1 (I-CR5, CR-SPEC §5.1/ADR-CR4): the fixed scope taxonomy. "corpus" is
# checked as its own dedicated branch above (I-NC31/6.9 item 3) and is
# deliberately excluded from this allowlist even though it's a scope value
# that exists conceptually -- it stays permanently prohibited, not merely
# unimplemented.
#
# "knowledge" (CR-SPEC ADR-CR9, general_reference): the one scope with NO
# grounding input -- input is a bare `question`, passages absent by design.
# It exists so a capability can answer from the model's own parametric
# knowledge (deliberately fenced, never claim_verify'd, never wearing the
# grounded-answer chrome). Adding it here is the SPEC change ADR-CR4 requires;
# it is not manifest-supplied.
ALLOWED_SCOPES = {"source", "passage_set", "answer", "knowledge"}

# P5-6/C-3: render ops. A fixed vocabulary for the same reason STAGE_KINDS
# is one -- a manifest supplies data, never code (I-NC31), so `op` names a
# function that already exists here, never one it invents. "format_passages"
# (C-3) formats context["input"]["passages"] (or a named source) into the
# numbered text block noteChat.ts:formatPassages produces client-side --
# reused by claim_verify, synthesize_across_passages, and coverage_report.
# "format_sub_retrieval" (C-6) formats decompose_and_answer's per-sub-
# question retrieval results the same way.
RENDER_OPS = ("window", "format_passages", "format_sub_retrieval")

# P5-3 (I-NC31, I-NC32): executor constants. SCRATCH_ROOT sits under SPOOL_DIR
# -- the same ephemeral, container-local volume ingest already uses for its
# workdir -- so a run's scratch space needs no new volume and is never
# confused with durable state (entries/, retrieval.db, artifacts.db).
SCRATCH_ROOT = f"{SPOOL_DIR}/capability_runs"
DEFAULT_STAGE_TIMEOUT_SEC = int(os.environ.get("CAPABILITY_STAGE_TIMEOUT_SEC", "180"))
DEFAULT_WALL_CLOCK_SEC = int(os.environ.get("CAPABILITY_WALL_CLOCK_SEC", "600"))


class ManifestError(Exception):
    """A manifest failed validation. `reason` is a short, stable,
    machine-matchable string, one per distinct failure class -- the
    acceptance test requires each of four cases to be "rejected with a
    distinct error", which means a caller must be able to tell them apart
    without parsing free text."""
    def __init__(self, reason, detail=""):
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason}: {detail}" if detail else reason)


def _resolve_within(root, ref):
    """The containment primitive I-NC31 requires wherever a reference is
    resolved against a fixed root -- the registry (below) and, as of P5-3,
    a run's scratch directory. realpath() resolves both `..` and symlinks
    before the containment check runs, so a symlink planted inside the root
    that points outside it is caught too, not just a literal `..` in the
    string. Returns the resolved path, or None if it escapes -- callers
    raise their own typed error, since "escaped the registry" and "escaped
    the scratch dir" are different failure classes with different callers."""
    root = os.path.realpath(root)
    candidate = os.path.realpath(os.path.join(root, ref))
    if candidate != root and not candidate.startswith(root + os.sep):
        return None
    return candidate


def _resolve_registry_ref(ref):
    """I-NC31: a prompt/schema reference -- and a manifest's own name, when
    loading it -- is resolved ONLY within CAPABILITY_REGISTRY_ROOT. Escaping
    it is REJECTED, never silently clamped back inside -- clamping would let
    a manifest silently resolve to a DIFFERENT file than the one an operator
    reviewing its `ref` string would expect, which is worse than a loud
    failure."""
    candidate = _resolve_within(CAPABILITY_REGISTRY_ROOT, ref)
    if candidate is None:
        raise ManifestError("reference_escapes_registry", ref)
    return candidate


class ScratchEscapeError(Exception):
    """P5-3 (I-NC31): a stage attempted to write outside its run's scratch
    directory. Distinct from ManifestError -- this is a run-time execution
    failure, not a manifest validation failure, so it is caught by the stage
    runner and turned into a failed stage, never a 500."""


def _resolve_scratch_ref(run_id, ref):
    root = os.path.join(SCRATCH_ROOT, run_id)
    candidate = _resolve_within(root, ref)
    if candidate is None:
        raise ScratchEscapeError(ref)
    return candidate


def validate_manifest(doc):
    """Validates a manifest dict; raises ManifestError with a distinct
    `reason` per failure class on the first one found. Structural validation
    only -- never executes a stage, never fetches a referenced prompt/schema
    file's contents (only checks the reference resolves inside the
    registry)."""
    if not isinstance(doc, dict):
        raise ManifestError("not_an_object")

    name = doc.get("name")
    if not isinstance(name, str) or not name:
        raise ManifestError("missing_name")

    # bool is an int subclass in Python -- version: true must not pass.
    version = doc.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise ManifestError("missing_version")

    # Item 2: unset defaults to the safe state, mirroring corrections'
    # own "absence is the safer state" posture (P4-2) rather than assuming
    # promoted.
    status = doc.get("status", "proposed")
    if status not in ("proposed", "active"):
        raise ManifestError("invalid_status", str(status))

    inp = doc.get("input")
    if not isinstance(inp, dict) or not isinstance(inp.get("type"), str) or not inp.get("type"):
        raise ManifestError("missing_input_type")
    scope = inp.get("scope")
    # Checked as its own branch, not folded into the generic invalid-scope
    # case below, so this exact rejection reason is stable and distinct --
    # I-NC31/6.9 item 3 singles this case out by name, not as "one of many
    # bad scope values".
    if scope == "corpus":
        raise ManifestError("scope_corpus_prohibited")
    # C-1 (I-CR5, CR-SPEC §5.1): the scope taxonomy is fixed here, not
    # user-extensible -- adding a scope value is a SPEC change (CR-SPEC
    # ADR-CR4), never a manifest-supplied one.
    if scope not in ALLOWED_SCOPES:
        raise ManifestError("invalid_scope", str(scope))
    # 2026-11-23 (one note generator): a `source`-scope manifest may also accept a document's text
    # directly (uploads the CKO does not ingest: pasted text, docx read client-side, transcribed
    # audio). `provides` names the stage output the text stands in for; the stages up to and
    # including the one producing it are skipped for such a run. Not a new scope -- the scope
    # taxonomy stays fixed (ADR-CR4); this is an alternative input to the same pipeline.
    text_input = inp.get("text_input")
    if text_input is not None:
        stage_outputs = [s.get("output_as") for s in (doc.get("stages") or []) if isinstance(s, dict)]
        if scope != "source" or not isinstance(text_input, dict):
            raise ManifestError("invalid_text_input")
        if not isinstance(text_input.get("provides"), str) or text_input["provides"] not in stage_outputs:
            raise ManifestError("invalid_text_input_provides")
        mc = text_input.get("max_chars")
        if not isinstance(mc, int) or isinstance(mc, bool) or not (1 <= mc <= 2_000_000):
            raise ManifestError("invalid_text_input_max_chars")

    out = doc.get("output")
    if not isinstance(out, dict) or not isinstance(out.get("type"), str) or not out.get("type"):
        raise ManifestError("missing_output_type")
    schema_ref = out.get("schema")
    if not isinstance(schema_ref, str) or not schema_ref:
        raise ManifestError("missing_output_schema")
    _resolve_registry_ref(schema_ref)

    worker_context = doc.get("worker_context", [])
    if not isinstance(worker_context, list) or not all(isinstance(w, str) for w in worker_context):
        raise ManifestError("invalid_worker_context")

    # P5-3 (I-NC32, SPEC 6.9 item 4): the manifest-level wall-clock budget.
    # Optional, additive -- absent means DEFAULT_WALL_CLOCK_SEC (defined next
    # to the executor), so enrichment_example (shipped under P5-2, before
    # this field existed) keeps validating exactly as it did then.
    wall_clock_sec = doc.get("wall_clock_sec")
    if wall_clock_sec is not None and (
            not isinstance(wall_clock_sec, int) or isinstance(wall_clock_sec, bool)
            or wall_clock_sec < 1):
        raise ManifestError("invalid_wall_clock_sec")

    stages = doc.get("stages")
    if not isinstance(stages, list) or not stages:
        raise ManifestError("missing_stages")
    for i, stage in enumerate(stages):
        if not isinstance(stage, dict):
            raise ManifestError("invalid_stage", str(i))
        kind = stage.get("kind")
        if kind not in STAGE_KINDS:
            raise ManifestError("invalid_stage_kind", f"stage {i}: {kind!r}")
        if not stage.get("failure_policy"):
            raise ManifestError("missing_failure_policy", f"stage {i}")

        # P5-3: optional per-stage timeout, same additive/backward-compatible
        # posture as wall_clock_sec above.
        timeout_sec = stage.get("timeout_sec")
        if timeout_sec is not None and (
                not isinstance(timeout_sec, int) or isinstance(timeout_sec, bool)
                or timeout_sec < 1):
            raise ManifestError("invalid_timeout_sec", f"stage {i}")

        # P5-3: optional output label. A stage that names one makes its
        # result addressable by later stages' {{name}} templates (executor
        # section, below); a stage with no consumer needs no label, so this
        # is opt-in, not required on every stage.
        output_as = stage.get("output_as")
        if output_as is not None and (not isinstance(output_as, str) or not output_as):
            raise ManifestError("invalid_output_as", f"stage {i}")

        # P5-3: failure_policy.on_exhaustion, when given, must be one of the
        # two terminal dispositions I-CKO3/6.9 name -- "degrade" (the
        # documented default, applied below when the key is absent) or
        # "fail" (a stage that must not silently go empty). retry, when
        # given, must be a non-negative count.
        fp = stage["failure_policy"]
        if isinstance(fp, dict):
            on_exhaustion = fp.get("on_exhaustion", "degrade")
            if on_exhaustion not in ("degrade", "fail"):
                raise ManifestError("invalid_on_exhaustion", f"stage {i}")
            retry = fp.get("retry", 0)
            if not isinstance(retry, int) or isinstance(retry, bool) or retry < 0:
                raise ManifestError("invalid_retry", f"stage {i}")

        if kind == "llm":
            prompt_ref = stage.get("prompt_ref")
            if not isinstance(prompt_ref, str) or not prompt_ref:
                raise ManifestError("missing_prompt_ref", f"stage {i}")
            _resolve_registry_ref(prompt_ref)
            # Optional per-stage schema, for a manifest with more than one
            # llm stage (each may target a different shape, e.g. flashcards'
            # topics pass vs. its cards pass). Absent falls back to the
            # manifest's own output.schema at run time -- exactly
            # enrichment_example's shape, unaffected by this being optional.
            schema_ref = stage.get("schema_ref")
            if schema_ref is not None:
                if not isinstance(schema_ref, str) or not schema_ref:
                    raise ManifestError("invalid_schema_ref", f"stage {i}")
                _resolve_registry_ref(schema_ref)
            mr = stage.get("map_reduce")
            if mr is not None:
                if not isinstance(mr, dict):
                    raise ManifestError("invalid_map_reduce", f"stage {i}")
                src = mr.get("source")
                if not isinstance(src, str) or not src:
                    raise ManifestError("missing_map_reduce_source", f"stage {i}")
                for ref in ("single_prompt_ref", "section_prompt_ref", "frame_prompt_ref"):
                    if not isinstance(mr.get(ref), str) or not mr.get(ref):
                        raise ManifestError(f"missing_map_reduce_{ref}", f"stage {i}")
                    _resolve_registry_ref(mr[ref])
                for f, lo, hi in (("chunk_tokens", 500, 32000), ("overlap_tokens", 0, 2000),
                                  ("section_max_tokens", 1, 32000), ("frame_max_tokens", 1, 32000),
                                  ("frame_max_input_tokens", 1, 32000), ("call_timeout_sec", 1, 900),
                                  ("seed", 0, 2 ** 31 - 1), ("retry_seed_offset", 1, 2 ** 20),
                                  ("coverage_min_ts", 1, 1000)):
                    v = mr.get(f)
                    if v is not None and (not isinstance(v, int) or isinstance(v, bool) or not (lo <= v <= hi)):
                        raise ManifestError(f"invalid_map_reduce_{f}", f"stage {i}")
            for field, lo, hi in (("max_tokens", 1, 32000), ("temperature", 0, 2),
                                  ("dry_multiplier", 0, 10), ("repeat_penalty", 0, 10)):
                v = stage.get(field)
                if v is not None and (not isinstance(v, (int, float))
                                       or isinstance(v, bool) or not (lo <= v <= hi)):
                    raise ManifestError(f"invalid_{field}", f"stage {i}")
            # Optional sampling + voting (interpret_paste): `samples` independent calls
            # with seeds seed, seed+1, ...; the majority value of `vote_on` wins when at
            # least `vote_min` samples agree, else `vote_fallback`.
            for field, lo, hi in (("samples", 1, 9), ("seed", 0, 2 ** 31 - 1),
                                  ("vote_min", 1, 9), ("call_timeout_sec", 1, 900)):
                v = stage.get(field)
                if v is not None and (not isinstance(v, int) or isinstance(v, bool) or not (lo <= v <= hi)):
                    raise ManifestError(f"invalid_{field}", f"stage {i}")
            if (stage.get("samples") or 1) > 1:
                if stage.get("map_reduce") is not None:
                    raise ManifestError("samples_with_map_reduce", f"stage {i}")
                if not isinstance(stage.get("vote_on"), str) or not stage["vote_on"]:
                    raise ManifestError("missing_vote_on", f"stage {i}")
            vf = stage.get("vote_fallback")
            if vf is not None and not isinstance(vf, str):
                raise ManifestError("invalid_vote_fallback", f"stage {i}")
        elif kind == "retrieve":
            op = stage.get("op")
            if op not in ("digest", "retrieve", "retrieve_each"):
                raise ManifestError("invalid_retrieve_op", f"stage {i}: {op!r}")
            if op == "retrieve":
                query = stage.get("query")
                if not isinstance(query, str) or not query:
                    raise ManifestError("missing_retrieve_query", f"stage {i}")
            elif op == "retrieve_each":
                # C-6: fans out one /retrieve call per sub-question. `source`
                # names the context entry holding the sub-question list (an
                # earlier llm stage's output_as); `field` (default
                # "sub_questions") is the key within it holding the list --
                # same source/field split _run_stage_render's "source" already
                # uses, not a new pattern.
                source = stage.get("source")
                if not isinstance(source, str) or not source:
                    raise ManifestError("missing_retrieve_source", f"stage {i}")
                field = stage.get("field", "sub_questions")
                if not isinstance(field, str) or not field:
                    raise ManifestError("invalid_retrieve_field", f"stage {i}")
        elif kind == "deterministic":
            # Structural only, matching prompt_ref's own posture (P5-2):
            # checked for shape here, checked for existence in
            # DETERMINISTIC_FNS by the executor at run time, not here --
            # this validator never reaches into executor-owned state.
            fn = stage.get("fn")
            if not isinstance(fn, str) or not fn:
                raise ManifestError("missing_deterministic_fn", f"stage {i}")
            # Optional data for the fn (never code, I-NC31): e.g. verbatim_quotes'
            # source/against/lists/field.
            if "args" in stage and not isinstance(stage["args"], dict):
                raise ManifestError("invalid_deterministic_args", f"stage {i}")
        elif kind == "render":
            source = stage.get("source")
            if not isinstance(source, str) or not source:
                raise ManifestError("missing_render_source", f"stage {i}")
            # P5-6: optional render op. Absent stays the pre-P5-6 passthrough
            # (still exercised by P5-3's own scratch-write acceptance case);
            # "window" is the one real op, added by this task.
            op = stage.get("op")
            if op is not None and op not in RENDER_OPS:
                raise ManifestError("invalid_render_op", f"stage {i}: {op!r}")
            write_to = stage.get("write_to")
            if write_to is not None and (not isinstance(write_to, str) or not write_to):
                raise ManifestError("invalid_write_to", f"stage {i}")

    return doc


def load_manifest(name):
    """Loads and validates one manifest by name. `name` itself is resolved
    through _resolve_registry_ref -- I-NC31 applies to loading the manifest,
    not just to the prompt/schema references inside it -- so a caller can
    never reach a manifest file outside the registry by passing a crafted
    name."""
    path = _resolve_registry_ref(os.path.join("manifests", f"{name}.json"))
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except FileNotFoundError:
        raise ManifestError("manifest_not_found", name)
    except (OSError, ValueError) as e:
        raise ManifestError("manifest_unreadable", str(e))
    return validate_manifest(doc)


def list_manifests():
    """Every manifest NAME present in the registry, without validating each
    -- a broken manifest should still be listable (so an operator can see it
    needs fixing), and deciding what "listed but not runnable" means for a
    proposed or invalid manifest is P5-4's job, not this function's."""
    manifests_dir = os.path.join(os.path.realpath(CAPABILITY_REGISTRY_ROOT), "manifests")
    if not os.path.isdir(manifests_dir):
        return []
    return sorted(fn[:-5] for fn in os.listdir(manifests_dir) if fn.endswith(".json"))


# ---------------------------------------------------------------------------
# P5-3 -- the sandboxed executor (SPEC 6.9, I-NC31, I-NC32).
#
# Design in one paragraph: a run walks its manifest's stage list in order,
# maintaining a `context` dict (`{"input": {...}} plus one entry per stage
# that declared `output_as`). Each stage kind is a plain Python function --
# never manifest-supplied code (I-NC31) -- looked up by `kind` in
# _STAGE_RUNNERS. Retry/degrade (I-CKO3) happens at ONE of two layers: an
# `llm` stage delegates entirely to call_text_llm's own fixed one-retry
# contract (P5-1, already shipped and tested) rather than being retried a
# second time here; every other kind is retried by the generic wrapper
# below, `failure_policy.retry` times, each attempt independently bounded by
# the stage's timeout via a thread-pool future -- the only way to bound a
# blocking call (an HTTP request, a flock wait) from another thread without
# subprocesses or signals. A timed-out attempt's thread is abandoned, not
# killed (Python cannot kill a thread); the RUN never waits for it past the
# budget, which is what "never hangs" means at the run level, and every
# stage's own HTTP calls also carry a `timeout=` as a second, independent
# backstop.

_TEMPLATE_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)(?:\.([a-zA-Z0-9_]+))?\s*\}\}")


def _stringify_context_value(value):
    """{{name}}/{{name.field}} substitution, in EITHER a system or a user
    prompt template. None (a degraded/absent stage output, I-CKO3) becomes
    the empty string -- this is the mechanism by which "degrade to empty"
    actually reaches a downstream prompt, with no per-capability configured
    default value needed. A list (e.g. flashcards' extracted topic labels)
    joins as a comma-separated phrase, matching flashcardsSystem's own
    `topics.join(", ")` in the frontend prompt library this ports from
    (frontend/src/lib/prompts/index.ts) -- not a generic templating feature,
    just what this one real prompt needs. Anything else serializes as JSON
    rather than raising, so a stage wired up wrong degrades to a visibly
    wrong prompt, not a 500."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return json.dumps(value, ensure_ascii=False)


def _resolve_template(text, context):
    def _sub(m):
        name, field = m.group(1), m.group(2)
        value = context.get(name)
        if field is not None and isinstance(value, dict):
            value = value.get(field)
        return _stringify_context_value(value)
    return _TEMPLATE_RE.sub(_sub, text)


_PROMPT_USER_DELIM = "\n---USER---\n"


def _load_prompt(prompt_ref):
    """A capability's prompt file is plain text, split on a literal
    `---USER---` line into (system, user-template). No delimiter (like
    enrichment.md, shipped under P5-2 before this split existed): the whole
    file is the system prompt and the user message defaults to the
    resolved stage input verbatim -- reproducing generate_enrichment's own
    shape (a fixed system message, the transcript excerpt as user content)
    as the degenerate case, so enrichment.md needs no rewrite."""
    path = _resolve_registry_ref(prompt_ref)
    with open(path, encoding="utf-8") as fh:
        raw = fh.read()
    if _PROMPT_USER_DELIM in raw:
        system, user = raw.split(_PROMPT_USER_DELIM, 1)
        return system.strip(), user.strip()
    return raw.strip(), "{{input}}"


def _load_schema(schema_ref):
    path = _resolve_registry_ref(schema_ref)
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _source_ids_of(input_data):
    """C-2: derives the set of source_ids a stage may retrieve/digest
    against, from whichever scope's input shape this run carries. `source`
    scope gives exactly one (source_id); `passage_set`/`answer` scope give
    none directly -- their source_id(s) come from the passages already
    carried, deduplicated, order-preserving (so a stable choice for anything
    that wants "the" source_id, e.g. create_run's evidence column)."""
    sid = input_data.get("source_id")
    if sid:
        return [sid]
    seen = []
    for p in (input_data.get("passages") or []):
        psid = p.get("source_id")
        if psid and psid not in seen:
            seen.append(psid)
    return seen


def _run_stage_retrieve(stage, context, manifest, input_data, run_id):
    """Consumes /digest or /retrieve exactly as any other client would --
    a real loopback HTTP call, not an in-process function call -- so this
    stage touches zero lines of either route (P5-3's do-not-modify) and
    genuinely IS "the executor consuming them as clients", not a relabeled
    internal call."""
    headers = {"X-API-Key": API_KEY} if API_KEY else {}
    timeout = stage.get("timeout_sec", DEFAULT_STAGE_TIMEOUT_SEC)
    source_ids = _source_ids_of(input_data)
    if stage["op"] == "digest":
        # digest is a `source`-scope-only op (one source_id, not a set) --
        # unaffected by C-2, since no new capability chains through it.
        r = requests.post("http://127.0.0.1:9000/digest",
                           json={"source_id": input_data.get("source_id")},
                           headers=headers, timeout=timeout)
        r.raise_for_status()
        data = r.json()
        chunks = data.get("chunks") or []
        if not chunks:
            return None  # degrades: I-CKO3, "no content" is a valid empty state
        # P5-6: no "text"/`windowed` key here -- that field is /digest's own,
        # gated behind DIGEST_WINDOWED for the product surface. A manifest
        # wanting windowed text adds an explicit render(op: "window") stage
        # over these chunks, so the capability path never inherits the
        # product surface's flag state by accident.
        return {"chunks": chunks}
    if stage["op"] == "retrieve_each":
        # C-6: fans out one /retrieve call per sub-question, scoped to the
        # source_ids implied by this run's passage set (never unscoped --
        # ADR-21's F1-corollary applies here exactly as it does to the
        # frontend's askAboutScope).
        source = context.get(stage["source"]) or {}
        field = stage.get("field", "sub_questions")
        sub_questions = source.get(field) or []
        sub_results = []
        for sq in sub_questions:
            r = requests.post("http://127.0.0.1:9000/retrieve",
                               json={"q": sq, "source_ids": source_ids},
                               headers=headers, timeout=timeout)
            r.raise_for_status()
            sub_results.append({"question": sq, "results": r.json().get("results") or []})
        return {"sub_results": sub_results} if sub_results else None
    # op == "retrieve"
    query = _resolve_template(stage["query"], context)
    body = {"q": query}
    if source_ids:
        body["source_ids"] = source_ids
    r = requests.post("http://127.0.0.1:9000/retrieve",
                       json=body, headers=headers, timeout=timeout)
    r.raise_for_status()
    results = r.json().get("results") or []
    return {"results": results} if results else None


def estimate_tokens(text):
    """frontend/src/lib/generation/chunk.ts estimateTokens: ceil(chars / 4)."""
    return -(-len(text) // 4)


def _split_units(text, max_chars):
    """Port of chunk.ts splitUnits: paragraphs, then sentences, then hard slices."""
    out = []
    for p in re.split(r"\n\s*\n", text):
        if len(p) <= max_chars:
            if p.strip():
                out.append(p.strip())
            continue
        buf = ""
        for s_ in re.split(r"(?<=[.!?])\s+", p):
            if len(s_) > max_chars:
                if buf.strip():
                    out.append(buf.strip())
                buf = ""
                for i in range(0, len(s_), max_chars):
                    out.append(s_[i:i + max_chars])
                continue
            if len(buf) + len(s_) + 1 > max_chars:
                if buf.strip():
                    out.append(buf.strip())
                buf = ""
            buf += (" " if buf else "") + s_
        if buf.strip():
            out.append(buf.strip())
    return out


def chunk_by_tokens(text, max_tokens, overlap_tokens=0):
    """Chunks of at most max_tokens (chars/4), breaking on paragraphs, then sentences, then hard
    slices, with `overlap_tokens` carried from the tail of the previous chunk. Originally a port of
    the frontend's chunkByTokens (removed 2026-11-23 with the client note generator); the
    testdata_chunk/ fixtures captured from it remain the parity reference."""
    max_chars = max(200, max_tokens * 4)
    if len(text) <= max_chars:
        return [text] if text.strip() else []
    chunks, cur = [], ""
    for u in _split_units(text, max_chars):
        if cur and len(cur) + len(u) + 2 > max_chars:
            chunks.append(cur.strip())
            ov = overlap_tokens * 4
            cur = (cur[-ov:] + "\n\n") if ov > 0 else ""
        cur += ("\n\n" if cur else "") + u
    if cur.strip():
        chunks.append(cur.strip())
    return chunks


def _strip_fence(md):
    """Port of noteMarkdown.ts stripFence: unwrap a code fence that wraps the ENTIRE answer."""
    m = re.match(r"^```[\w+-]*\r?\n([\s\S]*?)\r?\n```$", md.strip())
    return m.group(1) if m else md


def call_text_llm_plain(system, user, max_tokens, temperature, timeout=240, seed=None):
    """Free-text completion (no response_format) with the production grounded-turn sampler
    (dry_multiplier 0, repeat_penalty 1.0, thinking off -- commit c87a335: without it E4B
    garbles identifiers). One blind retry, like call_text_llm. Returns text or None.
    `seed` set -> repeatable call: the seed is sent AND the prompt cache is bypassed
    (cache_prompt false). Probe 2026-11-23 (eval/runs/notes-rerun4-20261123): with a seed but a
    warm cache, cold vs warm prefill diverged (26 vs 12 timestamps); seed + no cache was
    bit-identical 3/3 at temp 0 and 0.2."""
    req = {"model": LLAMA_MODEL_NAME, "temperature": temperature, "max_tokens": max_tokens,
           "dry_multiplier": 0.0, "repeat_penalty": 1.0,
           "chat_template_kwargs": {"enable_thinking": False},
           "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    if seed is not None:
        req["seed"] = int(seed)
        req["cache_prompt"] = False
    for _ in range(2):
        try:
            r = requests.post(f"{LLAMA_URL}/v1/chat/completions", json=req, timeout=timeout)
            r.raise_for_status()
            text = (r.json()["choices"][0]["message"]["content"] or "").strip()
            if text:
                return text
        except Exception:  # noqa: BLE001 - blind retry, then None (degrade)
            continue
    return None


_NOTE_TS_RE = re.compile(r"(\d{2,}):([0-5]\d)")
_NOTE_ANCHOR_RE = re.compile(r"\[(\d{2,}:[0-5]\d(?:\s*,\s*\d{2,}:[0-5]\d)*)\]")   # [mm:ss] or [mm:ss, mm:ss, ...]
_NOTE_WINDOW_RE = re.compile(r"^=== WINDOW \d+/\d+ — \[(\d{2,}):([0-5]\d)\]–\[(\d{2,}):([0-5]\d)\] ===$", re.M)


def _note_ts_secs(text):
    """Distinct [mm:ss] anchors in `text`, as seconds (mm is never wrapped at 60). A bracketed list
    `[10:31, 10:40]` counts each member (the section notes write both forms)."""
    return {int(m) * 60 + int(s) for grp in _NOTE_ANCHOR_RE.findall(text or "")
            for m, s in _NOTE_TS_RE.findall(grp)}


def _required_windows(chunk, min_ts):
    """The WINDOW spans (lo, hi) whose header is in this chunk AND whose content inside this chunk
    carries >= min_ts distinct anchors. A window that only starts at the chunk's tail, or one
    marked "(no indexed content ...)", has fewer and is not required."""
    heads = list(_NOTE_WINDOW_RE.finditer(chunk))
    out = []
    for k, h in enumerate(heads):
        seg = chunk[h.end(): heads[k + 1].start() if k + 1 < len(heads) else len(chunk)]
        if len(_note_ts_secs(seg)) >= min_ts:
            lo = int(h.group(1)) * 60 + int(h.group(2))
            hi = int(h.group(3)) * 60 + int(h.group(4))
            out.append((lo, hi))
    return out


def _uncovered(windows, md):
    """Required windows with no anchor of `md` inside [lo, hi)."""
    secs = _note_ts_secs(md)
    return [(lo, hi) for lo, hi in windows if not any(lo <= s < hi for s in secs)]


_TAKEAWAYS_RE = re.compile(r"^#{1,6}\s*Key Takeaways\s*$", re.M | re.I)


def _parse_frame(frame, allowed_secs):
    """Split the frame call's answer into (overview, takeaway_lines). Headings are dropped from the
    overview (the sections own the note's structure); a takeaway citing an anchor that is not in
    the sections is dropped (it cannot be grounded -- AbsenceBench: models cannot be trusted to
    check this themselves, so it is checked here)."""
    if not frame:
        return "", []
    m = _TAKEAWAYS_RE.search(frame)
    head, tail = (frame[:m.start()], frame[m.end():]) if m else (frame, "")
    overview = "\n".join(l for l in head.strip().splitlines() if not l.lstrip().startswith("#")).strip()
    take = []
    for l in tail.strip().splitlines():
        if not re.match(r"^\s*[-*]\s+\S", l):
            continue
        if _note_ts_secs(l) - allowed_secs:
            continue
        take.append(l.rstrip())
    return overview, take


def _run_llm_map_reduce(stage, context):
    """generate_notes v3 (2026-11-23): whole-video notes, repeatable, and no call ever re-emits
    the note. v2's REDUCE (a model call rewriting all section notes) is gone: it cut Day 33's
    sections to ~half and lost 33-46 of 103 anchors 3/3 times (output plateaus regardless of
    input -- eval/runs/notes-rerun4-20261123/REPORT.md).
      1. One chunk -> single_prompt_ref; else each chunk -> section_prompt_ref (sequential).
         Every call carries a fixed seed and bypasses the prompt cache (call_text_llm_plain).
      2. Coverage: a chunk's required WINDOWs with no anchor in its notes -> that call is re-run
         ONCE with seed + retry_seed_offset; the run covering more windows wins, ties keep the
         first. Both seeds are fixed, so the result stays repeatable.
      3. Sections are kept VERBATIM, joined in order (the shape v2 already shipped whenever the
         sections exceeded the reduce budget).
      4. frame_prompt_ref writes ONLY an overview paragraph + Key Takeaways from the sections; a
         failed / unparseable frame call degrades to the sections alone.
    A failed section fails the note (None). Output: {output_field: markdown}."""
    mr = stage["map_reduce"]
    name, _, field = mr["source"].partition(".")
    src = context.get(name)
    text = (src.get(field) if isinstance(src, dict) else src) or ""
    if not text.strip():
        return None
    chunks = chunk_by_tokens(text, mr.get("chunk_tokens", 6000), mr.get("overlap_tokens", 150))
    temp = stage.get("temperature", 0.2)
    timeout = mr.get("call_timeout_sec", 240)
    seed = mr.get("seed", 1123)
    retry_off = mr.get("retry_seed_offset", 1000)
    min_ts = mr.get("coverage_min_ts", 3)

    def run(ref, ctx, max_tokens, s):
        system_tpl, user_tpl = _load_prompt(ref)
        out = call_text_llm_plain(_resolve_template(system_tpl, ctx), _resolve_template(user_tpl, ctx),
                                  max_tokens, temp, timeout, seed=s)
        return _strip_fence(out).strip() if out is not None else None

    def covered_run(ref, ctx, max_tokens, chunk, i):
        md = run(ref, ctx, max_tokens, seed + i)
        if md is None:
            return None
        need = _required_windows(chunk, min_ts)
        miss = _uncovered(need, md)
        if miss:
            alt = run(ref, ctx, max_tokens, seed + retry_off + i)
            if alt is not None and len(_uncovered(need, alt)) < len(miss):
                md = alt
        return md

    out_field = mr.get("output_field", "markdown")
    if len(chunks) <= 1:
        md = covered_run(mr["single_prompt_ref"], {"chunk": {"text": text}},
                         stage.get("max_tokens", 16000), text, 0)
        return {out_field: md} if md else None
    parts = []
    for i, c in enumerate(chunks):
        md = covered_run(mr["section_prompt_ref"], {"section": {"index": i + 1, "total": len(chunks)},
                                                    "chunk": {"text": c}},
                         mr.get("section_max_tokens", 4000), c, i)
        if md is None:
            return None
        parts.append(md)
    sections = "\n\n".join(parts)
    frame_in = sections
    if estimate_tokens(frame_in) > mr.get("frame_max_input_tokens", 20000):
        frame_in = "\n".join(l for l in sections.splitlines() if l.lstrip().startswith("#"))
    frame = run(mr["frame_prompt_ref"], {"sections": {"text": frame_in}},
                mr.get("frame_max_tokens", 1200), seed + len(chunks))
    overview, take = _parse_frame(frame, _note_ts_secs(sections))
    pieces = ([overview] if overview else []) + [sections]
    if take:
        pieces.append("## Key Takeaways\n" + "\n".join(take))
    return {out_field: "\n\n".join(pieces)}


def _run_stage_llm(stage, context, manifest, input_data, run_id):
    """Delegates to call_text_llm (P5-1) unmodified. The manifest's declared
    JSON schema IS the validate step (I-NC31: data, not code, can be a
    validator) -- llama.cpp's strict grammar already guarantees the shape,
    so no per-capability Python `valid` callback is needed or possible."""
    if stage.get("map_reduce"):
        return _run_llm_map_reduce(stage, context)
    system_tpl, user_tpl = _load_prompt(stage["prompt_ref"])
    system = _resolve_template(system_tpl, context)
    user = _resolve_template(user_tpl, context)
    schema_ref = stage.get("schema_ref") or manifest["output"]["schema"]
    schema = _load_schema(schema_ref)
    schema_name = stage.get("output_as") or manifest["name"]
    sampler = {k: stage[k] for k in LLM_SAMPLER_FIELDS if k in stage}
    n = stage.get("samples") or 1
    seed = stage.get("seed")

    def _one(k):
        return call_text_llm(
            system=system, user=user, schema_name=schema_name, schema=schema,
            max_tokens=stage.get("max_tokens", 2000),
            temperature=stage.get("temperature", 0.3),
            timeout=stage.get("call_timeout_sec", stage.get("timeout_sec", DEFAULT_STAGE_TIMEOUT_SEC)),
            seed=None if seed is None else seed + k, sampler=sampler or None,
        )

    if n == 1:
        return _one(0)
    samples = [s for s in (_one(k) for k in range(n)) if isinstance(s, dict)]
    if not samples:
        return None
    return vote_samples(samples, stage["vote_on"], stage.get("vote_min", n // 2 + 1),
                        stage.get("vote_fallback", "unknown"))


# Sampler settings an llm stage may override (validated in validate_manifest).
LLM_SAMPLER_FIELDS = ("dry_multiplier", "repeat_penalty")


def vote_samples(samples, field, vote_min, fallback):
    """Majority vote over independent samples of one llm stage. The value of `field` held by
    the most samples wins; it is kept only when at least `vote_min` samples agree, else it is
    replaced by `fallback` (sample disagreement is the "unknown" signal: prompt-based
    abstention is near chance at this model size, LAB-GAP-PROGRAM.md 9.3). With no more
    samples than vote_min (some failed) the top value is kept. The rest of the output comes
    from the first sample holding the winning value; every sample is kept under `_samples`."""
    counts = collections.Counter(s.get(field) for s in samples)
    top, n = counts.most_common(1)[0]
    agreed = n >= vote_min if len(samples) > vote_min else True
    out = dict(next(s for s in samples if s.get(field) == top))
    out[field] = top if agreed else fallback
    out["_vote"] = {"field": field, "agreement": f"{n}/{len(samples)}",
                    "counts": {str(k): v for k, v in counts.items()}, "agreed": agreed}
    out["_samples"] = samples
    return out


def attach_answer_text(context, _source_id):
    """claim_verify v2 (VT-X1, 2026-11-22): the model no longer echoes the whole answer back
    (that echo grew with answer length and overflowed max_tokens on long answers -- measured:
    4000 tokens x2 attempts > the 150 s stage budget -> degraded). The claims stage returns
    only {claims, warnings}; this puts the caller's own answer_text back as `answer`, so the
    capability's output keeps its annotated_answer shape. None in -> None out (degrade)."""
    claims = context.get("claims")
    if not isinstance(claims, dict):
        return None
    return {"answer": (context.get("input") or {}).get("answer_text") or "", **claims}


def _run_stage_deterministic(stage, context, manifest, input_data, run_id):
    fn = DETERMINISTIC_FNS.get(stage["fn"])
    if fn is None:
        raise RuntimeError(f"unregistered deterministic fn {stage['fn']!r}")
    # Every registered fn today (provenance_for_cards) is source-scope-only
    # and expects a single source_id; a future passage_set-scope fn would
    # read context["input"]["passages"] itself instead of taking this arg.
    if "args" in stage:
        return fn(context, input_data.get("source_id"), stage["args"])
    return fn(context, input_data.get("source_id"))


def _context_ref(context, ref):
    """'name' or 'name.field' -> the context value (same addressing as {{name.field}})."""
    name, _, field = ref.partition(".")
    value = context.get(name)
    if field:
        value = value.get(field) if isinstance(value, dict) else None
    return value


def verbatim_quotes(context, _source_id, args):
    """Drop any quote a model claims from the input that is not actually there. args:
    source (context entry holding the model output), lists (its list fields to filter),
    field (the quote key in each item), against (context refs, the first non-empty string is
    the text quotes must occur in). Match is whitespace-collapsed and case-insensitive, the
    same normalisation as provenance matching. Never adds or rewrites an item; reports how
    many it dropped as `_quotes_dropped`. None in -> None out (degrade)."""
    src = context.get(args.get("source"))
    if not isinstance(src, dict):
        return None
    against = next((v for v in (_context_ref(context, r) for r in args.get("against") or [])
                    if isinstance(v, str) and v.strip()), "")
    hay = _prov_normalize(against)
    field = args.get("field", "quote")
    out, dropped = dict(src), 0
    for name in args.get("lists") or []:
        items = src.get(name) or []
        keep = [o for o in items if isinstance(o, dict) and isinstance(o.get(field), str)
                and o[field].strip() and _prov_normalize(o[field]) in hay]
        dropped += len(items) - len(keep)
        out[name] = keep
    out["_quotes_dropped"] = dropped
    return out


def _prov_normalize(s):
    """Port of frontend/src/lib/cko/provenance.ts's normalize(): whitespace-
    collapse, trim, lowercase -- byte-identical logic, not reimplemented
    differently."""
    return re.sub(r"\s+", " ", s or "").strip().lower()


def _prov_match_chunk(text, chunks):
    """Port of matchChunk(): first chunk whose text contains `text` verbatim
    (normalized substring match)."""
    needle = _prov_normalize(text)
    if not needle:
        return None
    for c in chunks:
        if needle in _prov_normalize(c.get("text")):
            return c
    return None


def _prov_for(source_id, texts, chunks):
    """Port of provenanceFor(): checks `texts` in caller's priority order,
    returns the first match's triple + frame_path + verbatim:true, or
    verbatim:false with no chunk key if none match -- I-NC6's wording
    exactly, ported field-for-field."""
    for t in texts:
        hit = _prov_match_chunk(t, chunks)
        if hit:
            return {"source_id": source_id, "content_type": hit.get("content_type"),
                    "chunk_index": hit.get("chunk_index"), "frame_path": hit.get("frame_path"),
                    "verbatim": True}
    return {"source_id": source_id, "verbatim": False}


# Populated at import time by substrate + vertical modules via
# `register_deterministic_fn` below. I-NC31 forbids a manifest supplying
# code, so `fn` can only ever name a function that this dict already holds,
# never one a manifest defines — the registration surface is code, not data.
# ADR-28's boundary: substrate ships an empty dict + the registration API;
# each vertical registers its own entries in its bootstrap module (see
# capabilities/learning/deterministic.py for `provenance_for_cards`).
DETERMINISTIC_FNS = {}


def register_deterministic_fn(name, fn):
    """Register a deterministic-stage function. Idempotent under identical
    (name, fn); a second registration with a different fn under the same
    name is rejected loudly rather than silently overwritten — a manifest
    referencing `fn` must resolve to exactly one implementation. ADR-27's
    Track A invariant.
    """
    existing = DETERMINISTIC_FNS.get(name)
    if existing is not None and existing is not fn:
        raise RuntimeError(
            f"deterministic fn {name!r} already registered with a different implementation"
        )
    DETERMINISTIC_FNS[name] = fn


register_deterministic_fn("attach_answer_text", attach_answer_text)
register_deterministic_fn("verbatim_quotes", verbatim_quotes)


def _format_passages_block(passages):
    """C-3: ports frontend/src/lib/chat/noteChat.ts:formatPassages field-for-
    field -- the same numbered block the R1 grounding prompt already builds
    client-side, so a claim_verify/synthesize/coverage_report run sees
    passages in the identical shape the model that produced the answer saw
    them in."""
    return "\n\n".join(
        f"[source_id: {p.get('source_id')} | chunk: {p.get('chunk_index')}]\n{p.get('text', '')}"
        for p in passages
    )


def _format_sub_retrieval_block(sub_results):
    """C-6: one formatted passage block per sub-question, so
    decompose_and_answer's merge stage can see which passages answer which
    sub-question rather than one undifferentiated pile."""
    parts = []
    for sr in sub_results:
        block = _format_passages_block(sr.get("results") or [])
        parts.append(f"Sub-question: {sr.get('question', '')}\n{block or '(no passages retrieved)'}")
    return "\n\n---\n\n".join(parts)


def _run_stage_render(stage, context, manifest, input_data, run_id):
    """P5-6: `op: "window"` calls render_windowed_digest (P2-1) directly, in
    process, on a prior retrieve stage's raw chunks -- the same function and
    the same DIGEST_WINDOW_SEC/DIGEST_COLLAPSE_VISUAL parameters
    digest_endpoint uses for /digest's own `windowed` field, so output is
    identical by construction (I-NC30, AC-22), not by a second implementation
    kept in sync by hand. This is what makes the capability path independent
    of DIGEST_WINDOWED -- that flag gates the product surface's HTTP field
    only; the executor now computes windowing itself regardless of it.
    `op: "format_passages"` (C-3) and `op: "format_sub_retrieval"` (C-6) are
    the render-kind reuse CR-SPEC's do-not-modify boundary calls for in place
    of a fifth `passage_inject` stage kind -- `source` names a context entry
    holding a `passages` list (context["input"] itself, for passage_set/
    answer scope) or a retrieve_each stage's `sub_results`, respectively.
    With no `op`, this stays the plain passthrough (plus the scratch-write
    path) P5-3's own acceptance test exercises ("a manifest attempting to
    write outside its scratch directory fails")."""
    value = context.get(stage["source"])
    op = stage.get("op")
    if op == "window":
        chunks = (value or {}).get("chunks") or []
        value = {"text": render_windowed_digest(
            chunks, window_sec=DIGEST_WINDOW_SEC, collapse=DIGEST_COLLAPSE_VISUAL)}
    elif op == "format_passages":
        passages = (value or {}).get("passages") or []
        value = {"text": _format_passages_block(passages)}
    elif op == "format_sub_retrieval":
        sub_results = (value or {}).get("sub_results") or []
        value = {"text": _format_sub_retrieval_block(sub_results)}
    write_to = stage.get("write_to")
    if write_to:
        path = _resolve_scratch_ref(run_id, write_to)  # raises ScratchEscapeError if it escapes
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
    return value


_STAGE_RUNNERS = {
    "retrieve": _run_stage_retrieve,
    "llm": _run_stage_llm,
    "deterministic": _run_stage_deterministic,
    "render": _run_stage_render,
}

# One shared pool bounds every stage attempt's wall-clock exposure; sized
# small since capability runs are already serialized one-at-a-time by the
# single worker below (_capability_worker) -- this pool exists to enforce
# TIMEOUT, not to add concurrency.
_capability_stage_pool = concurrent.futures.ThreadPoolExecutor(
    max_workers=4, thread_name_prefix="cap-stage")


def _run_stage_with_budget(stage, context, manifest, input_data, run_id, timeout_sec):
    """Validate -> retry -> degrade (I-CKO3), generically, for every kind
    except `llm` (which is already a validate/retry/degrade unit by itself
    via call_text_llm -- retried again here would be retry x2, not x1).
    Returns (result, state, error) with state in
    ("succeeded", "degraded", "failed")."""
    kind = stage["kind"]
    fp = stage["failure_policy"]
    on_exhaustion = fp.get("on_exhaustion", "degrade")
    retries = 0 if kind == "llm" else max(0, int(fp.get("retry", 0)))
    runner = _STAGE_RUNNERS[kind]

    last_err = None
    for _attempt in range(retries + 1):
        future = _capability_stage_pool.submit(
            runner, stage, context, manifest, input_data, run_id)
        try:
            result = future.result(timeout=timeout_sec)
        except concurrent.futures.TimeoutError:
            last_err = "stage_timeout"
            continue
        except Exception as exc:  # noqa: BLE001 - any stage exception is a stage failure, not a 500
            last_err = str(exc)
            continue
        if result is None and kind in ("retrieve", "llm"):
            last_err = last_err or "empty_result"
            continue
        return result, "succeeded", None

    if on_exhaustion == "degrade":
        return None, "degraded", last_err
    return None, "failed", last_err


def _acquire_ingest_lock_bounded(timeout_sec):
    """P5-3's do-not-modify: "capability runs share the single model slot."
    Polls LOCK_NB rather than blocking indefinitely on LOCK_EX -- a run must
    be able to give up and reach a terminal state within its own wall-clock
    budget even if ingest holds the lock for the whole budget, which a
    blocking acquire cannot guarantee (I-NC32: "never hangs" applies to lock
    contention too, not just to a stage's own work). Returns the open lock
    file (caller must close it, which releases LOCK_EX) or None on timeout."""
    deadline = time.monotonic() + timeout_sec
    lock = open(LOCK_PATH, "w")
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return lock
        except BlockingIOError:
            if time.monotonic() >= deadline:
                lock.close()
                return None
            time.sleep(0.2)


def _execute_capability(run_id, manifest, input_data, ingest_lock=True):
    """The whole run, start to terminal state. ALWAYS writes a run record,
    including on an exception this function itself never anticipated
    (P5-3's acceptance test: "A run record is written for every run
    including failures") -- the outer try/except is the backstop for
    exactly that case, mirroring _run_ingest_job's own "the job record IS
    the error surface" posture."""
    now = _now_iso()
    artifacts.update_run(run_id, now, state="running")
    wall_clock = manifest.get("wall_clock_sec", DEFAULT_WALL_CLOCK_SEC)
    scratch_dir = os.path.join(SCRATCH_ROOT, run_id)
    os.makedirs(scratch_dir, exist_ok=True)
    # C-2: `input_data` is the scope-appropriate dict the run route built --
    # {"source_id": ...} for `source` scope (unchanged shape), {"passages":
    # ...} for `passage_set`, {"answer_text": ..., "passages": ...} for
    # `answer`. Every stage runner now takes this dict instead of a bare
    # source_id string.
    context = {"input": input_data}
    stage_records = []
    start = time.monotonic()
    run_state, run_error, lock = "succeeded", None, None
    # text_input run: the text stands in for `provides`; stages up to and including the one that
    # would produce it are recorded as skipped (they read a stored source this run does not have).
    text_input = manifest["input"].get("text_input")
    skip_through = -1
    if text_input and "text" in input_data:
        context[text_input["provides"]] = {"text": input_data["text"]}
        skip_through = next(i for i, s in enumerate(manifest["stages"])
                            if s.get("output_as") == text_input["provides"])

    try:
        # ingest_lock=False: a chat-path run (run_capability_inline) does not queue behind
        # ingest, exactly like the decide stage and the chat itself, which never take it.
        lock = _acquire_ingest_lock_bounded(wall_clock) if ingest_lock else None
        if ingest_lock and lock is None:
            run_state, run_error = "cancelled", "ingest_lock_wait_exhausted"
        else:
            for i, stage in enumerate(manifest["stages"]):
                if i <= skip_through:
                    now_s = _now_iso()
                    stage_records.append({"index": i, "kind": stage["kind"], "state": "skipped",
                                          "started_at": now_s, "ended_at": now_s, "error": None})
                    continue
                elapsed = time.monotonic() - start
                remaining = wall_clock - elapsed
                if remaining <= 0:
                    run_state, run_error = "cancelled", "wall_clock_budget_exhausted"
                    break

                stage_timeout = min(stage.get("timeout_sec", DEFAULT_STAGE_TIMEOUT_SEC), remaining)
                rec = {"index": i, "kind": stage["kind"], "state": None,
                       "started_at": _now_iso(), "ended_at": None, "error": None}
                stage_records.append(rec)
                artifacts.update_run(run_id, _now_iso(), stages=stage_records)

                result, stage_state, err = _run_stage_with_budget(
                    stage, context, manifest, input_data, run_id, stage_timeout)
                rec["state"], rec["ended_at"], rec["error"] = stage_state, _now_iso(), err

                output_as = stage.get("output_as")
                if output_as:
                    context[output_as] = result
                artifacts.update_run(run_id, _now_iso(), stages=stage_records)

                if stage_state == "failed":
                    run_state, run_error = "failed", err
                    break
                if stage_state == "degraded":
                    run_state = "degraded"  # continues; a later stage may also degrade or fail
    except Exception as exc:  # noqa: BLE001 - the run record IS the error surface
        run_state, run_error = "failed", str(exc)
    finally:
        if lock is not None:
            lock.close()
        shutil.rmtree(scratch_dir, ignore_errors=True)

    output = None
    if run_state in ("succeeded", "degraded"):
        for stage in reversed(manifest["stages"]):
            label = stage.get("output_as")
            if label and label in context:
                output = context[label]
                break

    artifacts.update_run(run_id, _now_iso(), state=run_state, stages=stage_records,
                          output_json=output, error=run_error)
    return run_state, output


def run_capability_inline(name, input_data):
    """Run an ACTIVE capability synchronously on the caller's thread, for a chat-path caller
    that must answer within its own budget (interpret_paste as goclaw's context provider).
    Same executor, same run record (capability_runs), same promotion gate as POST /run --
    only the queue and the ingest lock are skipped. Returns (run_id, state, output); state
    'not_active' (no run) when the manifest is missing or not promoted."""
    try:
        manifest = load_manifest(name)
    except ManifestError:
        return None, "not_active", None
    if effective_status(manifest) != "active":
        return None, "not_active", None
    run_id = uuid.uuid4().hex
    ids = _source_ids_of(input_data)
    artifacts.create_run(run_id, manifest["name"], manifest["version"], ids[0] if ids else None,
                         _now_iso(), model_id=_current_model_id())
    state, output = _execute_capability(run_id, manifest, input_data, ingest_lock=False)
    return run_id, state, output


_CAPABILITY_QUEUE_MAXSIZE = 10  # same admission-bound posture as ingest's I-NC25 queue
_capability_run_queue = queue.Queue(maxsize=_CAPABILITY_QUEUE_MAXSIZE)


def _capability_worker():
    """Single background worker: capability runs are serialized against each
    other the same way ingest jobs are (P1-2's own precedent), and against
    ingest via the LOCK_PATH flock each run acquires above."""
    while True:
        run_id, manifest, input_data = _capability_run_queue.get()
        try:
            _execute_capability(run_id, manifest, input_data)
        except Exception:  # noqa: BLE001 - must never kill the worker thread
            app.logger.exception("capability run %s crashed outside its own handler", run_id)
        finally:
            _capability_run_queue.task_done()


threading.Thread(target=_capability_worker, daemon=True).start()


def _json_scalar(value) -> str:
    """Pinned per I-NC42/P1-0 (eval/oracle/spike_serialization_parity.py,
    5/5 parity): byte-identical to jq's `--arg v "$X" '$v'` / `-c`."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _chunk_stream(raw: str, chunk_words: int = 200) -> list[str]:
    """P1-1 port of _write_memory_entries.sh's chunk_stream(): word-bounded
    ~200-word chunks. Byte-identical line handling to bash's `<<< "$raw"`,
    which always appends exactly one trailing newline to the fed text (so a
    RAW already ending in \\n reads one extra blank final line)."""
    stream = raw + "\n"
    lines = stream.split("\n")[:-1]
    chunks: list[str] = []
    buf: list[str] = []
    cur = 0
    for line in lines:
        buf.append(line)
        buf.append("\n")
        cur += len(line.split())
        if cur >= chunk_words:
            chunks.append("".join(buf))
            buf = []
            cur = 0
    remainder = "".join(buf)
    if remainder.translate(str.maketrans("", "", "\n\t ")):
        chunks.append(remainder)
    return chunks


_VISUAL_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _distinct_visual_count(texts: list[str]) -> int:
    """P1-1 port of transcribe_and_store.sh's DISTINCT_VISUAL_JQ: consecutive
    near-identical caption collapse by Jaccard similarity at the VR-B1/VR-C1
    threshold (0.55), over the SAME token definition (lowercased [a-z0-9]+
    runs), in timeline order."""
    n = 0
    prev = None
    for t in texts:
        tk = set(_VISUAL_TOKEN_RE.findall((t or "").lower()))
        if prev is None:
            n = 1
        else:
            union = prev | tk
            jaccard = 1.0 if not union else len(prev & tk) / len(union)
            if jaccard < 0.55:
                n += 1
        prev = tk
    return n


def visual_status_for(manifest: dict) -> str:
    """P1-4 (NITRO-CKO-BACKLOG.md, I-NC3, §6.7, AC-4). The fixed threshold
    table, used exactly as given -- not merged, not simplified, not derived
    from the `visual_pass` boolean (which is affirmatively misleading: a
    source can have visual_pass=true with a single "Thank You" caption).
    Row order is the table's own precedence, first match wins:

        visual_distinct_count absent from manifest      -> unknown
        frames_with_content == 0                         -> absent
        visual_distinct_count <= 1                        -> absent
        frames_with_content >= 5 and distinct_count >= 3   -> complete
        otherwise                                          -> partial

    `unknown` must never be reported as `complete` (F-17) -- the first
    branch below guarantees that structurally: everything after it assumes
    the count exists."""
    if "visual_distinct_count" not in manifest:
        return "unknown"
    visual = manifest.get("visual") or {}
    frames_with_content = visual.get("frames_with_content") or 0
    distinct_count = manifest["visual_distinct_count"]
    if frames_with_content == 0:
        return "absent"
    if distinct_count <= 1:
        return "absent"
    if frames_with_content >= 5 and distinct_count >= 3:
        return "complete"
    return "partial"


def _content_digest(path: str) -> str:
    """A stable digest of a file's raw bytes; a fixed sentinel (the digest of
    empty bytes) when the file is absent, so absent-vs-present is itself a
    digest change (P1-6, I-NC20)."""
    if not os.path.exists(path):
        return hashlib.sha256(b"").hexdigest()
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _projection_generation(sid: str, db) -> int:
    row = db.execute(
        "SELECT generation FROM projection_generation WHERE source_id=?", (sid,)
    ).fetchone()
    return row[0] if row else 0


def source_etag_parts(sid: str, db) -> dict:
    """P3-2b (NITRO-CKO-BACKLOG.md): the four inputs source_etag hashes, exposed
    as themselves so a consumer can tell WHICH one moved.

    Why this exists. I-NC20 makes the ETag a hash, and a hash is exactly right
    for its own job -- "did anything change" in one comparison. But it is
    one-way, and P3-4's staleness sweep needs a question the hash cannot answer:
    a `/reindex_all` bumps `generation` for EVERY source (index_source, above),
    so every ETag changes and the whole library reads as stale even though no
    manifest, correction or sidecar byte moved. Regenerating a note costs 88-267
    s of model time (SPEC 3.1); doing that for 59 notes because the operator ran
    the documented recovery procedure is the failure this exists to prevent.

    With the parts, a generation-only delta is identifiable as "frames may have
    moved" -- re-run frame enrichment, not the model.

    ADDITIVE, not a replacement (backlog Rule 3). source_etag below still
    returns exactly the bytes it always did, over exactly the same four inputs
    in exactly the same order; it is now expressed in terms of this function so
    the two can never drift apart.
    """
    return {
        "manifest_digest": _content_digest(f"{ENTRIES}/{sid}-manifest.json"),
        "corrections_digest": _content_digest(f"{ENTRIES}/{sid}-corrections.json"),
        "sidecar_digest": _content_digest(f"{ENTRIES}/{sid}-sidecar.json"),
        "generation": _projection_generation(sid, db),
    }


def _etag_from_parts(parts: dict) -> str:
    """The hash half of source_etag, split out so source_etag_parts and the
    ETag are computed from one expression. Concatenation order and encoding are
    load-bearing: every ETag ever handed to a client came from this exact
    string, and changing it by one byte invalidates them all."""
    combined = (
        f"{parts['manifest_digest']}|{parts['corrections_digest']}"
        f"|{parts['sidecar_digest']}|{parts['generation']}"
    )
    return '"' + hashlib.sha256(combined.encode()).hexdigest() + '"'


def source_etag(sid: str, db) -> str:
    """P1-6 (I-NC20): a STRONG ETag (no `W/` prefix -- exact content, not
    semantic equivalence) over the content digests of the manifest, the
    corrections file and the sidecar, plus the projection generation counter
    (index_source, above) -- the one dimension that changes (frame_path, from
    a reindex) without touching any of the three files' bytes. v1.0's triple
    (ingest_timestamp, corrections_count, latest_correction_created) is
    rejected per I-NC20: it misses sidecar changes, reindex-driven frame_path
    changes, and `created` has one-second resolution."""
    return _etag_from_parts(source_etag_parts(sid, db))


def _render_entry(vid, wtype, kind, idx, title, channel, url, upload_date,
                   ingested, source, tags_json, summary, body,
                   source_type="youtube_video") -> str:
    """P1-1 port of write_chunk()'s frontmatter+body emission, byte-for-byte:
    13 keys, this order, line-based (not YAML), single-line scalars.

    DE2E-E1 / ADR-26: source_type is now an explicit parameter rather than a
    literal copy-pasted independently of write_cko_entries()'s manifest
    (F-39) -- pure refactor, output is byte-identical since this function
    has exactly one caller and one real value today. Defaulted (rather than
    required) so write_cko_entries() can pass it explicitly (I-NC38) while
    existing unit tests that predate this parameter (test_retrieval_units.py
    RenderEntryTests, do-not-modify) keep calling it without one."""
    heading_title = title if title else vid
    return (
        "---\n"
        f"type: {wtype}\n"
        f"source_type: {source_type}\n"
        f"source_id: {vid}\n"
        f"video_id: {vid}\n"
        f"chunk: {idx}\n"
        f"title: {_json_scalar(title)}\n"
        f"channel: {_json_scalar(channel)}\n"
        f"url: {url}\n"
        f'upload_date: "{upload_date}"\n'
        f"ingested: {ingested}\n"
        f"source: {source}\n"
        f"tags: {tags_json}\n"
        f"summary: {_json_scalar(summary)}\n"
        "---\n"
        "\n"
        f"# {heading_title} — {kind} part {idx}\n\n"
        f"{body}"
    )


# IV2-1-1 (INGESTION-V2-BACKLOG.md): the three atomic-write mechanics
# extracted from write_cko_entries below, so IV2-1-2's future text-mode
# /index payload writer can share them rather than reimplementing the same
# stage-dir/rename/stale-cleanup idiom a second time. Deliberately NOT a
# single write_cko_entries_from_normalized(normalized_doc) covering
# frontmatter/manifest CONSTRUCTION too: youtube_video's manifest carries
# fields (transcript_source, visual_pass, visual_distinct_count) with no
# obvious generic shape, and there is still only one real source_type to
# design a shared schema against -- exactly the "wrong abstraction from one
# example" risk IV2-0-1 already found once this session (the /digest
# windowing-gate branch). What genuinely IS identical regardless of
# source_type is the WRITE MECHANICS (how entries/sidecar/manifest reach
# disk safely), so that's what's shared; content construction stays with
# each caller.


def _atomic_write_entries(mem_dir, source_id, entries):
    """Stage every (filename, content) pair in a temp dir under mem_dir,
    then atomically rename each into place only once all are staged
    successfully (a mid-write crash never leaves a partial entry set
    visible), then remove any stale ${source_id}-*.md file NOT in this
    write's name set (existing re-ingest/regenerate cleanup semantics).
    Raises without renaming anything if staging any entry fails. Returns
    the set of filenames written."""
    stage_dir = tempfile.mkdtemp(prefix=f".stage-{source_id}.", dir=mem_dir)
    new_set = {name for name, _ in entries}
    try:
        for name, content in entries:
            with open(os.path.join(stage_dir, name), "w", encoding="utf-8") as fh:
                fh.write(content)
        for name in new_set:
            os.replace(os.path.join(stage_dir, name), os.path.join(mem_dir, name))
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)

    for old in glob.glob(f"{mem_dir}/{source_id}-*.md"):
        if os.path.basename(old) not in new_set:
            os.remove(old)
    return new_set


def _atomic_write_sidecar(mem_dir, source_id, structured_records):
    """Atomically write ${source_id}-sidecar.json when structured_records is
    non-empty, else remove any stale sidecar from a prior ingest that no
    longer has Level-1a/1b content. Callers gate structured_records'
    CONTENTS on whatever flag applies to them (e.g. CKO_LEVEL1A) before
    calling this -- this function only checks non-emptiness, not any flag,
    so it stays correct for any future caller's own gating."""
    sidecar_path = f"{mem_dir}/{source_id}-sidecar.json"
    if structured_records:
        sidecar = json.dumps({"source_id": source_id, "records": structured_records},
                              ensure_ascii=False, separators=(",", ":"))
        tmp = f"{sidecar_path}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(sidecar)
        os.replace(tmp, sidecar_path)
    else:
        with contextlib.suppress(FileNotFoundError):
            os.remove(sidecar_path)


def _atomic_write_manifest(mem_dir, source_id, manifest_dict):
    """Atomically write ${source_id}-manifest.json (temp file + rename,
    matching every other CKO write path's idiom)."""
    manifest_path = f"{mem_dir}/{source_id}-manifest.json"
    tmp = f"{manifest_path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(manifest_dict, ensure_ascii=False, separators=(",", ":")))
    os.replace(tmp, manifest_path)


def write_cko_entries(meta, gen, raw, source, visual, mem_dir=None):
    """P1-1 (NITRO-CKO-BACKLOG.md, ADR-1, I-NC24): ports
    goclaw/tools/_write_memory_entries.sh (chunking, frontmatter, staged
    atomic entry placement, stale-chunk cleanup, Level-1a sidecar) and the
    manifest-assembly half of transcribe_and_store.sh into media-worker.
    Behavior-preserving -- byte-identical to the bash path except the four
    fields AC-23 exempts (ingested, summary, tags, ingest_timestamp). Only
    called when CKO_WRITER=media-worker; the bash path is untouched and
    remains the default.

    IV2-1-1: the write MECHANICS (stage/rename/cleanup, sidecar, manifest)
    now live in the three _atomic_write_* helpers above, shared with
    IV2-1-2's future text-mode writer. Frontmatter/manifest CONSTRUCTION
    below is unchanged -- still youtube_video-specific, still calls
    _render_entry exactly as before.

    Level 1b (transcript fact extraction) is NOT ported here: it is gated by
    CKO_LEVEL1B, which is 0 across the entire corpus today (I-NC17 -- fact
    grounding is gated by the CKO program, not this one), and porting it
    would mean writing a NEW capability (a second LLM-call site) this task
    has no need to exercise. Level 1a sidecar records ARE ported: they need
    no new call, since run_visual_pass already attaches
    on_screen_text/commands/entities/extraction_method/evidence onto each
    frame dict when CKO_LEVEL1A is on.
    """
    mem_dir = mem_dir or ENTRIES
    os.makedirs(mem_dir, exist_ok=True)

    vid = meta["video_id"]
    title = meta.get("title") or ""
    channel = meta.get("channel") or ""
    url = meta.get("url") or ""
    upload_date = meta.get("upload_date") or ""
    # DE2E-E1 / ADR-26: computed once, threaded through, rather than two
    # independent literals (F-39) -- this function's own docstring already
    # states it is the sole writer for video ingestion today, so this is the
    # only real value in play; not gated by CKO_LOCATOR, output unchanged.
    source_type = "youtube_video"
    summary = gen.get("summary") or ""
    tags = gen.get("tags") or []
    tags_json = _json_scalar(tags)
    ingested = time.strftime("%Y-%m-%d", time.gmtime())

    entries = []          # [(filename, content), ...] for _atomic_write_entries
    structured_records = []

    def _add(wtype, kind, infix, seq, body, frame=None):
        name = f"{vid}{infix}-{seq:03d}.md"
        content = _render_entry(vid, wtype, kind, seq, title, channel, url,
                                 upload_date, ingested, source, tags_json,
                                 summary, body, source_type)
        entries.append((name, content))
        if kind == "visual" and CKO_LEVEL1A and frame is not None:
            structured_records.append({
                "source_id": vid, "content_type": "visual", "chunk_index": seq,
                "on_screen_text": frame.get("on_screen_text") or "",
                "commands": frame.get("commands") or [],
                "entities": frame.get("entities") or [],
                "extraction_method": frame.get("extraction_method") or "",
                "evidence": frame.get("evidence") or frame.get("timestamp") or "",
            })

    frames = (visual or {}).get("frames") or []
    for seqnum, body in enumerate(_chunk_stream(raw), start=1):
        _add("video_transcript", "transcript", "", seqnum, body)
    for frame in frames:
        ts, text = frame["timestamp"], frame["text"]
        _add("video_visual", "visual", "-visual", frame["seq"],
             f"{ts} {text}", frame=frame)

    new_set = _atomic_write_entries(mem_dir, vid, entries)
    total = len(new_set)

    _atomic_write_sidecar(mem_dir, vid, structured_records)

    distinct_count = _distinct_visual_count([f.get("text", "") for f in frames])
    visual_manifest = ({k: v for k, v in visual.items() if k != "frames"}
                       if visual is not None else None)
    visual_pass = bool(visual is not None and (visual.get("frames_with_content") or 0) > 0)

    manifest = {
        "source_id": vid,
        "source_type": source_type,
        "title": title,
        "ingest_timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "transcript_source": source,
        "chunks_written": total,
        "visual_pass": visual_pass,
        "visual": visual_manifest,
    }
    manifest["visual_distinct_count"] = distinct_count

    _atomic_write_manifest(mem_dir, vid, manifest)

    return total


def _render_text_mode_entry(source_id, source_type, chunk_index, locator_val,
                             title, url, ingested, source, tags_json, summary, text):
    """IV2-1-2 (INGESTION-V2-SPEC.md §2.4): frontmatter for a text-mode
    entry (article/pdf_born/pdf_ocr/repo). Deliberately separate from
    _render_entry (youtube's 13-key, positional, video-specific renderer --
    left completely untouched, zero risk to the existing corpus) rather
    than retrofitted with a per-source-type key-omission table bolted onto
    it: the same "don't design a shared abstraction from one example"
    caution IV2-1-1 already applied to the write mechanics, applied here to
    frontmatter shape. `video_id`, `channel`, `upload_date` are never
    emitted (spec §2.4: none has meaning for a non-video source). `type` is
    always "text" -- the only content_type any Stage-1 per-medium runbook
    in the spec produces; TYPE_MAP maps it to content_type="text" (added
    alongside this function)."""
    lines = [
        "---",
        "type: text",
        f"source_type: {source_type}",
        f"source_id: {source_id}",
        f"chunk: {chunk_index}",
        f"locator: {locator_val}",
        f"title: {_json_scalar(title)}",
    ]
    if url:
        lines.append(f"url: {url}")
    lines.append(f"ingested: {ingested}")
    lines.append(f"source: {source}")
    lines.append(f"tags: {tags_json}")
    lines.append(f"summary: {_json_scalar(summary)}")
    lines.append("---")
    lines.append("")
    lines.append(f"# {title or source_id} — part {chunk_index}")
    lines.append("")
    lines.append(text)
    return "\n".join(lines)


def write_and_index_from_payload(payload, db, mem_dir=None):
    """IV2-1-2 (INGESTION-V2-BACKLOG.md, INGESTION-V2-SPEC.md §2.2): the
    shared write seam for any non-video source_type. Text-mode ingestion
    HARD-REQUIRES CKO_TYPE_MAP=table (see TYPE_MAP's own comment) -- checked
    here, first, before anything is written, so a misconfigured deployment
    fails loudly rather than silently writing chunks that misclassify at
    every future /reindex_all.

    Idempotency and the source_id charter mirror /ingest's own P1-3 logic
    exactly (existing_ids computed once; already-indexed without `force` is
    a no-op rejection; charter is checked only for a genuinely new id).

    Raises ValueError for a malformed payload or a charter violation (caller
    maps to 400), FileExistsError when already indexed without `force`
    (caller maps to 409) -- index_source's own exceptions (e.g.
    sqlite3.OperationalError) propagate unchanged, same as Path A.

    Returns (source_id, source_type, n_indexed)."""
    if CKO_TYPE_MAP != "table":
        raise ValueError(
            "text-mode /index requires CKO_TYPE_MAP=table -- under 'legacy', "
            "every text-mode chunk's content_type would silently resolve to "
            "'transcript' via the filename heuristic")

    mem_dir = mem_dir or ENTRIES
    os.makedirs(mem_dir, exist_ok=True)

    source_id = payload.get("source_id")
    source_type = payload.get("source_type")
    entries_in = payload.get("entries") or []
    manifest_in = payload.get("manifest") or {}
    sidecar_records = payload.get("sidecar_records") or []
    force = bool(payload.get("force", False))

    if not source_id:
        raise ValueError("missing source_id")
    if not source_type:
        raise ValueError("missing source_type")
    if not entries_in:
        raise ValueError("missing entries")

    existing_ids = _existing_source_ids()
    if source_id in existing_ids and not force:
        raise FileExistsError(source_id)
    if source_id not in existing_ids:
        charter_error = _validate_source_id_charter(source_id, existing_ids)
        if charter_error:
            raise ValueError(charter_error)

    title = manifest_in.get("title") or ""
    url = manifest_in.get("url") or ""
    ingested = manifest_in.get("ingested") or time.strftime("%Y-%m-%d", time.gmtime())
    source = manifest_in.get("source") or ""
    tags_json = _json_scalar(manifest_in.get("tags") or [])
    summary = manifest_in.get("summary") or ""

    entries_out = []
    for e in entries_in:
        if "chunk_index" not in e:
            raise ValueError(f"entry missing chunk_index: {e!r}")
        try:
            chunk_index = int(e["chunk_index"])
        except (TypeError, ValueError):
            raise ValueError(
                f"entry chunk_index must be an integer: {e['chunk_index']!r}") from None
        name = f"{source_id}-{chunk_index:03d}.md"
        content = _render_text_mode_entry(
            source_id=source_id, source_type=source_type, chunk_index=chunk_index,
            locator_val=e.get("locator") or "", title=title, url=url,
            ingested=ingested, source=source, tags_json=tags_json,
            summary=summary, text=e.get("text") or "")
        entries_out.append((name, content))

    new_set = _atomic_write_entries(mem_dir, source_id, entries_out)
    total = len(new_set)

    _atomic_write_sidecar(mem_dir, source_id, sidecar_records)

    manifest = {
        "source_id": source_id,
        "source_type": source_type,
        "title": title,
        "ingest_timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "chunks_written": total,
    }
    _atomic_write_manifest(mem_dir, source_id, manifest)

    n = index_source(source_id, db)
    return source_id, source_type, n


def _acquire_transcript_and_visual(url, workdir, want_visual, source_id,
                                    metadata=None):
    """Shared by both /ingest paths: caption-first transcript with whisper
    fallback, then the visual pass if requested. Raises on failure; callers
    decide how to report it (sync 502 vs. a failed job record).

    `metadata` (yt-dlp dict) is only consulted for the whisper `--prompt`
    auto-derive; omit or pass None to skip priming (byte-identical to prior
    behavior, no domain bias)."""
    transcript = try_captions(url, workdir)
    source = "captions"
    if not transcript or len(transcript.strip()) < 20:
        transcript = whisper_transcribe(url, workdir,
                                         prompt=derive_whisper_prompt(metadata))
        source = "whisper"
    if not transcript or not transcript.strip():
        raise RuntimeError("no transcript could be produced")
    visual = None
    if want_visual:
        source_max_height = int(os.environ.get("SMOLVLM_SOURCE_MAX_HEIGHT", "480"))
        visual = run_visual_pass(
            download_video(url, workdir, max_height=source_max_height),
            workdir, source_id=source_id, transcript=transcript)
    return transcript, source, visual


# IV2-0-3 (INGESTION-V2-BACKLOG.md): registers the youtube_video fetcher in
# fetchers.py's registry. Additive only -- /ingest below still calls
# fetch_metadata and _acquire_transcript_and_visual directly, unchanged; this
# registration has no reader anywhere in this file today. It exists so
# fetchers.Fetcher's two-phase calling convention is pinned and testable
# ahead of Phase 2 registering a second, real fetcher.
def _youtube_resolve_meta(url):
    return fetch_metadata(url)


def _youtube_acquire(url, workdir, meta, want_visual, source_id):
    transcript, source, visual = _acquire_transcript_and_visual(
        url, workdir, want_visual, source_id)
    return {"transcript": transcript, "source": source, "visual": visual}


fetchers.register("youtube_video", fetchers.Fetcher(_youtube_resolve_meta, _youtube_acquire))


# P1-3 (NITRO-CKO-BACKLOG.md, I-NC1, I-NC24, I-NC39): idempotency and the
# source_id charter. Only exercised when CKO_WRITER=media-worker, for the
# same reason as P1-2 -- the default (goclaw) path assigns/validates nothing,
# exactly as today (F-2's defect is unchanged there by design). Existing
# source_ids in the corpus are NEVER retroactively charter-checked: the
# charter applies at assignment of a NEW id, not to the 59 already-ingested
# sources (do-not-modify boundary).
SOURCE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")


def _existing_source_ids():
    suffix = "-manifest.json"
    return {os.path.basename(p)[:-len(suffix)]
            for p in glob.glob(f"{ENTRIES}/*{suffix}")}


def _validate_source_id_charter(source_id, existing_ids):
    """Returns an error string, or None if source_id may be newly assigned.
    Only called for a source_id with no existing manifest (a genuinely new
    id) -- re-ingesting the SAME id is idempotency, not a charter question."""
    if not SOURCE_ID_RE.match(source_id or ""):
        return (f"source_id {source_id!r} does not match "
                f"^[A-Za-z0-9_-]{{6,64}}$")
    for existing in existing_ids:
        if existing.startswith(source_id) or source_id.startswith(existing):
            return (f"source_id {source_id!r} is a prefix of, or prefixed "
                    f"by, existing source_id {existing!r} -- rejected "
                    f"(stale-chunk cleanup globs on the id, I-NC39)")
    return None


# IV2-0-2 (INGESTION-V2-BACKLOG.md, ADR-29): tracking query params stripped
# during URL canonicalization for article source_id derivation below. Not
# used for the actual fetch URL (Phase 2's fetcher uses the URL as given) --
# only for computing a stable id independent of how a link was shared.
_TRACKING_PARAM_PREFIXES = ("utm_",)
_TRACKING_PARAMS = frozenset({"fbclid", "gclid"})


def canonicalize_url(url):
    """INGESTION-V2-SPEC.md §3.1: lowercase host, strip the scheme's default
    port, drop #fragment, strip tracking query params (utm_*, fbclid,
    gclid). Path case is retained. Two URLs differing only in these respects
    (e.g. shared with and without a utm_source tag) must hash to the same
    source_id."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    default_port = {"http": 80, "https": 443}.get(parts.scheme)
    netloc = host if parts.port in (None, default_port) else f"{host}:{parts.port}"
    kept = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
            if not k.lower().startswith(_TRACKING_PARAM_PREFIXES)
            and k.lower() not in _TRACKING_PARAMS]
    return urllib.parse.urlunsplit(
        (parts.scheme.lower(), netloc, parts.path, urllib.parse.urlencode(kept), ""))


def source_id_for(source_type, meta):
    """IV2-0-2 (INGESTION-V2-BACKLOG.md, ADR-29): deterministic source_id
    derivation for source types beyond youtube_video/course_recording --
    those two keep their existing derivation (yt-dlp's video_id, resolved
    and charter-validated at /ingest's one existing call site, unchanged and
    not duplicated here). Returns None for youtube_video/course_recording or
    any type/meta combination with no defined derivation; the caller decides
    what an unhandled case means (there is no live caller yet -- Phase 2+
    builds the /ingest handling that will call this; pinned now, same
    precedent as locator.py's article/pdf_born/pdf_ocr/repo ladder entries,
    so the formula is fixed and unit-tested ahead of the first real ingest
    of that type). Every prefix below is charter-safe by construction
    (SOURCE_ID_RE, _validate_source_id_charter's bidirectional-prefix rule):
    a distinct short literal prefix per source_type makes a cross-type
    collision structurally impossible, on top of the hash collision already
    being astronomically unlikely within one type."""
    if source_type == "article":
        url = meta.get("url")
        if not url:
            return None
        digest = hashlib.sha1(canonicalize_url(url).encode()).hexdigest()[:16]
        return f"art-{digest}"
    if source_type in ("pdf_born", "pdf_ocr"):
        content = meta.get("content_bytes")
        if not content:
            return None
        prefix = "pdfb" if source_type == "pdf_born" else "pdfo"
        digest = hashlib.sha1(content).hexdigest()[:16]
        return f"{prefix}-{digest}"
    if source_type == "repo":
        owner, name, commit_sha = (
            meta.get("owner"), meta.get("name"), meta.get("commit_sha"))
        if not (owner and name and commit_sha):
            return None
        digest = hashlib.sha1(f"{owner}/{name}@{commit_sha}".encode()).hexdigest()[:16]
        return f"repo-{digest}"
    return None


# P1-2 (NITRO-CKO-BACKLOG.md, ADR-2, I-NC25): job resource for async ingest.
# Only exercised when CKO_WRITER=media-worker -- ADR-1's own words are that
# THIS is what makes /ingest "the complete ingestion transaction" (acquire ->
# transcript -> visual -> enrich -> write -> project -> report). Under the
# default CKO_WRITER=goclaw, /ingest stays fully synchronous and unchanged
# (goclaw's transcribe_and_store.sh depends on that exact response shape
# TODAY; making /ingest return 202 unconditionally would break the live
# ingestion path, which I-NC47 forbids for a flag-off caller). No new flag is
# introduced for this -- it piggybacks on CKO_WRITER, which already governs
# whether media-worker owns the complete transaction.
JOBS_DIR = f"{MEMORY_ROOT}/jobs"
_JOB_QUEUE_MAXSIZE = 10  # bounded per I-NC25; admission beyond this is 503, never queued invisibly
_job_queue = queue.Queue(maxsize=_JOB_QUEUE_MAXSIZE)
_jobs_lock = threading.Lock()  # guards each job file's read-modify-write


def _now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _job_path(job_id):
    return f"{JOBS_DIR}/{job_id}.json"


def _write_job(record):
    os.makedirs(JOBS_DIR, exist_ok=True)
    path = _job_path(record["job_id"])
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
    os.replace(tmp, path)  # same-filesystem atomic rename, same idiom as manifest/sidecar


def _read_job(job_id):
    path = _job_path(job_id)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _new_job(source_id, url, want_visual, state="queued"):
    now = _now_iso()
    record = {
        "job_id": uuid.uuid4().hex,
        "state": state,  # queued|running|succeeded|failed|already_ingested (I-NC25, §6.1.3)
        "source_id": source_id,
        "url": url,
        "want_visual": want_visual,
        "stage": None,
        "stages": [],
        "error": None,
        "created_at": now,
        "updated_at": now,
    }
    _write_job(record)
    return record


def _update_job(job_id, **fields):
    with _jobs_lock:
        record = _read_job(job_id)
        if record is None:
            return
        record.update(fields)
        record["updated_at"] = _now_iso()
        _write_job(record)


def _stage_start(job_id, name):
    with _jobs_lock:
        record = _read_job(job_id)
        if record is None:
            return
        record["stage"] = name
        record["stages"].append({"name": name, "started_at": _now_iso(), "ended_at": None})
        record["updated_at"] = _now_iso()
        _write_job(record)


def _stage_end(job_id, name):
    with _jobs_lock:
        record = _read_job(job_id)
        if record is None:
            return
        for s in reversed(record["stages"]):
            if s["name"] == name and s["ended_at"] is None:
                s["ended_at"] = _now_iso()
                break
        record["updated_at"] = _now_iso()
        _write_job(record)


def _run_ingest_job(job_id, meta, url, want_visual):
    """The complete ingestion transaction (ADR-1 §2.2): transcript -> visual
    -> enrich -> write -> project -> terminal. Holds the SAME exclusive
    ingest lock the synchronous path always has, for the SAME reason
    (single-slot GPU/model server) -- so /reinspect's existing non-blocking
    lock check continues to correctly report unavailability while a job is
    actively running (do-not-modify boundary, P1-2)."""
    _update_job(job_id, state="running")
    os.makedirs(SPOOL_DIR, exist_ok=True)
    workdir = tempfile.mkdtemp(dir=SPOOL_DIR)
    try:
        with open(LOCK_PATH, "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)

            _stage_start(job_id, "transcript")
            transcript, source, visual = _acquire_transcript_and_visual(
                url, workdir, want_visual, meta.get("video_id"),
                metadata=meta)
            _stage_end(job_id, "transcript")

            _stage_start(job_id, "enrichment")
            gen = generate_enrichment(transcript)
            _stage_end(job_id, "enrichment")

            _stage_start(job_id, "write")
            write_cko_entries(meta, gen, transcript, source, visual)
            _stage_end(job_id, "write")

            _stage_start(job_id, "projection")
            db = get_db()
            try:
                index_source(meta.get("video_id"), db)
                db.commit()
            finally:
                db.close()
            _stage_end(job_id, "projection")

        _update_job(job_id, state="succeeded", stage=None)
    except Exception as exc:  # noqa: BLE001 - the job record IS the error surface
        _update_job(job_id, state="failed", stage=None, error=str(exc))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _run_article_ingest_job(job_id, source_id, url):
    """IV2-2-3: the article ingestion transaction: fetch -> extract ->
    write+index -> terminal. Does NOT hold LOCK_PATH (the GPU/whisper lock)
    -- article fetch/extract is pure CPU+network, no GPU contention, unlike
    video's transcript/visual passes -- but DOES hold _indexing_lock for the
    write+index step, matching /index's own Path B (both write through
    write_and_index_from_payload, so both must serialize against it and
    against /reindex_all the same way)."""
    _update_job(job_id, state="running")
    try:
        _stage_start(job_id, "acquire")
        fetched = fetchers.article.fetch(url)
        _stage_end(job_id, "acquire")

        _stage_start(job_id, "extract")
        extracted = extractors.article.extract(fetched["html"])
        _stage_end(job_id, "extract")

        _stage_start(job_id, "write")
        payload = {
            "source_id": source_id,
            "source_type": "article",
            "manifest": {
                "title": extracted["title"] or url,
                "url": url,
                "ingested": time.strftime("%Y-%m-%d", time.gmtime()),
                "source": "server-fetch",
            },
            "entries": [
                {"content_type": "text", "chunk_index": i,
                 "locator": e["locator"], "text": e["text"]}
                for i, e in enumerate(extracted["entries"], start=1)
            ],
        }
        if not _indexing_lock.acquire(blocking=True, timeout=60):
            raise RuntimeError("indexing lock unavailable after 60s")
        try:
            db = get_db()
            try:
                write_and_index_from_payload(payload, db)
                db.commit()
            finally:
                db.close()
        finally:
            _indexing_lock.release()
        _stage_end(job_id, "write")

        _update_job(job_id, state="succeeded", stage=None)
    except Exception as exc:  # noqa: BLE001 - the job record IS the error surface
        _update_job(job_id, state="failed", stage=None, error=str(exc))


def _run_pdf_born_ingest_job(job_id, source_id, content, ext, filename, force):
    """IV2-3-2: the pdf_born ingestion transaction: extract -> write+index
    -> terminal. No acquire stage -- unlike article/video, the bytes are
    already in hand at admission time (upload path only; see
    _ingest_pdf_born). Extractor selection is by file extension
    (_PDF_BORN_EXTRACTORS), not by any per-format source_type -- all three
    formats share source_type=pdf_born. Does NOT hold LOCK_PATH, same
    reasoning as article (pure CPU, no GPU contention); DOES hold
    _indexing_lock for the write+index step, same as article."""
    _update_job(job_id, state="running")
    try:
        _stage_start(job_id, "extract")
        extractor = _PDF_BORN_EXTRACTORS[ext]
        try:
            extracted = extractor.extract(content)
        except extractors.pdf_born.EmptyTextLayerError as exc:
            # INGESTION-V2-BACKLOG.md's own stated fallback for Phase 3
            # without Phase 4 (no OCR upgrade path exists yet): fail the
            # job with a labeled reason rather than silently guessing.
            raise RuntimeError(f"fatal_content=empty_text_layer: {exc}") from exc
        _stage_end(job_id, "extract")

        _stage_start(job_id, "write")
        payload = {
            "source_id": source_id,
            "source_type": "pdf_born",
            "manifest": {
                "title": extracted["title"] or filename,
                "url": None,
                "ingested": time.strftime("%Y-%m-%d", time.gmtime()),
                "source": "upload",
                "filename": filename,
            },
            "entries": [
                {"content_type": "text", "chunk_index": i,
                 "locator": e["locator"], "text": e["text"]}
                for i, e in enumerate(extracted["entries"], start=1)
            ],
            # Threaded through from admission: without this,
            # write_and_index_from_payload's own already-exists check
            # would reject a force=true re-ingest of an existing source_id
            # even though _ingest_pdf_born already decided to bypass the
            # admission-level already_ingested short-circuit for it.
            "force": force,
        }
        if not _indexing_lock.acquire(blocking=True, timeout=60):
            raise RuntimeError("indexing lock unavailable after 60s")
        try:
            db = get_db()
            try:
                write_and_index_from_payload(payload, db)
                db.commit()
            finally:
                db.close()
        finally:
            _indexing_lock.release()
        _stage_end(job_id, "write")

        _update_job(job_id, state="succeeded", stage=None)
    except Exception as exc:  # noqa: BLE001 - the job record IS the error surface
        _update_job(job_id, state="failed", stage=None, error=str(exc))


def _job_worker():
    """Single background worker -- ingestion stays serialized to one active
    job (I-NC25; the GPU and model server are single-slot). A bounded queue
    (not this thread) is what makes admission beyond capacity explicit.

    IV2-2-3/IV2-3-2: dispatches on the queue item's "kind" -- "video"
    (unchanged _run_ingest_job), "article" (_run_article_ingest_job), or
    "pdf_born" (_run_pdf_born_ingest_job). Non-video jobs share this SAME
    single-worker serialization even though they don't need the GPU lock,
    matching Stage 1's documented =1 ingest concurrency
    (INGESTION-V2-SPEC.md §5) rather than introducing concurrent ingestion
    now."""
    while True:
        item = _job_queue.get()
        try:
            if item["kind"] == "video":
                _run_ingest_job(item["job_id"], item["meta"], item["url"],
                                item["want_visual"])
            elif item["kind"] == "article":
                _run_article_ingest_job(item["job_id"], item["source_id"],
                                        item["url"])
            elif item["kind"] == "pdf_born":
                _run_pdf_born_ingest_job(item["job_id"], item["source_id"],
                                         item["content"], item["ext"],
                                         item["filename"], item["force"])
        except Exception:  # noqa: BLE001 - must never kill the worker thread
            app.logger.exception("job %s crashed outside its own handler",
                                 item.get("job_id"))
        finally:
            _job_queue.task_done()


threading.Thread(target=_job_worker, daemon=True).start()


@app.get("/jobs/<job_id>")
def get_job(job_id):
    record = _read_job(job_id)
    if record is None:
        return jsonify(error="job not found"), 404
    return jsonify(**record)


_YOUTUBE_URL_RE = re.compile(
    r"^https?://(www\.)?(youtube\.com/|youtu\.be/)", re.IGNORECASE)


def _infer_source_type(url):
    """IV2-2-3/IV2-3-2 (INGESTION-V2-SPEC.md §2.1's inference table):
    youtube_video and pdf_born (by URL extension) have real pattern rules;
    everything else defaults to "article". repo/pdf_ocr's inference rules
    are added when THEIR fetchers exist, not speculatively here. Upload
    presence (no url at all) is handled separately in ingest() -- this
    function only ever sees a url string, which is all it needs since a
    bare upload's source_type is set explicitly by the caller before this
    is even reached."""
    if _YOUTUBE_URL_RE.match(url or ""):
        return "youtube_video"
    if fetchers.pdf_born.ext_of(url):
        return "pdf_born"
    return "article"


def _ingest_article(url, body):
    """IV2-2-3: admission for source_type=article. Fast (no network):
    source_id is a pure hash of the canonicalized URL (ADR-29), so
    idempotency/charter can be checked before any queue entry -- unlike
    youtube's fetch_metadata, no network round trip is needed first."""
    force = bool(body.get("force", False))
    source_id = source_id_for("article", {"url": url})

    existing_ids = _existing_source_ids()
    if source_id in existing_ids and not force:
        job = _new_job(source_id, url, False, state="already_ingested")
        return jsonify(job_id=job["job_id"], source_id=job["source_id"],
                       state=job["state"]), 202
    if source_id not in existing_ids:
        charter_error = _validate_source_id_charter(source_id, existing_ids)
        if charter_error:
            return jsonify(error=charter_error), 400

    job = _new_job(source_id, url, False)
    try:
        _job_queue.put_nowait(
            {"kind": "article", "job_id": job["job_id"], "url": url,
             "source_id": source_id})
    except queue.Full:
        return jsonify(error="ingest queue is full, try again later"), 503
    return jsonify(job_id=job["job_id"], source_id=job["source_id"],
                   state=job["state"]), 202


def _ingest_pdf_born(upload_bytes, upload_filename, url, body):
    """IV2-3-2: admission for source_type=pdf_born. Upload path only for
    now (matches V-15's own acceptance scope, "multipart upload path"):
    the bytes already exist synchronously at request time, so -- like
    article's URL-hash id -- source_id can be computed and idempotency/
    charter checked BEFORE any queue entry (same precondition every other
    source_type's admission relies on). A bare url with no upload is
    correctly classified as pdf_born by _infer_source_type but has no bytes
    to hash yet; deferred rather than silently mishandled -- a remote
    fetch's source_id would only be knowable AFTER the (async) job runs it,
    which breaks the check-before-queueing invariant every other type
    relies on, and is its own future task rather than squeezed into this
    one."""
    if upload_bytes is None:
        return jsonify(error="pdf_born ingestion currently requires an "
                       "upload (multipart 'upload' field or JSON "
                       "upload.content_b64); remote-URL fetch is not yet "
                       "implemented"), 400

    try:
        fetched = fetchers.pdf_born.from_upload(upload_bytes, upload_filename)
    except fetchers.pdf_born.FatalContentError as exc:
        return jsonify(error=str(exc)), 400
    ext = fetched["ext"]

    force = bool(body.get("force", False))
    source_id = source_id_for("pdf_born", {"content_bytes": upload_bytes})

    existing_ids = _existing_source_ids()
    if source_id in existing_ids and not force:
        job = _new_job(source_id, upload_filename, False, state="already_ingested")
        return jsonify(job_id=job["job_id"], source_id=job["source_id"],
                       state=job["state"]), 202
    if source_id not in existing_ids:
        charter_error = _validate_source_id_charter(source_id, existing_ids)
        if charter_error:
            return jsonify(error=charter_error), 400

    job = _new_job(source_id, upload_filename, False)
    try:
        _job_queue.put_nowait(
            {"kind": "pdf_born", "job_id": job["job_id"],
             "content": upload_bytes, "ext": ext,
             "filename": upload_filename, "source_id": source_id,
             "force": force})
    except queue.Full:
        return jsonify(error="ingest queue is full, try again later"), 503
    return jsonify(job_id=job["job_id"], source_id=job["source_id"],
                   state=job["state"]), 202


@app.post("/ingest")
def ingest():
    # IV2-3-2 (INGESTION-V2-SPEC.md §2.1): a multipart request (the
    # "upload" file part) is checked FIRST -- request.get_json(force=True)
    # on a multipart body returns None/silently fails, so body safely
    # becomes {} below either way; request.form carries any accompanying
    # fields (source_type, force, url) for the multipart case, since they
    # can't live in a JSON body alongside a file part.
    upload_file = request.files.get("upload")
    if upload_file is not None:
        upload_filename = upload_file.filename
        upload_bytes = upload_file.read()
        # Fields that would normally live in a JSON body have to travel as
        # form fields alongside a multipart file part -- folded into `body`
        # here so every lookup below (url/visual/source_type/force) has
        # exactly ONE place to read from regardless of transport, rather
        # than every later line needing its own "or request.form.get(...)"
        # fallback (a real gap this closes: force was previously read only
        # from the JSON-only `body`, so a multipart caller's force=true was
        # silently dropped).
        body = {
            "url": request.form.get("url"),
            "source_type": request.form.get("source_type"),
            "visual": request.form.get("visual", "").lower() in ("1", "true"),
            "force": request.form.get("force", "").lower() in ("1", "true"),
        }
    else:
        body = request.get_json(force=True, silent=True) or {}
        upload_meta = body.get("upload") or {}
        upload_filename = upload_meta.get("filename")
        b64 = upload_meta.get("content_b64")
        if b64:
            try:
                upload_bytes = base64.b64decode(b64, validate=True)
            except ValueError:
                return jsonify(error="upload.content_b64 is not valid base64"), 400
        else:
            upload_bytes = None

    url = (body.get("url") or "").strip()
    want_visual = bool(body.get("visual", False))

    if upload_bytes is not None:
        max_bytes = INGEST_UPLOAD_MAX_MB * 1024 * 1024
        if len(upload_bytes) > max_bytes:
            return jsonify(error=f"upload exceeds INGEST_UPLOAD_MAX_MB "
                           f"({INGEST_UPLOAD_MAX_MB} MB)"), 400

    # IV2-2-3 (INGESTION-V2-SPEC.md §2.1): explicit source_type wins;
    # otherwise inferred. An upload with no explicit source_type infers
    # pdf_born directly (its filename, not a url, carries the signal);
    # everything else infers from the url exactly as before.
    effective_source_type = (
        body.get("source_type") or
        ("pdf_born" if upload_bytes is not None else None) or
        _infer_source_type(url))

    if effective_source_type == "pdf_born" and upload_bytes is not None:
        pass  # upload supplies the content; url is optional for this type.
    elif not url:
        return jsonify(error="missing url"), 400

    if effective_source_type != "youtube_video":
        # Article ingestion (and any future non-video type) dispatches here,
        # BEFORE the youtube-only synchronous path below, so it can never
        # fall through to fetch_metadata/_acquire_transcript_and_visual
        # (yt-dlp/whisper-specific) regardless of CKO_WRITER's value.
        #
        # CKO_WRITER deliberately plays NO role in this branch. It exists to
        # choose between TWO writer implementations of the SAME thing for
        # video (goclaw's bash script vs. media-worker's Python path,
        # ADR-1) -- a distinction that only exists because goclaw's bash
        # writer predates media-worker's and both still need to coexist
        # until AC-23 passes. Articles (and every other non-video type) have
        # exactly ONE writer, ever: media-worker's own
        # write_and_index_from_payload (IV2-1-2), called directly by
        # _run_article_ingest_job -- goclaw's bash scripts are 100%
        # youtube-specific and have no article equivalent to coexist with.
        # An earlier version of this branch incorrectly gated article
        # ingestion on CKO_WRITER=media-worker by over-generalizing from the
        # video case; fixed 2026-08-18 after it produced exactly the
        # confusing, unnecessary rejection this comment now explains against
        # on the live stack (which runs CKO_WRITER=goclaw for video, for
        # reasons that never applied to articles in the first place).
        if effective_source_type == "article":
            if not INGEST_ARTICLE:
                return jsonify(error="article ingestion is not enabled "
                               "(INGEST_ARTICLE=0)"), 400
            return _ingest_article(url, body)
        if effective_source_type == "pdf_born":
            if not INGEST_PDF_BORN:
                return jsonify(error="pdf_born ingestion is not enabled "
                               "(INGEST_PDF_BORN=0)"), 400
            return _ingest_pdf_born(upload_bytes, upload_filename, url, body)
        return jsonify(error=f"unsupported source_type: "
                       f"{effective_source_type!r}"), 400

    # P1-4 (I-NC2): a CKO ingest without a visual pass is a product defect,
    # not a variant -- rejected, not silently accepted. Only enforced when
    # this request actually IS a CKO ingest (CKO_WRITER=media-worker); under
    # the default, /ingest writes no CKO either way (F-1's old behavior,
    # unchanged), so nothing here is "a CKO source" to enforce the contract
    # against, and goclaw's own callers already always send visual:true
    # (INGEST_VISUAL=1) regardless.
    if CKO_WRITER == "media-worker" and not want_visual:
        return jsonify(error="a CKO ingest without a visual pass is "
                       "rejected (I-NC2)"), 400

    if CKO_WRITER == "media-worker":
        # P1-2: resolve source_id via the fast metadata-only call, then queue
        # the long work (transcript/visual/enrich/write/project) and return
        # immediately (ADR-2) -- no product request may depend on an HTTP
        # connection outliving a model pass.
        force = bool(body.get("force", False))
        try:
            meta = fetch_metadata(url)
        except Exception as exc:  # noqa: BLE001
            return jsonify(error=str(exc)), 502
        source_id = meta.get("video_id")

        # P1-3 (I-NC1, I-NC24): idempotency and the source_id charter. Checked
        # here, before a spool dir or the model server exist for this
        # request, so an already-ingested source truly does no acquisition,
        # transcription or visual pass (AC-3) -- not just an equivalent
        # response.
        existing_ids = _existing_source_ids()
        if source_id in existing_ids and not force:
            job = _new_job(source_id, url, want_visual, state="already_ingested")
            return jsonify(job_id=job["job_id"], source_id=job["source_id"],
                           state=job["state"]), 202
        if source_id not in existing_ids:
            charter_error = _validate_source_id_charter(source_id, existing_ids)
            if charter_error:
                return jsonify(error=charter_error), 400

        job = _new_job(source_id, url, want_visual)
        try:
            _job_queue.put_nowait(
                {"kind": "video", "job_id": job["job_id"], "meta": meta,
                 "url": url, "want_visual": want_visual})
        except queue.Full:
            return jsonify(error="ingest queue is full, try again later"), 503
        return jsonify(job_id=job["job_id"], source_id=job["source_id"],
                       state=job["state"]), 202

    os.makedirs(SPOOL_DIR, exist_ok=True)
    with open(LOCK_PATH, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        workdir = tempfile.mkdtemp(dir=SPOOL_DIR)
        try:
            meta = fetch_metadata(url)
            transcript, source, visual = _acquire_transcript_and_visual(
                url, workdir, want_visual, meta.get("video_id"),
                metadata=meta)
            return jsonify(metadata=meta, transcript=transcript,
                           source=source, visual=visual)
        except subprocess.TimeoutExpired:
            return jsonify(error="transcription timed out"), 504
        except Exception as exc:  # noqa: BLE001 - surface the reason to the caller
            return jsonify(error=str(exc)), 502
        finally:
            shutil.rmtree(workdir, ignore_errors=True)


# P1-7 (NITRO-CKO-BACKLOG.md, I-NC25, §6.2 clause 3): /index and /reindex_all
# share this lock scope so they cannot interleave. Non-blocking (matches
# /reinspect's existing convention below, and the same 423 status) --
# rejected outright, never silently queued, so a caller always knows which of
# two concurrent requests won rather than one hanging until the other
# finishes. index_source's own delete-then-rebuild semantics are untouched;
# this only wraps the two endpoints that call it.
_indexing_lock = threading.Lock()


@app.post("/index")
def index_endpoint():
    payload = request.get_json(force=True, silent=True) or {}
    sid = payload.get("source_id")

    # IV2-1-2 (INGESTION-V2-SPEC.md §2.2): text-mode payload (Path B),
    # detected by the presence of `entries`. Path A (below) is the ONLY path
    # reachable when INDEX_TEXT_MODE is off (default) or `entries` is
    # absent -- byte-identical to pre-IV2-1-2 behavior in that case.
    if INDEX_TEXT_MODE and payload.get("entries") is not None:
        if not _indexing_lock.acquire(blocking=False):
            return jsonify(error="indexing already in progress"), 423
        try:
            db = get_db()
            # Same db.close()-on-every-path discipline as Path A below (DE2E-E1
            # finding): write_and_index_from_payload's own index_source() call
            # can raise something other than the three caught here (e.g.
            # CKO_LOCATOR=1's missing-source_type RuntimeError, which cannot
            # actually occur for a text-mode entry since source_type is always
            # written, but the propagation discipline must match Path A's
            # documented "index_source's own exceptions propagate unchanged"
            # contract regardless).
            try:
                source_id, source_type, n = write_and_index_from_payload(payload, db)
                db.commit()
            except FileExistsError:
                return jsonify(error="already_indexed", source_id=sid), 409
            except ValueError as exc:
                return jsonify(error=str(exc)), 400
            except sqlite3.OperationalError as exc:
                return jsonify(error=str(exc)), 503
            finally:
                db.close()
            return jsonify(indexed=n, source_id=source_id, source_type=source_type)
        finally:
            _indexing_lock.release()

    if not sid:
        return jsonify(error="missing source_id"), 400
    if not _indexing_lock.acquire(blocking=False):
        return jsonify(error="indexing already in progress"), 423
    try:
        db = get_db()
        # DE2E-E1 finding: index_source can now raise something other than
        # sqlite3.OperationalError (e.g. CKO_LOCATOR=1's missing-source_type
        # RuntimeError) -- db.close() must run on every path, not just the
        # one this used to special-case, or the connection leaks and holds
        # the WAL lock, 503-ing every subsequent /index or /reindex_all call
        # until the container restarts.
        try:
            n = index_source(sid, db)
            db.commit()
        except sqlite3.OperationalError as exc:
            return jsonify(error=str(exc)), 503
        finally:
            db.close()
        return jsonify(indexed=n)
    finally:
        _indexing_lock.release()

@app.post("/reindex_all")
def reindex_all_endpoint():
    if not _indexing_lock.acquire(blocking=False):
        return jsonify(error="indexing already in progress"), 423
    try:
        db = get_db()
        try:
            sids = sorted({s for p in glob.glob(f"{ENTRIES}/*.md") if (s := source_id_of(p))})
            total = sum(index_source(s, db) for s in sids)
            db.commit()
        finally:
            db.close()
        return jsonify(sources=len(sids), chunks=total)
    finally:
        _indexing_lock.release()


def _corrections_summary(sid):
    records = corrections_for_source(sid)
    summary = {"count": len(records), "active": 0, "proposed": 0}
    for r in records:
        status = r.get("status")
        if status in summary:
            summary[status] += 1
    return summary


# P1-6 (NITRO-CKO-BACKLOG.md, I-NC20, §6.3.2). Not gated behind CKO_WRITER --
# a pure read path over data that exists regardless of which writer produced
# it (manifest/corrections/sidecar files, and retrieval.db's chunks table via
# index_source, which both write paths already call).
@app.get("/source/<sid>")
def get_source(sid):
    manifest_path = f"{ENTRIES}/{sid}-manifest.json"
    if not os.path.exists(manifest_path):
        return jsonify(error="source not found"), 404
    db = get_db()
    parts = source_etag_parts(sid, db)
    etag = _etag_from_parts(parts)
    if request.headers.get("If-None-Match") == etag:
        db.close()
        return Response(status=304, headers={"ETag": etag})
    with open(manifest_path, encoding="utf-8") as fh:
        manifest = json.load(fh)
    # P3-2b: `etag` and `etag_parts` are additive body fields (Rule 3 -- nothing
    # renamed, reordered or removed). The ETag is ALSO still a header, and the
    # header remains the one `If-None-Match` speaks to.
    #
    # It is in the body as well because a browser cannot read it from the
    # header in the one deployment that matters: the P2-2 dev CORS bridge sets
    # Access-Control-Allow-{Origin,Headers,Methods} but NOT
    # Access-Control-Expose-Headers, so cross-origin JS sees no ETag at all.
    # Widening the exposed-header set would loosen the P0-6/I-NC34 trust
    # boundary for the sake of a value we already control the body of; putting
    # it in the body costs 71 bytes and changes no security property.
    resp = jsonify(source_id=sid, manifest=manifest,
                   corrections=_corrections_summary(sid),
                   visual_status=visual_status_for(manifest),
                   etag=etag, etag_parts=parts)
    resp.headers["ETag"] = etag
    db.close()
    return resp


@app.get("/sources")
def get_sources():
    """AC-20: the whole library's staleness in ONE request -- the sweep;
    GET /source/{sid} is the drill-down, not the other way around."""
    db = get_db()
    rows = []
    for manifest_path in sorted(glob.glob(f"{ENTRIES}/*-manifest.json")):
        sid = os.path.basename(manifest_path)[:-len("-manifest.json")]
        with open(manifest_path, encoding="utf-8") as fh:
            manifest = json.load(fh)
        type_counts = dict(db.execute(
            "SELECT content_type, COUNT(*) FROM chunks WHERE source_id=? "
            "GROUP BY content_type", (sid,)).fetchall())
        # P3-2b: computed once and reused for the ETag, rather than calling
        # source_etag separately -- this loop already reads three files per
        # source, and AC-20 makes it the whole library in one request.
        parts = source_etag_parts(sid, db)
        rows.append({
            "source_id": sid,
            "etag": _etag_from_parts(parts),
            "etag_parts": parts,  # additive (Rule 3); see source_etag_parts
            "visual_status": visual_status_for(manifest),
            "chunk_counts": {"total": sum(type_counts.values()), **type_counts},
            "ingest_timestamp": manifest.get("ingest_timestamp"),
        })
    db.close()
    return jsonify(sources=rows)


# ---------------------------------------------------------------------------
# DD-1-5/DD-1-6 (DD-BACKLOG.md, DD-SPEC ADR-DD1/DD2/DD6, I-DD1/I-DD2).

def _current_model_id():
    """llama-server's loaded model (ADR-DD6), or None when it can't be read.
    Cached for 60 s inside decide.model_id()."""
    mid = decide.model_id()
    return None if mid == "unknown" else mid


SYSTEMONE_MAX_QUESTIONS = 8
SYSTEMONE_MAX_STATE_CHARS = 64_000
# One request at a time on decide's pinned llama slot (ADR-DD2 semaphore;
# see decide.decide's slot_gate). Waiting counts against the 5 s budget.
_decide_slot_gate = threading.Semaphore(1)


@app.post("/v1/systemone")
def systemone_endpoint():
    """Synchronous `decide` (ADR-DD2): runs in the request thread, never
    through _capability_run_queue, never takes the ingest lock -- an explicit
    amendment of P5-3's rationale for decisions only (a decision is one prompt
    evaluation plus one generated token on the pinned DECIDE_SLOT). Hard
    budget decide.BUDGET_S (I-DD2); on timeout or llama-server down each
    question comes back abstained ("budget" / "unavailable"), never a 5xx.
    Every question writes one decision_log row, failures included (I-DD1).

    Body: {state: str|object, questions: [{id, kind, text, options?}],
           backend?: "logprob_readout"|"constrained_enum", caller?: str}
    Question ids and option keys are opaque to the substrate (I-DD6)."""
    body = request.get_json(force=True, silent=True) or {}
    state, questions = body.get("state"), body.get("questions")
    if state is None or not isinstance(questions, list) or not questions:
        return jsonify(error="state and a non-empty questions list are required"), 400
    if len(questions) > SYSTEMONE_MAX_QUESTIONS:
        return jsonify(error=f"at most {SYSTEMONE_MAX_QUESTIONS} questions per request"), 400
    if not all(isinstance(q, dict) for q in questions):
        return jsonify(error="each question must be an object"), 400
    if len(decide.render_state(state)) > SYSTEMONE_MAX_STATE_CHARS:
        return jsonify(error=f"state exceeds {SYSTEMONE_MAX_STATE_CHARS} characters"), 413
    backend = body.get("backend") or decide.BACKEND_READOUT
    if backend not in (decide.BACKEND_READOUT, decide.BACKEND_ENUM):
        return jsonify(error=f"unknown backend {backend!r}"), 400
    caller = str(body.get("caller") or "")[:64] or None

    def log(row):
        artifacts.append_decision_log(row, int(time.time() * 1000), caller=caller)

    t0 = time.monotonic()
    conn = artifacts.connect()
    try:
        decisions = decide.decide(state, questions, backend=backend, conn=conn, log=log,
                                  slot_gate=_decide_slot_gate)
    finally:
        conn.close()
    return jsonify(decisions=[d.to_dict() for d in decisions],
                   model_id=decisions[0].model_id if decisions else None,
                   latency_ms=int((time.monotonic() - t0) * 1000))


# --- Declared decisions (eval/decisions/fit_policy.py; ADR-DD7) --------------
# A declaration (media-worker/decisions/<id>.json) is data: question, state template name, zone -> action/notice,
# costs. The client fetches it instead of hardcoding question text; the policy (derived offline, imported here by
# the operator) lets /v1/systemone return a zone. No threshold lives in code.
DECISIONS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "decisions")
_DECISION_ID_RE = re.compile(r"^[a-z0-9_]{1,64}$")


def _declaration(did):
    if not _DECISION_ID_RE.match(did or ""):
        return None, None
    path = os.path.join(DECISIONS_DIR, did + ".json")
    if not os.path.isfile(path):
        return None, None
    raw = open(path, "rb").read()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


@app.get("/v1/decisions/<did>")
def get_decision_declaration(did):
    decl, sha = _declaration(did)
    if decl is None:
        return jsonify(error="unknown decision"), 404
    return jsonify(declaration=decl, sha256=sha)


@app.get("/v1/decisions/<did>/policy")
def get_decision_policy(did):
    decl, _ = _declaration(did)
    if decl is None:
        return jsonify(error="unknown decision"), 404
    conn = artifacts.connect()
    try:
        decide.ensure_policy_table(conn)
        rows = conn.execute("SELECT backend, model_id, policy_json, imported_at FROM decision_policies"
                            " WHERE question_type=?", (decl["question"]["id"],)).fetchall()
    finally:
        conn.close()
    return jsonify(policies=[{"backend": b, "model_id": m, "imported_at": at, "policy": json.loads(pj)}
                             for b, m, pj, at in rows])


@app.post("/v1/decisions/<did>/policy")
def import_decision_policy(did):
    """Operator step: import a fit_policy.py policy.json. Refused unless it was fitted against this exact
    declaration (sha256) and question text (decide.import_policy re-checks the question hash)."""
    decl, sha = _declaration(did)
    if decl is None:
        return jsonify(error="unknown decision"), 404
    policy = (request.get_json(force=True, silent=True) or {}).get("policy")
    if not isinstance(policy, dict):
        return jsonify(error="body must be {policy: <policy.json>}"), 400
    if policy.get("declaration_sha256") != sha:
        return jsonify(error="policy was fitted against a different version of this declaration"), 409
    conn = artifacts.connect()
    try:
        row = decide.import_policy(conn, policy, decl["question"])
    except (ValueError, KeyError) as e:
        return jsonify(error=str(e)), 409
    finally:
        conn.close()
    return jsonify(imported=row)


# --- RETRIEVAL-SPEC A/T (RETRIEVAL-BACKLOG.md A-1..A-3, T-1) ----------------
# Every change below is behind its own flag, default off. With all three env
# flags off and no `frames` field in the body, /retrieve's response is
# byte-identical to the pre-RETRIEVAL code (I-RS2; golden test in
# test_retrieve_units.py). None of them touches chunks / chunks_fts /
# chunks_vec / facts_fts -- read-only (I-RS1).

# ADR-RS1: BM25 gets a sanitised OR query, never raw user text.
RETRIEVE_BM25_SANITISE = os.environ.get("RETRIEVE_BM25_SANITISE", "0") not in ("0", "", None)
# ADR-RS3: scoped dense search is scoped in the query (brute-force cosine).
RETRIEVE_SCOPED_DENSE = os.environ.get("RETRIEVE_SCOPED_DENSE", "0") not in ("0", "", None)
# ADR-RS7: a model-typed near-miss source id resolves to the real one.
RETRIEVE_RESOLVE_SOURCE_IDS = os.environ.get("RETRIEVE_RESOLVE_SOURCE_IDS", "0") not in ("0", "", None)

# Generic English function words (I-RS5: no topic vocabulary). Identical to
# eval/retrieval/variants.py's STOP so the eval replica and server agree.
RETRIEVE_STOPWORDS = frozenset("""a an the and or of to in on for with is are was were be been do does did how what where
why when which who whom i my me we our you your it its this that these those can could should would will
here there have has had from by as at into using use like about if then so not no yes just also any some
all get got want need make way thing things please tell explain show between vs""".split())
_FTS_TOKEN_RE = re.compile(r"[a-z0-9]+")

# RS-1: BM25 OperationalErrors used to vanish silently. Counted (and logged)
# whether or not the sanitiser is on -- counting/logging never changes the
# response body.
RETRIEVE_STATS = {"bm25_errors": 0}
_RETRIEVE_STATS_LOCK = threading.Lock()


def fts_or(q):
    """ADR-RS1: lowercase [a-z0-9]+ tokens, minus stopwords and 1-char tokens,
    de-duplicated in first-seen order, each double-quoted (so FTS5 operators
    and column filters in user text are inert), joined with OR. Returns "" when
    nothing survives -- the caller then skips BM25 entirely."""
    toks = [t for t in _FTS_TOKEN_RE.findall((q or "").lower())
            if len(t) > 1 and t not in RETRIEVE_STOPWORDS]
    return " OR ".join(f'"{t}"' for t in dict.fromkeys(toks))


def _note_bm25_error(exc, match):
    with _RETRIEVE_STATS_LOCK:
        RETRIEVE_STATS["bm25_errors"] += 1
        count = RETRIEVE_STATS["bm25_errors"]
    app.logger.warning("retrieve: BM25 MATCH failed (%s) for %r; total=%d",
                       exc, match[:120], count)


def scoped_dense_rows(db, qv, sids, k=200):
    """ADR-RS3: exact cosine over every chunk of the scope. Returns
    [(rowid, 1 - cosine)] best-first, the (rowid, distance) shape rrf_fuse
    consumes. chunks_vec is read by rowid equality (vec0 v0.1.9 does not
    support `rowid IN (...)`); a scope is <= a few hundred rows, so this is
    a few ms. Ties keep chunk-id order (stable sort over an ORDER BY id)."""
    rowids = [r[0] for r in db.execute(
        f"SELECT id FROM chunks WHERE source_id IN ({','.join('?' * len(sids))}) ORDER BY id",
        list(sids))]
    q = np.asarray(qv, dtype=np.float32)
    qn = float(np.linalg.norm(q))
    scored = []
    for rowid in rowids:
        row = db.execute("SELECT embedding FROM chunks_vec WHERE rowid = ?", (rowid,)).fetchone()
        if not row:
            continue
        v = np.frombuffer(row[0], dtype=np.float32)
        denom = qn * float(np.linalg.norm(v))
        cos = float(np.dot(q, v)) / denom if denom else 0.0
        scored.append((rowid, 1.0 - cos))
    scored.sort(key=lambda t: t[1])
    return scored[:k]


def _edit_distance(a, b):
    """Plain Levenshtein (insert/delete/substitute, each cost 1)."""
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


SOURCE_ID_MAX_EDITS = 2        # RS-11: every observed typo is within 2
SOURCE_ID_MIN_SEPARATION = 5   # ADR-RS7: resolve only while real ids stay >= 5 apart
_SEPARATION_CACHE = {}         # frozenset(known ids) -> closest-pair distance


def min_source_id_separation(known_ids):
    """Closest pair of real ids, measured case-insensitively (the same metric
    the resolver matches with). None for < 2 ids. Cached per id set, so the
    check re-runs only when the corpus' id set changes (e.g. after ingest)."""
    key = frozenset(known_ids)
    if key not in _SEPARATION_CACHE:
        low = sorted({s.lower() for s in key})
        if len(low) < len(key):
            best = 0  # two real ids differing only in case
        elif len(low) < 2:
            best = None
        else:
            best = min(_edit_distance(a, b) for i, a in enumerate(low) for b in low[i + 1:])
        _SEPARATION_CACHE[key] = best
    return _SEPARATION_CACHE[key]


def source_id_resolution_safe(known_ids):
    sep = min_source_id_separation(known_ids)
    return sep is None or sep >= SOURCE_ID_MIN_SEPARATION


def nearest_unique_source_id(typed, known_ids, max_edits=SOURCE_ID_MAX_EDITS):
    """The single known id within `max_edits` of `typed` (case-insensitive),
    or None when there is no candidate or more than one."""
    t = typed.lower()
    cands = [k for k in known_ids if _edit_distance(t, k.lower()) <= max_edits]
    return cands[0] if len(cands) == 1 else None


def _known_source_ids():
    db = get_db()
    try:
        return [r[0] for r in db.execute("SELECT DISTINCT source_id FROM chunks")]
    finally:
        db.close()


def resolve_source_ids(sids, known_ids=None):
    """ADR-RS7 / T-1. Returns (resolved, scope_resolved, unknown):
    - resolved: the ids to query, order kept, de-duplicated -- each requested
      id that exists as-is, or its unique near-miss (<= 2 edits,
      case-insensitive);
    - scope_resolved: [{"from": typed, "to": real}, ...] for each near-miss;
    - unknown: typed ids with no unique match (dropped from the scope).
    Resolution is disabled (every non-exact id is unknown) when the closest
    pair of real ids is < SOURCE_ID_MIN_SEPARATION edits apart -- then a typo
    could be equally close to two real sources."""
    known = list(_known_source_ids() if known_ids is None else known_ids)
    known_set = set(known)
    safe = source_id_resolution_safe(known)
    resolved, scope_resolved, unknown = [], [], []
    for s in sids:
        if s in known_set:
            target = s
        else:
            target = nearest_unique_source_id(s, known) if safe else None
            if target is None:
                unknown.append(s)
                continue
            scope_resolved.append({"from": s, "to": target})
        if target not in resolved:
            resolved.append(target)
    return resolved, scope_resolved, unknown


def _boot_check_source_id_resolution():
    if not RETRIEVE_RESOLVE_SOURCE_IDS:
        return
    try:
        known = _known_source_ids()
    except sqlite3.Error as exc:
        app.logger.warning("retrieve: source-id boot check skipped (%s)", exc)
        return
    sep = min_source_id_separation(known)
    if source_id_resolution_safe(known):
        app.logger.info("retrieve: source-id resolution ON (%d ids, closest pair %s edits)",
                        len(known), sep)
    else:
        app.logger.warning("retrieve: source-id resolution DISABLED -- closest pair of real ids "
                           "is %s edits apart (< %d)", sep, SOURCE_ID_MIN_SEPARATION)


_boot_check_source_id_resolution()


@app.post("/retrieve")
def retrieve_endpoint():
    body = request.get_json(force=True, silent=True) or {}
    q = (body.get("q") or "").strip()
    if not q:
        return jsonify(query=q, results=[])
    # P11-3 (ADR-21): `source_ids` is additive; the scalar `source_id` is
    # retained for back-compat and treated as a set of 1. Explicitly passing
    # `source_ids: []` is a scoped-but-empty query (an all-plain/empty
    # folder) and MUST short-circuit to empty results here, before any of
    # the logic below, rather than fall through to `sids is None`'s
    # unscoped/corpus behavior -- that fallthrough is exactly the
    # scope-inversion leak ADR-21's F1-corollary names.
    raw_source_ids = body.get("source_ids")
    sid = body.get("source_id")
    if raw_source_ids is not None:
        sids = [s for s in raw_source_ids if s]
        if not sids:
            return jsonify(query=q, results=[])
    elif sid:
        sids = [sid]
    else:
        sids = None

    # T-1 / ADR-RS7 (flag RETRIEVE_RESOLVE_SOURCE_IDS): a model-typed id that
    # is a unique near-miss of a real one is resolved and reported; one with
    # no unique match is reported as unknown and dropped. If every requested
    # id is unknown the scope is empty -> results [] (never the corpus).
    extra = {}
    if RETRIEVE_RESOLVE_SOURCE_IDS and sids:
        sids, scope_resolved, unknown = resolve_source_ids(sids)
        if scope_resolved:
            extra["scope_resolved"] = scope_resolved
        if unknown:
            extra["unknown_source_ids"] = unknown
        if not sids:
            return jsonify(query=q, results=[], **extra)
    sids_set = set(sids) if sids else None

    n   = int(body.get("n", 5))
    # A-3 / ADR-RS4: `frames` (default true) -- false disables the scoped
    # visual quota below (Q&A turns don't want OCR frames crowding passages).
    want_frames = body.get("frames", True) is not False
    db  = get_db()
    qv  = model.encode(q).tolist()
    # Scoped to one or more sources, both candidate pools are widened to 200
    # so they can cover the scope's chunk sets. Only the BM25 arm is scoped in
    # SQL (the `AND source_id IN` below). The dense arm, unless
    # RETRIEVE_SCOPED_DENSE is on, is a corpus-wide top-200 KNN filtered to
    # the scope only AFTER fusion -- so a source whose chunks don't make the
    # corpus-wide top-200 can come back short or empty (RETRIEVAL-SPEC RS-2).
    # With the flag on, the dense arm is exact cosine over the scope's own
    # rowids (scoped_dense_rows). Corpus-wide queries are unchanged either way.
    match = fts_or(q) if RETRIEVE_BM25_SANITISE else q
    bm_sql = "SELECT rowid, rank FROM chunks_fts WHERE text MATCH ?"
    bm_params = [match]
    if sids:
        bm_sql += f" AND source_id IN ({','.join('?' * len(sids))})"
        bm_params.extend(sids)
    bm_sql += " ORDER BY rank LIMIT ?"
    bm_params.append(200 if sids else 20)
    if match:  # empty only when the sanitiser leaves no tokens: skip BM25
        try:
            bm = db.execute(bm_sql, bm_params).fetchall()
        except sqlite3.OperationalError as exc:
            _note_bm25_error(exc, match)
            bm = []
    else:
        bm = []
    vec_k = 200 if sids else 20
    if sids and RETRIEVE_SCOPED_DENSE:
        vec = scoped_dense_rows(db, qv, sids, k=vec_k)
    else:
        vec = db.execute("SELECT rowid, distance FROM chunks_vec "
                         "WHERE embedding MATCH ? AND k = ? ORDER BY distance",
                         (serialize_vec(qv), vec_k)).fetchall()
    ranked = []
    fuse_top_n = 200 if sids else max(n * 4, 20)
    for rowid in rrf_fuse(bm, vec, top_n=fuse_top_n):
        row = db.execute("SELECT source_id, timestamp, content_type, text, md_path, frame_path, "
                         "chunk_index FROM chunks WHERE id=?", (rowid,)).fetchone()
        if not row or (sids_set and row[0] not in sids_set):
            continue
        # chunk_index (row[6]) matches corrections below by the same stable
        # key facts_fts already uses, AND (P1-5, I-NC26) stays on the
        # response as the stable chunk key clients need for provenance,
        # block merge keys and write-back -- the sole addition AC-7 covers.
        # DE2E-E1 / ADR-26 (CKO_LOCATOR): md_path (row[4]) still fetched --
        # nothing else downstream in this function reads the row value, only
        # the response dict -- but it's added to the dict only when the flag
        # is off; when on, `locator` (source-type-neutral, CKO-SPEC.md §4.4 --
        # today's only source type's locator form is byte-identical to
        # `timestamp`) replaces it instead. Off path is byte-identical to
        # today.
        result = {"source_id": row[0], "timestamp": row[1],
                  "content_type": row[2], "text": row[3],
                  "frame_path": row[5], "chunk_index": row[6]}
        if CKO_LOCATOR:
            result["locator"] = row[1]
        else:
            result["md_path"] = row[4]
        ranked.append(result)

    if sids and want_frames:
        # Scoped query (one or more sources — "tell me about THIS video" or
        # a folder): guarantee its on-screen frames get represented. A
        # generic query like "summary and deep dive" ranks the narration
        # transcript above the terser visual descriptions, so a plain top-n
        # can return zero frames even when in-scope sources have them — the
        # caller (goclaw) then has no `frame:` line to embed and the answer
        # shows no images. Reserve up to half the slots for the highest-RRF
        # visual chunks, fill the rest from the top of the ranked list, then
        # restore RRF order for a coherent read. Corpus-wide queries (no
        # scope) are unchanged. This used to run only for a single `sid`
        # (F5) -- a folder set fell into the corpus branch below and lost
        # the frame guarantee; now any non-empty scope gets it. A caller
        # sending `frames: false` (A-3) opts out and gets the plain top-n.
        visual_idx = [i for i, r in enumerate(ranked) if r["frame_path"]]
        quota = min(len(visual_idx), max(1, n // 2))
        keep = set(visual_idx[:quota])
        for i in range(len(ranked)):
            if len(keep) >= n:
                break
            keep.add(i)
        results = [ranked[i] for i in sorted(keep)][:n]
    else:
        results = ranked[:n]

    # CKO Phase E / E3: overlay ACTIVE corrections onto each result's text,
    # response-only (I-CKO7/I-CKO8: chunks.text/BM25/dense/facts_fts are never
    # touched). The response shape is identical whether or not CKO_CORRECTIONS
    # is on except for the `corrected`/`corrections` fields this loop adds
    # ONLY to a result an active correction actually applied to (AC-9: never
    # presented as original extraction without attribution).
    # Corrections are loaded per DISTINCT source_id actually present in
    # `results` -- correct for both a single-video query (sid given) and a
    # corpus-wide query (sid absent, results may span many sources). Nested
    # by source_id so chunk_index cannot collide across two different
    # sources in the same corpus-wide response.
    corrections_by_source = {}
    if CKO_CORRECTIONS:
        for result_sid in {r["source_id"] for r in results}:
            corrections_by_source[result_sid] = _corrections_by_key(
                result_sid, lambda s=result_sid: _source_anchor_chunks(db, s))
    for r in results:
        # P1-5 (I-NC26, AC-7): chunk_index stays on the response now -- it is
        # no longer stripped after use for correction matching. Additive
        # only: still the same key, same position, just no longer popped.
        chunk_index = r.get("chunk_index")
        by_key = corrections_by_source.get(r["source_id"])
        if by_key:
            new_text, applied = _apply_corrections(
                r["content_type"], chunk_index, r["text"], by_key)
            if applied:
                r["text"] = new_text
                r["corrected"] = True
                r["corrections"] = applied

    # CKO C4/D1 / SPEC §4.3: Level 1a/1b facts are searched separately from
    # `results` and returned in their own key -- they must never displace a
    # transcript or visual chunk from the existing slot-reservation logic
    # above (do-not-modify boundary). Gated behind EITHER flag (a source can
    # have one on without the other) so a query with both off returns the
    # exact same JSON shape as pre-C4 (AC-6, I-CKO5).
    resp = {"query": q, "results": results}
    if CKO_LEVEL1A or CKO_LEVEL1B:
        fact_sql = ("SELECT value, field, source_id, content_type, chunk_index, "
                    "frame_path, evidence, extraction_method FROM facts_fts "
                    "WHERE facts_fts MATCH ?")
        fact_params = ['"' + q.replace('"', '""') + '"']
        if sids:
            fact_sql += f" AND source_id IN ({','.join('?' * len(sids))})"
            fact_params.extend(sids)
        fact_sql += " LIMIT 10"
        try:
            frows = db.execute(fact_sql, fact_params).fetchall()
        except sqlite3.OperationalError:
            frows = []
        resp["facts"] = [{"value": r[0], "field": r[1], "source_id": r[2],
                          "content_type": r[3], "chunk_index": r[4],
                          "frame_path": r[5], "evidence": r[6],
                          "extraction_method": r[7]} for r in frows]
    resp.update(extra)  # T-1: scope_resolved / unknown_source_ids, only when set
    db.close()
    return jsonify(**resp)


def _ts_seconds(ts):
    """'[mm:ss]' -> int seconds for timeline ordering; unparseable sorts last.
    Handles unbounded minutes (a 90-min video yields '[90:12]'), unlike
    TS_RETRIEVAL_RE which caps minutes at two digits.

    IV2-0-1: thin wrapper over locator.parse("youtube_video", ...) --
    verified byte-identical against every one of the 1572 distinct
    `chunks.timestamp` values in the live corpus before this wrapper
    existed (locator.py's module docstring), so this function's return
    value is unchanged for any real input. No production call site invokes
    it anymore: /digest's sort now calls locator.sort_key(source_type)
    directly, since it must order by whichever locator form the source
    actually has, not just youtube_video's. Retained as a standalone,
    separately-unit-tested pure function (AC-2's regression-coverage
    requirement, and its historical name referenced elsewhere in the
    docs/comments).

    One narrowing on a synthetic (never-real) input: this used a
    non-anchored re.match before IV2-0-1 and silently tolerated trailing
    garbage ("[12:34]junk" -> 754); locator.py's grammar rejects it (matches
    _digest_secs, which already did). Safe only because this function has
    zero production callers left -- see TimestampParserConsistencyTests."""
    parsed = locator.parse("youtube_video", ts)
    return parsed[0] * 60 + parsed[1] if parsed is not None else locator.SENTINEL_LAST


# P2-1 (NITRO-CKO-BACKLOG.md, I-NC4, I-NC5, I-NC30): port of
# GC/tools/digest.sh's windowing (155 lines of jq), byte-for-byte for the
# "placed" case -- Q-6 resolved this to media-worker (NITRO-CKO-SPEC.md),
# so the ported windowing has exactly one home. digest.sh itself is
# UNTOUCHED and stays the reference until the fallback is frozen (P2-1's own
# do-not-modify boundary); it keeps computing its own rendering in bash and
# never reads the "windowed" field this adds to /digest's response.
#
# ONE deliberate departure from digest.sh (I-NC30/F-16): digest.sh's window
# filter requires a parseable timestamp, so a chunk whose locator doesn't
# parse appears in NO window and is silently dropped -- the exact failure
# class windowing was built to prevent. This port instead renders every such
# chunk in an explicit terminal "unplaced" section, so
# placed + unplaced == n_chunks always (AC-22). For every source in the
# current corpus every chunk has a parseable timestamp, so this section is
# always empty today and never perturbs byte parity with digest.sh (AC-39).
_CAPTION_HEADING_RE = re.compile(r"^#[^\n]*\n\n")
_CAPTION_TS_RE = re.compile(r"^\[[0-9]+:[0-9]{2}\][ ]*")


def _digest_secs(ts):
    """Port of digest.sh's `secs` (AC-39's byte-parity target).

    IV2-0-1: thin wrapper over locator.parse("youtube_video", ...) -- the
    grammar locator._parse_mmss implements IS this function's original
    body, moved verbatim; verified byte-identical against every one of the
    1572 distinct `chunks.timestamp` values in the live corpus before this
    wrapper existed, so AC-39's byte-parity commitment with digest.sh is
    unaffected. The one addition (ss<60) matches what the live corpus
    already satisfies universally -- see locator.py's module docstring."""
    parsed = locator.parse("youtube_video", ts)
    return parsed[0] * 60 + parsed[1] if parsed is not None else None


def _digest_fmt(total_seconds):
    """Port of digest.sh's `fmt`: seconds -> '[mm:ss]', mm never truncated."""
    t = total_seconds or 0
    return f"[{str(t // 60).zfill(2)}:{str(t % 60).zfill(2)}]"


def _digest_tshow(ts):
    """Port of digest.sh's `tshow`: normalize a chunk timestamp for display,
    '[--:--]' when absent."""
    s = ts if ts is not None else "--:--"
    if s.startswith("["):
        s = s[1:]
    if s.endswith("]"):
        s = s[:-1]
    return f"[{s}]"


def _strip_one_leading_slash(s):
    """Port of jq's ltrimstr('/'): strips at most ONE leading slash, unlike
    Python's str.lstrip which would strip every leading slash."""
    return s[1:] if s.startswith("/") else s


def _caption_body(text):
    """Port of digest.sh's `caption_body`: strips the entry heading line and
    a leading '[mm:ss] ' timestamp, so the Jaccard similarity measure runs on
    caption text only (matching VR-B1's measurement basis)."""
    text = text or ""
    text = _CAPTION_HEADING_RE.sub("", text, count=1)
    text = _CAPTION_TS_RE.sub("", text, count=1)
    return text


def _jaccard_similarity(a: set, b: set) -> float:
    union = a | b
    if not union:
        return 1.0
    return len(a & b) / len(union)


def _digest_tokens(text):
    return set(_VISUAL_TOKEN_RE.findall(_caption_body(text).lower()))


def _group_visual(window_chunks, threshold=0.55):
    """Port of digest.sh's `group_visual`: groups consecutive VISUAL chunks
    within one window into runs by caption-token Jaccard similarity >=
    threshold; a transcript chunk is always its own singleton group. Never
    reorders, never looks outside the given window."""
    groups = []
    cur = None
    curtok = None
    for item in window_chunks:
        if item.get("content_type") != "visual":
            if cur is not None:
                groups.append(cur)
            groups.append([item])
            cur = None
            curtok = None
        elif cur is None:
            cur = [item]
            curtok = _digest_tokens(item.get("text"))
        else:
            tk = _digest_tokens(item.get("text"))
            if _jaccard_similarity(curtok, tk) >= threshold:
                cur.append(item)
            else:
                groups.append(cur)
                cur = [item]
                curtok = tk
    if cur is not None:
        groups.append(cur)
    return groups


def _digest_corrected_line(chunk):
    """Port of digest.sh's `corrected_line`."""
    if not chunk.get("corrected"):
        return ""
    parts = [f"\"{c.get('original_text')}\" -> \"{c.get('corrected_text')}\" "
            f"(reason: {c.get('reason')})" for c in chunk.get("corrections") or []]
    return "\ncorrected: " + "; ".join(parts)


def _render_digest_item(item):
    """Port of digest.sh's `render_flat` (single item) / the singleton branch
    of `render_group`."""
    line = (f"{_digest_tshow(item.get('timestamp'))} ({item.get('content_type')}) "
            f"{item.get('text')}")
    fp = item.get("frame_path")
    if fp:
        line += f"\nframe: /{_strip_one_leading_slash(fp)}"
    line += _digest_corrected_line(item)
    line += "\n---"
    return line


def _render_digest_group(group):
    """Port of digest.sh's `render_group`."""
    if len(group) <= 1:
        return _render_digest_item(group[0])
    ts0, ts1, n = group[0].get("timestamp"), group[-1].get("timestamp"), len(group)
    rep = group[0].get("text")
    fp = next((g.get("frame_path") for g in group if g.get("frame_path")), None)
    line = (f"{_digest_tshow(ts0)}–{_digest_tshow(ts1)} "
            f"(visual, collapsed {n} frames) {rep}")
    if fp:
        line += f"\nframe: /{_strip_one_leading_slash(fp)}"
    line += _digest_corrected_line(group[0])
    line += "\n---"
    return line


def render_windowed_digest(chunks, window_sec=180, collapse=False):
    """Port of digest.sh's main jq program. `chunks` is /digest's own chunk
    list (same dicts, unmodified). Returns the full rendered text,
    byte-identical to digest.sh's output for a source where every chunk has
    a parseable timestamp (true of the whole corpus today) -- plus an
    explicit unplaced section digest.sh does not have (I-NC30)."""
    placed, unplaced = [], []
    for c in chunks:
        (placed if _digest_secs(c.get("timestamp")) is not None else unplaced).append(c)

    parsed_secs = [_digest_secs(c.get("timestamp")) for c in placed]
    maxsec = max(parsed_secs) if parsed_secs else 0
    nwin = (maxsec // window_sec) + 1
    ntot = len(chunks)

    values = [
        f"=== WHOLE-VIDEO DIGEST — {ntot} chunks, span {_digest_fmt(0)}–"
        f"{_digest_fmt(maxsec)}, {nwin} window(s) of {window_sec}s ===",
        "Write ONE section per window below, in timeline order. Every window "
        "must appear in your answer; do not skip or merge the middle windows.",
        "",
    ]
    for w in range(nwin):
        lo, hi = w * window_sec, (w + 1) * window_sec
        win = [c for c in placed if lo <= _digest_secs(c.get("timestamp")) < hi]
        values.append(f"=== WINDOW {w + 1}/{nwin} — {_digest_fmt(lo)}–"
                      f"{_digest_fmt(hi)} ===")
        if not win:
            values.append("(no indexed content in this window — say so "
                          "briefly; do not invent content for it)")
        elif collapse:
            for group in _group_visual(win, 0.55):
                values.append(_render_digest_group(group))
        else:
            for item in win:
                values.append(_render_digest_item(item))
        values.append("")

    if unplaced:
        values.append(f"=== UNPLACED — {len(unplaced)} chunk(s) with no "
                      f"parseable timestamp (I-NC30: never dropped) ===")
        for item in unplaced:
            values.append(_render_digest_item(item))
        values.append("")

    return "\n".join(values) + "\n"


def _render_unwindowed_item(item):
    """IV2-0-1 sibling of _render_digest_item, for a source_type outside
    locator.uses_minute_windowing. Does not call _digest_tshow: that
    function's bracket-wrap is a [mm:ss]-specific display convention
    (digest.sh's `tshow`), and forcing e.g. an article's `§Intro#2` locator
    through it would render the nonsensical `[§Intro#2]`. Shows the raw
    locator string as-is instead."""
    loc = item.get("locator") or item.get("timestamp") or "(no locator)"
    line = f"{loc} ({item.get('content_type')}) {item.get('text')}"
    fp = item.get("frame_path")
    if fp:
        line += f"\nframe: /{_strip_one_leading_slash(fp)}"
    line += _digest_corrected_line(item)
    line += "\n---"
    return line


def render_unwindowed_digest(chunks):
    """INGESTION-V2-SPEC.md §3.2 Stage-1 fallback: for a source_type whose
    locator is not minute-windowable (locator.uses_minute_windowing is
    False), the digest is every chunk in locator sort order with no window
    buckets -- there is no minute axis to bucket against. `chunks` is
    already locator-sorted by digest_endpoint's own ordering (IV2-0-1), so
    this only renders; it never re-sorts.

    No real non-youtube_video/course_recording source exists in the corpus
    yet (INGESTION-V2-BACKLOG.md IV2-0-1's own scope note), so this path is
    exercised only by synthetic unit-test fixtures until a later phase
    lands a real second source_type; it is otherwise dead code on today's
    corpus, by construction (uses_minute_windowing is true for every real
    row today)."""
    ntot = len(chunks)
    values = [f"=== DIGEST — {ntot} chunk(s), locator order "
              f"(no minute windowing for this source type) ===", ""]
    if not chunks:
        values.append("(no indexed content for this source)")
    else:
        for item in chunks:
            values.append(_render_unwindowed_item(item))
    return "\n".join(values) + "\n"


@app.post("/digest")
def digest_endpoint():
    """Whole-video read path (Option 1). Unlike /retrieve's top-k relevance slice,
    this returns EVERY chunk for one source in timeline order — transcript and visual
    interleaved by timestamp — so a summary/deep-dive is synthesized from the entire
    video, not a fragment. No embedding, BM25, or RRF: a deterministic ordered scan.
    A single video (~25 chunks / ~8K tokens here) fits Gemma's 32K context with room
    to spare; callers must not use this for pinpoint Q&A (that is /retrieve's job)."""
    body = request.get_json(force=True, silent=True) or {}
    sid = (body.get("source_id") or "").strip()
    if not sid:
        return jsonify(source_id=sid, chunks=[])
    db = get_db()
    rows = db.execute(
        "SELECT timestamp, content_type, text, frame_path, chunk_index, "
        "source_type FROM chunks WHERE source_id=?", (sid,)).fetchall()
    db.close()
    # IV2-0-1 (INGESTION-V2-SPEC.md §3.2): a source's rows all share one
    # source_type (set once at index time, per row -- see index_source).
    # Default to youtube_video for an empty/unknown sid so the pre-IV2-0-1
    # windowed path (today's only real case) is unaffected when no rows are
    # found -- byte-identical to prior behavior for that case.
    effective_source_type = rows[0][5] if rows else "youtube_video"
    # Timeline order; ties (same locator, or unplaceable) fall back to
    # chunk_index so a source's transcript and visual streams interleave
    # coherently and deterministically. Routed through locator.sort_key so a
    # non-mm:ss source_type orders by its own ladder form (CKO-SPEC.md §4.4)
    # rather than being coerced through the mm:ss grammar -- verified
    # byte-identical to the prior _ts_seconds-only sort for every value in
    # the live corpus (IV2-0-1; youtube_video is the only source_type any
    # real row has, so this is the only path actually exercised today).
    rows = sorted(rows, key=lambda r: (
        locator.sort_key(effective_source_type)(r[0]), r[1], r[4]))

    # CKO Phase E / E3: same overlay as /retrieve, applied to /digest's chunk
    # list. chunk_index (r[4]) is used for correction matching here too,
    # exactly like /retrieve, AND (P1-5, I-NC26) is now included in the chunk
    # dict itself -- the sole addition; window segmentation, ordering, and
    # everything else about the chunk dict's shape are untouched (do-not-
    # modify boundary: "ordering, ranking, slot reservation, and window
    # segmentation are untouched").
    by_key = {}
    if CKO_CORRECTIONS:
        # rows are (timestamp, content_type, text, frame_path, chunk_index,
        # source_type): the whole source is already here, so anchors cost no
        # extra query.
        by_key = _corrections_by_key(sid, lambda: _anchor_chunks(
            [(r[0], r[1], r[2], r[4], r[5]) for r in rows]))

    chunks = []
    for r in rows:
        chunk = {"timestamp": r[0], "content_type": r[1], "text": r[2],
                 "frame_path": r[3], "chunk_index": r[4]}
        # DE2E-E1 / ADR-26 (CKO_LOCATOR): additive `locator` field, same
        # value as `timestamp` (CKO-SPEC.md §4.4 -- today's only source
        # type's locator form is identical to timestamp). No md_path here to
        # remove: it was never part of /digest's chunk shape. Off path is
        # byte-identical to today.
        if CKO_LOCATOR:
            chunk["locator"] = r[0]
        if by_key:
            new_text, applied = _apply_corrections(r[1], r[4], chunk["text"], by_key)
            if applied:
                chunk["text"] = new_text
                chunk["corrected"] = True
                chunk["corrections"] = applied
        chunks.append(chunk)
    resp = {"source_id": sid, "chunks": chunks, "n_chunks": len(chunks)}
    if DIGEST_WINDOWED:
        # IV2-0-1: the historical minute-based windowing renderer is
        # meaningful only for a source_type whose locator IS minute-based
        # (CKO-SPEC.md §4.4 -- youtube_video and course_recording share that
        # form); every other source_type falls back to a plain locator-sort
        # rendering with no window buckets (INGESTION-V2-SPEC.md §3.2's
        # Stage-1 minimum-viable behavior). No real non-mm:ss source exists
        # in the corpus yet, so only the first branch is exercised against
        # real data today; the second is covered by synthetic unit tests
        # ahead of a later phase landing a real second source_type.
        if locator.uses_minute_windowing(effective_source_type):
            resp["windowed"] = render_windowed_digest(
                chunks, window_sec=DIGEST_WINDOW_SEC, collapse=DIGEST_COLLAPSE_VISUAL)
        else:
            resp["windowed"] = render_unwindowed_digest(chunks)
    return jsonify(**resp)


REQ_TS_RE = re.compile(r"^\[?(\d+):(\d{2})\]?$")
REINSPECT_PROMPT_TEMPLATE = (
    "Answer this question about what is visible in the frame: {question}\n"
    "If the frame does not show anything relevant to the question, reply with "
    "exactly: NO_CONTENT")


def parse_ts_seconds(ts):
    """Parse '[mm:ss]' or 'mm:ss' into total seconds, or None if malformed.

    IV2-0-1: deliberately NOT routed through locator.py, unlike _ts_seconds
    and _digest_secs. This is the /reinspect and /correct HTTP-boundary
    validator, and REQ_TS_RE is strictly narrower than locator.py's lenient
    internal-ordering grammar in two ways that matter for external input:
    it requires ss to be EXACTLY two digits (locator.parse accepts any
    width, e.g. "12:5"), and it is fully anchored (^...$, no trailing
    garbage, e.g. "12:34]junk" is rejected here but locator's historical
    _ts_seconds sibling would have matched its prefix). Routing this
    function through the lenient core would silently WIDEN what /reinspect
    and /correct accept as a valid timestamp from a client -- a real
    behavior change at an HTTP boundary, not an internal refactor. Every
    real chunks.timestamp value already satisfies this stricter grammar too
    (IV2-0-1's live-corpus check), so this divergence only matters for
    external input, never for DB-sourced values."""
    if not ts:
        return None
    m = REQ_TS_RE.match(ts.strip())
    if not m:
        return None
    mm, ss = int(m.group(1)), int(m.group(2))
    if ss >= 60:
        return None
    return mm * 60 + ss


def _ask_frame(port, frame_abs_path, question):
    with open(frame_abs_path, "rb") as fh:
        b64 = base64.b64encode(fh.read()).decode()
    payload = {"model": "smolvlm2", "max_tokens": 256, **smolvlm_sampling(),
        "messages": [{"role": "user", "content": [
            {"type": "image_url",
             "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
            {"type": "text", "text": REINSPECT_PROMPT_TEMPLATE.format(question=question)}]}]}
    r = requests.post(f"http://127.0.0.1:{port}/v1/chat/completions",
                      json=payload, timeout=120)
    r.raise_for_status()
    return (r.json()["choices"][0]["message"]["content"] or "").strip()


@app.post("/reinspect")
def reinspect():
    body = request.get_json(force=True, silent=True) or {}
    source_id = (body.get("source_id") or "").strip()
    timestamp = (body.get("timestamp") or "").strip()
    question  = (body.get("question") or "").strip()

    if not source_id or not timestamp or not question:
        return jsonify(status="bad_request", frame_path=None,
                       answer="source_id, timestamp, and question are all required"), 400

    req_sec = parse_ts_seconds(timestamp)
    if req_sec is None:
        return jsonify(status="bad_request", frame_path=None,
                       answer=f"malformed timestamp: {timestamp!r} "
                               "(expected [mm:ss] or mm:ss)"), 400

    if not smolvlm_gguf_present():
        return jsonify(status="unavailable", frame_path=None,
                       answer="visual model unavailable"), 503

    window = int(os.environ.get("REINSPECT_WINDOW_SEC", "60"))
    max_frames = int(os.environ.get("REINSPECT_MAX_FRAMES", "3"))

    os.makedirs(SPOOL_DIR, exist_ok=True)
    lock = open(LOCK_PATH, "w")
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return jsonify(status="busy", frame_path=None,
                           answer="visual system busy (ingest in progress)"), 423

        db = get_db()
        rows = db.execute(
            "SELECT timestamp, frame_path FROM chunks WHERE source_id=? "
            "AND content_type='visual' AND frame_path IS NOT NULL", (source_id,)
        ).fetchall()
        db.close()

        candidates = []
        for ts, frame_path in rows:
            sec = parse_ts_seconds(ts)
            if sec is None:
                continue
            delta = abs(sec - req_sec)
            if delta <= window:
                candidates.append((delta, sec, frame_path))
        candidates.sort(key=lambda c: (c[0], c[1]))
        candidates = candidates[:max_frames]

        app.logger.info("reinspect %s @%s: %d candidate(s) in window",
                        source_id, timestamp, len(candidates))

        if not candidates:
            return jsonify(status="no_candidate", frame_path=None,
                           answer="no frame near that timestamp"), 200

        with smolvlm_server() as port:
            for _, _, frame_path in candidates:
                frame_abs = os.path.join(MEMORY_ROOT, frame_path)
                try:
                    answer = _ask_frame(port, frame_abs, question)
                except Exception as e:
                    app.logger.warning("reinspect ask failed for %s: %s", frame_path, e)
                    continue
                if answer and not NO_CONTENT_RE.match(answer):
                    app.logger.info("reinspect %s: answered from %s",
                                    source_id, frame_path)
                    return jsonify(status="ok", frame_path=frame_path,
                                   answer=answer), 200

            nearest_frame_path = candidates[0][2]
            app.logger.info("reinspect %s: no candidate qualified, "
                            "falling back to nearest %s", source_id, nearest_frame_path)
            return jsonify(status="ok", frame_path=nearest_frame_path,
                           answer="No specific information found in the frame "
                                  "near that timestamp."), 200
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()


def _write_correction_record(source_id, content_type, chunk_index, original_text,
                              corrected_text, reason, status, version=None, author=None,
                              promoted_from=None):
    """CKO Phase E / E2: append one correction record, atomically. Mirrors
    goclaw/tools/_write_correction.sh's exact JSON schema and append-without-
    rewrite semantics (E1) -- reimplemented here in Python because /correct
    runs in media-worker, a different container from the one E1's bash script
    is baked into; both write the same shared-volume path
    (${ENTRIES}/${source_id}-corrections.json), so the schema, not the
    script, is the contract between them (I-CKO2, I-CKO8: never chunks.id,
    original_text always retained verbatim).

    version/author (request 1, oracle correction pipeline): optional
    provenance tags for WHO/WHICH-RUN authored this record -- e.g. an
    external oracle pass tags every record it writes with the same version
    string, making that pass a diffable, attributable checkpoint without any
    chunk ever being copied or rewritten (the checkpoint IS the set of
    correction records, not a new file). Omitted entirely when not given, so
    a record written by the chat-facing /correct flow (goclaw's
    correction.sh, which never sends these) has the exact pre-existing shape
    -- no empty/null version or author key added where none existed before.

    promoted_from (P4-5, ADR-5, §6.5): set ONLY on a record written by
    /correct/promote -- the `created` timestamp of the proposed record this
    one supersedes, the citation §6.5's "Effect" clause requires. There is no
    record id in this schema, so (source_id, content_type, chunk_index,
    created) is the natural key a reader would use to find the record this
    cites; `created` is included here as a self-contained pointer rather
    than making a reader reconstruct the rest from context. The proposed
    record itself is never touched (ADR-5: promotion appends, never rewrites
    history) -- this field lives only on the NEW active record.

    P4-1 (I-NC27, AC-25): the read-modify-write is wrapped in an exclusive
    flock, held across read, merge AND the rename -- not just the write --
    because the race is "two writers both read the old file before either
    renames", and releasing the lock before the rename would still let that
    interleaving happen. The atomic-rename idiom itself is unchanged (still
    the only thing that makes a torn read impossible); the lock's only job
    is to stop a second read from starting before the first writer's
    rename lands. Per-source, not global: EV/oracle/run_playlist.py writes
    many sources concurrently by design (AC-28-style), and a single global
    lock would serialize all of them for no reason -- only writers touching
    the SAME source's file can conflict. Lock file lives on the shared
    goclaw-memory volume (not /spool, which is media-worker-only) because
    flock() only excludes other processes locking the SAME path, and
    _write_correction.sh (goclaw container) must contend for that exact
    path for this to work cross-container, which is what AC-25 tests."""
    path = f"{ENTRIES}/{source_id}-corrections.json"
    lock_path = f"{ENTRIES}/.{source_id}-corrections.lock"
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            existing = []
            if os.path.exists(path):
                try:
                    with open(path, encoding="utf-8") as fh:
                        existing = json.load(fh).get("records") or []
                except (OSError, ValueError):
                    existing = []
            record = {
                "source_id": source_id,
                "content_type": content_type,
                "chunk_index": chunk_index,
                "original_text": original_text,
                "corrected_text": corrected_text,
                "reason": reason,
                "status": status,
                "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            if version:
                record["version"] = version
            if author:
                record["author"] = author
            if promoted_from:
                record["promoted_from"] = promoted_from
            payload = {"source_id": source_id, "records": existing + [record]}
            fd, tmp_path = tempfile.mkstemp(dir=ENTRIES, prefix=f".stage-corr-{source_id}-")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh)
                # tempfile.mkstemp defaults to 0600 (this process runs as root in the
                # media-worker container); the goclaw container's _write_correction.sh
                # runs as uid 1000 and needs to read (and, on append, atomically
                # replace) this same shared-volume file. 0644 matches the house
                # convention every other cross-container JSON artifact already uses
                # (sidecar.json, manifest.json are written 0644 by goclaw's uid 1000;
                # retrieval.db is written 0644 by this same root process's sqlite3
                # driver, whose default create mode is not 0600). Without this, a
                # correction written here would be silently invisible to the sibling
                # writer, which degrades a read failure to an empty list and would
                # overwrite -- not merely fail to see -- these records on next append.
                os.chmod(tmp_path, 0o644)
                os.replace(tmp_path, path)
            except Exception:
                os.unlink(tmp_path) if os.path.exists(tmp_path) else None
                raise
            return len(payload["records"])
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


@app.post("/correct")
def correct():
    """CKO Phase E / E2: resolve a correction submission to a stable chunk key
    by SNAPSHOT first (original_text must literally occur in the chunk text),
    disambiguating by locator only when the snapshot alone is not unique --
    never the reverse. This makes the fuzzy transcript-locator problem
    (a chunk's stored `timestamp` is only its FIRST [mm:ss], not its span)
    non-load-bearing (FINDINGS.md, eval/runs/e-sim). No read-path change --
    write only (I-CKO1, I-CKO8: the original entry/chunk is never touched).

    Status-code convention (mixed, deliberately, per SPEC §6.4 item 1 --
    documented here rather than left for a client to discover): almost every
    outcome is `200` with a `status` field in the JSON body (`ok`,
    `snapshot_not_found`, `ambiguous_unresolvable`), because most of these
    are "the request was well-formed but the correction doesn't apply"
    rather than a caller error. `400` is a genuine bad request (missing
    field, invalid content_type/status, or a user:*-authored `active`
    attempt). `412` (P4-4, I-NC20/I-NC21 clause 1) is a real HTTP
    precondition failure: an `If-Match` ETag that no longer matches the
    source. `500` is a write failure after everything else validated."""
    body = request.get_json(force=True, silent=True) or {}
    source_id = (body.get("source_id") or "").strip()
    content_type = (body.get("content_type") or "").strip()
    locator = (body.get("locator") or "").strip()
    original_text = body.get("original_text") or ""
    corrected_text = body.get("corrected_text") or ""
    reason = (body.get("reason") or "").strip()
    # request 1 (oracle pipeline): optional, additive overrides. Every existing
    # caller (goclaw's correction.sh) never sends these three keys, so
    # body.get(...) is None -> "" -> falsy -> status_override empty -> the
    # pre-existing heuristic below is reached exactly as before this change;
    # version/author are passed through as None to _write_correction_record,
    # which omits them from the record entirely in that case (I-CKO8: no
    # prior caller's record shape changes).
    status_override = (body.get("status") or "").strip()
    version = (body.get("version") or "").strip() or None
    author = (body.get("author") or "").strip() or None

    if not source_id or not content_type or not original_text or not corrected_text or not reason:
        return jsonify(status="bad_request", chunk_index=None,
                       answer="source_id, content_type, original_text, corrected_text, "
                              "and reason are all required"), 400
    if content_type not in ("transcript", "visual"):
        return jsonify(status="bad_request", chunk_index=None,
                       answer=f"content_type must be 'transcript' or 'visual', "
                              f"got {content_type!r}"), 400
    if status_override and status_override not in ("active", "proposed"):
        return jsonify(status="bad_request", chunk_index=None,
                       answer=f"status, if given, must be 'active' or 'proposed', "
                              f"got {status_override!r}"), 400
    # P4-2 (I-NC14, I-NC28, AC-26): a user-authored write-back can never reach
    # `active`, and this is the enforcement point -- not the caller. An
    # author matching `user:*` requesting `active` explicitly is rejected;
    # requesting `proposed` or omitting status is fine (it was already
    # heading to `proposed` -- see the forced override below -- so this
    # branch only exists to reject the one combination that isn't already
    # equivalent to a no-op). Checked before the DB snapshot lookup so a
    # rejected request costs nothing. Do-not-modify per the SPEC: this must
    # not touch the substring-vs-whole-chunk heuristic for non-`user:*`
    # authors (oracle callers) -- it is a separate branch, not a change to
    # that one.
    is_user_authored = _is_user_authored(author)
    if is_user_authored and status_override == "active":
        return jsonify(status="bad_request", chunk_index=None,
                       answer="a user-authored correction can never be submitted "
                              "as 'active' -- it is always recorded as 'proposed'"), 400

    db = get_db()
    rows = db.execute(
        "SELECT chunk_index, text, timestamp FROM chunks WHERE source_id=? AND content_type=?",
        (source_id, content_type)).fetchall()
    db.close()

    candidates = [(idx, text, ts) for idx, text, ts in rows if original_text in (text or "")]

    if not candidates:
        return jsonify(status="snapshot_not_found", chunk_index=None,
                       answer="original_text was not found in any chunk of that "
                              "source_id/content_type"), 200

    if len(candidates) > 1:
        req_sec = parse_ts_seconds(locator) if locator else None
        if req_sec is None:
            return jsonify(
                status="ambiguous_unresolvable", chunk_index=None,
                answer=f"original_text matches {len(candidates)} chunks and no usable "
                       f"locator was given to disambiguate"), 200
        scored = []
        for idx, text, ts in candidates:
            sec = parse_ts_seconds(ts)
            if sec is not None:
                scored.append((abs(sec - req_sec), idx, text))
        scored.sort(key=lambda s: s[0])
        if not scored or (len(scored) > 1 and scored[0][0] == scored[1][0]):
            return jsonify(
                status="ambiguous_unresolvable", chunk_index=None,
                answer=f"original_text matches {len(candidates)} chunks and the locator "
                       f"does not separate them"), 200
        chunk_index, chunk_text = scored[0][1], scored[0][2]
    else:
        chunk_index, chunk_text, _ = candidates[0]

    # P4-2: user-authored records never reach the substring-vs-whole-chunk
    # heuristic at all -- forced 'proposed' regardless of status_override
    # (the 400 above already rejected the only case where that would silently
    # discard the caller's explicit intent). Every other author -- None
    # (goclaw's correction.sh, unauthenticated chat write-back) or an oracle
    # version string -- reaches the exact pre-existing line, unchanged.
    if is_user_authored:
        correction_status = "proposed"
    else:
        correction_status = status_override or (
            "proposed" if original_text.strip() == (chunk_text or "").strip() else "active")

    # P4-4 (I-NC20, I-NC21 clause 1): optimistic concurrency, opt-in. A caller
    # that sends no `If-Match` gets exactly today's behavior -- this is the
    # do-not-modify boundary, so existing callers (goclaw's correction.sh,
    # EV/oracle/apply_corrections.py) are unaffected without a flag. A caller
    # that DOES send one is asserting "I read the source at this ETag"; if the
    # source (manifest, corrections file, sidecar, or projection generation --
    # source_etag's own inputs, P1-6) has moved since, the write is rejected
    # rather than blindly landing on top of whatever changed. Recomputed here,
    # not reused from the snapshot lookup above, because the ETag must reflect
    # state as of THIS moment, immediately before the write it is guarding --
    # the whole point of a precondition check is to close the gap between
    # "I read the resource" and "I'm about to write it". Same exact-string
    # comparison convention as GET /source/{sid}'s own If-None-Match check;
    # no comma-list or weak-tag parsing exists there either.
    if_match = request.headers.get("If-Match")
    if if_match is not None:
        etag_db = get_db()
        current_etag = source_etag(source_id, etag_db)
        etag_db.close()
        if if_match != current_etag:
            return jsonify(status="precondition_failed", chunk_index=chunk_index,
                           answer="the source has changed since this ETag was read; "
                                  "re-fetch GET /source/{source_id} and retry"), 412

    try:
        _write_correction_record(source_id, content_type, chunk_index, original_text,
                                 corrected_text, reason, correction_status,
                                 version=version, author=author)
    except Exception as e:
        app.logger.warning("correction write failed for %s: %s", source_id, e)
        return jsonify(status="write_failed", chunk_index=chunk_index,
                       answer=f"failed to write correction: {e}"), 500

    return jsonify(status="ok", chunk_index=chunk_index, correction_status=correction_status,
                   answer=f"correction recorded for chunk {chunk_index} "
                          f"(status={correction_status})"), 200


@app.get("/correct/<sid>")
def get_corrections(sid):
    """P4-5: read-only, added so eval/oracle/aggregate_audit.py (a host-side
    script with no filesystem path into the goclaw-memory volume -- it is a
    named Docker volume, reached only from inside a container) can see
    EXISTING records, including `proposed` ones, to find promotion
    candidates (F-7: today it never reads this file at all). Raw records,
    not the count-only shape _corrections_summary gives GET /source/{sid} --
    a promotion candidate needs each record's chunk_index and original/
    corrected text, not just how many there are."""
    return jsonify(source_id=sid, records=corrections_for_source(sid))


@app.get("/correct/<sid>/resolution")
def get_correction_resolution(sid):
    """CKO_CORRECTION_ANCHORS: read-only report of where every ACTIVE
    correction lands against the source's chunks as they are now --
    in_place / moved / not_needed / detached(reason) / unanchored. This is the
    review list that replaces silent detachment. Computed whether or not the
    flag is on, so an operator can preview the effect before enabling it;
    `anchors_enabled` says whether reads are actually using it."""
    db = get_db()
    try:
        chunks = _source_anchor_chunks(db, sid)
    finally:
        db.close()
    anchors = anchors_for_source(sid)
    _, report = correction_anchors.resolve(corrections_for_source(sid), chunks, anchors)
    return jsonify(source_id=sid, anchors_enabled=CKO_CORRECTION_ANCHORS,
                   anchored=len(anchors), summary=correction_anchors.summarize(report),
                   records=report)


@app.post("/correct/promote")
def promote_correction():
    """P4-5 (I-NC22, ADR-5, §6.5): the promotion mechanism -- explicit
    machinery, not a side effect of anything else (F-7). Trusts the caller's
    declared tier/version as the "oracle evidence" §6.5 requires as input;
    this endpoint does not itself run or re-derive agreement -- that stays
    the audit aggregator's job (do-not-modify: its gating, including
    MIN_SURVIVE, is reused unchanged), matching the same trust model
    /correct already uses for a caller-declared `author`/`version`."""
    body = request.get_json(force=True, silent=True) or {}
    source_id = (body.get("source_id") or "").strip()
    content_type = (body.get("content_type") or "").strip()
    chunk_index = body.get("chunk_index")
    original_text = body.get("original_text") or ""
    corrected_text = body.get("corrected_text") or ""
    tier = (body.get("tier") or "").strip()
    version = (body.get("version") or "").strip()
    reason = (body.get("reason") or "").strip()

    if (not source_id or not content_type or chunk_index is None
            or not original_text or not corrected_text or not version):
        return jsonify(status="bad_request", chunk_index=None,
                       answer="source_id, content_type, chunk_index, original_text, "
                              "corrected_text, and version are all required"), 400
    if content_type not in ("transcript", "visual"):
        return jsonify(status="bad_request", chunk_index=None,
                       answer=f"content_type must be 'transcript' or 'visual', "
                              f"got {content_type!r}"), 400
    if isinstance(chunk_index, bool) or not isinstance(chunk_index, int) or chunk_index < 0:
        return jsonify(status="bad_request", chunk_index=None,
                       answer="chunk_index must be a non-negative integer"), 400
    if tier not in ("unanimous", "majority"):
        return jsonify(status="bad_request", chunk_index=chunk_index,
                       answer="tier must be 'unanimous' or 'majority'"), 400

    # Gate (§6.5): only the unanimous tier promotes. Majority evidence is a
    # well-formed, expected outcome -- AC-27 -- not an error, so this is 200
    # with a status, the same "request was fine, doesn't apply" convention
    # /correct itself already uses for snapshot_not_found/ambiguous_unresolvable.
    if tier != "unanimous":
        return jsonify(status="not_promotable", chunk_index=chunk_index,
                       answer="majority-tier evidence does not promote; "
                              "the record stays proposed"), 200

    norm_orig = _normalize_correction_text(original_text)
    norm_corr = _normalize_correction_text(corrected_text)

    def matches(r):
        return (r.get("content_type") == content_type and r.get("chunk_index") == chunk_index
                and _normalize_correction_text(r.get("original_text")) == norm_orig
                and _normalize_correction_text(r.get("corrected_text")) == norm_corr)

    records = corrections_for_source(source_id)
    proposed = [r for r in records if r.get("status") == "proposed" and matches(r)]
    if not proposed:
        return jsonify(status="not_found", chunk_index=chunk_index,
                       answer="no proposed record matches (content_type, chunk_index, "
                              "normalized original_text, normalized corrected_text)"), 200
    # The freshest matching proposed submission is the one being promoted;
    # any earlier duplicates are untouched (append-only -- ADR-5).
    target = max(proposed, key=lambda r: r.get("created") or "")

    # Idempotency (§6.5): promoting an already-promoted record is a no-op
    # success, not an error -- a caller re-running an apply script after a
    # partial failure must be able to retry safely.
    already = any(r.get("status") == "active" and r.get("promoted_from") == target.get("created")
                 for r in records)
    if already:
        return jsonify(status="already_promoted", chunk_index=chunk_index,
                       answer="this proposed record was already promoted"), 200

    try:
        _write_correction_record(
            source_id, content_type, chunk_index, target["original_text"],
            target["corrected_text"], reason or target.get("reason") or "oracle promotion",
            "active", version=version, author="gemini-oracle",
            promoted_from=target.get("created"))
    except Exception as e:
        app.logger.warning("promotion write failed for %s: %s", source_id, e)
        return jsonify(status="write_failed", chunk_index=chunk_index,
                       answer=f"failed to write promotion: {e}"), 500

    return jsonify(status="ok", chunk_index=chunk_index, correction_status="active",
                   promoted_from=target.get("created"),
                   answer=f"promoted proposed record from chunk {chunk_index} to active"), 200


# ── artifacts.db — P3-1 (NITRO-CKO-BACKLOG.md, ADR-4, I-NC29, §6.6, §7.6) ───
#
# The migration and rollback surface for moving notes/blocks/cards/chat/folders
# out of the browser's IndexedDB. Deliberately only two directions and no
# per-row CRUD: P3-3 owns the CRUD store that makes the server authoritative,
# and ADR-4 requires the rollback path to exist and be exercised BEFORE that
# happens. Everything here is reversible; nothing here cuts over.
#
# The "up" direction has to originate in the browser -- IndexedDB is readable
# only from the page that owns it, so no server-side script can pull it. That
# is why this is an HTTP route rather than a one-off script like P2-3's
# backfill.
#
# Auth: inherited, not re-implemented. P0-6's _require_api_key is a single
# before_request hook covering every non-/health route, so these two get the
# same X-API-Key gate (and the same MEDIA_WORKER_REQUIRE_AUTH=0 dev bypass) as
# everything else, automatically.


@app.post("/artifacts/import")
def artifacts_import():
    """Migrate a full library snapshot up into artifacts.db (replace-all)."""
    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify(error="expected a JSON snapshot body"), 400
    try:
        counts = artifacts.import_snapshot(payload)
    except ValueError as e:
        # Wrong `kind`/`version` -- a mis-typed or unrelated file, rejected
        # whole rather than half-imported.
        return jsonify(error=str(e)), 400
    return jsonify(status="ok", imported=counts)


@app.get("/artifacts/export")
def artifacts_export():
    """The rollback direction: a browser-restorable snapshot of the store."""
    return jsonify(artifacts.export_snapshot())


@app.get("/artifacts/stats")
def artifacts_stats():
    """Row counts -- the cheap 'did the migration land' check."""
    return jsonify(artifacts.stats())


# P3-3 core CRUD, first vertical slice: a single note by id. Deliberately not
# called by any live route yet -- the frontend's Repo still targets IndexedDB
# exclusively (P3-3 has not cut over). This exists to be tested and to let
# later P3-3 sub-tasks (P3-3c's offline buffering, P3-5's regeneration route)
# build on it, not to change anything in the running app today.
#
# Versioning: a strong ETag over content (artifacts.note_etag), the exact
# pattern /correct's own If-Match already uses (server.py's source_etag,
# P4-4) -- not a new stored version column. Recomputed fresh at write time,
# inside the same transaction as the write, for the identical reason
# /correct's own comment gives: the precondition check must close the gap
# between "I read this" and "I'm about to write this", which a value handed
# back from an earlier read cannot do.

@app.get("/artifacts/notes/<note_id>")
def artifacts_get_note(note_id):
    note = artifacts.get_note(note_id)
    if note is None:
        return jsonify(error="note not found"), 404
    resp = jsonify(note)
    resp.headers["ETag"] = artifacts.note_etag(note_id)
    return resp


@app.put("/artifacts/notes/<note_id>")
def artifacts_put_note(note_id):
    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify(error="expected a JSON note body"), 400
    if payload.get("id") != note_id:
        return jsonify(error="body id must match the URL"), 400

    if_match = request.headers.get("If-Match")
    etag, status = artifacts.put_note(payload, if_match=if_match)
    if status == "precondition_failed":
        return jsonify(error="the note has changed since this ETag was read; "
                              "re-fetch GET /artifacts/notes/{id} and retry"), 412

    resp = jsonify(status="ok")
    resp.headers["ETag"] = etag
    return resp


# P3-3f: create-or-get by source_id, closing the two-devices-backfill race
# (NITRO-CKO-P3-3-EXPLAINER.md Sec 3.9). No id in the path -- unlike PUT
# above, the caller doesn't know ahead of time whether its proposed note
# will be the one that sticks; the response says which happened.

@app.post("/artifacts/notes")
def artifacts_create_note_for_source():
    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify(error="expected a JSON note body"), 400
    if not payload.get("id"):
        return jsonify(error="id is required"), 400
    if not payload.get("sourceId"):
        return jsonify(error="sourceId is required -- a non-CKO note has no "
                             "source to create-or-get against; use PUT "
                             "/artifacts/notes/{id} directly"), 400

    note, created = artifacts.create_note_for_source(payload)
    return jsonify(note=note, created=created), (201 if created else 200)


@app.get("/artifacts/notes")
def artifacts_list_notes():
    """HttpStore.all("notes") -- P3-3 store cutover."""
    return jsonify(notes=artifacts.list_notes())


@app.delete("/artifacts/notes/<note_id>")
def artifacts_delete_note(note_id):
    """HttpStore.delete("notes", id). Cascading to cards/chat is the client's
    own job (Repo.deleteNote already does it via Store.delete on those
    collections) -- this only removes the note and its blocks."""
    artifacts.delete_note(note_id)
    return jsonify(status="ok")


# ---------------------------------------------------------------------------
# P3-3 store cutover -- folders, cards, chat turns. Cards and chat get their
# own per-row routes, nested under the owning note for listing, rather than
# being folded into PUT /artifacts/notes/{id}'s blocks-replacement: an FSRS
# review writes one card far more often than a note is edited, and folding
# it in would widen every review's blast radius to unrelated blocks.

@app.get("/artifacts/folders")
def artifacts_list_folders():
    return jsonify(folders=artifacts.list_folders())


@app.get("/artifacts/folders/<folder_id>")
def artifacts_get_folder(folder_id):
    folder = artifacts.get_folder(folder_id)
    if folder is None:
        return jsonify(error="folder not found"), 404
    return jsonify(folder)


@app.put("/artifacts/folders/<folder_id>")
def artifacts_put_folder(folder_id):
    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify(error="expected a JSON folder body"), 400
    if payload.get("id") != folder_id:
        return jsonify(error="body id must match the URL"), 400
    return jsonify(artifacts.put_folder(payload))


@app.delete("/artifacts/folders/<folder_id>")
def artifacts_delete_folder(folder_id):
    """P11-2 (ADR-20): reparents children to the deleted folder's parent
    atomically, rather than the bare row delete (`delete_folder`) that used
    to orphan them -- that gap is what ADR-20's context section names. 404
    distinguishes "already gone" from "deleted" for a client that may retry
    a lost response."""
    result = artifacts.delete_folder_reparent(folder_id)
    if result is None:
        return jsonify(error="folder not found"), 404
    return jsonify(status="ok", **result)


# Card CRUD routes moved to capabilities/learning/routes.py under
# FLASHCARDS-BACKEND-SEPARATION.md Phase 3-A. The blueprint is registered
# at the bottom of this file (see the `capabilities.learning` import), so
# the URL surface is unchanged and no client migration is needed.


@app.get("/artifacts/notes/<note_id>/chat")
def artifacts_chat_for_note(note_id):
    return jsonify(chat=artifacts.chat_for_note(note_id))


@app.delete("/artifacts/notes/<note_id>/chat")
def artifacts_clear_chat_for_note(note_id):
    """One operation for the note chat's "Clear chat" (HttpStore's
    clearChatForNote): see artifacts.clear_chat_for_note. A failure rolls
    everything back and surfaces as a 500 the UI reports."""
    return jsonify(status="ok", **artifacts.clear_chat_for_note(note_id))


@app.get("/artifacts/chat/<turn_id>")
def artifacts_get_chat_turn(turn_id):
    turn = artifacts.get_chat_turn(turn_id)
    if turn is None:
        return jsonify(error="chat turn not found"), 404
    return jsonify(turn)


@app.put("/artifacts/chat/<turn_id>")
def artifacts_put_chat_turn(turn_id):
    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify(error="expected a JSON chat turn body"), 400
    if payload.get("id") != turn_id:
        return jsonify(error="body id must match the URL"), 400
    return jsonify(artifacts.put_chat_turn(payload))


@app.delete("/artifacts/chat/<turn_id>")
def artifacts_delete_chat_turn(turn_id):
    artifacts.delete_chat_turn(turn_id)
    return jsonify(status="ok")


@app.delete("/artifacts/<collection>")
def artifacts_clear_collection(collection):
    """HttpStore.clear(collection) -- Repo.clearLibrary calls this once per
    collection (notes/folders/cards/chat; deliberately never `jobs`, which
    HttpStore never routes here at all)."""
    if collection not in artifacts.CLEARABLE:
        return jsonify(error=f"unknown collection {collection!r}"), 404
    artifacts.clear_collection(collection)
    return jsonify(status="ok")


# ---------------------------------------------------------------------------
# P5-4 -- capability routes (SPEC 6.9, I-NC32, 2.4). List, run by name, and
# read run history -- built directly on P5-2's registry and P5-3's executor,
# no new machinery beyond wiring them to HTTP.
#
# ADR-19 -- effective status. The manifest file's own "status" field is the
# fallback default (I-NC28: ships proposed, never silently active), but the
# record of truth is capability_promotions in artifacts.db, because the
# registry root (media-worker/capabilities/) is baked into the image, not a
# bind mount -- a status edited in the file does not survive a rebuild, and
# I-NC22's oracle-agreement gate has no meaning for a manifest (there is no
# oracle that judges a prompt template correct). One function, so "is this
# capability active" has exactly one answer everywhere it's asked.

def _capability_content_hash(name, manifest):
    """§2 fix (CR-diagnose-error-session-2026-09-08.md): sha256 over the
    manifest file's own bytes plus every prompt/schema file it references,
    so a re-authored capability (files rewritten under the same name +
    version -- exactly what happened to diagnose_error this session) hashes
    differently from whatever was actually promoted. Reads straight from
    disk rather than from the already-loaded `manifest` dict so this catches
    a prompt/schema-only edit too, not just a manifest.json edit -- the real
    diagnose_error bug (§1.2) was a PROMPT change, not a manifest change.
    Used only to invalidate a stale capability_promotions row; never gates
    anything else, and a missing/unreadable referenced file is skipped
    rather than raised (this is a staleness check, not a second validation
    pass -- validate_manifest already enforces the refs resolve)."""
    h = hashlib.sha256()
    manifest_path = _resolve_registry_ref(os.path.join("manifests", f"{name}.json"))
    with open(manifest_path, "rb") as fh:
        h.update(fh.read())
    refs = [manifest.get("output", {}).get("schema")]
    for stage in manifest.get("stages", []):
        refs.append(stage.get("prompt_ref"))
        refs.append(stage.get("schema_ref"))
    for ref in refs:
        if not ref:
            continue
        try:
            path = _resolve_registry_ref(ref)
            with open(path, "rb") as fh:
                h.update(fh.read())
        except (ManifestError, OSError):
            continue
    return h.hexdigest()


def effective_status(manifest):
    """manifest is a loaded (dict) manifest, not just a name -- callers
    already have one by the time they need this.

    §2 fix: an active promotion only counts if its recorded manifest_hash
    either matches the capability's CURRENT on-disk content, or is NULL (a
    promotion written before this check existed -- grandfathered so this fix
    does not silently demote anything already promoted, e.g. diagnose_error).
    A hash mismatch means the registry files were rewritten after this
    promotion was granted (a stale re-author, §2's actual bug) -- falls
    through to the manifest's own `status` instead of trusting it."""
    promo = artifacts.get_active_promotion(manifest["name"], manifest["version"])
    if promo is not None:
        stored_hash = promo.get("manifest_hash")
        if stored_hash is None or stored_hash == _capability_content_hash(manifest["name"], manifest):
            return "active"
    return manifest.get("status", "proposed")


@app.get("/capabilities")
def list_capabilities():
    """Every manifest in the registry, each with its status. A `proposed`
    manifest is listed -- an operator must be able to see it exists and
    needs promotion -- but is marked `runnable: false`; POST .../run
    enforces that, this route only reports it (I-NC28's own "proposed
    enforced server-side, not just in a UI hint" posture, reapplied here to
    capabilities)."""
    out = []
    for name in list_manifests():
        try:
            doc = load_manifest(name)
            status = effective_status(doc)
            out.append({
                "name": doc["name"], "version": doc["version"],
                "status": status,
                "runnable": status == "active",
                "input": doc["input"], "output": doc["output"],
            })
        except ManifestError as e:
            # A broken manifest is still listed (P5-2's list_manifests()
            # docstring: "an operator can see it needs fixing"), not omitted.
            out.append({"name": name, "status": "invalid", "runnable": False,
                        "error": e.reason})
    return jsonify(capabilities=out)


@app.post("/capabilities/<name>/run")
def run_capability(name):
    """`trial: true` (ADR-19) bypasses the active-only gate below -- found
    necessary, not designed in up front: promotion requires citing a
    succeeded run as evidence, but nothing can succeed while a manifest is
    still `proposed`, which is a bootstrapping deadlock for every
    manifest's *first* promotion. A trial run executes identically (same
    executor, same capability_runs row, same evidence quality for
    /promote) -- it is not a weaker or simulated path. It does NOT weaken
    I-NC28: the confirm flow (goclaw's capability_proposal.go) never sets
    `trial`, checks GET /capabilities' `runnable` before ever proposing,
    and calling this route with `trial: true` requires the same API key
    that can already promote/demote directly -- no new trust boundary,
    just a way to produce the evidence the gate itself requires.

    C-2 (CR-SPEC §5.1/ADR-CR4): the required body shape depends on the
    manifest's own `input.scope` -- `source_id` is no longer unconditionally
    required. `source` scope keeps its exact original contract; `passage_set`
    takes `passages` (an array of CkoRetrieveResult-shaped dicts, already
    fetched client-side -- this route never retrieves on the caller's
    behalf); `answer` takes `answer_text` plus the `passages` it was built
    from."""
    body = request.get_json(force=True, silent=True) or {}
    trial = body.get("trial") is True

    try:
        manifest = load_manifest(name)
    except ManifestError as e:
        return jsonify(error=e.reason, detail=e.detail), 404

    # I-NC28-equivalent for capabilities: `proposed` is enforced here, at the
    # one place a run can actually start, not left to a caller's discipline.
    if not trial and effective_status(manifest) != "active":
        return jsonify(error="not_runnable", reason="manifest is proposed, not active"), 409

    scope = manifest["input"]["scope"]
    text_input = manifest["input"].get("text_input")
    text = body.get("text")
    if scope == "source" and text_input and not (body.get("source_id") or "").strip() \
            and isinstance(text, str) and text.strip():
        # A document the CKO does not hold, sent as text (see validate_manifest's text_input).
        if len(text) > text_input["max_chars"]:
            return jsonify(error="text_too_long", max_chars=text_input["max_chars"]), 400
        input_data = {"text": text}
    elif scope == "source":
        source_id = (body.get("source_id") or "").strip()
        if not source_id:
            return jsonify(error="missing source_id"), 400
        input_data = {"source_id": source_id}
    elif scope == "passage_set":
        passages = body.get("passages")
        if not isinstance(passages, list) or not passages:
            return jsonify(error="missing_passages"), 400
        # CR-SPEC §5.1's passage_set input shape is "an array of passages" --
        # silent on a question, since the SPEC's scope taxonomy describes
        # input SHAPE, not any one capability's prompt needs. Every
        # passage_set capability registered under C-5/C-6/C-7 answers a
        # question over the passages, so `question` is required here rather
        # than left manifest-specific -- the alternative (each manifest
        # inventing its own extra required field with no route-level
        # validation) is worse, not more spec-faithful.
        question = (body.get("question") or "").strip()
        if not question:
            return jsonify(error="missing_question"), 400
        input_data = {"passages": passages, "question": question}
    elif scope == "knowledge":
        # ADR-CR9: no grounding input -- a bare question the model answers from
        # its own parametric knowledge. Deliberately takes NO passages (that is
        # the whole point of this scope); the executor's llm stage reads only
        # {{input.question}}, and no render/format_passages stage is involved.
        question = (body.get("question") or "").strip()
        if not question:
            return jsonify(error="missing_question"), 400
        input_data = {"question": question}
    else:  # scope == "answer"
        answer_text = body.get("answer_text")
        passages = body.get("passages")
        if not isinstance(answer_text, str) or not answer_text:
            return jsonify(error="missing_answer_text"), 400
        if not isinstance(passages, list):
            return jsonify(error="missing_passages"), 400
        input_data = {"answer_text": answer_text, "passages": passages}

    # create_run's source_id column is evidence/filtering metadata, not
    # executor input -- for non-source scope it's the first passage's
    # source_id if any passages carry one (operator's call, C-2), or None.
    evidence_source_ids = _source_ids_of(input_data)
    evidence_source_id = evidence_source_ids[0] if evidence_source_ids else None

    run_id = uuid.uuid4().hex
    artifacts.create_run(run_id, manifest["name"], manifest["version"], evidence_source_id, _now_iso(),
                         model_id=_current_model_id())
    try:
        _capability_run_queue.put_nowait((run_id, manifest, input_data))
    except queue.Full:
        artifacts.update_run(run_id, _now_iso(), state="failed",
                              error="capability run queue is full, try again later")
        return jsonify(error="capability run queue is full, try again later"), 503

    return jsonify(run_id=run_id, manifest=manifest["name"],
                   version=manifest["version"], state="queued"), 202


@app.get("/capabilities/runs/<run_id>")
def get_capability_run(run_id):
    rec = artifacts.get_run(run_id)
    if rec is None:
        return jsonify(error="run not found"), 404
    return jsonify(**rec)


@app.get("/capabilities/<name>/runs")
def list_capability_runs(name):
    limit = min(int(request.args.get("limit", 50)), 200)
    source_id = (request.args.get("source_id") or "").strip() or None
    return jsonify(runs=artifacts.list_runs(manifest_name=name, source_id=source_id, limit=limit))


@app.post("/capabilities/<name>/promote")
def promote_capability_route(name):
    """ADR-19: operator sign-off over a durable record, not the corrections
    gate -- I-NC22's oracle-agreement gate has no meaning for a manifest.
    Mirrors /correct/promote's own "no auto-promotion, structurally: the
    endpoint never computes agreement itself, only trusts a caller-declared
    input" posture (P4-5) -- this route trusts a caller-declared run_id as
    evidence rather than computing anything, and requires that run to have
    actually succeeded against this exact manifest version, so the evidence
    cited is real, even though its sufficiency is the caller's judgment."""
    body = request.get_json(force=True, silent=True) or {}
    run_id = (body.get("run_id") or "").strip()
    if not run_id:
        return jsonify(error="missing run_id"), 400

    try:
        manifest = load_manifest(name)
    except ManifestError as e:
        return jsonify(error=e.reason, detail=e.detail), 404

    run = artifacts.get_run(run_id)
    if run is None:
        return jsonify(error="run not found"), 404
    if run["manifest_name"] != manifest["name"] or run["manifest_version"] != manifest["version"]:
        return jsonify(error="evidence_mismatch",
                        reason="run_id does not belong to this manifest's current version"), 400
    if run["state"] != "succeeded":
        return jsonify(error="evidence_not_succeeded",
                        reason=f"run state is {run['state']!r}, not succeeded"), 400

    # Idempotent (same convention as /correct/promote): promoting an
    # already-active (name, version) is a no-op, not an error.
    existing = artifacts.get_active_promotion(manifest["name"], manifest["version"])
    if existing is not None:
        return jsonify(status="already_promoted", **existing), 200

    promotion_id = uuid.uuid4().hex
    now = _now_iso()
    manifest_hash = _capability_content_hash(manifest["name"], manifest)
    artifacts.promote_capability(promotion_id, manifest["name"], manifest["version"], run_id, now,
                                  manifest_hash=manifest_hash, model_id=run.get("model_id"))
    return jsonify(status="promoted", id=promotion_id, name=manifest["name"],
                   version=manifest["version"], evidence_run_id=run_id,
                   promoted_at=now), 200


@app.post("/capabilities/<name>/demote")
def demote_capability_route(name):
    """Revokes the active promotion, if one exists. Additive (P3-5's
    retiredAt convention): the promotion row's evidence stays, only
    revoked_at is set, so the record of what was promoted and by which run
    survives being turned off. Idempotent: demoting an already-proposed or
    already-demoted (name, version) is a no-op, not an error -- matching
    /correct/promote's own idempotency posture on the promote side."""
    try:
        manifest = load_manifest(name)
    except ManifestError as e:
        return jsonify(error=e.reason, detail=e.detail), 404

    revoked = artifacts.revoke_promotion(manifest["name"], manifest["version"], _now_iso())
    return jsonify(status="demoted" if revoked else "already_proposed",
                   name=manifest["name"], version=manifest["version"]), 200


@app.get("/capabilities/<name>/promotions")
def list_capability_promotions_route(name):
    limit = min(int(request.args.get("limit", 50)), 200)
    return jsonify(promotions=artifacts.list_promotions(manifest_name=name, limit=limit))


# ---------------------------------------------------------------------------
# P9-1 (ADR-10; SPEC 2.2's dataflow diagram: registry lookup "found" goes to
# the executor, "gap" goes to "gap recorded; STOP"). goclaw's
# capability_proposal.go is the only writer -- the one moment it already
# has to ask "does a capability by this name exist" (its own
# lookupCapability call to GET /capabilities) and gets no back. This route
# is deliberately dumb: it never judges whether a gap is real or matches an
# existing capability under a different name, never triggers generation
# (ADR-10: that is a development-layer activity, never in the runtime
# path) -- it only appends a record for a human, or P10's offline step, to
# read later.

CAPABILITY_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")

# Ship 2 (CAPABILITY-GAP-LOOP-SHIPS.md): the stage vocabulary is fixed
# (STAGE_KINDS/RENDER_OPS above) because a manifest supplies data, never
# code (I-NC31) -- so an LLM-drafted manifest must not be free to invent
# `stages[].op` values, or most drafts would silently fail at run time with
# no operator able to tell why from the JSON alone. Gemma drafts only the
# two artifacts that are safe for a model to freehand -- the prompt
# (markdown) and the output schema (JSON Schema) -- and this function fills
# in the deterministic stage skeleton around them from the same fixed
# templates the seven shipped capabilities already use (mirrors
# enrichment_example.json for `source`, coverage_report.json/claim_verify.json
# for `passage_set`/`answer`).
def _draft_manifest_for_gap(name, scope, output_type):
    prompt_ref = f"prompts/{name}.md"
    schema_ref = f"schemas/{name}.schema.json"
    if scope == "source":
        input_type, stages = "cko_source", [
            {"kind": "retrieve", "op": "digest", "output_as": "digest",
             "timeout_sec": 30, "failure_policy": {"retry": 1, "on_exhaustion": "fail"}},
            {"kind": "render", "op": "window", "source": "digest", "output_as": "windowed",
             "failure_policy": {"retry": 0, "on_exhaustion": "fail"}},
            {"kind": "llm", "prompt_ref": prompt_ref, "schema_ref": schema_ref,
             "output_as": "result", "max_tokens": 1500, "temperature": 0.3,
             "timeout_sec": 60, "failure_policy": {"retry": 1, "on_exhaustion": "degrade"}},
        ]
    elif scope in ("passage_set", "answer"):
        input_type, stages = scope, [
            {"kind": "render", "op": "format_passages", "source": "input", "output_as": "formatted",
             "failure_policy": {"retry": 0, "on_exhaustion": "fail"}},
            {"kind": "llm", "prompt_ref": prompt_ref, "schema_ref": schema_ref,
             "output_as": "result", "max_tokens": 2000, "temperature": 0.3,
             "timeout_sec": 90, "failure_policy": {"retry": 0, "on_exhaustion": "degrade"}},
        ]
    else:
        return None
    return {
        "name": name, "version": 1, "status": "proposed",
        "input": {"type": input_type, "scope": scope},
        "output": {"type": output_type or "unknown", "schema": schema_ref},
        "worker_context": ["gemma"], "wall_clock_sec": 180,
        "stages": stages,
    }


@app.post("/capability_gaps")
def record_capability_gap():
    body = request.get_json(force=True, silent=True) or {}
    name = (body.get("name") or "").strip()
    if not name:
        return jsonify(error="missing name"), 400
    arguments = body.get("arguments")
    description = body.get("description")
    desired_input_scope = body.get("desired_input_scope")
    desired_output_type = body.get("desired_output_type")
    example = body.get("example")
    one_shot_trace = body.get("one_shot_trace")

    # Ship 2: Gemma may optionally draft a prompt + schema in the same tool
    # call that records the gap (goclaw's capability_request.go). Both are
    # required together -- a lone prompt or lone schema can't be turned into
    # a runnable draft manifest, so it's stored as neither (I-CR11 still
    # holds: this route never registers, promotes, or executes anything,
    # drafted or not).
    draft_name = (body.get("draft_name") or "").strip() or None
    draft_prompt = body.get("draft_prompt") or None
    draft_schema = body.get("draft_schema") or None
    draft_manifest = None
    if (draft_name and draft_prompt and draft_schema
            and CAPABILITY_NAME_RE.match(draft_name)
            and desired_input_scope in ALLOWED_SCOPES):
        template = _draft_manifest_for_gap(draft_name, desired_input_scope, desired_output_type)
        if template is not None:
            draft_manifest = json.dumps(template, indent=2)

    gap_id = uuid.uuid4().hex
    now = _now_iso()
    artifacts.record_gap(gap_id, name, arguments, now,
                         description=description,
                         desired_input_scope=desired_input_scope,
                         desired_output_type=desired_output_type,
                         example=example,
                         one_shot_trace=one_shot_trace,
                         draft_name=draft_name if draft_manifest else None,
                         draft_manifest=draft_manifest,
                         draft_prompt=draft_prompt if draft_manifest else None,
                         draft_schema=draft_schema if draft_manifest else None)
    return jsonify(id=gap_id, requested_name=name, created_at=now,
                   drafted=draft_manifest is not None), 201


@app.patch("/capability_gaps/<gap_id>")
def update_capability_gap(gap_id):
    """Ship 2: also the operator's inline-edit + discard surface for a
    gap's drafts (CAPABILITY-GAP-LOOP-SHIPS.md Ship 2 item 3). `discard:
    true` clears all three draft fields but keeps the gap row -- the demand
    signal survives a rejected draft."""
    body = request.get_json(force=True, silent=True) or {}
    if body.get("discard") is True:
        artifacts.clear_gap_drafts(gap_id)
        return jsonify(id=gap_id, discarded=True), 200

    trace = body.get("one_shot_trace")
    draft_name = body.get("draft_name")
    draft_manifest = body.get("draft_manifest")
    draft_prompt = body.get("draft_prompt")
    draft_schema = body.get("draft_schema")
    if trace is None and draft_name is None and draft_manifest is None \
            and draft_prompt is None and draft_schema is None:
        return jsonify(error="nothing to update"), 400
    if trace is not None:
        artifacts.update_gap_trace(gap_id, trace)
    if draft_name is not None or draft_manifest is not None \
            or draft_prompt is not None or draft_schema is not None:
        artifacts.update_gap_drafts(gap_id, draft_name=draft_name,
                                    draft_manifest=draft_manifest,
                                    draft_prompt=draft_prompt,
                                    draft_schema=draft_schema)
    return jsonify(id=gap_id, updated=True), 200


@app.get("/capability_gaps")
def list_capability_gaps_route():
    limit = min(int(request.args.get("limit", 50)), 200)
    return jsonify(gaps=artifacts.list_gaps(limit=limit))


@app.post("/capability_gaps/<gap_id>/author")
def author_capability_gap(gap_id):
    """Ship 2's `[Author]` action (CAPABILITY-GAP-LOOP-SHIPS.md) -- the
    human authoring action ADR-10/I-CR13 require. Writes the gap's (possibly
    operator-edited) drafts to the registry as `proposed`; it never sets
    `active` itself (that is still only ever /promote, ADR-19), and it never
    executes anything. Idempotent guard: a manifest name already present in
    the registry is rejected, not overwritten -- silently replacing an
    existing capability's files would be a different, much larger action
    than "author this draft" and needs its own explicit step if ever wanted."""
    gap = artifacts.get_gap(gap_id)
    if gap is None:
        return jsonify(error="gap not found"), 404

    manifest_text = gap.get("draft_manifest")
    prompt_text = gap.get("draft_prompt")
    schema_text = gap.get("draft_schema")
    if not manifest_text or not prompt_text or not schema_text:
        return jsonify(error="incomplete_draft",
                       reason="draft_manifest, draft_prompt, and draft_schema are all required"), 400

    try:
        doc = json.loads(manifest_text)
    except ValueError as e:
        return jsonify(error="invalid_manifest_json", detail=str(e)), 400
    try:
        schema_doc = json.loads(schema_text)
    except ValueError as e:
        return jsonify(error="invalid_schema_json", detail=str(e)), 400

    name = doc.get("name")
    if not isinstance(name, str) or not CAPABILITY_NAME_RE.match(name):
        return jsonify(error="invalid_name", detail=str(name)), 400
    if doc.get("status", "proposed") != "proposed":
        return jsonify(error="cannot_author_as_active",
                       reason="authored manifests always land as proposed; use /promote"), 400
    doc["status"] = "proposed"

    try:
        validate_manifest(doc)
    except ManifestError as e:
        return jsonify(error=e.reason, detail=e.detail), 400

    if name in list_manifests():
        return jsonify(error="name_taken", detail=name), 409

    llm_stage = next((s for s in doc["stages"] if s.get("kind") == "llm"), None)
    if llm_stage is None:
        return jsonify(error="missing_llm_stage"), 400

    try:
        manifest_path = _resolve_registry_ref(os.path.join("manifests", f"{name}.json"))
        prompt_path = _resolve_registry_ref(llm_stage["prompt_ref"])
        schema_path = _resolve_registry_ref(doc["output"]["schema"])
    except ManifestError as e:
        return jsonify(error=e.reason, detail=e.detail), 400

    # Reject, never overwrite: `name in list_manifests()` above only guards
    # the manifest file, but prompt_ref/output.schema come from the
    # operator-editable manifest JSON and could (accidentally, or via an
    # unedited draft) point at another capability's existing prompt/schema
    # files. _resolve_registry_ref keeps them inside the registry root but
    # does not stop them clobbering a sibling capability -- so a target that
    # already exists on disk is refused here, matching the manifest-name
    # posture. Authoring is create-only; replacing a shipped capability's
    # files is a different, larger action that needs its own explicit step.
    for path in (prompt_path, schema_path):
        if os.path.exists(path):
            return jsonify(error="ref_target_exists",
                           detail=os.path.relpath(path, os.path.realpath(CAPABILITY_REGISTRY_ROOT))), 409

    for path in (manifest_path, prompt_path, schema_path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    with open(prompt_path, "w", encoding="utf-8") as fh:
        fh.write(prompt_text)
    with open(schema_path, "w", encoding="utf-8") as fh:
        json.dump(schema_doc, fh, indent=2)
        fh.write("\n")

    now = _now_iso()
    artifacts.mark_gap_authored(gap_id, now)
    return jsonify(id=gap_id, name=name, status="proposed", authored_at=now), 201


# Learning vertical bootstrap (FLASHCARDS-BACKEND-SEPARATION.md Phase 3-A,
# ADR-28). The single import site substrate has that names the vertical;
# nothing else in server.py imports capabilities.learning.* by name.
# Deleting the package produces an ImportError here and nowhere deeper.
import capabilities.learning as _learning  # noqa: E402
app.register_blueprint(_learning.routes.bp)
# DD-3 (DD-BACKLOG.md): the diagnosis vertical -- POST /diagnosis/interpret,
# goclaw's H1 context provider. Same single-entry-point bootstrap (ADR-28).
import capabilities.diagnosis as _diagnosis  # noqa: E402
app.register_blueprint(_diagnosis.routes.bp)
# TR-1-7 (TRIAGE-BACKLOG.md): the triage vertical -- /triage/*. Same single-entry-point bootstrap.
import capabilities.triage as _triage  # noqa: E402
app.register_blueprint(_triage.routes.bp)


if __name__ == "__main__":
    # threaded so /health stays responsive during a long transcription.
    app.run(host="0.0.0.0", port=9000, threaded=True)
