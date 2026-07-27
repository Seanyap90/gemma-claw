# VR — Implementation Backlog

**Authority:** `VR-SPEC.md`, subordinate to `CKO-SPEC.md`. On any conflict, CKO-SPEC wins.
**Audience:** an implementing model that **must never make architectural decisions**.
**Date:** 2026-07-26

---

## How to use this backlog

Execute **one task at a time, in dependency order**. For each task:

1. Read the referenced SPEC sections before starting.
2. Change only the files listed under **Files Touched**.
3. Run the **Acceptance Test** and report its actual output.
4. **Stop and report** if the task cannot be completed exactly as written.

**If implementation requires a decision not specified here — stop and report. Do not guess, do not
pick a reasonable default, do not "improve" the design while implementing.**

---

## Global do-not-modify boundaries

- **Do not** change frame extraction geometry, sampling cadence, `SMOLVLM_MAX_FRAMES`, or any
  `SMOLVLM_*` / `QWEN3VL*` default. VA-6 owns geometry; VR must not touch it.
- **Do not** change `VISUAL_PROMPT`, `_describe_frame`'s prompt, the visual model pins, or
  `/reinspect`'s prompt — all are governed by I-CKO9's frozen gate, and VR is deterministic
  post-processing that must not trigger a gate re-run (I-VR4).
- **Do not** implement pixel/SSIM similarity anywhere. It is rejected with measured evidence
  (SPEC §4.1). Reintroducing it is a spec violation, not an optimization.
- **Do not** reduce, merge, or delete entry files (I-VR1). VR changes derived output only.
- **Do not** redefine `frames_with_content` (SPEC §5.3, I-CKO10).
- **Do not** change BM25 params, RRF `k`, the dense arm, or visual slot-reservation quotas.
- **Do not** restart or rebuild containers. Report when a restart is required and let the operator
  perform it.
- **Do not** delete corpus data.

---

# Phase A — Sentinel leak repair

*Gate: AC-5. Independent of B/C; no flag.*

---

## VR-A1 — Strip trailing sentinel markers from captions

**Objective:** Stop the literal strings `NO_CONTENT` / `NO_CODE_SHOWN` from being stored inside
otherwise-valid captions, where they become noise in every digest.

**Inputs:** SPEC §2, AC-5.

**Measured defect:** `NO_CONTENT_RE` is anchored `^…$`, so it only filters a frame whose entire
output is the sentinel. When the model emits a real description *and then appends* the marker, the
marker is stored. Verified on the 2026-07-26 `afUL5jGoLx0` ingest: **11** `NO_CONTENT` and **1**
`NO_CODE_SHOWN` occurrences in stored captions.

**Files Touched:** `media-worker/server.py` only.

**Do-not-modify boundaries:**
- Do **not** change `NO_CONTENT_RE` itself or the whole-string abstention behavior — a frame whose
  output is *only* the sentinel must still be dropped exactly as today (AC-5, second sentence).
- Do not change the prompt to stop the model emitting it (that is a gate-governed prompt change).
- Do not alter `/reinspect`'s use of `NO_CONTENT_RE` at `server.py:844`.

**Specification:** After a caption passes the whole-string abstention check, strip any trailing
sentinel marker and surrounding whitespace/punctuation from the retained text. Stripping applies to
the text that gets stored and returned, not to the abstention decision.

**Acceptance Test:**
1. Unit-test the strip helper directly: bare sentinel still abstains; `"real content. NO_CONTENT"`
   yields `"real content."`; `"real content"` is unchanged; a caption containing the word in prose
   mid-sentence is not truncated.
2. Re-ingest one source; confirm zero `NO_CONTENT`/`NO_CODE_SHOWN` substrings in stored captions.
3. Confirm `frames_no_content` for that source is unchanged versus its prior manifest.
4. Report all three.

**Spec References:** AC-5.

---

# Phase B — Measurement

*Gate: AC-3. **Phase C must not begin until this reports a threshold.***

---

## VR-B1 — Select the similarity threshold by measurement

**Objective:** Choose the caption-similarity threshold from evidence, not intuition. Picking it by
feel is the exact failure SPEC §4.1 records for the pixel approach.

**Inputs:** SPEC §5.2, AC-3.

**Dependencies:** none (can run before or after VR-A1; note which ingest state was used).

**Files Touched:** new results file under `eval/runs/` only. **No production file may be modified
by this task.**

**Do-not-modify boundaries:**
- Do not implement collapsing in production code under this task — measurement only.
- Do not modify `eval/` fixtures, adjudications, or the scorer (I-CKO9).
- Do not use pixel similarity as a comparison baseline; it is rejected, and re-measuring it invites
  reintroduction.

**Specification:** Over the visual captions of both currently-ingested sources
(`afUL5jGoLx0`, `Q9fHJLSyd7Q`), score a range of candidate thresholds using a deterministic text
similarity (standard library is sufficient; token-set overlap and `difflib`-style ratio are both
acceptable — report which was used and why). For each candidate report:

