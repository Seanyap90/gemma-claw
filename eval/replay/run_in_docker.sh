#!/usr/bin/env sh
# Run a replay script in a throwaway python:3.12-slim container on the host
# network (reaches goclaw /ws :18789, llama-server :8080, media-worker :9000
# like the host does), so the host needs no Python packages. Output lands in
# eval/runs/replay/ as usual.
#
#   eval/replay/run_in_docker.sh run.py --suite day26-netpol --arm goclaw --label baseline
set -eu
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
SCRIPT="$1"; shift
exec docker run --rm --network host \
  --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$REPO":/repo -w /repo \
  -e LLAMA_URL -e MEDIA_WORKER_URL -e GOCLAW_WS_URL \
  python:3.12-slim sh -c \
  "pip install -q --user --disable-pip-version-check --no-warn-script-location 'websockets>=12' && python eval/replay/$SCRIPT $*"
