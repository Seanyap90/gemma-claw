#!/usr/bin/env bash
# Operator-chat tool (ADR-29, OPERATOR-CHAT-SPEC.md Phase 1): list every
# capability in the registry.  Backs onto GET /capabilities.
set -u
curl -sS --max-time 15 \
  -H "X-API-Key: ${MEDIA_WORKER_API_KEY:-}" \
  http://media-worker:9000/capabilities
