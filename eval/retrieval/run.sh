#!/usr/bin/env sh
# RS-0 retrieval eval entry point (RETRIEVAL-BACKLOG E-1). make-style targets:
#
#   eval/retrieval/run.sh fidelity        GATE: replica `current` == live /retrieve (40 lists)
#   eval/retrieval/run.sh baseline-check  synthetic/base vs the stored §3.1 baseline (±0.01)
#   eval/retrieval/run.sh eval (= report) all fixture sets, reported per (origin, variant) group;
#                                         writes eval/runs/retrieval/eval-<stamp>.json
#   eval/retrieval/run.sh all             fidelity, then baseline-check, then eval (stops on failure)
#   eval/retrieval/run.sh real-extract    re-pull real note-chat turns (read-only) -> stdout
#   eval/retrieval/run.sh variants        regenerate paraphrase + pasted sets (calls llama-server,
#                                         serially; only when the slice or prompts change)
#
# Everything runs inside the media-worker container (retrieval.db, sqlite_vec, MiniLM, and
# localhost:9000 for live /retrieve). Files go to a unique /tmp dir there, removed on exit.
# All DB access is read-only. Env: MW_CONTAINER (default media-worker), BASELINE.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
C="${MW_CONTAINER:-media-worker}"
RUNS="$REPO/eval/runs/retrieval"
BASELINE="${BASELINE:-$RUNS/baseline-20261027.json}"
FX="$HERE/fixtures"
SETS="synthetic_questions.jsonl synthetic_paraphrase.jsonl synthetic_pasted.jsonl real_questions.jsonl day13_hand.jsonl sample12.jsonl"
D="/tmp/rs0-$(date +%s)-$$"

stage() {  # copy scripts + fixtures into the container
  docker exec "$C" mkdir -p "$D"
  for f in variants.py extract_real.py make_variants.py; do docker cp "$HERE/$f" "$C:$D/$f"; done
  for f in $SETS; do docker cp "$FX/$f" "$C:$D/$f"; done
}
cleanup() { docker exec "$C" rm -rf "$D" >/dev/null 2>&1 || true; }
trap cleanup EXIT INT TERM
run() { docker exec -w "$D" -e PYTHONWARNINGS=ignore "$C" python3 "$@"; }

fidelity() { run variants.py fidelity --lists 40 synthetic_questions.jsonl real_questions.jsonl; }
baseline_check() {
  docker cp "$BASELINE" "$C:$D/baseline.json"
  run variants.py baseline-check baseline.json synthetic_questions.jsonl
}
do_eval() {
  mkdir -p "$RUNS"
  out="eval-$(date +%Y%m%d-%H%M%S).json"
  run variants.py eval --json "$out" $SETS
  docker cp "$C:$D/$out" "$RUNS/$out"
  echo "wrote $RUNS/$out"
}

target="${1:-all}"
stage
case "$target" in
  fidelity) fidelity ;;
  baseline-check) baseline_check ;;
  eval|report) do_eval ;;
  all) fidelity && baseline_check && do_eval ;;
  real-extract) run extract_real.py ;;
  variants)
    run make_variants.py paraphrase synthetic_questions.jsonl > "$FX/synthetic_paraphrase.jsonl"
    run make_variants.py pasted synthetic_questions.jsonl > "$FX/synthetic_pasted.jsonl"
    wc -l "$FX/synthetic_paraphrase.jsonl" "$FX/synthetic_pasted.jsonl" ;;
  *) sed -n '2,15p' "$0"; exit 2 ;;
esac
