#!/usr/bin/env bash
# restore_corpus.sh <archive.tar.gz> <destination-dir>
#
# CKO A5 — operator action only. This script is never invoked automatically
# by any ingest or index path (CKO-SPEC.md §5, "3am operator").
#
# Extracts an export_corpus.sh archive into DESTINATION. DESTINATION must not
# already exist, so a restore can never silently merge into (and corrupt) a
# live corpus -- the operator decides where the restored copy lands and how
# it gets promoted back into service.
#
# After restoring into the real corpus location, run `POST /reindex_all`
# against media-worker to rebuild retrieval.db (I-CKO1: it is derived, not
# exported, and is not restored by this script).
set -euo pipefail

ARCHIVE="${1:?archive.tar.gz required}"
DEST="${2:?destination directory required}"

if [[ ! -f "$ARCHIVE" ]]; then
  echo "ERROR: archive '$ARCHIVE' not found" >&2
  exit 1
fi

if [[ -e "$DEST" ]]; then
  echo "ERROR: destination '$DEST' already exists -- refusing to overwrite" >&2
  exit 1
fi

mkdir -p "$DEST"
tar -xzf "$ARCHIVE" -C "$DEST"

echo "Restored into ${DEST}."
echo "Next steps (operator, manual): copy entries/ and frames/ into the live"
echo "memory volume, then POST /reindex_all against media-worker to rebuild"
echo "retrieval.db."
