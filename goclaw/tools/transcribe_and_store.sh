#!/usr/bin/env bash
# The ONLY exec-allowlisted command. The model calls:
#     transcribe_and_store.sh "<youtube-url>"
#
# Everything here is deterministic. The only model-influenced value is the URL
# argument, which is validated and canonicalized to a bare watch URL before use.
# The bounded, model-generated part (summary + tags) is produced by a separate
# helper and schema-validated before anything is written.
set -euo pipefail

TOOLS_DIR="${TOOLS_DIR:-/tools}"
MEM_DIR="${MEM_DIR:-/home/goclaw/.goclaw/memory/entries}"

URL_RAW="${1:-}"
if [[ -z "$URL_RAW" ]]; then
  echo "ERROR: no URL provided" >&2
  exit 2
fi

# --- validate + canonicalize: pull an 11-char video id out of common forms ---
VID=""
if [[ "$URL_RAW" =~ (v=|/shorts/|youtu\.be/)([A-Za-z0-9_-]{11}) ]]; then
  VID="${BASH_REMATCH[2]}"
elif [[ "$URL_RAW" =~ ^[A-Za-z0-9_-]{11}$ ]]; then
  VID="$URL_RAW"
fi
if [[ -z "$VID" ]]; then
  echo "ERROR: could not parse a YouTube video id from: $URL_RAW" >&2
  exit 3
fi
URL="https://www.youtube.com/watch?v=${VID}"

# --- 1. DETERMINISTIC: transcript + metadata from the media-worker ----------
if ! RESP="$("$TOOLS_DIR/_acquire_and_meta.sh" "$URL")"; then
  echo "ERROR: transcription service failed for $URL" >&2
  exit 4
fi
META="$(printf '%s' "$RESP" | jq -c '.metadata')"
RAW="$(printf '%s' "$RESP" | jq -r '.transcript')"
SOURCE="$(printf '%s' "$RESP" | jq -r '.source')"
VISUAL_JSON="$(printf '%s' "$RESP" | jq -c '.visual // null')"
VISUAL_FRAMES="$(printf '%s' "$RESP" | jq -c '.visual.frames // []')"
VISUAL_MANIFEST="$(printf '%s' "$RESP" | jq -c '.visual | del(.frames) // null')"
if [[ -z "$RAW" || "$RAW" == "null" ]]; then
  echo "ERROR: empty transcript for $URL" >&2
  exit 5
fi

# --- 2. VARIABLE but VALIDATED: {summary, tags} (never blocks ingest) -------
GEN="$("$TOOLS_DIR/_model_metadata.sh" "$RAW" 2>/dev/null || true)"
if ! printf '%s' "$GEN" | jq -e '.summary and (.tags | type == "array")' >/dev/null 2>&1; then
  GEN="$("$TOOLS_DIR/_model_metadata.sh" "$RAW" 2>/dev/null || true)"   # one retry
  if ! printf '%s' "$GEN" | jq -e '.summary and (.tags | type == "array")' >/dev/null 2>&1; then
    GEN='{"summary":"","tags":[]}'   # enrichment failed; store transcript anyway
  fi
fi

# --- 3. DETERMINISTIC: chunk + write one memory entry per chunk -------------
COUNT="$("$TOOLS_DIR/_write_memory_entries.sh" "$META" "$GEN" "$RAW" "$SOURCE" "$MEM_DIR" "$VISUAL_FRAMES")"

TITLE="$(printf '%s' "$META" | jq -r '.title // "unknown"')"

# VR-C2: distinct-visual count, manifest field only (no entry/sidecar change).
# `frames_with_content` above is left exactly as-is (SPEC §5.3, I-CKO10 —
# prior recorded values must stay comparable). This is a second, additional
# field: the number of distinct visuals in the source after collapsing
# near-identical consecutive captions, using the SAME deterministic
# token-set (Jaccard) similarity and the SAME 0.55 threshold as VR-C1's
# digest-time collapse (goclaw/tools/digest.sh's group_visual), which is
# VR-B1's measured value (eval/runs/vr-b1/results.md) and, per I-VR5, not
# independently configurable. Computed over the whole source in timeline
# order (frames are already seq-ordered), not per digest window. If the
# value cannot be computed, it is omitted rather than failing ingest
# (I-CKO3) — chunks_written/visual above are unaffected either way.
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

MANIFEST="${MEM_DIR}/${VID}-manifest.json"
jq -nc \
  --arg id "$VID" --arg title "$TITLE" --arg src "$SOURCE" \
  --argjson n "$COUNT" --arg ts "$(date -u +%FT%TZ)" \
  --argjson visual "$VISUAL_MANIFEST" \
  --argjson distinct "$DISTINCT_VISUAL_ARG" \
  '{source_id:$id, source_type:"youtube_video", title:$title,
    ingest_timestamp:$ts, transcript_source:$src, chunks_written:$n,
    visual_pass: ($visual != null and (($visual.frames_with_content // 0) > 0)),
    visual: $visual}
   + (if $distinct != null then {visual_distinct_count: $distinct} else {} end)' \
  > "${MANIFEST}.tmp"
mv -f "${MANIFEST}.tmp" "$MANIFEST"      # atomic rename on the same filesystem

if "$TOOLS_DIR/_index_chunks.sh" "$VID" >/dev/null 2>&1; then
  echo "Ingested \"$TITLE\" (id=${VID}, source=${SOURCE}) — wrote ${COUNT} memory chunk(s). You can now ask questions about it."
else
  echo "WARN: retrieval index update failed for $VID" >&2   # never blocks ingest
  echo "Ingested \"$TITLE\" (id=${VID}, source=${SOURCE}) — wrote ${COUNT} memory chunk(s), but indexing failed: the source is stored but not yet searchable. Run a reindex to make it queryable."
fi
