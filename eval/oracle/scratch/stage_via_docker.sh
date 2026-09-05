#!/usr/bin/env bash
# Temporary: same job as run_bsisduck_video_analyzer.sh but uses an ephemeral
# container from the gemma-openclaw-media-worker image for yt-dlp/ffmpeg, so
# the compose stack can stay stopped and no host packages get installed.
#
# Only side effects: (a) writes video files into $STAGE on the host, (b) prints
# the paste-in prompt for the bsisduck skill. Does not touch prod code, does
# not start the compose stack, does not persist any container.
#
# Usage:
#   eval/oracle/scratch/stage_via_docker.sh <youtube-id-or-url> [<id-or-url> ...]
set -euo pipefail

IMAGE="gemma-openclaw-media-worker"
STAGE="/tmp/video-analyzer-stage"
SKILL_DIR="${HOME}/.claude/skills/video-analyzer"

if [[ $# -lt 1 ]]; then
  echo "usage: $0 <youtube-id-or-url> [<id-or-url> ...]" >&2
  exit 2
fi

command -v docker >/dev/null || { echo "docker not on PATH" >&2; exit 1; }
docker image inspect "$IMAGE" >/dev/null 2>&1 || { echo "missing image: $IMAGE" >&2; exit 1; }

mkdir -p "$STAGE"

if [[ ! -d "$SKILL_DIR" ]]; then
  command -v git >/dev/null || { echo "git required to install skill" >&2; exit 1; }
  echo "[install] cloning bsisduck/video-analyzer-skill -> $SKILL_DIR"
  git clone --depth 1 https://github.com/bsisduck/video-analyzer-skill.git "$SKILL_DIR"
  chmod +x "$SKILL_DIR"/scripts/*.sh 2>/dev/null || true
else
  echo "[install] skill already present at $SKILL_DIR"
fi

declare -a STAGED=()
for arg in "$@"; do
  case "$arg" in
    http*) URL="$arg"; VID=$(basename "${arg%%&*}" | sed 's/.*v=//; s/.*\///') ;;
    *)     VID="$arg"; URL="https://www.youtube.com/watch?v=${arg}" ;;
  esac
  OUT="$STAGE/${VID}.mp4"
  if [[ -f "$OUT" ]]; then
    echo "[skip] $VID already staged -> $OUT"
  else
    echo "[fetch] $URL -> $OUT"
    docker run --rm --network host -v "$STAGE:/out" --entrypoint yt-dlp "$IMAGE" \
      -f 'bv*[height<=480]+ba/b[height<=480]' --merge-output-format mp4 \
      -o "/out/${VID}.mp4" "$URL"
  fi
  STAGED+=("$OUT")
done

cat <<EOF

[ready] Staged ${#STAGED[@]} video(s):
$(printf '  - %s\n' "${STAGED[@]}")

Next: in this Claude Code session (or a fresh one after skill install),
invoke the video-analyzer skill on each file, e.g.:

    Use the video-analyzer skill on /tmp/video-analyzer-stage/RORhczcOrWs.mp4
    and produce a scene-change timeline with (if whisper is available) a
    transcript. Output structured markdown.

Then compare its findings against the on-disk Gemini oracle at:
    eval/runs/oracle/<video_id>/audit-run*.json

Nothing here modifies prod code or the compose stack.
EOF
