#!/usr/bin/env bash
# e2e_stack.sh up|down|reset|status
#
# DE2E-B1 (DE2E-BACKLOG.md) — brings the GPU-free E2E characterization stack
# (docker-compose.e2e.yml) up or down. Isolated by compose project name
# `gemma-openclaw-e2e` (set in the compose file's top-level `name:`), so this
# never touches the dev stack's containers, volumes, or network — no `-p`
# flag needed, and running this alongside `docker compose up` on the main
# stack is safe.
#
# `reset` tears the stack down WITH its volumes and brings it back up empty,
# for a clean-fixture re-run (DE2E-B2/B3 use this between test sessions,
# never the dev stack's `goclaw-memory`/`knowledgeos-artifacts` volumes).
set -euo pipefail

CMD="${1:-}"
COMPOSE_FILE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/docker-compose.e2e.yml"
PORT="${DE2E_MEDIA_WORKER_PORT:-19000}"

# Decided 2026-08-16: the dev stack's llama-server shares the one 8GB GPU
# with this profile's llama-server. up-gpu checks the dev stack's health
# before starting and keeps checking after, so a second full model process
# never gets to silently starve or crash the live one.
check_live_llama_health() {
  if ! curl -fsS -m 5 http://localhost:8080/health >/dev/null 2>&1; then
    echo "WARNING: the dev stack's llama-server (port 8080) is not responding" >&2
    return 1
  fi
  return 0
}

case "$CMD" in
  up-gpu)
    if ! check_live_llama_health; then
      echo "ERROR: refusing to start the gpu profile -- the live dev-stack llama-server is already unhealthy; starting a second GPU consumer now would make diagnosis harder." >&2
      exit 1
    fi
    echo "dev-stack llama-server healthy before start. GPU memory before:"
    nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader || true

    docker compose -f "$COMPOSE_FILE" --profile gpu up -d --build
    echo "waiting for e2e media-worker health..."
    for _ in $(seq 1 40); do
      curl -fsS "http://localhost:${PORT}/health" >/dev/null 2>&1 && break
      sleep 1
    done
    echo "waiting for e2e llama-server health (small context, may take a while to load)..."
    # Not published to the host on purpose -- only goclaw/media-worker inside
    # e2e-net need to reach it -- so check via `docker exec`, not a host curl.
    for i in $(seq 1 60); do
      if docker exec gemma-openclaw-e2e-llama-server curl -fsS -m 5 http://localhost:8080/health >/dev/null 2>&1; then
        break
      fi
      if ! check_live_llama_health; then
        echo "ERROR: dev-stack llama-server went unhealthy while the e2e one was loading -- tearing the gpu profile down now." >&2
        docker compose -f "$COMPOSE_FILE" --profile gpu down
        exit 1
      fi
      sleep 3
    done
    echo "GPU memory after both llama-servers up:"
    nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader || true
    if ! check_live_llama_health; then
      echo "ERROR: dev-stack llama-server unhealthy after e2e gpu profile came up -- tearing down." >&2
      docker compose -f "$COMPOSE_FILE" --profile gpu down
      exit 1
    fi
    echo "up-gpu: e2e media-worker at http://localhost:${PORT}; e2e llama-server/goclaw are internal-network-only (no published port)."
    ;;
  down-gpu)
    docker compose -f "$COMPOSE_FILE" --profile gpu down
    echo "GPU memory after teardown:"
    nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader || true
    check_live_llama_health && echo "dev-stack llama-server still healthy."
    ;;
  up)
    docker compose -f "$COMPOSE_FILE" up -d --build
    echo "waiting for health..."
    for _ in $(seq 1 40); do
      if curl -fsS "http://localhost:${PORT}/health" >/dev/null 2>&1; then
        echo "up: http://localhost:${PORT}"
        curl -s "http://localhost:${PORT}/health"; echo
        exit 0
      fi
      sleep 1
    done
    echo "ERROR: media-worker did not become healthy in time" >&2
    docker compose -f "$COMPOSE_FILE" logs --tail 50
    exit 1
    ;;
  down)
    docker compose -f "$COMPOSE_FILE" down
    ;;
  reset)
    docker compose -f "$COMPOSE_FILE" down -v
    "$0" up
    ;;
  reset-gpu)
    # DE2E-D2: the gpu profile's fixture-derived state (e.g. generated
    # flashcards) persists across plain up-gpu/down-gpu, since down-gpu
    # doesn't pass -v. Playwright runs that need a clean fixture (row 7)
    # use this instead of up-gpu directly.
    docker compose -f "$COMPOSE_FILE" --profile gpu down -v
    "$0" up-gpu
    ;;
  status)
    docker compose -f "$COMPOSE_FILE" ps
    curl -s "http://localhost:${PORT}/health" 2>&1; echo
    ;;
  *)
    echo "usage: e2e_stack.sh up|down|reset|status|up-gpu|down-gpu|reset-gpu" >&2
    exit 2
    ;;
esac
