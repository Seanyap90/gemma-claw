#!/usr/bin/env bash
# export_corpus.sh [output-dir]
#
# CKO A5 — the rollback plan for the whole CKO program (CKO-SPEC.md §5).
# Exports everything needed to reconstruct the CKO: entries, sidecars, and
# manifests (all under memory/entries/) plus extracted frames (memory/frames/).
#
# retrieval.db is deliberately NOT exported: per I-CKO1 it is a derived
# projection, fully reconstructible from entries + sidecars via
# `POST /reindex_all` on media-worker. Re-ingestion is NOT an acceptable
# substitute for this export, because ASR transcript output is not
# reproducible and source videos can disappear -- entries and frames are the
# only content that cannot be regenerated.
#
# Safe to run against a live system: it execs `tar` inside the running
# container that has the corpus volume mounted (no container is stopped,
# restarted, or paused) and streams the archive straight to the host.
set -euo pipefail

OUT_DIR="${1:-./corpus-backups}"
CONTAINER="${CORPUS_CONTAINER:-media-worker}"
MEMORY_ROOT="/home/goclaw/.goclaw/memory"
TS="$(date -u +%Y%m%dT%H%M%SZ)"
ARCHIVE="corpus-${TS}.tar.gz"

if ! docker inspect -f '{{.State.Running}}' "$CONTAINER" >/dev/null 2>&1; then
  echo "ERROR: container '$CONTAINER' is not running (set CORPUS_CONTAINER to override)" >&2
  exit 1
fi

mkdir -p "$OUT_DIR"

docker exec "$CONTAINER" tar -C "$MEMORY_ROOT" -czf - entries frames \
  > "${OUT_DIR}/${ARCHIVE}"

FILE_COUNT="$(tar -tzf "${OUT_DIR}/${ARCHIVE}" | wc -l | tr -d ' ')"
SIZE="$(du -h "${OUT_DIR}/${ARCHIVE}" | cut -f1)"

echo "Exported corpus to ${OUT_DIR}/${ARCHIVE}"
echo "Files in archive: ${FILE_COUNT}"
echo "Archive size: ${SIZE}"
echo "retrieval.db was NOT included (reconstructible via POST /reindex_all — I-CKO1)."
