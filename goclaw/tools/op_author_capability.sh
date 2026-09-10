#!/usr/bin/env bash
# Operator-chat tool (ADR-29, OPERATOR-CHAT-SPEC.md Phase 1): land a gap's
# current draft as a `proposed` capability.  Backs onto
# POST /capability_gaps/<id>/author.
#
# The endpoint is create-only (rejects name/ref collisions) and never
# executes the authored capability — landing to `proposed` alone is inert.
# Activation still requires the human-confirmed promote (ADR-19).
set -u
GAP_ID="$1"
curl -sS --max-time 30 -X POST \
  -H 'Content-Type: application/json' \
  -H "X-API-Key: ${MEDIA_WORKER_API_KEY:-}" \
  "http://media-worker:9000/capability_gaps/${GAP_ID}/author"
