# VSR — Implementation Backlog

**Authority:** `VSR-SPEC.md`, subordinate to `VR-SPEC.md` and `CKO-SPEC.md`. On any conflict, the
higher SPEC wins.
**Audience:** an implementing model that **must never make architectural decisions**.
**Date:** 2026-07-28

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

## Orientation — read this before Phase A

A pre-implementation simulation was run against the real pass-1 output of both currently-ingested
sources (`eval/runs/vsr-sim/FINDINGS.md`, with reproducible scripts). It found that VSR's seeding
signal (§5.1 step 2) is **non-separable** in the same measured way pixels were (VR §4.1): the
critical `cpu=1`→`cpu=18` transition scores *higher* similarity than genuinely-redundant static
frames across every candidate text signal. **The simulation predicts Phase A will REJECT VSR.**

This backlog is therefore written as a **kill-gate, not a build.** Phase A is a measurement that
formally confirms or overturns that prediction on a fair source set. **Phases B and C are BLOCKED**
and intentionally left unelaborated — they must not be written or built until Phase A produces a
separable signal with margin. A REJECT verdict from Phase A is a **successful completion of this
backlog**, exactly as VR Phase B was permitted to report "no threshold works, stop," and as CKO
Phase D was permitted to terminate in rejection.

---

## Global do-not-modify boundaries

- **Do not** change any frame extraction geometry, sampling stride, `SMOLVLM_MAX_FRAMES`, the
  visual prompt, the model pins, or the C2 structured-extraction contract — VSR changes *which
  timestamps* are captioned, never *how* (VSR-SPEC §1, I-VSR3). Phase A changes **no production
  code at all.**
- **Do not** implement pixel/SSIM similarity anywhere (VR §4.1, VSR §4.3 — rejected, measured).
- **Do not** modify `eval/` fixtures, adjudications, the scorer, or VR's `digest.sh` collapse and
  `frames_with_content`/`visual_distinct_count` metrics.
- **Do not** re-tune or "fix" VR-C1's 0.55 threshold under this backlog — the ingest-instability
  finding (FINDINGS §5) is recorded for VR, not actioned here.
- **Do not** begin Phase B/C. They are blocked (see the gate below).

---

# Phase A — Kill-gate: is the seeding signal separable at all?

*Gate: AC-2. This phase changes no production code. It either unblocks Phase B or rejects VSR.*

---

## VSR-A1 — Assemble a fair source set for the separability test

**Objective:** The two ingested sources exercise the disqualifier (`afUL5jGoLx0`) and the
verbose-caption case (`DswQe7shSa4`), but **neither contains a genuinely dense continuous-evolution
region** (a terminal accumulating one line per frame) — the one phenomenon VSR is supposed to
reclaim budget for. Testing only these two would reject VSR without ever giving its best case a
chance. Add one such source so the measurement is fair.

**Inputs:** VSR-SPEC §2.2, §5.2; `eval/runs/vsr-sim/FINDINGS.md`.

**Outputs:** A short note naming the third source, why it qualifies (a sustained terminal/log or
progressive-build stretch of ≥ 6 consecutive content frames), and its ingest state. If no such
source is readily ingestable, **stop and report** — do not fabricate the case; record that the
continuous-evolution case could not be tested and proceed to VSR-A2 on the two existing sources
with that caveat explicit in the verdict.

**Files Touched:** new note under `eval/runs/vsr-a1/` only. No production code. Ingesting a source
is permitted (it is the normal ingest path); do it with `CKO_LEVEL1A=1` so the structured signal is
available for VSR-A2.

**Acceptance Test:** Report the three (or two + caveat) sources, each with its content-frame count
and whether a structured sidecar exists.

**Spec References:** VSR-SPEC §2, §5.2.

---

## VSR-A2 — Measure separability of every candidate signal

**Objective:** For each candidate similarity signal, determine whether it puts a **known static run
strictly above** (more similar than) a **known real transition**, with a reported margin — the
minimum property VSR's seeding needs to not mis-allocate budget.

**Inputs:** VSR-SPEC §5.2, AC-2; the reproducible method in `eval/runs/vsr-sim/simulate.py`.

**Dependencies:** VSR-A1.

**Files Touched:** new results file under `eval/runs/vsr-a2/` only. **No production file may be
modified.**

**Do-not-modify boundaries:**
- Do not implement any seeding or sampling in production code — measurement only.
- Use the **same deterministic tokenization** as `digest.sh`'s `group_visual` (lowercase,
  `[a-z0-9]+`, unique) so results are comparable to VR-B1 and VR-C1 (I-VR2, I-VR4).

