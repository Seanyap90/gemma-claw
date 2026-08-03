#!/usr/bin/env bash
# Helper (not allowlisted; only ever invoked by transcribe_and_store.sh).
# Calls the media-worker's /ingest and echoes its JSON:
#   { "metadata": {...}, "transcript": "...", "source": "captions|whisper" }
set -euo pipefail

MEDIA_URL="${MEDIA_URL:-http://media-worker:9000}"
URL="${1:?url required}"
VISUAL="${INGEST_VISUAL:-false}"

# --max-time is generous: the Whisper fallback transcribes on CPU and can run
# for several minutes on a longer video.
curl -sS --fail-with-body --max-time 3600 \
  -X POST "${MEDIA_URL}/ingest" \
  -H 'Content-Type: application/json' -H "X-API-Key: ${MEDIA_WORKER_API_KEY:-}" \
  --data "$(jq -nc --arg u "$URL" --argjson v "$VISUAL" '{url: $u, visual: $v}')"
