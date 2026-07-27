# VR — Visual Redundancy: Specification

**Status:** Authority document for the VR program
**Date:** 2026-07-26
**Derived from:** measured simulation on `afUL5jGoLx0` and `Q9fHJLSyd7Q` (2026-07-26 session)
**Relationship to CKO:** subordinate. On any conflict, `CKO-SPEC.md` wins. VR introduces no
change to the CKO's identity, storage contract, or visual-extraction contract.
**Contains no code.** Implementation tasks live in `VR-BACKLOG.md`.

---

## 1. Purpose and scope

A whole-video digest currently renders one visual chunk per content-bearing frame, with no notion
of whether consecutive frames carry *distinct* information. On slide-heavy sources this floods the
answer with near-identical frames; the sampling budget is also consumed by the repetition.

**In scope:** collapsing redundant visual chunks at projection/presentation time; correcting the
`frames_with_content` metric's meaning; repairing the `NO_CONTENT` sentinel leak.

**Out of scope:** changing frame extraction geometry (that is VA-6, a separate open lever);
changing sampling cadence; changing the visual prompt or model (governed by I-CKO9's frozen gate);
adaptive/two-pass sampling.

---

## 2. Problem statement (measured, not inferred)

`afUL5jGoLx0` ("HPA vs VPA", 25:39, ingested 2026-07-26):

| Metric | Value |
|---|---|
| frames processed | 50 |
| `frames_with_content` | 23 |
| captions describing the *same* "Scaling types" slide | **11** |
| literal `NO_CONTENT` strings leaked into stored captions | **11** |
| literal `NO_CODE_SHOWN` leaked | 1 |

The "Scaling types" slide is static on screen for roughly five minutes. Uniform 31-second
sampling takes ~11 independent snapshots of it. Because per-frame extraction is stateless and
parallel, each produces a separately-generated description, with wording drift between them
(one instance renders `HPA` as `HHA`).

---

## 3. Invariants

- **I-VR1 — Redundancy is removed by projection, never by discarding source signal.** Every
  extracted frame that the model reported content for is retained as an entry file. Collapsing
  happens in derived output only. This follows I-CKO1 (entry file is the source of truth,
  `retrieval.db` and digest output are derived projections) and I-CKO4 (retain so the artifact can
  be rebuilt better later).
- **I-VR2 — Dedup decisions are made on extracted text, never on pixels.** See §6 for the
  measurement that forecloses pixel similarity.
- **I-VR3 — Failure direction must be under-collapse.** When the similarity signal is ambiguous,
  the system keeps both chunks. Losing a distinct visual is a correctness failure; keeping a
  duplicate is a cosmetic one.
- **I-VR4 — Deterministic only.** Collapsing uses deterministic text comparison. No model call
  participates in the dedup decision, so I-CKO6 is not engaged and no gate re-run is required.
- **I-VR5 — Inert default, one-variable rollback.** Ships behind a flag defaulting to current
  behavior (I-CKO5).
- **I-VR6 — Provenance survives collapse.** A collapsed chunk states the full time span it covers
  and the number of frames collapsed, and retains a reference to at least one representative
  frame, so I-CKO7 still holds for anything drawn from it.

---

## 4. Rejected alternatives

Recorded with evidence so they are not silently revisited.

### 4.1 Pixel/SSIM dedup at sampling time — **REJECTED, measured**

Proposed: compare each newly extracted frame to the last kept one; skip the model call when
similarity exceeds a threshold.

Measured on the two ingested sources (consecutive-pair SSIM, `ffmpeg -lavfi ssim`):

| Transition | SSIM |
|---|---|
| `[06:12]`→`[06:43]`, `cpu=1` → `cpu=18` (**the VPA resize — the video's central concept**) | **0.963** |
| `[08:47]`→`[09:18]`, static "Scaling types" slide (**genuinely redundant**) | **0.920** |

**The critical transition is more pixel-similar than a true duplicate.** Any threshold dropping the
duplicate also destroys the `cpu=18` frame. Distributions across the two sources overlap almost
entirely (median 0.963 slide-heavy vs 0.934 terminal); at 0.95 dedup would drop 55% of the
slide-heavy source *and* 37% of the VS-Code source that is already content-starved.

Root cause: for small text changes inside a large static layout, pixel similarity is
**anti-correlated** with information novelty. This is non-separability, not a tuning problem.

### 4.2 Adaptive sampling (detect static stretches, sample them less) — **REJECTED**

Fails for the identical reason as §4.1: identifying a "static stretch" before reading it requires
a pixel-level judgment, and a terminal accumulating one line per frame is pixel-static while being
information-dense.

### 4.3 Collapsing at write time (fewer entry files) — **REJECTED**

Violates I-VR1/I-CKO1: it destroys per-frame captions that a future, better extractor or a future
consumer may need, and makes the collapse irreversible without re-ingest (which I-CKO4 establishes
is not a rollback plan, since ASR output is not reproducible).

### 4.4 Prompt change — **REJECTED as structurally impossible**

`_describe_frame` is stateless and dispatched in parallel; a frame's extraction never sees any
other frame's output. No instruction can ask a model to avoid repeating what it cannot observe.

---

## 5. Interface contracts

### 5.1 Collapsed digest chunk

When consecutive visual chunks for one `source_id` are judged near-identical, digest output emits
one chunk carrying: the span (`[mm:ss]`–`[mm:ss]`), the count of frames collapsed, the retained
representative caption, and at least one `frame_path` (I-VR6).

Ordering, window assignment, and the transcript stream are unchanged.

### 5.2 Similarity measure

A deterministic text comparison over caption bodies, tolerant of the observed wording drift
(`HPA`/`HHA`, reordering, verbosity differences). The threshold is a configuration value, chosen
by the measurement in AC-3 rather than asserted.

### 5.3 Metric correction

`frames_with_content` retains its current meaning (frames the model reported content for) and is
**not** redefined. A separate, additional field reports distinct-visual count after collapse, so
existing recorded values across prior ingests stay comparable (I-CKO10).

---

## 6. Acceptance criteria

### AC-1 — Inert by default
With the flag unset, digest, retrieve, index, and entry files are byte-identical to pre-VR
behavior (I-VR5, I-CKO5).

### AC-2 — Collapse works on the measured case
With the flag on, `afUL5jGoLx0`'s digest renders the "Scaling types" run as a small number of
spanned chunks rather than 11, while the `cpu=1` and `cpu=18` frames remain **separate** chunks.
The second half of that sentence is the load-bearing half.

### AC-3 — Threshold chosen by measurement
The similarity threshold is selected by scoring candidate values against both ingested sources,
reporting for each: duplicates collapsed, and — decisively — whether the `cpu=1`/`cpu=18` pair
survives. Any threshold that merges that pair is disqualified regardless of its collapse rate.

### AC-4 — No source signal lost
Entry-file count and content are unchanged by VR; `/reindex_all` reproduces identical entries.
Disabling the flag restores full per-frame digest output with no re-ingest (I-VR1).

### AC-5 — Sentinel leak repaired
No stored caption contains a literal `NO_CONTENT` or `NO_CODE_SHOWN` substring. Frames whose
output is *only* the sentinel continue to be dropped exactly as today.

### AC-6 — Provenance preserved
Every collapsed chunk renders its span, its collapsed-frame count, and a usable frame reference
(I-VR6, I-CKO7).

---

## 7. Sequencing

| Phase | Content | Gate |
|---|---|---|
| A | Sentinel leak repair (independent, no flag) | AC-5 |
| B | Similarity measurement + threshold selection | AC-3 |
| C | Digest-time collapse behind flag | AC-1, AC-2, AC-4, AC-6 |

Phase A is worth doing regardless of whether B/C are built. Phase C must not begin before
Phase B's threshold is measured — selecting it by intuition is the specific failure §4.1 records.

---

## 8. Known deferred items

- **Reclaiming sampling budget.** Redundancy consumes the 50-frame cap (~11 of 50 slots on one
  slide). A two-pass ingest could caption, collapse, then re-sample the freed budget into
  non-static regions. Not authorized: it changes sampling, which §1 puts out of scope.
- **Frame extraction geometry (VA-6).** The separate, still-unmeasured lever for the *opposite*
  failure (illegible dense text). Independent of VR; do not bundle them.
- **`frames_with_content` as a quality signal.** It counts frames, not distinct information. VR
  adds a truer field but does not fix consumers that read the old one.
