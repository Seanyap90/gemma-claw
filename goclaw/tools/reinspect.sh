#!/usr/bin/env bash
SID="$1"; TS="$2"; Q="$3"
BODY=$(jq -nc --arg s "$SID" --arg t "$TS" --arg q "$Q" \
  '{source_id:$s, timestamp:$t, question:$q}')

# Capture the body and the HTTP status separately. curl without -f exits 0 on an
# HTTP error, so the `||` branch fires only on a transport failure — i.e. the
# media-worker is unreachable, which is NOT the same as a held ingest lock (423).
# Reporting both as "busy" once masked a dead container for hours; keep them distinct.
RESP=$(curl -sS --max-time 500 -w '\n%{http_code}' \
  -X POST http://media-worker:9000/reinspect \
  -H 'Content-Type: application/json' -H "X-API-Key: ${MEDIA_WORKER_API_KEY:-}" \
  --data "$BODY" 2>/dev/null) \
  || { echo "(visual system unreachable: media-worker is not responding)"; exit 0; }

CODE=${RESP##*$'\n'}
PAYLOAD=${RESP%$'\n'*}

case "$CODE" in
  423) echo "(visual system busy: an ingest is in progress)"; exit 0 ;;
  503) echo "(visual system unavailable: the visual model is not installed)"; exit 0 ;;
esac

echo "$PAYLOAD" | jq -r '
  if .status == "ok" then
    "answer: \(.answer)" + (if .frame_path then "\nframe: /\(.frame_path | ltrimstr("/"))" else "" end)
  else
    "\(.answer)"
  end' 2>/dev/null \
  || echo "(visual system returned an unreadable response: HTTP $CODE)"
