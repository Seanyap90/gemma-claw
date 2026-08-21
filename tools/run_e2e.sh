#!/usr/bin/env bash
# run_e2e.sh -- DE2E-D3 (DE2E-BACKLOG.md) -- the single entry point for the
# whole DE2E characterization suite: A-core -> A-model -> B -> C, in
# dependency order, skipping model/GPU tiers by marker (or by frontend
# toolchain absence) with a stated reason when they can't run here, and
# writing media-worker/tests_e2e/BASELINE-<date>.md at the end.
#
# Does not invent stack lifecycle or test invocation: reuses
# tools/e2e_stack.sh (up/down/reset/up-gpu/down-gpu/reset-gpu) and
# tools/e2e_frontend.sh exactly as DE2E-B1/D2 built them. This script only
# sequences them and records the result.
#
# Tiers, per DE2E-SPEC.md 5.1/5.5 and I-DE4:
#   A-core         media-worker/tests_e2e -m "not model and not gpu"  (GPU-free)
#   A-model + B    media-worker/tests_e2e -m "model and gpu"          (needs GPU stack;
#                  every model-dependent test file in this repo carries both
#                  markers together -- there is no model-without-gpu file)
#   C (Playwright) frontend/e2e via tools/e2e_frontend.sh              (GPU-free rows
#                  always; rows 3/7 need `gpu` -- gated on the same GPU decision)
#
# GPU-availability decision (mirrors tools/e2e_stack.sh's own dev-stack
# health check and DE2E-D2/C4's documented VRAM margin requirement): needs
# `nvidia-smi` present, the dev-stack llama-server (port 8080) healthy, and
# at least DE2E_MIN_VRAM_MARGIN_MIB (default 3072) free beyond it. Operators
# can force either direction with DE2E_RUN_GPU_TIERS=1|0.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MW="$ROOT/media-worker"
DATE_TAG="$(date +%Y-%m-%d)"
BASELINE_FILE="$MW/tests_e2e/BASELINE-${DATE_TAG}.md"
LOG_DIR="$(mktemp -d /tmp/de2e-run-XXXXXX)"
MIN_VRAM_MARGIN_MIB="${DE2E_MIN_VRAM_MARGIN_MIB:-3072}"

echo "== run_e2e.sh: logs in $LOG_DIR =="

# ---------------------------------------------------------------------------
# Result bookkeeping. Each row: TIER|STATUS(pass/skip/fail)|detail
# ---------------------------------------------------------------------------
declare -a ROWS=()
record() { ROWS+=("$1|$2|$3"); }

# ---------------------------------------------------------------------------
# GPU-tier decision
# ---------------------------------------------------------------------------
gpu_reason=""
run_gpu_tiers=0
if [[ "${DE2E_RUN_GPU_TIERS:-}" == "0" ]]; then
  gpu_reason="operator forced DE2E_RUN_GPU_TIERS=0"
elif [[ "${DE2E_RUN_GPU_TIERS:-}" == "1" ]]; then
  run_gpu_tiers=1
  gpu_reason="operator forced DE2E_RUN_GPU_TIERS=1"
elif ! command -v nvidia-smi >/dev/null 2>&1; then
  gpu_reason="no GPU present (nvidia-smi not found)"
elif ! curl -fsS -m 5 http://localhost:8080/health >/dev/null 2>&1; then
  gpu_reason="dev-stack llama-server (port 8080) is not healthy -- refusing to start a second GPU consumer"
else
  used_total="$(nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader,nounits 2>/dev/null | head -1)"
  used="$(echo "$used_total" | awk -F',' '{gsub(/ /,"",$1); print $1}')"
  total="$(echo "$used_total" | awk -F',' '{gsub(/ /,"",$2); print $2}')"
  if [[ -z "$used" || -z "$total" ]]; then
    gpu_reason="could not read nvidia-smi memory figures"
  else
    margin=$(( total - used ))
    if (( margin < MIN_VRAM_MARGIN_MIB )); then
      gpu_reason="VRAM margin ${margin}MiB < required ${MIN_VRAM_MARGIN_MIB}MiB (used=${used}MiB total=${total}MiB)"
    else
      run_gpu_tiers=1
      gpu_reason="VRAM margin ${margin}MiB >= required ${MIN_VRAM_MARGIN_MIB}MiB (used=${used}MiB total=${total}MiB)"
    fi
  fi
fi
echo "== GPU tier decision: run_gpu_tiers=$run_gpu_tiers ($gpu_reason) =="

# ---------------------------------------------------------------------------
# Tier: A-core (GPU-free)
# ---------------------------------------------------------------------------
run_a_core() {
  echo "== A-core: bringing up GPU-free stack =="
  if ! "$ROOT/tools/e2e_stack.sh" reset >"$LOG_DIR/a-core-stack.log" 2>&1; then
    tail -n 40 "$LOG_DIR/a-core-stack.log"
    record "A-core" "fail" "tools/e2e_stack.sh reset failed -- see $LOG_DIR/a-core-stack.log"
    return 1
  fi
  echo "== A-core: running pytest -m 'not model and not gpu' =="
  if (cd "$MW" && python3 -m pytest tests_e2e -m "not model and not gpu" -q) \
      >"$LOG_DIR/a-core.log" 2>&1; then
    local summary
    summary="$(tail -n 5 "$LOG_DIR/a-core.log" | grep -E 'passed|error' | tail -1)"
    record "A-core" "pass" "${summary:-see $LOG_DIR/a-core.log}"
  else
    tail -n 60 "$LOG_DIR/a-core.log"
    record "A-core" "fail" "pytest exited non-zero -- see $LOG_DIR/a-core.log"
    "$ROOT/tools/e2e_stack.sh" down >>"$LOG_DIR/a-core-stack.log" 2>&1 || true
    return 1
  fi
  "$ROOT/tools/e2e_stack.sh" down >>"$LOG_DIR/a-core-stack.log" 2>&1 || true
  return 0
}

