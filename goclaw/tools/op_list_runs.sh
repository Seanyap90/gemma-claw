#!/usr/bin/env bash
# Operator-chat tool (ADR-29, OPERATOR-CHAT-SPEC.md Phase 1): list recent
# runs for a named capability.  Backs onto GET /capabilities/<name>/runs.
#
# Usage: op_list_runs.sh <capability_name> [source_id] [limit]
#   source_id and limit are optional query filters; omit them for the full
#   recent-runs slice the server chooses to return.
set -u
NAME="$1"; SID="${2:-}"; LIMIT="${3:-}"
QS=""
if [[ -n "$SID" ]]; then QS="${QS}${QS:+&}source_id=${SID}"; fi
if [[ -n "$LIMIT" ]]; then QS="${QS}${QS:+&}limit=${LIMIT}"; fi
URL="http://media-worker:9000/capabilities/${NAME}/runs"
if [[ -n "$QS" ]]; then URL="${URL}?${QS}"; fi
curl -sS --max-time 15 -H "X-API-Key: ${MEDIA_WORKER_API_KEY:-}" "$URL"
