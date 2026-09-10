#!/usr/bin/env bash
# Operator-chat tool (ADR-29, OPERATOR-CHAT-SPEC.md Phase 1): list unmet
# capability gaps.  Backs onto GET /capability_gaps in media-worker.
set -u
curl -sS --max-time 15 \
  -H "X-API-Key: ${MEDIA_WORKER_API_KEY:-}" \
  http://media-worker:9000/capability_gaps
