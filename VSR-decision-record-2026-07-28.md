# VSR — Decision Record

**Date:** 2026-07-28
**Task:** VSR-BACKLOG.md VSR-A3, acting on VSR-A2.
**Verdict: REJECT.**

---

## Evidence

`eval/runs/vsr-a2/results.md` (full tables and raw data in that directory and
`eval/runs/vsr-a1/`, `eval/runs/vsr-sim/`):

**Part 1 — disqualifier separability, `afUL5jGoLx0`.** None of the four candidate signals (prose
caption Jaccard, structured `on_screen_text`, structured `entities`, union of structured fields)
separates the video's critical `cpu=1`→`cpu=18` transition from VR-B1's own labelled static
"Scaling types" run (9 consecutive pairs, `[08:16]`–`[12:55]`). All four fail; prose is fully
inverted (disqualifier scores *higher* similarity, 0.613, than the static run's own worst internal
pair, 0.195 — caption wording drift alone produces more apparent dissimilarity than the real
content change does).

**Part 2 — continuous-evolution region, `VcWpZoRAQXE`** (added by VSR-A1 specifically to give
VSR's best case a fair test, since neither source used in the original SPEC draft contained one).
Mixed, not simply backwards: some genuinely novel command transitions score correctly low, but
others score spuriously high because Jaccard on shared surface vocabulary (`kubectl get ... -o
wide`, shared column headers) cannot distinguish "same query re-run" from "different query, same
schema." The same unreliability that sank Part 1 recurs here.

**No candidate signal passes VSR-A2's bar** (separate the labelled disqualifier from the labelled
static run, on every source that has one).

## Verdict rationale

VSR-SPEC §7 and VSR-BACKLOG.md's orientation section both state this explicitly in advance: Phase
A is empowered to terminate the program, and a REJECT here is a successful completion of the
backlog, not a failure to execute it. AC-2 requires separability on every labelled source; Part 1
alone already fails that unconditionally.

This is VR §4.1's pixel-similarity rejection reproduced at the text level, now confirmed twice
(once in the pre-implementation simulation, once in this formal measurement with a corrected,
complete static-run definition and an added continuous-evolution source). The root cause is the
same in both cases: **for a small, semantically important change embedded in a large, stable
surrounding context, similarity — whether pixel or token-based — is not a reliable proxy for
information novelty.** No threshold rescues a signal that is inverted at the population level.

## What was NOT built

Per VSR-BACKLOG.md's explicit boundary: **Phase B (two-pass sampling) and Phase C (gate
confirmation) remain unwritten and unbuilt.** No production code was touched anywhere in the VSR
program — Phase A's own do-not-modify boundary ("this phase changes no production code") holds
across VSR-A1 (one source was re-ingested with `CKO_LEVEL1A=1`, the existing, already-shipped
Phase C flag — not a VSR-specific change), VSR-A2, and this record. `git status` confirms no
tracked file outside `eval/runs/vsr-a1/`, `eval/runs/vsr-a2/`, `eval/runs/vsr-sim/`, and this
decision record was modified by the VSR program.

## Disposition

VSR-SPEC.md and VSR-BACKLOG.md are retained as-authored, un-amended, for provenance — they
correctly predicted their own rejection criteria and the backlog structure correctly permitted a
clean stop. No further prompt, threshold, or signal-combination tuning was attempted after this
measurement, per the same discipline CKO Phase D and VR Phase B were held to.

**Path forward, if ever revisited:** §8's "Known deferred items" already names the open question —
whether *any* deterministic, non-model signal can localize reclaimable content without inheriting
this non-separability. The evidence here is that simple lexical-overlap measures cannot. A future
attempt would need either a different (still deterministic, still I-CKO6-compliant) signal
altogether, or an argument for abandoning the "no model call in the loop" constraint (I-VSR3),
which is itself a bigger architectural change than VSR was scoped to make.
