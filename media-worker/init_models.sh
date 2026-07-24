#!/usr/bin/env bash
set -euo pipefail
DIR="${SMOLVLM_MODEL_DIR:-/models/smolvlm2}"
BASE="https://huggingface.co/ggml-org/SmolVLM2-2.2B-Instruct-GGUF/resolve/main"
mkdir -p "$DIR"
fetch() {   # <filename> <expected-sha256-or-empty> [<base-url>]
  local name="$1" want="${2:-}" base="${3:-$BASE}" path="$DIR/$1"
  if [ -s "$path" ]; then
    if [ -z "$want" ] || echo "${want}  ${path}" | sha256sum -c - >/dev/null 2>&1; then
      return 0                     # present (and matching, if a sum was given)
    fi
    echo "checksum mismatch for $name; re-downloading" >&2; rm -f "$path"
  fi
  echo "downloading $name" >&2
  curl -fSL --retry 3 -o "${path}.tmp" "${base}/${name}"
  [ -n "$want" ] && echo "${want}  ${path}.tmp" | sha256sum -c -
  mv -f "${path}.tmp" "$path"
}
fetch "SmolVLM2-2.2B-Instruct-Q4_K_M.gguf"      "${SMOLVLM_SHA_MODEL:-}"
fetch "mmproj-SmolVLM2-2.2B-Instruct-f16.gguf"  "${SMOLVLM_SHA_MMPROJ:-}"

# QV SPEC §3.3: gated Qwen3-VL fetch, additive only — never replaces the
# SmolVLM2 fetch above. Filenames/base recorded at QV-C1 from the vendor repo's
# file listing (HF API, repo commit 52d6c8ffea26cc873ac5ad116f8631268d7eb503,
# 2025-11-01) — Q4_K_M for the LM (1,107,409,952 bytes, matches the ~1.11GB
# estimate in qwen3vl-adaptation-implementation.md §7) and the F16 mmproj
# (819,394,848 bytes, matching SPEC §6's ~0.5-0.8GB estimate and the existing
# SmolVLM2 mmproj-*-f16.gguf precision convention; Q8_0 mmproj was also
# published but not used).
QWEN3VL_BASE="https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/resolve/main"
QWEN3VL_MODEL_FILE="Qwen3VL-2B-Instruct-Q4_K_M.gguf"
QWEN3VL_MMPROJ_FILE="mmproj-Qwen3VL-2B-Instruct-F16.gguf"
if [ "${QWEN3VL_FETCH:-}" = "1" ]; then
  fetch "$QWEN3VL_MODEL_FILE"  "${SMOLVLM_SHA_MODEL_QV:-}"  "$QWEN3VL_BASE"
  fetch "$QWEN3VL_MMPROJ_FILE" "${SMOLVLM_SHA_MMPROJ_QV:-}" "$QWEN3VL_BASE"
fi

# SPEC Amendment A1 (2026-07-23): 4B candidate — the one that passed the QV-2 gate
# (2B was rejected; both stay resident per I-QV6). Same gated-fetch pattern.
QWEN3VL4B_BASE="https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/resolve/main"
QWEN3VL4B_MODEL_FILE="Qwen3VL-4B-Instruct-Q4_K_M.gguf"
QWEN3VL4B_MMPROJ_FILE="mmproj-Qwen3VL-4B-Instruct-F16.gguf"
if [ "${QWEN3VL4B_FETCH:-}" = "1" ]; then
  fetch "$QWEN3VL4B_MODEL_FILE"  "${SMOLVLM_SHA_MODEL_QV4B:-}"  "$QWEN3VL4B_BASE"
  fetch "$QWEN3VL4B_MMPROJ_FILE" "${SMOLVLM_SHA_MMPROJ_QV4B:-}" "$QWEN3VL4B_BASE"
fi
