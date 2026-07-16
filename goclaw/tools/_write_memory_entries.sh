#!/usr/bin/env bash
# Helper (not allowlisted). Chunks the transcript to ~word-bounded pieces and
# writes one Markdown memory entry per chunk, each carrying shared frontmatter
# (so a single retrieved chunk still knows the video, source and summary).
# Prints the number of chunks written.
#
# Args: <metadata-json> <gen-json> <raw-transcript> <source> [mem-dir]
set -euo pipefail

META="${1:?metadata required}"
GEN="${2:?gen required}"
RAW="${3:?transcript required}"
SOURCE="${4:?source required}"
MEM_DIR="${5:-/home/goclaw/.goclaw/memory/entries}"
CHUNK_WORDS="${CHUNK_WORDS:-200}"   # keep entries under goclaw's ~2000-char prompt cap

mkdir -p "$MEM_DIR"

VID="$(printf '%s' "$META" | jq -r '.video_id // "video"')"
TITLE="$(printf '%s' "$META" | jq -r '.title // ""')"
CHANNEL="$(printf '%s' "$META" | jq -r '.channel // ""')"
URL="$(printf '%s' "$META" | jq -r '.url // ""')"
UPLOAD="$(printf '%s' "$META" | jq -r '.upload_date // ""')"
SUMMARY="$(printf '%s' "$GEN" | jq -r '.summary // ""')"
TAGS="$(printf '%s' "$GEN" | jq -c '.tags // []')"
INGESTED="$(date +%F)"

# Re-ingesting a video is idempotent: drop its old chunks first.
find "$MEM_DIR" -maxdepth 1 -name "${VID}-*.md" -delete 2>/dev/null || true

n=0
write_one() {
  local body="$1" seq out
  n=$((n + 1))
  seq="$(printf '%03d' "$n")"
  out="${MEM_DIR}/${VID}-${seq}.md"
  {
    echo "---"
    echo "type: video_transcript"
    echo "video_id: ${VID}"
    echo "chunk: ${n}"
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
    printf '# %s — part %s\n\n' "${TITLE:-$VID}" "$n"
    printf '%s' "$body"
  } > "$out"
  if [[ ! -s "$out" ]]; then
    echo "ERROR: chunk $out missing or empty after write" >&2   # stderr only
    exit 1                    # stdout stays the integer count (Invariant I4)
  fi
}

buf=""
cur=0
while IFS= read -r line || [[ -n "$line" ]]; do
  words="$(printf '%s' "$line" | wc -w | tr -d ' ')"
  buf+="${line}"$'\n'
  cur=$((cur + words))
  if (( cur >= CHUNK_WORDS )); then
    write_one "$buf"
    buf=""
    cur=0
  fi
done <<< "$RAW"

# flush any remainder that still has non-whitespace content
if [[ -n "${buf//[$'\n\t ']/}" ]]; then
  write_one "$buf"
fi

echo "$n"
