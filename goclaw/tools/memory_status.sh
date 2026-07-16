#!/usr/bin/env bash
MEM="${MEM_DIR:-/home/goclaw/.goclaw/memory/entries}"
printf 'video_id | chunks | visual | title\n---------|--------|--------|------\n'
for m in "$MEM"/*-manifest.json; do
  [ -f "$m" ] || continue
  jq -r '"\(.source_id) | \(.chunks_written) | \(.visual_pass) | \(.title|.[0:50])"' "$m" 2>/dev/null \
    || echo "$(basename "$m") | ? | ? | (unreadable)"
done
