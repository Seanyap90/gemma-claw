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

# T-2 (RETRIEVAL-SPEC ADR-RS7 / I-RS6, RBC-3): TOOL_STATUS_LINES (default 0 =
# off, byte-identical to before T-2) -- the one flag shared with retrieve.sh
# and digest.sh. On (=1) the script never prints empty output and never lets
# "nothing found" read as "the source lacks the answer":
#  - empty or unreadable body -> explicit line with the HTTP code;
#  - HTTP 404 -> unknown-id line (no such server response today; reserved);
#  - status "no_candidate" -> /reinspect returns this both for an unknown or
#    mistyped source_id and for a real source with no frame near the
#    timestamp (it cannot tell them apart yet), so the line names both causes;
#  - `scope_resolved` / `unknown_source_ids`, if /reinspect ever returns them
#    (same shape as /retrieve), are reported.
if [ "${TOOL_STATUS_LINES:-0}" = "1" ]; then
  NOTE='this does NOT mean the source lacks the answer'
  if [ "$CODE" = "404" ]; then
    echo "(unknown source_id $SID — nothing retrieved; $NOTE)"; exit 0
  fi
  if [ -z "${PAYLOAD//[[:space:]]/}" ]; then
    echo "(visual system returned an empty response: HTTP $CODE — nothing retrieved; $NOTE)"; exit 0
  fi
  OUT=$(echo "$PAYLOAD" | jq -r --arg s "$SID" --arg t "$TS" --arg code "$CODE" --arg note "$NOTE" '
    def aslist: if . == null then [] elif type == "array" then . else [.] end;
    ((.scope_resolved | aslist)[] | "(source_id \(.from) resolved to \(.to))"),
    ((.unknown_source_ids | aslist)[] | "(unknown source_id \(.) — nothing retrieved; \($note))"),
    ( if (.unknown_source_ids | aslist | length) > 0 then empty
      elif .status == "no_candidate" then
        "(no frame found near \($t) in source_id \($s) — the id may be mistyped or unknown, or the source has no frame near that time; nothing retrieved; \($note))"
      elif .status == "ok" and ((.answer // "") | test("\\S") | not) then
        "(the visual model gave no answer for the frame near \($t)"
        + (if .frame_path then "; frame: /\(.frame_path | ltrimstr("/"))" else "" end)
        + " — \($note))"
      elif .status == "ok" then
        "answer: \(.answer)" + (if .frame_path then "\nframe: /\(.frame_path | ltrimstr("/"))" else "" end)
      elif ((.answer // "") | test("\\S")) then
        "\(.answer)"
      else
        "(visual system returned no answer: HTTP \($code) — nothing retrieved; \($note))"
      end )' 2>/dev/null)
  if [ -z "$OUT" ]; then
    OUT="(visual system returned an unreadable response: HTTP $CODE — nothing retrieved; $NOTE)"
  fi
  printf '%s\n' "$OUT"
  exit 0
fi

echo "$PAYLOAD" | jq -r '
  if .status == "ok" then
    "answer: \(.answer)" + (if .frame_path then "\nframe: /\(.frame_path | ltrimstr("/"))" else "" end)
  else
    "\(.answer)"
  end' 2>/dev/null \
  || echo "(visual system returned an unreadable response: HTTP $CODE)"
