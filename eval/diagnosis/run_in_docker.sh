#!/usr/bin/env sh
# DD-0 fixtures without host Python dependencies: a throwaway python:3.12-slim
# container on the host network (reaches llama-server :8080, media-worker
# :9000 and goclaw /ws :18789 exactly like the host does), with the repo
# mounted so run output lands in eval/runs/diagnosis/ as usual.
#
#   eval/diagnosis/run_in_docker.sh lab_replay.py --arm ws --n 3
#   eval/diagnosis/run_in_docker.sh run_all.py --skip-replay
#
# build_labels.py is the exception: it reads artifacts.db via `docker exec`,
# so run it on the host.
set -eu
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
SCRIPT="$1"; shift
exec docker run --rm --network host \
  --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$REPO":/repo -w /repo \
  -e LLAMA_URL -e MEDIA_WORKER_URL -e DECIDE_SLOT \
  python:3.12-slim sh -c \
  "pip install -q --user --disable-pip-version-check --no-warn-script-location -r eval/diagnosis/requirements.txt && python eval/diagnosis/$SCRIPT $*"
