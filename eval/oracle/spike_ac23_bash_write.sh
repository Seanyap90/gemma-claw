#!/usr/bin/env bash
# P1-1 AC-23 differential, isolated -- bash side.
# Replays the SAME captured (meta, gen, transcript, source, visual) tuple
# spike_ac23_capture_and_write.py wrote to
# /home/goclaw/.goclaw/memory/ac23-shared/input/<sid>.json through the REAL
# bash writer (_write_memory_entries.sh + transcribe_and_store.sh's manifest
# assembly, copied here verbatim), into a scratch dir -- so the two writers
# are compared on IDENTICAL input, isolating the write-path port from the
# visual pass's inherent nondeterminism (SMOLVLM_TEMPERATURE=0.3, no seed).
#
# Run inside goclaw: bash /tools/spike_ac23_bash_write.sh <source_id>
set -euo pipefail

SID="${1:?source_id required}"
SHARED=/home/goclaw/.goclaw/memory/ac23-shared
INPUT="${SHARED}/input/${SID}.json"
BASH_OUT="${SHARED}/bash/${SID}"
TOOLS_DIR="${TOOLS_DIR:-/tools}"

mkdir -p "$BASH_OUT"

META="$(jq -c '.meta' "$INPUT")"
GEN="$(jq -c '.gen' "$INPUT")"
RAW="$(jq -r '.transcript' "$INPUT")"
SOURCE="$(jq -r '.source' "$INPUT")"
VISUAL_FRAMES="$(jq -c '.visual.frames // []' "$INPUT")"
VISUAL_MANIFEST="$(jq -c '.visual | del(.frames) // null' "$INPUT")"

COUNT="$("$TOOLS_DIR/_write_memory_entries.sh" "$META" "$GEN" "$RAW" "$SOURCE" "$BASH_OUT" "$VISUAL_FRAMES")"
TITLE="$(printf '%s' "$META" | jq -r '.title // "unknown"')"

# Verbatim from transcribe_and_store.sh's distinct-visual-count block.
DISTINCT_VISUAL_JQ='
def tokens: (. // "" | ascii_downcase | [scan("[a-z0-9]+")] | unique);
def jaccard($a; $b):
  ($a + $b | unique | length) as $u
  | (($a | length) + ($b | length) - $u) as $i
  | if $u == 0 then 1 else ($i / $u) end;
reduce (map(.text) | .[]) as $t (
  {n: 0, prev: null};
  ($t | tokens) as $tk
  | if .prev == null then {n: 1, prev: $tk}
    elif jaccard(.prev; $tk) >= 0.55 then {n: .n, prev: $tk}
    else {n: (.n + 1), prev: $tk}
    end
) | .n
'
DISTINCT_VISUAL_COUNT="$(printf '%s' "$VISUAL_FRAMES" | jq "$DISTINCT_VISUAL_JQ" 2>/dev/null || true)"
if [[ "$DISTINCT_VISUAL_COUNT" =~ ^[0-9]+$ ]]; then
  DISTINCT_VISUAL_ARG="$DISTINCT_VISUAL_COUNT"
else
  DISTINCT_VISUAL_ARG="null"
fi

MANIFEST="${BASH_OUT}/${SID}-manifest.json"
jq -nc \
  --arg id "$SID" --arg title "$TITLE" --arg src "$SOURCE" \
  --argjson n "$COUNT" --arg ts "$(date -u +%FT%TZ)" \
  --argjson visual "$VISUAL_MANIFEST" \
  --argjson distinct "$DISTINCT_VISUAL_ARG" \
  '{source_id:$id, source_type:"youtube_video", title:$title,
    ingest_timestamp:$ts, transcript_source:$src, chunks_written:$n,
    visual_pass: ($visual != null and (($visual.frames_with_content // 0) > 0)),
    visual: $visual}
   + (if $distinct != null then {visual_distinct_count: $distinct} else {} end)' \
  > "${MANIFEST}.tmp"
mv -f "${MANIFEST}.tmp" "$MANIFEST"

echo "${SID}: bash writer wrote ${COUNT} chunks to ${BASH_OUT}"
