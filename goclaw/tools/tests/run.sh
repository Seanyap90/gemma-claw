#!/usr/bin/env bash
# Golden tests for retrieve.sh / digest.sh / reinspect.sh (T-2, RBC-3, I-RS2, I-RS6).
#
# Hermetic: a fake `curl` (tests/bin/curl) is put first on PATH, so the
# production scripts run unmodified against fixture responses -- no network.
# Needs bash + jq (the goclaw container toolset). From the repo root:
#
#   bash goclaw/tools/tests/run.sh
#   # host without jq -- run it in a throwaway goclaw-image container:
#   docker run --rm --network none --entrypoint bash -v "$PWD":/w -w /w \
#     gemma-openclaw-goclaw goclaw/tools/tests/run.sh
#
# Per case (cases/<script>/<case>/: args = one argument per line, plus the
# fake-curl files documented in bin/curl):
#   1. flag off (TOOL_STATUS_LINES unset, and =0): stdout+stderr, exit code and
#      the request sent are byte-identical to the ORIGINAL pre-T-2 script
#      (tests/orig/, copied from commit f4618f0) on the same response;
#   2. flag off output == cases/.../expected.off (frozen golden);
#   3. flag on (TOOL_STATUS_LINES=1) output == expected.on, non-empty (I-RS6),
#      exit 0, and the request is unchanged.
# UPDATE=1 rewrites expected.off / expected.on from the current scripts.
set -u
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
TOOLS=$(dirname "$HERE")
export PATH="$HERE/bin:$PATH"
command -v jq >/dev/null || { echo "jq not found"; exit 2; }
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
pass=0; fail=0

# run <script-path> <case-dir> <flag-value|-> <outfile> ; writes rc + request log
run() {
  local script=$1 case=$2 flag=$3 out=$4 args=()
  mapfile -t args < "$case/args"
  : > "$out.req"
  ( unset TOOL_STATUS_LINES
    [ "$flag" != "-" ] && export TOOL_STATUS_LINES="$flag"
    export FAKE_CURL_CASE="$case" FAKE_CURL_LOG="$out.req" MEDIA_WORKER_API_KEY=test
    bash "$script" "${args[@]}" > "$out" 2>&1 ); echo $? > "$out.rc"
}
check() {  # check <name> <cond-description> <command...>
  local name=$1 what=$2; shift 2
  if "$@"; then pass=$((pass+1)); else fail=$((fail+1)); echo "FAIL $name: $what"; fi
}
same() { cmp -s "$1" "$2"; }

for case in "$HERE"/cases/*/*/; do
  case=${case%/}; s=$(basename "$(dirname "$case")"); c=$(basename "$case"); n="$s/$c"
  o="$TMP/${s}_$c"
  run "$HERE/orig/$s.sh" "$case" - "$o.orig"
  run "$TOOLS/$s.sh" "$case" - "$o.off"
  run "$TOOLS/$s.sh" "$case" 0 "$o.off0"
  run "$TOOLS/$s.sh" "$case" 1 "$o.on"
  if [ "${UPDATE:-0}" = "1" ]; then
    cp "$o.off" "$case/expected.off"; cp "$o.on" "$case/expected.on"
  fi
  check "$n" "flag-off output != original"        same "$o.off" "$o.orig"
  check "$n" "flag-off exit code != original"     same "$o.off.rc" "$o.orig.rc"
  check "$n" "flag-off request != original"       same "$o.off.req" "$o.orig.req"
  check "$n" "TOOL_STATUS_LINES=0 != original"    same "$o.off0" "$o.orig"
  check "$n" "flag-off != expected.off"           same "$o.off" "$case/expected.off"
  check "$n" "flag-on != expected.on"             same "$o.on" "$case/expected.on"
  check "$n" "flag-on output is empty (I-RS6)"    test -n "$(tr -d '[:space:]' < "$o.on")"
  check "$n" "flag-on exit code != 0"             test "$(cat "$o.on.rc")" = 0
  check "$n" "flag-on request != original"        same "$o.on.req" "$o.orig.req"
  if ! same "$o.on" "$case/expected.on" && [ "${VERBOSE:-0}" = "1" ]; then
    diff "$case/expected.on" "$o.on" | sed 's/^/    /'
  fi
done
echo "tool-script goldens: $pass passed, $fail failed ($(ls -d "$HERE"/cases/*/*/ | wc -l) cases)"
[ "$fail" = 0 ]
