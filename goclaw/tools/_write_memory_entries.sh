#!/usr/bin/env bash
# Args: <metadata-json> <gen-json> <raw-transcript> <source> [mem-dir] [visual-frames-json]
# Writes ${VID}-NNN.md (transcript) and, if visual-frames-json non-empty, ${VID}-visual-NNN.md.
# Echoes the TOTAL entry count on stdout; all diagnostics go to stderr.
set -euo pipefail

META="${1:?metadata required}"
GEN="${2:?gen required}"
RAW="${3:?transcript required}"
SOURCE="${4:?source required}"
MEM_DIR="${5:-/home/goclaw/.goclaw/memory/entries}"
VISUAL_FRAMES="${6:-}"
CHUNK_WORDS="${CHUNK_WORDS:-200}"

mkdir -p "$MEM_DIR"

VID="$(printf '%s' "$META" | jq -r '.video_id // "video"')"
TITLE="$(printf '%s' "$META" | jq -r '.title // ""')"
CHANNEL="$(printf '%s' "$META" | jq -r '.channel // ""')"
URL="$(printf '%s' "$META" | jq -r '.url // ""')"
UPLOAD="$(printf '%s' "$META" | jq -r '.upload_date // ""')"
SUMMARY="$(printf '%s' "$GEN" | jq -r '.summary // ""')"
TAGS="$(printf '%s' "$GEN" | jq -c '.tags // []')"
INGESTED="$(date +%F)"

# Re-ingest is idempotent: drop ALL prior entries for this id (transcript + visual).
find "$MEM_DIR" -maxdepth 1 -name "${VID}-*.md" -delete 2>/dev/null || true

total=0
# write_chunk <body> <wtype> <infix> <seq(3-digit)>
write_chunk() {
  local body="$1" wtype="$2" infix="$3" seq="$4" out idx kind
  idx=$((10#$seq))                                   # "001"->1, "010"->10 (base-10)
  [ "$wtype" = video_visual ] && kind=visual || kind=transcript
  out="${MEM_DIR}/${VID}${infix}-${seq}.md"
  {
    echo "---"
    echo "type: ${wtype}"
    echo "source_type: youtube_video"
    echo "source_id: ${VID}"
    echo "video_id: ${VID}"
    echo "chunk: ${idx}"
    printf 'title: %s\n'   "$(jq -nc --arg v "$TITLE"   '$v')"
    printf 'channel: %s\n' "$(jq -nc --arg v "$CHANNEL" '$v')"
    echo "url: ${URL}"
    echo "upload_date: \"${UPLOAD}\""
    echo "ingested: ${INGESTED}"
    echo "source: ${SOURCE}"
    echo "tags: ${TAGS}"
    printf 'summary: %s\n' "$(jq -nc --arg v "$SUMMARY" '$v')"
    echo "---"
    echo
    printf '# %s — %s part %s\n\n' "${TITLE:-$VID}" "$kind" "${idx}"
    printf '%s' "$body"
  } > "$out"
  if [[ ! -s "$out" ]]; then
    echo "ERROR: chunk $out missing or empty after write" >&2
    exit 1
  fi
  total=$((total + 1))
}

# chunk_stream <raw-text> <wtype> <infix> — word-bounded ~CHUNK_WORDS chunks
chunk_stream() {
  local raw="$1" wtype="$2" infix="$3" buf="" cur=0 seqnum=0 words line
  while IFS= read -r line || [[ -n "$line" ]]; do
    words="$(printf '%s' "$line" | wc -w | tr -d ' ')"
    buf+="${line}"$'\n'; cur=$((cur + words))
    if (( cur >= CHUNK_WORDS )); then
      seqnum=$((seqnum + 1))
      write_chunk "$buf" "$wtype" "$infix" "$(printf '%03d' "$seqnum")"
      buf=""; cur=0
    fi
  done <<< "$raw"
  if [[ -n "${buf//[$'\n\t ']/}" ]]; then
    seqnum=$((seqnum + 1))
    write_chunk "$buf" "$wtype" "$infix" "$(printf '%03d' "$seqnum")"
  fi
}

chunk_stream "$RAW" "video_transcript" ""
if [[ -n "${VISUAL_FRAMES//[$'\n\t ']/}" ]]; then
  while IFS=$'\t' read -r seq ts text; do
    write_chunk "${ts} ${text}" "video_visual" "-visual" "$(printf '%03d' "$seq")"
  done < <(printf '%s' "$VISUAL_FRAMES" | jq -r '.[] | "\(.seq)\t\(.timestamp)\t\(.text)"')
fi

echo "$total"
