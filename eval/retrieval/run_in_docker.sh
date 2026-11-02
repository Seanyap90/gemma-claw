#!/usr/bin/env sh
# Same pattern as eval/diagnosis/run_in_docker.sh: a throwaway python:3.12-slim
# on the host network (reaches goclaw /ws, media-worker, llama-server) with the
# repo mounted. The docker CLI socket is mounted so answer_sim can delete its
# goclaw session files afterwards. MEDIA_WORKER_API_KEY must be exported.
set -eu
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
SCRIPT="$1"; shift
exec docker run --rm --network host \
  -v /var/run/docker.sock:/var/run/docker.sock -v "$(command -v docker)":/usr/bin/docker:ro \
  -v "$REPO":/repo -w /repo \
  -e MEDIA_WORKER_API_KEY -e LLAMA_URL -e MEDIA_WORKER_URL \
  python:3.12-slim sh -c \
  "pip install -q --disable-pip-version-check --root-user-action=ignore 'websockets>=12' && python -u eval/retrieval/$SCRIPT $*"
