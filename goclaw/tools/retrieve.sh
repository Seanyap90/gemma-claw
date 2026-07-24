#!/usr/bin/env bash
Q="$1"; SID="${2:-}"
BODY=$(jq -nc --arg q "$Q" --arg s "$SID" \
  '{q:$q} + (if $s=="" then {} else {source_id:$s} end)')
RESP=$(curl -sS --max-time 20 -X POST http://media-worker:9000/retrieve \
  -H 'Content-Type: application/json' --data "$BODY") \
  || { echo "(retrieval unavailable)"; exit 0; }
echo "$RESP" | jq -r '.results[] |
  "[\(.timestamp // "--:--")] (\(.content_type)) \(.text[0:300])" +
  (if .frame_path then "\nframe: /\(.frame_path | ltrimstr("/"))" else "" end) +
  "\n---"'
