#!/usr/bin/env bash
# Args: <source_id> <content_type> <original_text> <corrected_text> <reason> [locator]
# CKO Phase E / E2: submit a correction from chat. Mirrors reinspect.sh's
# curl/status-code/render conventions exactly.
#
# content_type must be "transcript" or "visual", matching a prior retrieve.sh
# or digest.sh result's own "(content_type)" field. original_text must be a
# verbatim substring copied from that same prior result -- never invented --
# because /correct resolves by snapshot (does this text literally occur in a
# chunk?), not by locator alone (a chunk's stored timestamp is only its FIRST
# [mm:ss], not its span). locator is optional and used only to disambiguate
# when original_text matches more than one chunk.
SID="$1"; CONTENT_TYPE="$2"; ORIGINAL="$3"; CORRECTED="$4"; REASON="$5"; LOCATOR="${6:-}"

BODY=$(jq -nc --arg s "$SID" --arg ct "$CONTENT_TYPE" --arg o "$ORIGINAL" \
  --arg c "$CORRECTED" --arg r "$REASON" --arg l "$LOCATOR" \
  '{source_id:$s, content_type:$ct, original_text:$o, corrected_text:$c,
    reason:$r, locator:$l}')

# Same distinct-transport-failure-vs-HTTP-error split as reinspect.sh: curl
# without -f exits 0 on an HTTP error, so the `||` branch fires only when
# media-worker itself is unreachable.
RESP=$(curl -sS --max-time 30 -w '\n%{http_code}' \
  -X POST http://media-worker:9000/correct \
  -H 'Content-Type: application/json' -H "X-API-Key: ${MEDIA_WORKER_API_KEY:-}" \
  --data "$BODY" 2>/dev/null) \
  || { echo "(correction system unreachable: media-worker is not responding)"; exit 0; }

CODE=${RESP##*$'\n'}
PAYLOAD=${RESP%$'\n'*}

case "$CODE" in
  400) echo "(correction rejected: $(echo "$PAYLOAD" | jq -r '.answer // "bad request"'))"; exit 0 ;;
  500) echo "(correction system error: $(echo "$PAYLOAD" | jq -r '.answer // "write failed"'))"; exit 0 ;;
esac

echo "$PAYLOAD" | jq -r '
  if .status == "ok" then
    "recorded: \(.answer)"
  elif .status == "snapshot_not_found" then
    "not found: \(.answer)"
  elif .status == "ambiguous_unresolvable" then
    "ambiguous: \(.answer)"
  else
    "\(.answer)"
  end' 2>/dev/null \
  || echo "(correction system returned an unreadable response: HTTP $CODE)"
