#!/usr/bin/env bash
# Args: <source_id> <content_type> <chunk_index> <original_text> <corrected_text> <reason> [status] [mem_dir]
# Appends one correction record to ${mem_dir}/${source_id}-corrections.json, written
# atomically (temp-plus-rename, mirroring the sidecar writer's proven idiom).
#
# CKO Phase E / E1: corrections are a separate, additive artifact -- this script
# never touches _write_memory_entries.sh, the sidecar, or any existing entry/record
# (I-CKO8). Every record carries the stable chunk key
# (source_id, content_type, chunk_index), never chunks.id (I-CKO2). original_text
# is always retained verbatim alongside corrected_text; nothing is edited in place.
# Appending never rewrites the VALUES of existing records -- the whole file is
# replaced atomically with existing records unchanged plus the one new record.
# Absence of the corrections file is valid (no prior corrections for this source);
# this script creates it on first use rather than requiring it to pre-exist.
#
# Echoes the total record count for this source on stdout after the append;
# diagnostics go to stderr.
set -euo pipefail

SOURCE_ID="${1:?source_id required}"
CONTENT_TYPE="${2:?content_type required}"
CHUNK_INDEX="${3:?chunk_index required}"
ORIGINAL_TEXT="${4:?original_text required}"
CORRECTED_TEXT="${5:?corrected_text required}"
REASON="${6:?reason required}"
STATUS="${7:-active}"
MEM_DIR="${8:-/home/goclaw/.goclaw/memory/entries}"

case "$STATUS" in
  active|proposed|rolled_back) ;;
  *) echo "ERROR: status must be one of active|proposed|rolled_back, got: ${STATUS}" >&2
     exit 2 ;;
esac

if ! [[ "$CHUNK_INDEX" =~ ^[0-9]+$ ]]; then
  echo "ERROR: chunk_index must be a non-negative integer, got: ${CHUNK_INDEX}" >&2
  exit 2
fi

mkdir -p "$MEM_DIR"
CORRECTIONS_PATH="${MEM_DIR}/${SOURCE_ID}-corrections.json"
CREATED="$(date -u +%FT%TZ)"

STAGE_DIR="$(mktemp -d "${MEM_DIR}/.stage-corr-${SOURCE_ID}.XXXXXX")"
cleanup() { rm -rf "$STAGE_DIR"; }
trap cleanup EXIT

# P4-1 (I-NC27, AC-25): exclusive lock across read, merge AND rename -- not
# just the write -- because the race this closes is "two writers both read
# the old file before either renames". Same lock file path convention as
# media-worker's Python writer (server.py's _write_correction_record), on
# the shared goclaw-memory volume so this actually contends with it: flock()
# only excludes other processes locking the SAME path, and these two writers
# run in different containers, which is exactly what AC-25's cross-container
# case tests. Fd 200 is released automatically when the script exits (bash
# closes all fds on exit) -- no explicit unlock needed since the critical
# section below is the rest of this script.
exec 200>"${MEM_DIR}/.${SOURCE_ID}-corrections.lock"
flock -x 200

# Existing records, or an empty array if the file is absent or unreadable --
# absence is valid and never blocks this write (mirrors the sidecar's I-CKO3
# degrade-on-absence posture, applied here to a malformed/missing prior file).
EXISTING="[]"
if [[ -f "$CORRECTIONS_PATH" ]]; then
  EXISTING="$(jq -c '.records // []' "$CORRECTIONS_PATH" 2>/dev/null || echo '[]')"
fi

FINAL="$(jq -nc \
  --argjson existing "$EXISTING" \
  --arg sid "$SOURCE_ID" --arg ct "$CONTENT_TYPE" --argjson idx "$CHUNK_INDEX" \
  --arg orig "$ORIGINAL_TEXT" --arg corr "$CORRECTED_TEXT" --arg reason "$REASON" \
  --arg status "$STATUS" --arg created "$CREATED" '
  {
    source_id: $sid,
    records: ($existing + [{
      source_id: $sid,
      content_type: $ct,
      chunk_index: $idx,
      original_text: $orig,
      corrected_text: $corr,
      reason: $reason,
      status: $status,
      created: $created
    }])
  }' 2>/dev/null || true)"

if [[ -z "$FINAL" ]]; then
  echo "ERROR: corrections file assembly failed for ${SOURCE_ID}" >&2
  exit 1
fi

printf '%s' "$FINAL" > "${STAGE_DIR}/corrections.json.tmp"
if [[ ! -s "${STAGE_DIR}/corrections.json.tmp" ]]; then
  echo "ERROR: corrections file empty after assembly for ${SOURCE_ID}" >&2
  exit 1
fi

mv -f "${STAGE_DIR}/corrections.json.tmp" "$CORRECTIONS_PATH"

jq '.records | length' "$CORRECTIONS_PATH"
