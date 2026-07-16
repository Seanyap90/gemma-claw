#!/usr/bin/env bash
set -euo pipefail
DIR="${SMOLVLM_MODEL_DIR:-/models/smolvlm2}"
BASE="https://huggingface.co/ggml-org/SmolVLM2-2.2B-Instruct-GGUF/resolve/main"
mkdir -p "$DIR"
fetch() {   # <filename> <expected-sha256-or-empty>
  local name="$1" want="${2:-}" path="$DIR/$1"
  if [ -s "$path" ]; then
    if [ -z "$want" ] || echo "${want}  ${path}" | sha256sum -c - >/dev/null 2>&1; then
      return 0                     # present (and matching, if a sum was given)
    fi
    echo "checksum mismatch for $name; re-downloading" >&2; rm -f "$path"
  fi
  echo "downloading $name" >&2
  curl -fSL --retry 3 -o "${path}.tmp" "${BASE}/${name}"
  [ -n "$want" ] && echo "${want}  ${path}.tmp" | sha256sum -c -
  mv -f "${path}.tmp" "$path"
}
fetch "SmolVLM2-2.2B-Instruct-Q4_K_M.gguf"      "${SMOLVLM_SHA_MODEL:-}"
fetch "mmproj-SmolVLM2-2.2B-Instruct-f16.gguf"  "${SMOLVLM_SHA_MMPROJ:-}"
