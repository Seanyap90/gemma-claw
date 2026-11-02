#!/usr/bin/env bash
# digest.sh <video-id>
# Whole-video read (Option 1): EVERY chunk of one video in timeline order,
# transcript + visual interleaved — for summaries / deep dives. Distinct from
# retrieve.sh, which returns a top-k relevance slice for pinpoint questions.
#
# The raw chunk stream is SEGMENTED INTO FIXED TIME WINDOWS with explicit
# `=== WINDOW k/N — [lo]–[hi] ===` headers. This is a structural fix for the
# "lost-in-the-middle" synthesis failure: given a flat ~40-chunk dump, the small
# synthesis model covered only the video's start and end and silently dropped the
# entire middle (the hands-on/terminal demos and the CronJob-syntax block) — see
# qwen3vl-QV2-test-report §8 and the kvITrySpy_k deep-dive. Labeled windows turn
# "walk the whole timeline" from a request the model can ignore into a checklist
# it must answer window-by-window; empty windows are printed explicitly so a real
# gap is visible rather than mistaken for nothing-to-say.
#
# DIGEST_WINDOW_SEC (default 180 = 3 min) sets the window width.
#
# VR-C1: DIGEST_COLLAPSE_VISUAL (default 0 = off, byte-identical to pre-VR
# output) collapses consecutive content_type='visual' chunks within a single
# window into one spanned chunk when their text is near-identical, so a
# static slide sampled repeatedly renders as a few chunks instead of one per
# frame. Collapsing never crosses a window boundary (it runs on $win, already
# split above), never touches transcript chunks, and never reorders anything.
# The 0.55 similarity threshold is VR-B1's measured value (token-set/Jaccard
# overlap on afUL5jGoLx0 + Q9fHJLSyd7Q, see eval/runs/vr-b1/results.md) and is
# not independently configurable, per I-VR5's one-flag rule. Entry files and
# /retrieve are untouched (I-VR1) — this only reshapes /digest's rendering.
VID="$1"
WSEC="${DIGEST_WINDOW_SEC:-180}"
COLLAPSE="${DIGEST_COLLAPSE_VISUAL:-0}"
[ "$COLLAPSE" = "1" ] && COLLAPSE_ARG=true || COLLAPSE_ARG=false

RESP=$(curl -sS --max-time 30 -X POST http://media-worker:9000/digest \
  -H 'Content-Type: application/json' -H "X-API-Key: ${MEDIA_WORKER_API_KEY:-}" \
  --data "$(jq -nc --arg s "$VID" '{source_id:$s}')") \
  || { echo "(digest unavailable)"; exit 0; }

