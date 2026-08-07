#!/usr/bin/env bash
# restore_artifacts.sh <backup.db> [--yes]
#
# P3-1 (NITRO-CKO-BACKLOG.md) — the other half of SPEC §7.3 item 2. Restores an
# export_artifacts.sh backup over the live artifacts.db.
#
# DESTRUCTIVE. This replaces every note, block, card, FSRS scheduling row,
# chat turn and folder currently in the store with the backup's copy. It
# refuses to run without --yes, and it takes a safety export of the CURRENT
# database first (to ./artifacts-backups) so a mistaken restore is itself
# undoable — the one thing ADR-4's point of no return does not give you for
# free.
#
# WAL-safe in both directions: the incoming file is staged inside the container
# and copied in via SQLite's online backup API, so the live database is
# replaced through the engine rather than by overwriting a file that a running
# process has open (which would strand its -wal and corrupt the result).
set -euo pipefail

SRC="${1:-}"
CONFIRM="${2:-}"
CONTAINER="${ARTIFACTS_CONTAINER:-media-worker}"
DB_PATH="${ARTIFACTS_DB:-/artifacts/artifacts.db}"

if [[ -z "$SRC" ]]; then
  echo "usage: restore_artifacts.sh <backup.db> [--yes]" >&2
  exit 2
fi
if [[ ! -f "$SRC" ]]; then
  echo "ERROR: no such backup file: $SRC" >&2
  exit 1
fi
if ! docker inspect -f '{{.State.Running}}' "$CONTAINER" >/dev/null 2>&1; then
  echo "ERROR: container '$CONTAINER' is not running (set ARTIFACTS_CONTAINER to override)" >&2
  exit 1
fi
if [[ "$CONFIRM" != "--yes" ]]; then
  echo "REFUSING: this replaces the live artifacts.db (notes, cards, FSRS history, chat)." >&2
  echo "Re-run with --yes once you're sure:  tools/restore_artifacts.sh $SRC --yes" >&2
  exit 3
fi

echo "Taking a safety export of the CURRENT artifacts.db first..."
"$(dirname "$0")/export_artifacts.sh" ./artifacts-backups >/dev/null
echo "  (saved under ./artifacts-backups — restore that file to undo this)"

docker exec -i "$CONTAINER" sh -c 'cat > /tmp/artifacts-restore.db' < "$SRC"

docker exec "$CONTAINER" python3 -c "
import sqlite3, sys
src = sqlite3.connect('file:/tmp/artifacts-restore.db?mode=ro', uri=True)
# Fail before touching the live database if the file isn't what it claims.
try:
    tables = {r[0] for r in src.execute(
        \"SELECT name FROM sqlite_master WHERE type='table'\")}
except sqlite3.DatabaseError:
    print('ERROR: not a SQLite database', file=sys.stderr); sys.exit(1)
missing = {'folders','notes','blocks','cards','chat_turns'} - tables
if missing:
    print(f'ERROR: not an artifacts.db backup (missing tables: {sorted(missing)})',
          file=sys.stderr)
    sys.exit(1)
dst = sqlite3.connect('${DB_PATH}')
src.backup(dst)
counts = {t: dst.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]
          for t in ('folders','notes','blocks','cards','chat_turns')}
dst.close(); src.close()
print('restored: ' + ' '.join(f'{k}={v}' for k, v in counts.items()))
"

docker exec "$CONTAINER" rm -f /tmp/artifacts-restore.db
echo "Restored ${SRC} into ${CONTAINER}:${DB_PATH}"
