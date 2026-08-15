#!/usr/bin/env bash
Q="$1"; SID="${2:-}"
# P11-3 (ADR-21): the second arg may still be one source_id (unchanged,
# byte-identical body to before this task) or a comma-separated set for a
# folder/multi-note scope, e.g. "id1,id2,id3" -> {"source_ids":["id1","id2","id3"]}.
# The exact grounding-instruction format the model is told to produce is
# P11-4's decision, coupled to the enforcement option chosen there -- this
# script only needs to be able to carry a set once one arrives.
if [[ "$SID" == *,* ]]; then
  BODY=$(jq -nc --arg q "$Q" --arg s "$SID" \
    '{q:$q, source_ids: ($s | split(","))}')
else
  BODY=$(jq -nc --arg q "$Q" --arg s "$SID" \
    '{q:$q} + (if $s=="" then {} else {source_id:$s} end)')
fi
RESP=$(curl -sS --max-time 20 -X POST http://media-worker:9000/retrieve \
  -H 'Content-Type: application/json' -H "X-API-Key: ${MEDIA_WORKER_API_KEY:-}" \
  --data "$BODY") \
  || { echo "(retrieval unavailable)"; exit 0; }
# CKO Phase E / E3: when CKO_CORRECTIONS is on and a result was corrected,
# media-worker's /retrieve already returns the CORRECTED text in .text plus
# a `corrections` array -- render that attribution here (AC-9: never let
# corrected text reach the model looking like unmodified original
# extraction). Flag off, or no correction applied: `.corrected` is absent
# and this line renders as empty, byte-identical to pre-E3.
echo "$RESP" | jq -r '.results[] |
  "[\(.timestamp // "--:--")] (\(.content_type)) \(.text)" +
  (if .frame_path then "\nframe: /\(.frame_path | ltrimstr("/"))" else "" end) +
  (if .corrected then "\ncorrected: " + (.corrections | map(
     "\"" + .original_text + "\" -> \"" + .corrected_text + "\" (reason: " + .reason + ")"
   ) | join("; ")) else "" end) +
  "\n---"'