JQ='
# zero-pad an integer to 2 digits
def pad2: tostring | if length < 2 then "0" + . else . end;
# integer seconds -> "[mm:ss]"
def fmt: (. // 0) as $t | (($t / 60) | floor) as $m | ($t % 60) as $s
         | "[" + ($m | pad2) + ":" + ($s | pad2) + "]";
# "[mm:ss]" (with or without brackets) -> integer seconds, or null if unparseable
def secs: if . == null then null
          else (ltrimstr("[") | rtrimstr("]") | split(":")) as $p
               | if ($p | length) == 2 and ($p[0] | test("^[0-9]+$")) and ($p[1] | test("^[0-9]+$"))
                 then (($p[0] | tonumber) * 60 + ($p[1] | tonumber))
                 else null end
          end;
# normalize a chunk timestamp to a single-bracketed "[mm:ss]" for display
def tshow: (. // "--:--") | ltrimstr("[") | rtrimstr("]") | "[" + . + "]";

# VR-C1 helpers -------------------------------------------------------------
# chunk.text is "<entry heading>\n\n[mm:ss] <caption>"; strip the heading and
# leading timestamp so the similarity measure runs on caption body only,
# matching VR-B1'"'"'s measurement basis (eval/runs/vr-b1/results.md), which
# scored the same caption text with no heading.
def caption_body: (.text // "")
  | sub("^#[^\\n]*\\n\\n"; "")
  | sub("^\\[[0-9]+:[0-9]{2}\\][ ]*"; "");
# deterministic text tokenization for the similarity measure (I-VR2, I-VR4)
def tokens: (caption_body | ascii_downcase | [scan("[a-z0-9]+")] | unique);
def jaccard($a; $b):
  ($a + $b | unique | length) as $u
  | (($a | length) + ($b | length) - $u) as $i
  | if $u == 0 then 1 else ($i / $u) end;

# group a window'"'"'s chunks into runs, each run a list of one-or-more chunks:
# a transcript chunk is always its own singleton run; consecutive visual
# chunks whose Jaccard token-overlap >= threshold join the same run.
def group_visual($threshold):
  reduce .[] as $it (
    {groups: [], cur: null, curtok: null};
    if $it.content_type != "visual" then
      (if .cur != null then .groups += [.cur] else . end)
      | .groups += [[$it]] | .cur = null | .curtok = null
    elif .cur == null then
      .cur = [$it] | .curtok = ($it | tokens)
    else
      ($it | tokens) as $tk
      | (jaccard(.curtok; $tk)) as $sim
      | if $sim >= $threshold then .cur += [$it]
        else .groups += [.cur] | .cur = [$it] | .curtok = $tk
        end
    end
  )
  | (if .cur != null then .groups += [.cur] else . end)
  | .groups;

# CKO Phase E / E3: media-worker'"'"'s /digest response already carries the
# CORRECTED .text plus a `corrections` array when CKO_CORRECTIONS is on and a
# correction applied -- render that attribution the same way frame: lines are
# rendered (AC-9: never let corrected text look like unmodified original
# extraction). Flag off, or no correction applied: `.corrected` is absent and
# this renders as empty, byte-identical to pre-E3.
def corrected_line: (
  if .corrected then
    "\ncorrected: " + (.corrections | map(
      "\"" + .original_text + "\" -> \"" + .corrected_text + "\" (reason: " + .reason + ")"
    ) | join("; "))
  else "" end );

def render_flat: (
  .[] | "\(.timestamp | tshow) (\(.content_type)) \(.text)"
        + (if .frame_path then "\nframe: /\(.frame_path | ltrimstr("/"))" else "" end)
        + corrected_line
        + "\n---" );

def render_group: (
  if (length) > 1 then
    (.[0].timestamp) as $ts0
    | (.[-1].timestamp) as $ts1
    | (length) as $n
    | (.[0].text) as $rep
    | ([.[] | select(.frame_path != null) | .frame_path][0]) as $fp
    | "\($ts0 | tshow)–\($ts1 | tshow) (visual, collapsed \($n) frames) \($rep)"
      + (if $fp then "\nframe: /\($fp | ltrimstr("/"))" else "" end)
      + (.[0] | corrected_line)
      + "\n---"
  else
    (.[0]) as $item
    | "\($item.timestamp | tshow) (\($item.content_type)) \($item.text)"
      + (if $item.frame_path then "\nframe: /\($item.frame_path | ltrimstr("/"))" else "" end)
      + ($item | corrected_line)
      + "\n---"
  end );

def render_collapsed: (group_visual(0.55)[] | render_group);
# -----------------------------------------------------------------------

(.chunks // []) as $c
| ($c | map(.timestamp | secs) | map(select(. != null))) as $ss
| (if ($ss | length) > 0 then ($ss | max) else 0 end) as $maxsec
| ((($maxsec / $wsec) | floor) + 1) as $nwin
| ($c | length) as $ntot
| "=== WHOLE-VIDEO DIGEST — \($ntot) chunks, span \(0 | fmt)–\($maxsec | fmt), \($nwin) window(s) of \($wsec)s ===",
  "Write ONE section per window below, in timeline order. Every window must appear in your answer; do not skip or merge the middle windows.",
  "",
  ( range(0; $nwin) as $w
    | ($w * $wsec) as $lo
    | (($w + 1) * $wsec) as $hi
    | ( $c | map(select((.timestamp | secs) as $t | $t != null and $t >= $lo and $t < $hi)) ) as $win
    | "=== WINDOW \($w + 1)/\($nwin) — \($lo | fmt)–\($hi | fmt) ===",
      ( if ($win | length) == 0
        then "(no indexed content in this window — say so briefly; do not invent content for it)"
        elif $collapse
        then ($win | render_collapsed)
        else ($win | render_flat)
        end ),
      ""
  )
'
# T-2 (RETRIEVAL-SPEC ADR-RS7 / I-RS6, RBC-3): TOOL_STATUS_LINES (default 0 =
# off, byte-identical to before T-2) -- the one flag shared with retrieve.sh
# and reinspect.sh. On (=1) the script never prints empty or misleading
# output: an unexpected/empty response gets an explicit line, and a response
# with no chunks (what /digest returns today for an unknown or mistyped id --
# it cannot yet tell that apart from a source with no indexed chunks) gets the
# unknown-id line instead of an all-empty window skeleton. `scope_resolved` /
# `unknown_source_ids`, if /digest ever returns them (same shape as /retrieve),
# are reported too.
if [ "${TOOL_STATUS_LINES:-0}" = "1" ]; then
  NOTE='this does NOT mean the source lacks the answer'
  if ! echo "$RESP" | jq -e 'type == "object" and (.chunks | type) == "array"' >/dev/null 2>&1; then
    echo "(digest unavailable: unexpected response from the media service — nothing retrieved; $NOTE)"
    exit 0
  fi
  echo "$RESP" | jq -r --arg s "$VID" --arg note "$NOTE" '
    def aslist: if . == null then [] elif type == "array" then . else [.] end;
    (.scope_resolved | aslist)[] | "(source_id \(.from) resolved to \(.to))"'
  if echo "$RESP" | jq -e '(.chunks // []) | length == 0' >/dev/null 2>&1; then
    if [ -z "$VID" ]; then
      echo "(no source_id given — nothing retrieved; pass the source's id)"
    else
      echo "$RESP" | jq -r --arg s "$VID" --arg note "$NOTE" '
        def aslist: if . == null then [] elif type == "array" then . else [.] end;
        (.unknown_source_ids | aslist) as $unk
        | (.scope_resolved | aslist) as $res
        | if ($unk | length) > 0 then
            $unk[] | "(unknown source_id \(.) — nothing retrieved; \($note))"
          elif ($res | length) > 0 then
            $res[] | "(no indexed content found in source \(.to) — nothing retrieved; \($note))"
          else
            "(unknown source_id \($s) — nothing retrieved; \($note))"
          end'
    fi
    exit 0
  fi
fi
echo "$RESP" | jq -r --argjson wsec "$WSEC" --argjson collapse "$COLLAPSE_ARG" "$JQ"
