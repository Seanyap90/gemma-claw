#!/usr/bin/env bash
# digest.sh <video-id>
# Whole-video read (Option 1): returns EVERY chunk of one video in timeline order —
# transcript and visual interleaved — for summaries / deep dives. Distinct from
# retrieve.sh, which returns a top-k relevance slice for pinpoint questions.
VID="$1"
RESP=$(curl -sS --max-time 30 -X POST http://media-worker:9000/digest \
  -H 'Content-Type: application/json' --data "$(jq -nc --arg s "$VID" '{source_id:$s}')") \
  || { echo "(digest unavailable)"; exit 0; }
echo "$RESP" | jq -r '.chunks[] |
  "[\(.timestamp // "--:--")] (\(.content_type)) \(.text)" +
  (if .frame_path then "\nframe: /\(.frame_path | ltrimstr("/"))" else "" end) +
  "\n---"'
