#!/usr/bin/env bash
# e2e_frontend.sh [gpu]
#
# DE2E-D2 (DE2E-BACKLOG.md) -- one command for the Layer C Playwright suite:
# brings the e2e stack up (GPU-free by default, `up-gpu` with the `gpu` arg
# or DE2E_GPU=1), runs `npm run test:e2e` from frontend/, then tears the
# stack back down. Mirrors e2e_stack.sh's own conventions (project name,
# port vars) rather than inventing new ones.
#
# GPU-dependent rows (3, 7 -- DE2E-SPEC.md §5.5) additionally need
# DE2E_GPU=1 for frontend/playwright.config.ts to un-skip them AND a real
# host-reachable llama-server, which the gpu profile's llama-server
# deliberately is not (docker-compose.e2e.yml keeps it internal-network-only
# on purpose -- see frontend/e2e/note-formation.spec.ts's header comment).
# `gpu` here only brings up goclaw + llama-server for whatever of that IS
# reachable (e.g. the N-of-M chat-send journey, which only needs goclaw);
# it does not by itself make rows 3/7 pass.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODE="${1:-}"

if [[ "$MODE" == "gpu" || "${DE2E_GPU:-}" == "1" ]]; then
  export DE2E_GPU=1
  "$ROOT/tools/e2e_stack.sh" up-gpu
  trap '"$ROOT/tools/e2e_stack.sh" down-gpu' EXIT
else
  "$ROOT/tools/e2e_stack.sh" up
  trap '"$ROOT/tools/e2e_stack.sh" down' EXIT
fi

cd "$ROOT/frontend"
npm run test:e2e
