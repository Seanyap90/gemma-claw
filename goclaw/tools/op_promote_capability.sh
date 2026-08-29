#!/usr/bin/env bash
# Operator-chat tool (ADR-29, OPERATOR-CHAT-SPEC.md Phase 1): promote a
# `proposed` capability to `active`.  Backs onto
# POST /capabilities/<name>/promote.
#
# THE ONLY PATH TO `active`.  ADR-19 requires this step be operator-
# confirmed and cite a succeeded run.  The operator agent's system prompt
# forbids calling this without an explicit user confirmation for THIS
# specific capability, but the server-side guard is what actually enforces
# the requirement (media-worker validates the referenced run exists and
# succeeded before promoting).
#
# Usage: op_promote_capability.sh <capability_name> <run_id> <notes>
set -u
NAME="$1"; RUN_ID="$2"; NOTES="$3"
BODY=$(jq -nc --arg r "$RUN_ID" --arg n "$NOTES" '{run_id:$r, notes:$n}')
curl -sS --max-time 15 -X POST \
  -H 'Content-Type: application/json' \
  -H "X-API-Key: ${MEDIA_WORKER_API_KEY:-}" \
  --data "$BODY" \
  "http://media-worker:9000/capabilities/${NAME}/promote"