**Specification:** Over each source, for the candidate signals
{prose caption; structured `on_screen_text`; structured `entities`; union of all structured
fields}, compute consecutive-pair Jaccard. For each source with a labelled disqualifier
(`afUL5jGoLx0`'s `cpu=1`→`cpu=18` pair) and a labelled static run (its "Scaling types" stretch),
report per signal: the disqualifier's similarity, the static run's **minimum** similarity, and
whether `disqualifier < static_min` (the separability condition). For the continuous-evolution
source, additionally report whether its dense region shows **high** consecutive similarity (which
would mean the dissimilarity-ranked allocator ranks it **last** — the backwards-ranking failure).

**Acceptance Test:** Report the full per-signal, per-source table. State explicitly, per signal,
whether it satisfies `disqualifier < static_min` on `afUL5jGoLx0`. **A signal PASSES the gate only
if it separates on every source that has a labelled pair.** If no candidate signal passes — the
predicted outcome — report that as the verdict.

**Spec References:** AC-2, AC-3, I-VSR1.

---

## VSR-A3 — Verdict: unblock Phase B, or reject VSR

**Objective:** Act on VSR-A2 without drift.

**Inputs:** VSR-A2's table.

**Dependencies:** VSR-A2.

**Files Touched:** new `VSR-decision-record-<date>.md` at repo root; a one-line status note added
to `VSR-SPEC.md`'s header (verdict + date only — no change to the SPEC body under this task).

**Specification:**
- **If at least one signal passes VSR-A2** (separates the disqualifier from the static run with
  margin on every labelled source) **and** the continuous-evolution source shows that low-similarity
  intervals actually localize reclaimable content: record ACCEPT, name the winning signal, and note
  that Phase B may now be **written** (Phase B tasks do not yet exist and must be authored against
  the winning signal — this backlog does not pre-author them, because their shape depends on which
  signal wins).
- **If no signal passes** — the predicted outcome — record **REJECT** with the evidence table.
  State that VSR's §5.1 seeding model is refuted by measurement on the same non-separability grounds
  as VR §4.1's pixel rejection, that no production code was added, and that the decision feeds back
  to either abandoning VSR or revising VSR-SPEC §5.1/§5.2 before any future attempt. Do **not** tune
  a threshold, invent a new signal mid-verdict, or defer — reject cleanly, as VR Phase B and CKO
  Phase D were empowered to.

**Acceptance Test:** The decision record contains the VSR-A2 table verbatim, the explicit verdict,
and — on REJECT — confirmation that no file outside `eval/runs/` and the two record/status files was
touched across all of Phase A.

**Spec References:** AC-2, VSR-SPEC §7 (Phase A "explicitly permitted to terminate the program").

---

# Phase B — Two-pass sampling behind a flag

## **BLOCKED**

**Do not implement, and do not author these tasks.** Phase B is unblocked only by a VSR-A3 ACCEPT.
Its contract is specified in VSR-SPEC §5.1, §5.3, §5.4 and its gates in AC-1/AC-3/AC-4/AC-5/AC-7 so
it is ready to be written **if** the kill-gate ever passes. Writing it now would build the
additive-cost second pass on a seeding signal the Phase A simulation predicts is non-separable —
the exact "select the mechanism by intuition before measuring" failure VSR-SPEC §7 exists to
prevent.

---

# Phase C — Gate confirmation

## **BLOCKED**

Depends on Phase B. Contract: VSR-SPEC AC-6 (no confabulation regression; frozen fixtures
unaffected because they are fixed frames, not a re-sampled set). Not authorized.

---

## Known deferred items

Recorded so they are not lost. **None are authorized for implementation.**

- **Revising the seeding model.** If VSR is to be salvaged after a REJECT, the open question is
  whether *any* deterministic, non-circular signal localizes reclaimable (continuously-evolving)
  regions without a model call — the Phase A simulation suggests not, since caption noise is
  non-separable from real change at the token level and continuous evolution presents as *high*
  consecutive similarity. This is a SPEC-level redesign, not a backlog task.
- **VR-C1 threshold ingest-instability** (FINDINGS §5). Belongs to VR, not VSR; recorded here only
  because Phase A surfaced it.
- **VA-6 frame geometry.** Independent lever for the opposite failure (illegible dense text); must
  not be bundled with VSR.
