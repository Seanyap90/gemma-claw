# `eval/` — Visual-Intelligence End-Result Accuracy

Executes `smolvlm2-visual-accuracy-SPEC.md` / `-BACKLOG.md`. This directory is the
**only** place round-two writes (VA-I1). `eval/runs/` is gitignored (run artifacts,
regenerable); everything else here is committed.

## Freeze procedure (VA-3)

Frames live only in the `gemma-openclaw_goclaw-memory` Docker volume — not on the host.
Freeze a read-only copy with a throwaway container (works with the stack down, no
running container required):

```bash
docker run --rm \
  -v gemma-openclaw_goclaw-memory:/mem:ro \
  -v "$(pwd)/eval/groundtruth/frames":/out \
  alpine sh -c 'for v in <video_id...>; do cp /mem/frames/$v/*.jpg /out/$v/; done'
```

**⚠️ Freeze before any further `/ingest{visual:true}` on that video.** `run_visual_pass`
atomically replaces `memory/frames/{id}/` on every visual-pass ingest, and
`SMOLVLM_SAMPLING` (temp=0.3) makes the content-bearing frame set differ run to run — a
re-ingest after freezing silently invalidates the freeze. See
`M-VPS-acceptance-record-2026-07-22.md` for the incident that discovered this (VA-2's
GPU-gate ingest overwrote `oe2zjRb51F0`'s original frames mid-session; the two frames
underpinning the SPEC §0 evidence were preserved separately beforehand and live in
`eval/groundtruth/historical/` as a named exception — see below).

**Current freeze (2026-07-22):** all 69 frames from the 4 ingested videos
(`RORhczcOrWs` 13, `kvITrySpy_k` 12, `lXs1VCWqIH4` 35, `oe2zjRb51F0` 9), matching VA-D6's
"69 already-persisted frames" baseline.

### `eval/groundtruth/historical/`

Two frames — `oe2zjRb51F0-visual-001-ORIGINAL.jpg`, `-004-ORIGINAL.jpg` — copied out
*before* VA-2's acceptance-gate ingest overwrote the live volume's `oe2zjRb51F0` set.
`-004-ORIGINAL` is the SPEC §0 anchor: the frame SmolVLM2 confabulated as "Dependency
Injection" at `[23:10]` (actually a VS Code window showing `kubectl scale` docs).
`-001-ORIGINAL` is the accurate discriminator frame at `[02:48]` (byte-identical to the
current `frames/oe2zjRb51F0/oe2zjRb51F0-visual-001.jpg` — this particular frame has
reproduced across every re-ingest so far). These are **not** part of the live frozen set
used by M-local/M-claude/M-gemini arms; they are the historical record VA-5's "reproduces
the known failure" check compares against.

## Schema

### Per-frame hand-adjudicated set (`hand_set.json`) — validates the oracle (VA-AC4)

```
{video_id, seq, source: "frozen"|"historical", timestamp, layout_class,
 legible_text_present, key_facts[], must_not_claim[], expect_no_content, notes}
```

- `layout_class`: `text_dense` (small/dense glyphs — terminal, code, doc UI, tables),
  `large_label` (few words, large glyphs — title slides, diagram labels),
  `talking_head`/`mixed` where applicable.
- `key_facts[]`: short strings that must appear (verbatim or close paraphrase) in a
  faithful description of the frame.
- `must_not_claim[]`: terms that are **absent from the frame** and **plausible for the
  video's topic** — i.e. the exact confabulation shape being measured (SPEC §4). A term
  goes here only if both conditions hold; "obviously wrong" terms don't test anything.
- `expect_no_content`: true only for frames with no informative visual content (talking
  head only) — distinct from "text present but illegible" (VA-D10 abstention target,
  which gets `legible_text_present: false` with `key_facts` empty rather than
  `expect_no_content: true`).

Adjudicated directly (Claude Code reading the frozen JPEGs via the Read tool — the same
method as SPEC §0). Gemini cross-check: the two `historical/` frames were independently
read by both Claude and Gemini during the 2026-07-22 smoke test
(`eval/smoke/gemini-smoke-2026-07-22.md`) with matching verdicts (no confabulation on
either), so those two entries are the first oracle-agreement datapoints. Tolerance for
VA-AC4: oracle and hand verdict must agree on `hallucinated` vs `not hallucinated` for
every entry with a `must_not_claim` term, and on `legible_text_present` within one
severity band (e.g. "marginally legible" vs "illegible" is a pass; "illegible" vs
"clearly legible" is not).

### Per-query ground truth (`{video_id}/summary.json`, `{video_id}/deepdive.json`)

```
{video_id, mode: "summary"|"deepdive", key_points: [
  {point, cited_ts, frame_seq, key_facts[], must_not_claim[], expect_no_content}
]}
```

Oracle-authored (Claude reading frames + transcript; Gemini cross-check where budget
allows), frozen per VA-I2. `frame_seq` refers to the **live frozen set**
(`eval/groundtruth/frames/{video_id}/`), not `historical/`.

## "Material improvement" threshold (VA-AC7, set before Phase 3 results)

**≥50% relative reduction** in `hallucinated` + `frame_mismatch` on the mode/layout-class
the crux names as capped — a first cut per SPEC §7, to be revisited against the observed
spread once Phase 3 runs, not a derived constant.

## Frame⇄point timestamp tolerance (VA-D17)

`FRAME_TOL_SEC = 15` — half the `/reinspect` window-search granularity is too tight given
frame extraction stride varies by video length; ±15s keeps adjacent-frame near-misses out
of the `frame_mismatch` bucket while still catching a wrong-video-section citation.
