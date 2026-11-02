#!/usr/bin/env bash
Q="$1"; SID="${2:-}"
# P11-3 (ADR-21): the second arg may still be one source_id (unchanged,
# byte-identical body to before this task) or a comma-separated set for a
# folder/multi-note scope, e.g. "id1,id2,id3" -> {"source_ids":["id1","id2","id3"]}.
# The exact grounding-instruction format the model is told to produce is
# P11-4's decision, coupled to the enforcement option chosen there -- this
# script only needs to be able to carry a set once one arrives.
#
# T-2 (RETRIEVAL-SPEC ADR-RS7 / I-RS6, RBC-3): TOOL_STATUS_LINES (default 0 =
# off) -- the one flag shared by retrieve.sh, digest.sh and reinspect.sh. Off:
# output is byte-identical to before T-2 for every input, including the empty
# output for an unknown id / zero matches (golden-tested in tools/tests/).
# On (=1): the script never prints empty output. It prints a status line for
# each id the server resolved (`scope_resolved`), each id it did not know
# (`unknown_source_ids`), and for zero matches -- each saying that nothing
# found here does NOT mean the source lacks the answer.
if [[ "$SID" == *,* ]]; then
  BODY=$(jq -nc --arg q "$Q" --arg s "$SID" \
    '{q:$q, source_ids: ($s | split(","))}')
else
  BODY=$(jq -nc --arg q "$Q" --arg s "$SID" \
    '{q:$q} + (if $s=="" then {} else {source_id:$s} end)')
fi
RESP=$(curl -sS --max-time 20 -X POST http://media-worker:9000/retrieve \
  -H 'Content-Type: application/json' -H "X-API-Key: ${MEDIA_WORKER_API_KEY:-}" \
  --data "$BODY") \
  || { echo "(retrieval unavailable)"; exit 0; }
# CKO Phase E / E3: when CKO_CORRECTIONS is on and a result was corrected,
# media-worker's /retrieve already returns the CORRECTED text in .text plus
# a `corrections` array -- render that attribution here (AC-9: never let
# corrected text reach the model looking like unmodified original
# extraction). Flag off, or no correction applied: `.corrected` is absent
# and this line renders as empty, byte-identical to pre-E3.
RENDER='
  "[\(.timestamp // "--:--")] (\(.content_type)) \(.text)" +
  (if .frame_path then "\nframe: /\(.frame_path | ltrimstr("/"))" else "" end) +
  (if .corrected then "\ncorrected: " + (.corrections | map(
     "\"" + .original_text + "\" -> \"" + .corrected_text + "\" (reason: " + .reason + ")"
   ) | join("; ")) else "" end) +
  "\n---"'
if [ "${TOOL_STATUS_LINES:-0}" != "1" ]; then
  echo "$RESP" | jq -r ".results[] | $RENDER"
  exit   # jq's own exit status, as before T-2
fi

NOTE='this does NOT mean the source lacks the answer'
if ! echo "$RESP" | jq -e 'type == "object" and (.results | type) == "array"' >/dev/null 2>&1; then
  echo "(retrieval unavailable: unexpected response from the retrieval service — nothing retrieved; $NOTE)"
  exit 0
fi
# scope_resolved / unknown_source_ids are additive server fields (flag
# RETRIEVE_RESOLVE_SOURCE_IDS); absent means "nothing to report". A single
# {from,to} object is accepted as well as the list form.
OUT=$(echo "$RESP" | jq -r --arg s "$SID" --arg note "$NOTE" "
  def render: $RENDER;"'
  def aslist: if . == null then [] elif type == "array" then . else [.] end;
  def dedupe: reduce .[] as $x ([]; if index([$x]) == null then . + [$x] else . end);
  ($s | split(",") | map(select(. != ""))) as $req
  | (.scope_resolved | aslist) as $res
  | (.unknown_source_ids | aslist) as $unk
  | ($res[] | "(source_id \(.from) resolved to \(.to))"),
    ($unk[] | "(unknown source_id \(.) — nothing retrieved; \($note))"),
    ( if (.results | length) > 0 then (.results[] | render)
      else
        ( [ $req[] as $id | select($unk | index([$id]) == null)
            | ([ $res[] | select(.from == $id) | .to ][0] // $id) ] | dedupe ) as $known
        | if ($req | length) == 0 then
            "(no passages matched this query in the library — this does NOT mean the library lacks the answer)"
          elif ($known | length) == 0 then empty
          elif ($known | length) == 1 then
            "(no passages matched this query in source \($known[0]) — \($note))"
          else
            "(no passages matched this query in sources \($known | join(", ")) — this does NOT mean the sources lack the answer)"
          end
      end )' 2>/dev/null)
if [ -z "$OUT" ]; then
  OUT="(nothing retrieved for this query — $NOTE)"
fi
printf '%s\n' "$OUT"
