#!/usr/bin/env bash
# _index_chunks.sh <source_id>
curl -sS --fail-with-body --max-time 300 -X POST http://media-worker:9000/index \
  -H 'Content-Type: application/json' -H "X-API-Key: ${MEDIA_WORKER_API_KEY:-}" \
  --data "$(jq -nc --arg s "$1" '{source_id:$s}')"
