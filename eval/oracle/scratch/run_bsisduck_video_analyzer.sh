#!/usr/bin/env bash
# Temporary: install bsisduck/video-analyzer-skill and stage a video for it.
# The skill runs *inside* a Claude Code session (it dispatches subagents to
# Claude's vision), so this script only preps inputs and prints the invocation
# you paste into Claude Code. Uses your Pro seat, no external API bill.
#
# Usage:
#   eval/oracle/scratch/run_bsisduck_video_analyzer.sh <youtube-url-or-video-id>
set -euo pipefail

SKILL_DIR="${HOME}/.claude/skills/video-analyzer"
REPO="https://github.com/bsisduck/video-analyzer-skill.git"
STAGE="/tmp/video-analyzer-stage"

if [[ $# -ne 1 ]]; then
  echo "usage: $0 <youtube-url-or-video-id>" >&2
  exit 2
fi
INPUT="$1"
case "$INPUT" in
  http*) URL="$INPUT" ;;
  *)     URL="https://www.youtube.com/watch?v=${INPUT}" ;;
esac

for bin in yt-dlp ffmpeg git; do
  command -v "$bin" >/dev/null || { echo "missing: $bin (install first)" >&2; exit 1; }
done

if [[ ! -d "$SKILL_DIR" ]]; then
  echo "[install] cloning skill -> $SKILL_DIR"
  git clone --depth 1 "$REPO" "$SKILL_DIR"
  chmod +x "$SKILL_DIR"/scripts/*.sh 2>/dev/null || true
else
  echo "[install] skill already present at $SKILL_DIR"
fi

mkdir -p "$STAGE"
VID_FILE="$STAGE/$(date +%s).mp4"
echo "[fetch] $URL -> $VID_FILE"
yt-dlp -f 'bv*[height<=720]+ba/b[height<=720]' --merge-output-format mp4 \
       -o "$VID_FILE" "$URL"

cat <<EOF

[ready] Video staged at:
    $VID_FILE

Next: open a Claude Code session in this repo and paste:

    Use the video-analyzer skill on $VID_FILE and produce a timeline with
    scene-change highlights and (if whisper is installed) an audio transcript.

Notes:
  - Analysis burns Pro-seat tokens; long videos cap at ~1 frame/20s by design.
  - Optional whisper CLI enables audio transcription; without it the skill is
    visual-only.
  - Nothing here writes into eval/runs/. This is a one-off staging tool.
EOF
