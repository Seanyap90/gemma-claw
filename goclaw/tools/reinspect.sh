#!/usr/bin/env bash
SID="$1"; TS="$2"; Q="$3"
BODY=$(jq -nc --arg s "$SID" --arg t "$TS" --arg q "$Q" \
  '{source_id:$s, timestamp:$t, question:$q}')
RESP=$(curl -sS --max-time 500 -X POST http://media-worker:9000/reinspect \
  -H 'Content-Type: application/json' --data "$BODY") \
  || { echo "(visual system busy or unavailable)"; exit 0; }
echo "$RESP" | jq -r '
  if .status == "ok" then
    "answer: \(.answer)" + (if .frame_path then "\nframe: \(.frame_path)" else "" end)
  else
    "\(.answer)"
  end'