1. number of consecutive-pair collapses triggered;
2. length of the longest collapsed run;
3. **whether the `[06:12]` (`cpu=1`) and `[06:43]` (`cpu=18`) captions are merged.**

Item 3 is the disqualifier: any threshold merging that pair is rejected regardless of its collapse
rate (AC-3). Recommend a single threshold, and state the margin between it and the nearest
disqualifying value. If no threshold both collapses the "Scaling types" run and preserves the
`cpu` pair, **stop and report that** — it means text similarity fails the same way pixels did, and
Phase C must not proceed.

**Acceptance Test:** Report the full candidate table, the recommended threshold, its margin, and
the explicit `cpu=1`/`cpu=18` verdict per candidate.

**Spec References:** AC-3, I-VR2, I-VR3.

---

# Phase C — Digest-time collapse

*Gate: AC-1, AC-2, AC-4, AC-6. **Do not begin until VR-B1 reports a threshold.***

---

## VR-C1 — Collapse near-identical consecutive visual chunks in digest output

**Objective:** Render a static-slide run as a small number of spanned chunks instead of one per
sampled frame, without touching stored data.

**Inputs:** SPEC §5.1, §5.2; VR-B1's threshold.

**Dependencies:** VR-B1.

**Files Touched:** `media-worker/server.py` (`/digest` response construction only) **or**
`goclaw/tools/digest.sh` (rendering only) — choose the smaller change and state which you chose and
why in the task report. Plus `docker-compose.yml` for the flag pass-through.

**Do-not-modify boundaries:**
- Collapse **only** consecutive chunks of `content_type='visual'` within one `source_id`. Never
  collapse transcript chunks, never collapse across a window boundary, never reorder.
- Do not change `/digest`'s window segmentation, `DIGEST_WINDOW_SEC`, or the preamble instruction.
- Do not change `/retrieve` at all — this task is digest-only.
- Do not write anything to disk. No entry, manifest, or sidecar change (I-VR1).
- Exactly **one** new flag for all of Phase C (I-VR5). Bake the real default into compose, matching
  the existing `SMOLVLM_*` pattern; empty-string defaults are forbidden where the consuming code
  needs a real value.

**Specification:** Implement SPEC §5.1 exactly. A collapsed chunk states its span, the number of
frames collapsed, the representative caption, and at least one `frame_path` (I-VR6). Ambiguous
comparisons keep both chunks (I-VR3).

**Acceptance Test:**
1. Flag unset: `/digest` output for both sources is byte-identical to pre-change. Report the diff
   (expected: empty).
2. Flag on, `afUL5jGoLx0`: report the chunk count before and after, and **show that the `cpu=1` and
   `cpu=18` chunks are still separate** in the rendered output.
3. Flag on, `Q9fHJLSyd7Q` (single-frame source): confirm no crash and no change — the boundary case
   of nothing to collapse.
4. Confirm entry-file count and bytes unchanged; run `/reindex_all` and confirm identical entries
   (AC-4).
5. Confirm every collapsed chunk renders span + count + frame reference (AC-6).
6. Report all five.

**Spec References:** AC-1, AC-2, AC-4, AC-6, I-VR1, I-VR3, I-VR5, I-VR6.

---

## VR-C2 — Report distinct-visual count alongside the existing metric

**Objective:** Make the manifest state how many *distinct* visuals a source has, without breaking
comparability of the existing field.

**Inputs:** SPEC §5.3; SPEC §2 (`frames_with_content: 23` vs ~10 distinct visuals).

**Dependencies:** VR-C1.

**Files Touched:** `goclaw/tools/transcribe_and_store.sh` (manifest construction only).

**Do-not-modify boundaries:**
- **Do not** change or redefine `frames_with_content` — prior recorded values must stay comparable
  (I-CKO10, SPEC §5.3).
- Add exactly one additional field; change nothing else in the manifest.
- Do not fail ingest if the value cannot be computed — omit it (I-CKO3).

**Acceptance Test:** Ingest one source; show the manifest carrying both the unchanged
`frames_with_content` and the new distinct count, with the new value lower on `afUL5jGoLx0`.

**Spec References:** SPEC §5.3, I-CKO3, I-CKO10.

---

## Known deferred items

Recorded so they are not lost. **None are authorized for implementation.**

- **Sampling-budget reclamation** — redundancy consumes the 50-frame cap (~11 of 50 slots on one
  slide). A two-pass caption→collapse→re-sample design would recover it. Out of scope per SPEC §1.
- **VA-6 frame geometry** — the unmeasured lever for the *opposite* failure (illegible dense text
  in VS Code/terminal sources). Independent of VR; must not be bundled with it.
- **`/reinspect` cannot re-extract frames at query time** — it searches only already-persisted
  frames, so a source that abstained at ingest has no frame available to answer against later.
  Separate capability, outside VR entirely.
- **Consumers reading `frames_with_content` as a quality signal** — VR-C2 adds a truer field but
  does not migrate readers of the old one.
