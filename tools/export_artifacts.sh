#!/usr/bin/env bash
# export_artifacts.sh [output-dir]
#
# P3-1 (NITRO-CKO-BACKLOG.md) — the artifacts.db half of the operator's backup
# contract. SPEC §7.3 item 2: "artifacts.db export/restore is a separate,
# equally mandatory tool. /reindex_all does not restore it and must never
# touch it."
#
# This is NOT covered by export_corpus.sh. That tool backs up the CKO (entries
# + frames) from the goclaw-memory volume; artifacts.db lives on its own
# volume (knowledgeos-artifacts) and holds the things the CKO cannot
# regenerate: FSRS scheduling history, chat turns, user block edits, todo
# state. Losing the corpus costs a re-ingest. Losing this costs the user's
# actual study history — ADR-4's "no" row in the Kleppmann recreatability
# table. Run both.
#
# WAL-safe: uses SQLite's online backup API rather than copying the file, so a
# concurrent write can't produce a torn snapshot and the -wal/-shm sidecars
# don't have to be captured separately. Safe to run against a live system; no
# container is stopped, restarted, or paused.
set -euo pipefail

OUT_DIR="${1:-./artifacts-backups}"
CONTAINER="${ARTIFACTS_CONTAINER:-media-worker}"
DB_PATH="${ARTIFACTS_DB:-/artifacts/artifacts.db}"
TS="$(date -u +%Y%m%dT%H%M%SZ)"
ARCHIVE="artifacts-${TS}.db"

if ! docker inspect -f '{{.State.Running}}' "$CONTAINER" >/dev/null 2>&1; then
  echo "ERROR: container '$CONTAINER' is not running (set ARTIFACTS_CONTAINER to override)" >&2
  exit 1
fi

mkdir -p "$OUT_DIR"

# Online backup to a scratch file inside the container, then stream it out.
docker exec "$CONTAINER" python3 -c "
import sqlite3, sys
src = sqlite3.connect('file:${DB_PATH}?mode=ro', uri=True)
dst = sqlite3.connect('/tmp/artifacts-backup.db')
src.backup(dst)
counts = {}
for t in ('folders','notes','blocks','cards','chat_turns'):
    counts[t] = dst.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]
dst.close(); src.close()
print(' '.join(f'{k}={v}' for k, v in counts.items()), file=sys.stderr)
"

docker exec "$CONTAINER" cat /tmp/artifacts-backup.db > "${OUT_DIR}/${ARCHIVE}"
docker exec "$CONTAINER" rm -f /tmp/artifacts-backup.db

SIZE="$(du -h "${OUT_DIR}/${ARCHIVE}" | cut -f1)"

echo "Exported artifacts.db to ${OUT_DIR}/${ARCHIVE}"
echo "Archive size: ${SIZE}"
echo "Restore with: tools/restore_artifacts.sh ${OUT_DIR}/${ARCHIVE}"
