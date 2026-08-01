# VSR — Visual Sampling Reclamation: Specification

**Status:** Authority document for the VSR program
**Date:** 2026-07-28
**Derived from:** VR-SPEC.md §8 (deferred item "Reclaiming sampling budget"); measured evidence
from `afUL5jGoLx0` (2026-07-26) and `DswQe7shSa4` (2026-07-27 ingest, this session).
**Relationship to CKO / VR:** subordinate to both. On any conflict, `CKO-SPEC.md` wins, then
`VR-SPEC.md`. VSR introduces no change to the CKO's identity, storage contract, or
visual-extraction contract, and no change to VR's collapse behavior — it reuses both.
**Contains no code.** Implementation tasks will live in `VSR-BACKLOG.md` (not yet written).

---

## 1. Purpose and scope

The visual pass samples a fixed budget of frames (`SMOLVLM_MAX_FRAMES`, default 50) at a uniform
stride across the whole video. On slide-heavy sources a large fraction of that budget is spent
re-captioning a handful of static slides, while genuinely information-dense regions (terminal
demos accumulating one line per frame, a sequence of distinct slides shown quickly) are sampled no
more densely than the static ones. VR collapses the resulting redundancy at *render* time; it does
not stop the budget from being *spent* on redundancy in the first place. VSR is the second-pass
design VR-SPEC §8 deferred: caption a first pass, use the resulting text to locate where change is
actually happening, and spend additional sampling budget *there*.

**In scope:** a two-pass ingest-time sampling loop that allocates additional frame captures toward
high-change temporal regions, identified by deterministic comparison of already-extracted text;
the measurement that decides whether the reclamation signal is strong enough to justify the second
pass at all.

**Out of scope:** changing the per-frame extraction prompt, the visual model, the output contract,
or the frozen gate (all governed by I-CKO9 — VSR changes *which timestamps* are captioned, never
*how* a frame is captioned); pixel-level similarity (rejected with measured evidence, VR §4.1);
frame extraction geometry (VA-6); any change to VR's render-time collapse (VSR composes with it,
does not modify it).

---

## 2. Problem statement (measured, not inferred)

### 2.1 Budget spent on redundancy — `afUL5jGoLx0` ("HPA vs VPA", 25:39)

| Metric | Value |
|---|---|
| frames sampled (uniform, 50-cap) | 50 |
| `frames_with_content` | 23 |
| captions describing the *same* "Scaling types" slide | 11 |

Roughly **11 of 50 slots** captured one slide that is static for ~5 minutes. That budget captured
no information the first of those 11 frames did not already carry.

### 2.2 The reclamation signal is weakest exactly where it is most needed — `DswQe7shSa4`

`DswQe7shSa4` ("RBAC Continued", 14:55, ingested this session) is a whiteboard-heavy source. Its
manifest records `frames_with_content: 21` and, after VR's render-time collapse at the VR-B1
threshold (0.55 Jaccard), `visual_distinct_count: 19`. A human viewer sees far fewer distinct
visuals: windows 1–2 alone contain **13 consecutive captions of the same auth/authz whiteboard**,
each independently generated with heavy wording drift (bullet reordering, verbosity differences,
and per-frame hallucinated detail).

**The collapse recognized only 2 of those ~13 as redundant.** The prose captions drift far enough
that token-set Jaccard on the *caption body* stays below 0.55 even for frames of the same slide.
This is the load-bearing finding for VSR: the same deterministic text signal VSR would use to
locate static regions **under-detects redundancy on verbose-caption sources** — the very sources
that motivate reclamation. A design that assumes the signal is reliable is unfounded; §5.2 and AC-2
make choosing and validating that signal the first gate, and §7 permits the program to terminate in
rejection if no signal separates static runs from real transitions with adequate margin.

---

## 3. Invariants

Numbered for citation, in the VR/CKO series.

