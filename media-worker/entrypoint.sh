#!/usr/bin/env bash
set -e
case "${INGEST_VISUAL:-false}" in
  ""|false|0) : ;;                 # visual off -> skip model fetch
  *) /app/init_models.sh ;;        # visual on  -> ensure GGUFs present
esac
exec python /app/server.py
