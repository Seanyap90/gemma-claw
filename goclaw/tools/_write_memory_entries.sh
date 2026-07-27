#!/usr/bin/env bash
# Args: <metadata-json> <gen-json> <raw-transcript> <source> [mem-dir] [visual-frames-json]
# Writes ${VID}-NNN.md (transcript) and, if visual-frames-json non-empty, ${VID}-visual-NNN.md.
# Echoes the TOTAL entry count on stdout; all diagnostics go to stderr.
#
# Non-destructive re-ingest (CKO A4): new entries are written to a staging
# directory first and only moved into place (atomic same-filesystem rename,
# per file -- the idiom already used for the manifest write) once every entry
# for this source is durable. Stale chunks left over from a shorter previous
# run are removed only as the final step, after all new content is in place,
# so an interruption never leaves the source with less content than before.
#
# CKO Phase C1/I-CKO5: when CKO_LEVEL1A is unset or "0", none of the below
# sidecar logic runs and behavior is byte-identical to pre-Phase-C. When it is
# set, each visual frame object in visual-frames-json may additionally carry
# on_screen_text/commands/entities/extraction_method/evidence (SPEC §4.2);
# these become one sidecar record per source at
# ${MEM_DIR}/${VID}-sidecar.json, keyed by the SAME stable
# (source_id, content_type, chunk_index) as the corresponding .md entry --
# never chunks.id (I-CKO2). Fields absent from a frame degrade to empty
# (I-CKO3) rather than failing ingest; `confidence` is never emitted (SPEC
# §4.2 -- no calibration procedure exists yet). Absence of the sidecar file
# is valid: it is deleted, not left stale, when the flag is off or a source
# has no structured content, so a re-ingest never leaves file state that
# contradicts the current flag/content (mirrors A4's stale-chunk cleanup).
set -euo pipefail

META="${1:?metadata required}"
GEN="${2:?gen required}"
RAW="${3:?transcript required}"
SOURCE="${4:?source required}"
MEM_DIR="${5:-/home/goclaw/.goclaw/memory/entries}"
VISUAL_FRAMES="${6:-}"
CHUNK_WORDS="${CHUNK_WORDS:-200}"
CKO_LEVEL1A="${CKO_LEVEL1A:-0}"

mkdir -p "$MEM_DIR"

VID="$(printf '%s' "$META" | jq -r '.video_id // "video"')"
TITLE="$(printf '%s' "$META" | jq -r '.title // ""')"
CHANNEL="$(printf '%s' "$META" | jq -r '.channel // ""')"
URL="$(printf '%s' "$META" | jq -r '.url // ""')"
UPLOAD="$(printf '%s' "$META" | jq -r '.upload_date // ""')"
SUMMARY="$(printf '%s' "$GEN" | jq -r '.summary // ""')"
TAGS="$(printf '%s' "$GEN" | jq -c '.tags // []')"
INGESTED="$(date +%F)"

STAGE_DIR="$(mktemp -d "${MEM_DIR}/.stage-${VID}.XXXXXX")"
cleanup() { rm -rf "$STAGE_DIR"; }
trap cleanup EXIT

total=0
declare -A NEW_SET
declare -a STRUCTURED_RECORDS
# write_chunk <body> <wtype> <infix> <seq(3-digit)> [frame-json]
write_chunk() {
  local body="$1" wtype="$2" infix="$3" seq="$4" frame_json="${5:-}" out idx kind name record
  idx=$((10#$seq))                                   # "001"->1, "010"->10 (base-10)
  [ "$wtype" = video_visual ] && kind=visual || kind=transcript
  name="${VID}${infix}-${seq}.md"
  out="${STAGE_DIR}/${name}"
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
  NEW_SET["$name"]=1
  total=$((total + 1))

  # Level 1a sidecar record (SPEC §4.2), keyed to this exact chunk. Any
  # malformed frame_json degrades this one record to skipped, never aborts
  # ingest (I-CKO3).
  if [[ "$kind" == "visual" && "$CKO_LEVEL1A" != "0" && -n "$frame_json" ]]; then
    record="$(printf '%s' "$frame_json" | jq -c \
      --arg sid "$VID" --argjson idx "$idx" '
      {
        source_id: $sid,
        content_type: "visual",
        chunk_index: $idx,
        on_screen_text: (.on_screen_text // ""),
        commands: (.commands // []),
        entities: (.entities // []),
        extraction_method: (.extraction_method // ""),
        evidence: (.evidence // .timestamp // "")
      }' 2>/dev/null || true)"
    [[ -n "$record" ]] && STRUCTURED_RECORDS+=("$record")
  fi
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
  while IFS= read -r frame_json; do
    seq="$(printf '%s' "$frame_json" | jq -r '.seq')"
    ts="$(printf '%s' "$frame_json" | jq -r '.timestamp')"
    text="$(printf '%s' "$frame_json" | jq -r '.text')"
    write_chunk "${ts} ${text}" "video_visual" "-visual" "$(printf '%03d' "$seq")" "$frame_json"
  done < <(printf '%s' "$VISUAL_FRAMES" | jq -c '.[]')
fi

# All new entries are durable in the staging dir. Move each into place with an
# atomic same-filesystem rename (mirrors the manifest's temp-plus-rename idiom).
for name in "${!NEW_SET[@]}"; do
  mv -f "${STAGE_DIR}/${name}" "${MEM_DIR}/${name}"
done

# Only now remove stale chunks left over from a longer previous run for this
# source -- every new chunk is already durably in place, so an interruption
# during this cleanup can only ever leave a stale extra file behind, never
# lose content.
for old in "${MEM_DIR}/${VID}"-*.md; do
  [[ -e "$old" ]] || continue
  base="$(basename "$old")"
  [[ -z "${NEW_SET[$base]+x}" ]] && rm -f "$old"
done

# Level 1a sidecar (SPEC §4.2): one file per source, written atomically
# (temp-plus-rename, same idiom as the entries above and the manifest).
# Absence is valid -- when the flag is off or there is no structured content,
# any stale sidecar from a previous flagged-on run is removed instead of left
# behind, so file state never contradicts the current flag/content.
SIDECAR_PATH="${MEM_DIR}/${VID}-sidecar.json"
if [[ "$CKO_LEVEL1A" != "0" && "${#STRUCTURED_RECORDS[@]}" -gt 0 ]]; then
  if printf '%s\n' "${STRUCTURED_RECORDS[@]}" | \
      jq -cs --arg sid "$VID" '{source_id:$sid, records:.}' \
      > "${STAGE_DIR}/sidecar.json.tmp" 2>/dev/null; then
    mv -f "${STAGE_DIR}/sidecar.json.tmp" "$SIDECAR_PATH" || \
      echo "WARN: sidecar rename failed for ${VID}; sidecar omitted (I-CKO3)" >&2
  else
    echo "WARN: sidecar assembly failed for ${VID}; sidecar omitted (I-CKO3)" >&2
  fi
else
  rm -f "$SIDECAR_PATH" 2>/dev/null || true
fi

echo "$total"
