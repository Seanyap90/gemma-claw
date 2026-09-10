#!/usr/bin/env bash
# Operator-chat tool (ADR-29, OPERATOR-CHAT-SPEC.md Phase 1): patch one field
# on a capability gap's draft.  Backs onto PATCH /capability_gaps/<id>.
#
# Usage: op_draft_capability.sh <gap_id> <field> <json_value>
#   The third arg is passed AS JSON via jq --argjson, so a string field must
#   be quoted like `"my name"` including the surrounding quotes; an object
#   or array field is passed as bare JSON.  This mirrors what the media-
#   worker endpoint expects on the wire.
set -u
GAP_ID="$1"; FIELD="$2"; VALUE="$3"
BODY=$(jq -nc --arg f "$FIELD" --argjson v "$VALUE" '{($f): $v}')
curl -sS --max-time 15 -X PATCH \
  -H 'Content-Type: application/json' \
  -H "X-API-Key: ${MEDIA_WORKER_API_KEY:-}" \
  --data "$BODY" \
  "http://media-worker:9000/capability_gaps/${GAP_ID}"