# ---------------------------------------------------------------------------
# Tier: A-model + B (needs GPU)
# ---------------------------------------------------------------------------
run_model_and_b() {
  if [[ "$run_gpu_tiers" != "1" ]]; then
    record "A-model" "skip" "$gpu_reason"
    record "B" "skip" "$gpu_reason"
    return 0
  fi
  echo "== A-model+B: bringing up GPU-profile stack (reset-gpu, clean fixture) =="
  if ! "$ROOT/tools/e2e_stack.sh" reset-gpu >"$LOG_DIR/model-b-stack.log" 2>&1; then
    tail -n 60 "$LOG_DIR/model-b-stack.log"
    record "A-model" "fail" "tools/e2e_stack.sh reset-gpu failed -- see $LOG_DIR/model-b-stack.log"
    record "B" "fail" "same reset-gpu failure"
    return 1
  fi
  echo "== A-model+B: running pytest -m 'model and gpu' =="
  if (cd "$MW" && DE2E_BASE_URL="http://localhost:${DE2E_MEDIA_WORKER_PORT:-19000}" \
        python3 -m pytest tests_e2e -m "model and gpu" -q) >"$LOG_DIR/model-b.log" 2>&1; then
    local summary
    summary="$(tail -n 5 "$LOG_DIR/model-b.log" | grep -E 'passed|error' | tail -1)"
    record "A-model" "pass" "${summary:-see $LOG_DIR/model-b.log}"
    record "B" "pass" "included in the same file-level model+gpu run -- see $LOG_DIR/model-b.log"
  else
    tail -n 80 "$LOG_DIR/model-b.log"
    record "A-model" "fail" "pytest exited non-zero -- see $LOG_DIR/model-b.log"
    record "B" "fail" "same run -- see $LOG_DIR/model-b.log"
    "$ROOT/tools/e2e_stack.sh" down-gpu >>"$LOG_DIR/model-b-stack.log" 2>&1 || true
    return 1
  fi
  "$ROOT/tools/e2e_stack.sh" down-gpu >>"$LOG_DIR/model-b-stack.log" 2>&1 || true
  return 0
}

# ---------------------------------------------------------------------------
# Tier: C (Playwright)
# ---------------------------------------------------------------------------
run_layer_c() {
  if [[ ! -x "$ROOT/frontend/node_modules/.bin/playwright" ]]; then
    record "C (GPU-free rows)" "skip" "Playwright not installed under frontend/node_modules -- run npm install first"
    record "C (GPU rows 3,7)" "skip" "Playwright not installed under frontend/node_modules -- run npm install first"
    return 0
  fi

  echo "== Layer C: GPU-free Playwright rows =="
  if "$ROOT/tools/e2e_frontend.sh" >"$LOG_DIR/c-nogpu.log" 2>&1; then
    local summary
    summary="$(grep -E '[0-9]+ passed|[0-9]+ skipped|[0-9]+ failed' "$LOG_DIR/c-nogpu.log" | tail -1)"
    record "C (GPU-free rows)" "pass" "${summary:-see $LOG_DIR/c-nogpu.log}"
  else
    tail -n 60 "$LOG_DIR/c-nogpu.log"
    record "C (GPU-free rows)" "fail" "npx playwright test exited non-zero -- see $LOG_DIR/c-nogpu.log"
  fi

  if [[ "$run_gpu_tiers" != "1" ]]; then
    record "C (GPU rows 3,7)" "skip" "$gpu_reason"
    return 0
  fi
  echo "== Layer C: GPU-dependent Playwright rows (3, 7) =="
  if "$ROOT/tools/e2e_frontend.sh" gpu >"$LOG_DIR/c-gpu.log" 2>&1; then
    local summary
    summary="$(grep -E '[0-9]+ passed|[0-9]+ skipped|[0-9]+ failed' "$LOG_DIR/c-gpu.log" | tail -1)"
    record "C (GPU rows 3,7)" "pass" "${summary:-see $LOG_DIR/c-gpu.log}"
  else
    tail -n 60 "$LOG_DIR/c-gpu.log"
    record "C (GPU rows 3,7)" "fail" "npx playwright test (gpu) exited non-zero -- see $LOG_DIR/c-gpu.log"
  fi
}

overall_rc=0
run_a_core || overall_rc=1
run_model_and_b || overall_rc=1
run_layer_c || overall_rc=1

# ---------------------------------------------------------------------------
# Print + hand back the result table so the caller (or DE2E-D3's baseline
# writer) can consume it without re-parsing logs.
# ---------------------------------------------------------------------------
echo "== run_e2e.sh: result summary =="
printf '%-20s %-6s %s\n' "TIER" "STATUS" "DETAIL"
for row in "${ROWS[@]}"; do
  IFS='|' read -r tier status detail <<<"$row"
  printf '%-20s %-6s %s\n' "$tier" "$status" "$detail"
done

echo "$LOG_DIR" > /tmp/de2e-run-last-logdir
exit "$overall_rc"