- **I-VSR1 — Strictly additive; never removes a sample today would take.** Pass 1 is today's
  uniform sampling, unchanged. VSR only *adds* captures in high-change regions. The distinct-frame
  yield of a VSR ingest is therefore never lower than today's for the same source. This is the
  I-VR3 failure-direction rule ("losing a distinct visual is a correctness failure; keeping a
  duplicate is cosmetic") applied to sampling: reclamation may only over-sample, never under-sample.
- **I-VSR2 — Reallocation decisions are made on extracted text, never on pixels** (inherits I-VR2;
  the pixel non-separability of VR §4.1 is unchanged and still forecloses the pixel route).
- **I-VSR3 — No model call participates in the reallocation decision.** The second pass is *seeded*
  by deterministic comparison of pass-1 output; the extra frames are then captioned by the
  unchanged per-frame path. Because the allocation is deterministic and the caption path is
  untouched, I-CKO6 is not engaged and no frozen-gate re-run is triggered (inherits I-VR4).
- **I-VSR4 — Peak VRAM is unchanged; the cost is ingest wall-time.** Peak VRAM is bounded by
  concurrent parallelism (`SMOLVLM_PARALLEL` via `_safe_parallel`), not by total frame count.
  VSR captions more frames in total, serialized through the single model slot (CKO §5), so its
  only resource cost is wall-time. That cost must be bounded (§5.3) and measured (AC-4), never
  the VRAM envelope QV-E2 already gated.
- **I-VSR5 — Inert default, one-variable rollback.** Ships behind a single flag defaulting to
  current behavior. Flag off ⇒ pass 1 only ⇒ byte-identical to pre-VSR ingest (I-CKO5, I-VR5).
- **I-VSR6 — Every captioned frame with content is retained as an entry** (inherits I-VR1/I-CKO1).
  Second-pass frames are added to the entry set in timeline order; nothing from either pass is
  discarded at write time. Render-time collapse (VR-C1) still runs on the combined set.
- **I-VSR7 — Bounded passes.** A fixed, small number of passes (this SPEC authorizes exactly two:
  one coarse-to-full uniform pass, one targeted reclamation pass). No unbounded resample loop —
  that is the only guard against a static-heavy source re-triggering reclamation indefinitely.

---

## 4. Rejected alternatives

Recorded with reasons so they are not silently revisited.

### 4.1 Within-cap budget split (shrink pass 1 to fund pass 2) — **REJECTED**
Proposed: sample pass 1 at half density (e.g. 25 uniform frames), then spend the other 25 on
dynamic regions, keeping total captures at the 50-cap. Rejected: a slide visible for only one
uniform-50 stride can fall *between* the coarser pass-1 samples and be missed entirely — a distinct
visual lost, violating I-VSR1/I-VR3. The correctness floor (never worse than today) requires pass 1
to remain today's full uniform sampling; reclamation must be additional budget, not reallocated
budget. (The wall-time cost of "additional" is the tradeoff, bounded by §5.3.)

### 4.2 Pre-read adaptive sampling (detect static stretches, then sample them less) — **REJECTED**
This is VR §4.2 verbatim and remains rejected for the same reason: judging a stretch "static"
*before* captioning it requires a pixel-level judgment, and a terminal accumulating one line per
frame is pixel-static while information-dense. VSR is **not** this design: it captions first (pass
1, full uniform), and the staticness judgment is made *after the fact* on extracted **text**, never
on pixels and never before reading. This distinction is the whole reason VSR is admissible where
§4.2 was not — stated here so the two are never conflated.

### 4.3 Pixel/SSIM similarity anywhere — **REJECTED, measured** (VR §4.1, unchanged).
The `cpu=1`→`cpu=18` transition (the video's central concept) is *more* pixel-similar (SSIM 0.963)
than a genuinely redundant slide pair (0.920). Reintroducing pixel similarity is a spec violation.

### 4.4 Raise `SMOLVLM_MAX_FRAMES` uniformly — **REJECTED as non-responsive**
Increasing the uniform cap spends the extra budget proportionally on static and dynamic regions
alike — it re-hits the "Scaling types" slide with more of the new budget too. It buys density
everywhere at uniform wall-time cost without concentrating it where change is happening, which is
the entire point. VSR must place the extra budget by measured change, not spread it.

---

## 5. Interface contracts

### 5.1 Two-pass sampling flow

1. **Pass 1 — unchanged uniform sampling.** Extract and caption `SMOLVLM_MAX_FRAMES` frames at the
   current uniform stride, exactly as today, including the C2 structured extraction when
   `CKO_LEVEL1A` is on. This establishes today's distinct-yield floor (I-VSR1).
2. **Reallocation seeding (deterministic, no model call).** Compare consecutive pass-1 captures by
   the §5.2 similarity signal. Rank the inter-sample intervals by *dissimilarity*: intervals whose
   endpoints differ most are where the most change occurred per unit time and the coarse stride is
   most likely hiding intermediate distinct states. Static runs (high similarity) receive no
   reclamation budget.
3. **Pass 2 — targeted reclamation.** Distribute an additional budget of up to `VSR_RECLAIM_MAX`
   frames into the highest-dissimilarity intervals (proportional allocation, subdividing each
   targeted interval), extract and caption them by the unchanged per-frame path.
4. **Merge, order, persist.** Combine pass-1 and pass-2 content-bearing frames, sort by timestamp,
   renumber `-visual-NNN` seq in timeline order, write entries and (if `CKO_LEVEL1A`) the sidecar
   as today. Render-time collapse (VR-C1) applies to the combined set unchanged.

### 5.2 Similarity signal — chosen by measurement, not asserted

The signal that decides "these two captures show the same thing" is a deterministic text
comparison, and *which text* it runs on is the central measured decision (AC-2). Two candidates:

- **(a) prose-caption Jaccard** — the VR-B1 basis. Known from §2.2 to under-detect on verbose
  sources.
- **(b) structured `on_screen_text` Jaccard** — the C2 Level 1a field, which is terser and closer
  to verbatim, so two capturings of one slide should agree even when their prose descriptions
  drift. Requires `CKO_LEVEL1A`; VSR's reclamation signal would then depend on it, a dependency the
  backlog must state and the flag interaction (§5.4) must handle.

The measurement picks whichever candidate most widely separates a known static run from the
`cpu=1`/`cpu=18` transition on both reference sources — the same disqualifier VR-B1 used. If
neither separates them with adequate margin, VSR does not proceed (§7).

### 5.3 Budget and wall-time bound

`VSR_RECLAIM_MAX` caps the second pass (I-VSR7). Total captions per source ≤
`SMOLVLM_MAX_FRAMES + VSR_RECLAIM_MAX`; peak VRAM is unchanged (I-VSR4); added wall-time is
bounded by `VSR_RECLAIM_MAX` × per-frame caption time and must be reported per source (AC-4).

### 5.4 Composition and flags

VSR ships behind a single flag (I-VSR5). It composes with, and does not modify, VR-C1's
render-time collapse and VR-C2's `visual_distinct_count`. If §5.2 selects candidate (b), VSR
requires `CKO_LEVEL1A`; with `CKO_LEVEL1A` off, VSR must degrade to candidate (a) or to no-op
(pass 1 only) rather than fail ingest (I-CKO3). Metric meanings are unchanged (I-CKO10):
`frames_with_content` still counts content-bearing frames (now including pass 2);
`visual_distinct_count` still counts post-collapse distinct visuals.

---

## 6. Acceptance criteria

### AC-1 — Inert by default
With the flag unset, ingest performs pass 1 only; entries, sidecar, manifest, digest, retrieve,
and index are byte-identical to pre-VSR behavior (I-VSR5, I-CKO5).

### AC-2 — Reclamation signal validated before the second pass is built
On both reference sources, the selected §5.2 signal separates at least one known static slide run
from the `cpu=1`/`cpu=18` transition with a reported margin, and identifies a non-trivial
reclaimable budget on `afUL5jGoLx0`. If no signal achieves this — in particular if the verbose
`DswQe7shSa4` case cannot be made separable — the finding is recorded and VSR terminates without
building pass 2 (§7). This is the VR-B1-style "measure before you build" gate.

### AC-3 — Additive, never subtractive
For a fixed source, the set of distinct visuals VSR captures is a **superset** of what pass-1-only
(today) captures — no timestamp today would sample is dropped, and the `cpu=1`/`cpu=18` frames
remain distinct (I-VSR1). Demonstrated on `afUL5jGoLx0`.

### AC-4 — Cost is bounded wall-time, not VRAM
Total captions ≤ `SMOLVLM_MAX_FRAMES + VSR_RECLAIM_MAX`; peak VRAM during a VSR ingest is within
the QV-E2-gated envelope (unchanged from a pass-1-only ingest); added wall-time is reported and
within `VSR_RECLAIM_MAX` × measured per-frame time (I-VSR4, I-VSR7).

### AC-5 — Reclamation lands where change is
On `afUL5jGoLx0`, the second pass allocates its budget into the dynamic regions (e.g. the
`cpu=1`→`cpu=18` neighborhood and any terminal stretches), not into the static "Scaling types"
run. Reported as the per-interval allocation.

### AC-6 — No gate re-run required, and none regressed
VSR changes no prompt, model, or output contract (I-VSR3); the frozen HD/QV fixtures are unaffected
because they are fixed frames, not a re-sampled set. The C3 confabulation baseline is not re-opened.

### AC-7 — Rollback restores today exactly
Disabling the flag returns ingest to pass-1-only with byte-identical output and no re-ingest of
already-stored sources required (I-VSR5, I-VSR6).

---

## 7. Sequencing and gates

| Phase | Content | Gate |
|---|---|---|
| A | Similarity-signal selection + reclaimable-budget measurement (no production change) | AC-2 |
| B | Two-pass sampling behind flag | AC-1, AC-3, AC-4, AC-5, AC-7 |
| C | Gate confirmation (no confab regression, VRAM within envelope) | AC-6 |

**Phase B must not begin until Phase A reports a usable signal and margin.** Phase A is explicitly
permitted to terminate the program: if the §2.2 verbose-caption case proves that no deterministic
text signal both reclaims meaningful budget and preserves the `cpu` transition, VSR is rejected and
recorded as rejected — selecting a signal by intuition is the specific failure this sequencing
exists to prevent, exactly as VR Phase B guarded the threshold.

---

## 8. Known deferred items

- **Signal on the verbose-caption case.** If Phase A finds candidate (b) (structured
  `on_screen_text`) separates `DswQe7shSa4`'s whiteboard run but candidate (a) does not, that is an
  argument for making `CKO_LEVEL1A` a prerequisite of VSR — recorded, decided in Phase A, not
  assumed here.
- **Interaction with VA-6 geometry.** Denser sampling of dense-text terminal frames may still be
  illegible if the frame geometry is too small (VA-6, the opposite failure). VSR places more frames
  but does not make any one frame more legible; the two levers are independent and must not be
  bundled.
- **Reclamation across sources / corpus-level budget.** VSR reasons per source. A corpus-level
  budget policy (spend more on information-dense videos, less on talking-head ones) is a separate,
  later question.
