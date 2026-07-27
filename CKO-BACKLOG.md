# CKO — Implementation Backlog

**Authority:** `CKO-SPEC.md`. On any conflict, the SPEC wins.
**Audience:** an implementing model that **must never make architectural decisions**.
**Date:** 2026-07-25

---

## How to use this backlog

Execute **one task at a time, in dependency order**. For each task:

1. Read the referenced SPEC sections before starting.
2. Change only the files listed under **Files Touched**.
3. Run the **Acceptance Test** and report its actual output.
4. **Stop and report** if the task cannot be completed exactly as written.

**If implementation requires a decision not specified here — stop and report. Do not guess,
do not pick a reasonable default, do not "improve" the design while implementing.** A task
that seems under-specified is a defect in this backlog; report it as one.

---

## Global do-not-modify boundaries

These apply to **every** task unless a task explicitly authorizes the change:

- **Do not** change the visual model pins, GGUF filenames, SHA pins, or `SMOLVLM_*` /
  `QWEN3VL*` environment defaults.
- **Do not** modify `eval/` fixtures, adjudications, or recorded ground truth (I-CKO9 —
  evidence is immutable). Adding new test files is permitted where a task says so.
- **Do not** change `llama-server`'s command, context size, or sampling.
- **Do not** change the `goclaw.json5` allowlist except where a task explicitly says to.
- **Do not** change existing retrieval ranking behavior (BM25 params, RRF `k`, dense arm,
  slot-reservation quota) — no task in this backlog authorizes tuning retrieval.
- **Do not** rename, restructure, or reformat existing entry frontmatter fields.
- **Do not** introduce a new external service, database, or model.
- **Do not** restart or rebuild production containers. Report when a restart is required and
  let the operator perform it.
- **Do not** delete corpus data. Phase A5 is the only task that touches backup/restore.

---

# Phase A — Foundation repair

*Gate: AC-1, AC-2, AC-3. Worth completing regardless of whether later phases are built.*

---

## A1 — Widen timestamp minute parsing to unbounded minutes

**Objective:** Sources of 100 minutes or longer must produce correct locators. Currently the
minute field is capped at two digits, so every chunk of such a source gets a null timestamp
and its digest renders as entirely empty.

**Inputs:** SPEC §6 AC-1; `CKO-implementation-review.md` §1 L1.

**Outputs:** Minute values of any length parse correctly at every consuming site.

**Dependencies:** none. **Do this first.**

**Files Touched:** `media-worker/server.py` only.

**Do-not-modify boundaries:**
- Do not change the `[mm:ss]` **output** format anywhere — only the parsing width.
- Do not change `_ts_seconds`, which is already correct; use it as the reference behavior.
- Do not change second-field parsing (two digits is correct).
- Do not alter `vtt_to_text`'s minute arithmetic.

**Specification:** Three regexes parse timestamps. `_ts_seconds`'s pattern is correct.
The other two cap minutes at two digits and must be widened to match it:
- the module-level retrieval timestamp pattern used by `first_timestamp`
- the re-inspection request pattern used by `parse_ts_seconds`

**Acceptance Test:**
1. In a Python shell inside the repo, exercise `first_timestamp` and `parse_ts_seconds`
   with minute values `9, 59, 99, 100, 101, 120, 185`.
2. **Every** value must parse to a non-`None` result with the minute preserved exactly
   (`[120:30]` must not become `[20:30]`).
3. Confirm `[99:30]` still parses as before (no regression on the previously-working range).
4. Report the full before/after table.

**Spec References:** AC-1, I-CKO1 (repair is by re-projection, not re-ingestion).

---

## A2 — Pure-function unit test harness

**Objective:** Create regression coverage for the retrieval/chunking layer, which currently
has none. Every defect found in review lives in a pure function.

**Inputs:** SPEC §6 AC-2.

**Outputs:** A test file runnable without containers, models, or network.

**Dependencies:** A1 (its fix becomes the first test case).

**Files Touched:** new test file under `media-worker/` (name it `test_retrieval_units.py`);
no production file may be modified by this task.

**Do-not-modify boundaries:**
- Do not modify any function to make it testable. If a function cannot be imported without
  side effects, **stop and report** — do not refactor production code under this task.
- Do not add a test framework dependency; use the standard library.
- Note: importing the server module currently loads a sentence-transformer model at import
  time. If that makes import infeasible in the test environment, **stop and report** rather
  than restructuring the module.

**Specification:** Cover, at minimum:
- `first_timestamp` — minutes 9 / 59 / 99 / 100 / 120 / 185; missing timestamp; malformed.
- `parse_ts_seconds` — same range, bracketed and unbracketed forms.
- `_ts_seconds` — valid, `None`, unparseable (must sort last).
- `source_id_of` — plain chunk, visual chunk, source id containing hyphens and digits,
  and the ≥1000-chunk filename case (record actual behavior; do **not** fix it here).
- `content_type_for` — transcript vs visual.
- `parse_md` — frontmatter present/absent, quoted values, values containing a colon.
- `rrf_fuse` — both arms populated, one arm empty, both empty, ties.

**Acceptance Test:** Run the test file. All tests pass. Report the count and the full output.
The ≥1000-chunk test must **document** current behavior, not assert a fix.

**Spec References:** AC-2.

---

## A3 — Surface indexing failures instead of swallowing them

**Objective:** An ingest whose indexing failed currently reports success, leaving the source
unqueryable with no error anywhere.

**Inputs:** `CKO-implementation-review.md` §1 L2; SPEC §5, AC-3.

**Outputs:** Indexing failure produces a user-visible failure.

**Dependencies:** none (independent of A1/A2).

**Files Touched:** `goclaw/tools/_index_chunks.sh`, `goclaw/tools/transcribe_and_store.sh`,
`media-worker/server.py` (index endpoint error handling only).

**Do-not-modify boundaries:**
- Do not add locking, retries, or queueing — error surfacing only.
- Do not change `index_source`'s indexing logic.
- Do not change the ingest lock's scope.

**Specification:**
1. The index helper must fail on HTTP error status (the acquisition helper already uses the
   correct curl idiom — match it).
2. The index endpoint must catch database-locked errors and return a non-2xx status rather
   than an unhandled 500.
3. `transcribe_and_store.sh` must include the indexing failure in the message the **user**
   sees, stating the source was stored but is not yet searchable and that a reindex is
   required. Ingest itself must still not be aborted (I-CKO3).

**Acceptance Test:**
1. With media-worker stopped, run the index helper directly against the unreachable endpoint;
   confirm it exits non-zero.
2. Confirm the user-facing ingest message reports the indexing failure.
3. With media-worker running, confirm a normal ingest path is unchanged.
4. Report all three outputs.

**Spec References:** AC-3, I-CKO3.

---

## A4 — Make entry writes non-destructive

**Objective:** Entry writing currently deletes all prior entries for a source **before**
writing replacements, so an interruption destroys the source with no transaction.

**Inputs:** `CKO-implementation-review.md` §1 L3; SPEC §5.

**Outputs:** An interrupted re-ingest leaves prior content intact.

**Dependencies:** A2 (so a regression is detectable).

**Files Touched:** `goclaw/tools/_write_memory_entries.sh` only.

**Do-not-modify boundaries:**
- Do not change the entry file **format**, frontmatter fields, chunking, or naming scheme.
- Do not change the manifest write (already atomic — use it as the reference pattern).
- Do not change the chunk word-size default.

**Specification:** Write new entries to a staging location first, and only replace the
previous set once **all** entries for the source are durable. Re-ingest must remain
idempotent: no stale chunk from a previous longer run may survive. The atomic
temp-plus-rename idiom already used for the manifest is the reference.

**Acceptance Test:**
1. Re-ingest a source normally; confirm the entry count matches the reported count and no
   stale files remain.
2. Simulate an interruption partway through writing (kill the script mid-run); confirm the
   **previous** entry set is still intact and the source is still queryable.
3. Report both results.

**Spec References:** AC-3, I-CKO1.

---

## A5 — Corpus export and verified restore

**Objective:** Provide the rollback plan for the entire CKO program. None exists; re-ingestion
is not a rollback plan because ASR output is not reproducible and sources can disappear.

**Inputs:** SPEC §5 (Backup), AC-3.

**Outputs:** A documented, tested export/restore procedure.

**Dependencies:** none. **Must complete before Phase C begins.**

**Files Touched:** new script under `media-worker/` or a top-level `tools/` location; plus a
short usage note in `CKO-SPEC.md` §5 if the procedure differs from what is written there.

**Do-not-modify boundaries:**
- Do not delete or move any existing corpus data.
- Do not make export part of the ingest path.
- The restore path must not be automatic — it is an operator action.

**Specification:** Export must capture everything needed to reconstruct the CKO: entries,
sidecars, manifests, and frames. `retrieval.db` need **not** be exported — it is
reconstructible by reindex (I-CKO1); state this explicitly in the script's header comment.
Export must be runnable while the system is live and must not require stopping containers.

**Acceptance Test:**
1. Run the export against the current corpus. Report size and file counts.
2. Restore into a scratch location and diff against the live corpus — must be identical.
3. Confirm the export omits `retrieval.db` and that the header explains why.

**Spec References:** AC-3, I-CKO1, I-CKO4.

---

# Phase B — Design record truth-up

*Gate: AC-4.*

---

## B1 — Correct `CKO.md` against the codebase

**Objective:** Remove claims the code contradicts, so implementation is not driven from a
wrong design.

**Inputs:** `CKO-implementation-review.md` §0, D1, D2, D3, D5; SPEC §2, §3, §8.

**Outputs:** `CKO.md` containing no claim contradicted by the codebase.

**Dependencies:** A1 (so the doc describes the fixed behavior).

**Files Touched:** `CKO.md` only.

**Do-not-modify boundaries:**
- Do not delete the vision, principles, or roadmap sections — correct them in place.
- Do not change `CKO-SPEC.md` or `CKO-implementation-review.md` under this task.
- Do not add new design proposals; this task records decisions already made.

**Specification:** Apply exactly these corrections:
1. **CKO identity** — state that the entry file plus manifest is the CKO and `retrieval.db`
   is a rebuildable projection; Level 0 is formalization, not greenfield.
2. **Vector retrieval** — the "Why No Vector Retrieval" section is factually wrong; dense
   retrieval with RRF fusion is deployed. Restate as a switchable component, retained
   pending measurement.
3. **Layer ownership** — replace the GoClaw row with the as-built split (SPEC §2.3).
4. **Diagrams** — replace the two contradictory diagrams with the compile-time / query-time
   split (SPEC §2.2).
5. **"Sources are temporary"** — invert per I-CKO4.
6. **Level 1** — split into 1a (visual, Qwen) and 1b (transcript, Gemma, gated).
7. **Storage** — record the sidecar decision and the rejected alternatives (SPEC §8).
8. **Visual model** — add Qwen3-VL to the layer table.
9. **`confidence`** — remove from the Level 1 example fields; note it is deferred pending a
   calibration procedure.
10. **MoE section** — remove it; it compares a data representation against an orchestration
    pattern and yields no decision.

**Acceptance Test:** Re-read `CKO.md` end to end against SPEC §2, §3, §8 and confirm no
remaining contradiction. List each of the ten corrections with the section it landed in.

**Spec References:** AC-4.

---

# Phase C — Level 1a, structured visual extraction

*Gate: AC-5, AC-6. **Do not begin until A5 is complete.***

---

## C1 — Sidecar format and writer

**Objective:** Establish the Level 1 storage artifact before anything writes to it.

**Inputs:** SPEC §4.2.

**Outputs:** A documented sidecar format and an atomic writer.

**Dependencies:** A4, A5.

**Files Touched:** `goclaw/tools/_write_memory_entries.sh` **or** a new sibling helper —
choose the smaller change and state which you chose and why in the task report.

**Do-not-modify boundaries:**
- Do not put Level 1 data in frontmatter (SPEC §8, rejected).
- Do not key any record on `chunks.id` (I-CKO2).
- Do not include a `confidence` field (SPEC §4.2).
- Do not fail ingest when sidecar writing fails (I-CKO3).

**Specification:** Implement SPEC §4.2 exactly: one file per source, stable chunk keys,
`extraction_method` and `evidence` per record, atomic write, absence tolerated.

**Acceptance Test:**
1. Ingest one source with the feature flag **off** — confirm no sidecar is produced and the
   entry set is byte-identical to before.
2. With the flag on and a hand-written stub record, confirm the sidecar is written atomically
   and parses as valid JSON with all required fields.
3. Confirm deleting the sidecar breaks nothing (index, retrieve, digest all still work).

**Spec References:** AC-6, I-CKO2, I-CKO3, I-CKO7.

---

## C2 — Qwen3-VL structured output contract

**Objective:** Have the visual model emit structured fields directly instead of one prose
blob, so verbatim on-screen text becomes exactly matchable.

**Inputs:** SPEC §4.2, I-CKO6, AC-5.

**Outputs:** Structured visual records written to the sidecar; prose caption retained for
the digest timeline.

**Dependencies:** C1.

**Files Touched:** `media-worker/server.py` (frame-description contract and visual pass only).

**Do-not-modify boundaries:**
- **Do not** route this through Gemma (I-CKO6).
- Do not change frame extraction geometry, count, sampling, or the model pins.
- Do not change the existing prose caption's role in the digest timeline — it must remain,
  because digest synthesis depends on it.
- Do not change `/reinspect`'s prompt.

**Specification:** Extend the per-frame extraction to return, in addition to the existing
caption: verbatim on-screen text, commands, and entities. Verbatim fields must be captured
**exactly as displayed**, with no normalization, expansion, or correction. When a frame has
no legible content, the structured fields must be empty — emitting plausible content for an
illegible frame is the specific failure the gate tests for.

**Acceptance Test:**
1. With the flag off, confirm visual chunk text is byte-identical to pre-change output.
2. With the flag on, ingest a source containing on-screen commands; confirm verbatim text
   appears in the sidecar exactly as shown on screen.
3. Confirm a frame with no legible content produces empty structured fields, not invented ones.
4. Report all three, with the actual emitted records.

**Spec References:** AC-5, AC-6, I-CKO6, I-CKO7.

---

## C3 — Re-run the frozen visual gate

**Objective:** Confirm the changed output contract did not regress visual truthfulness.

**Inputs:** I-CKO9; existing HD/QV evaluation harness and the 4B adoption baseline.

**Outputs:** A gate verdict: adopt or revert C2.

**Dependencies:** C2.

**Files Touched:** none in production. New results file under `eval/` only.

**Do-not-modify boundaries:**
- **Do not** modify fixtures, adjudications, prompts, or the scorer (I-CKO9).
- **Do not** use the narrow phrase-matcher for the verdict — broad scorer only.
- Do not adjust the baseline to accommodate the result.

**Specification:** Run the existing evaluation unchanged against the C2 contract. Compare
broad-scorer confabulation against the recorded 4B adoption baseline. One variable changes
(I-CKO10): the output contract.

**Acceptance Test:** Report the baseline and post-change numbers side by side and state the
verdict explicitly. **If confabulation is worse than baseline, C2 is reverted** — report
this as the outcome; do not tune the prompt to pass.

**Spec References:** AC-5, I-CKO9, I-CKO10.

---

## C4 — Project Level 1a into retrieval

**Objective:** Make structured visual fields searchable by exact match without disturbing
existing retrieval behavior.

**Inputs:** SPEC §4.3.

**Outputs:** Facts searchable; digest and retrieve behavior preserved.

**Dependencies:** C3 passing.

**Files Touched:** `media-worker/server.py` (indexing and query paths).

**Do-not-modify boundaries:**
- Do not change BM25 parameters, RRF `k`, the dense arm, or the visual slot-reservation quota.
- Do not let facts enter `/digest`'s timeline output (SPEC §4.3).
- Do not let facts displace transcript or visual chunks in `/retrieve`'s reserved slots.
- The projection must rebuild from the sidecar on every index run (I-CKO1).

**Specification:** Implement SPEC §4.3's three behavioral requirements. If the chosen shape
requires a schema migration, **stop and report before migrating** — migration is not
authorized by this task.

**Acceptance Test:**
1. Search for an exact on-screen string that previously sat inside a prose blob; confirm it
   is now found and was not before.
2. Confirm `/digest` output for the same source is unchanged relative to pre-C4.
3. Confirm `/retrieve` returns the same number of visual and transcript chunks as pre-C4 for
   a fixed query.
4. Run `/reindex_all`; confirm facts survive and re-derive from the sidecar.
5. Report all four.

**Spec References:** AC-5, AC-6, AC-9, I-CKO1.

---

## C5 — Flag and rollback verification

**Objective:** Prove one-variable rollback for the whole of Phase C.

**Inputs:** I-CKO5, AC-6.

**Dependencies:** C4.

**Files Touched:** `docker-compose.yml` (pass-through with a default preserving current
behavior), and the environment profile documentation.

**Do-not-modify boundaries:**
- Empty-string defaults are forbidden where the consuming code needs a real default — bake
  the real default into compose, matching the existing pattern for visual env vars.
- Do not add more than one flag for Phase C.

**Specification:** A single environment variable enables all of Phase C. Unset or `0`
produces byte-identical pre-Phase-C behavior end to end.

**Acceptance Test:** With the flag unset, ingest a source and compare entries, digest output,
and retrieve output against pre-Phase-C recorded output — must be identical. Report the
diff (expected: empty). Confirm the compose-rendered config shows the intended default.

**Spec References:** AC-6, I-CKO5.

---

# Phase D — Level 1b, transcript extraction (gated, may be rejected)

*Gate: AC-7. **This phase is permitted to terminate in rejection and code removal.***

---

## D1 — Per-chunk transcript extraction

**Objective:** Extract structured facts from transcript chunks at compile time.

**Inputs:** SPEC §2.2, §4.2; `CKO.md` Gemma Limitations §0–6.

**Dependencies:** C5.

**Files Touched:** a new helper under `goclaw/tools/`, invoked from
`transcribe_and_store.sh`; sidecar writer from C1.

**Do-not-modify boundaries:**
- Do not run extraction over visual chunk text (I-CKO6 — visual structure comes from C2).
- Do not block ingest on failure; retry at most once, then store the transcript anyway
  (I-CKO3).
- Do not exceed one model call per chunk.
- Do not change chunking or the existing whole-source summary/tags call.

**Specification:** Follow the existing compile-time enrichment helper's proven pattern:
strict schema-constrained output, thinking channel explicitly disabled, bounded input,
retry-once-then-empty. Extraction runs **per chunk**, after chunking. Record the added wall
time per source.

**Acceptance Test:**
1. Ingest one source with the flag on; report added wall-clock time and the per-chunk call
   count.
2. Confirm a forced model failure still produces a complete, queryable ingest (I-CKO3).
3. Confirm no extraction ran over visual chunks.

**Spec References:** AC-7, I-CKO3, I-CKO6.

---

## D2 — Measure Level 1b against the enumeration test

**Objective:** Decide adopt or reject on evidence.

**Inputs:** SPEC §6 AC-7.

**Dependencies:** D1.

**Files Touched:** new results file only.

**Do-not-modify boundaries:**
- Do not tune extraction prompts to improve the result before measuring.
- Ranking improvement alone does **not** justify adoption — the decisive test is enumeration.

**Specification:** Two measurements, one variable each:
1. **Ranking:** fixed pinpoint queries, `/retrieve` top-n with facts indexed vs not. Report
   whether the top-n changes.
2. **Enumeration:** queries of the form "every definition in this source." Report whether
   they are answerable from Level 1b records and whether they are answerable from BM25 over
   raw transcript alone.

**Acceptance Test:** Report both measurements and state the verdict against AC-7 explicitly.

**Spec References:** AC-7, I-CKO10.

---

## D3 — Adopt or remove

**Objective:** Act on D2's verdict without drift.

**Dependencies:** D2.

**Specification:** If AC-7 is met, keep Level 1b behind its flag and record the decision.
**If AC-7 is not met, remove the D1 code path entirely** — do not leave it disabled, do not
tune it, do not defer the decision. Record the rejection and its evidence.

**Acceptance Test:** State the verdict and show the resulting state of the code path.

**Spec References:** AC-7.

---

# Phase E — Corrections overlay

*Gate: AC-8. Required before transformations, because errors become durable once they feed
flashcards and quizzes.*

---

## E1 — Correction record and storage

**Objective:** Record user corrections durably, without mutating extracted content.

**Inputs:** SPEC §4.2, I-CKO2, I-CKO8.

**Dependencies:** C5 (sidecar pattern established).

**Files Touched:** sidecar writer; a new corrections artifact alongside it.

**Do-not-modify boundaries:**
- **Do not** key corrections on `chunks.id` (I-CKO2, SPEC §8 — rejected).
- **Do not** edit entry bodies or extracted records in place (I-CKO8).
- Do not auto-apply corrections in this task.

**Specification:** A correction record carries: the stable chunk key, the original text
snapshot, the corrected text, a reason, a status, and a timestamp. Corrections are stored in
the CKO (I-CKO1) so they survive reindex.

**Acceptance Test:** Write a correction, run `/reindex_all`, and confirm it still resolves to
the **same** chunk and that the original text is still retrievable. Report both.

**Spec References:** AC-8, I-CKO1, I-CKO2, I-CKO8.

---

## E2 — Correction tool

**Objective:** Let the user submit a correction from chat.

**Dependencies:** E1.

**Files Touched:** new script in `goclaw/tools/`; `goclaw/goclaw.json5` allowlist (this task
**is** authorized to add exactly one entry); `goclaw/workspace-default/IDENTITY.md`.

**Do-not-modify boundaries:**
- Add exactly one allowlist entry; change nothing else in the security config.
- The tool must accept only a source id, a locator, and correction text — never a raw
  chunk id (I-CKO2).
- Do not let the model invent a source id or locator; both must come from a prior tool result.

**Specification:** Follow the existing re-inspection tool's argument and error-reporting
conventions, including its distinct failure states.

**Acceptance Test:** Submit a correction end-to-end from chat; confirm the record lands with
the correct stable key and that a bad locator is rejected rather than guessed.

**Spec References:** AC-8, I-CKO7.

---

## E3 — Apply corrections at retrieval

**Objective:** Corrections visibly take effect without destroying the original.

**Dependencies:** E2.

**Files Touched:** `media-worker/server.py` (retrieval and digest projection).

**Do-not-modify boundaries:**
- Applied corrections must not delete or overwrite the original record (I-CKO8).
- Corrections must be attributed in output — never presented as original extraction (I-CKO7).
- Do not auto-apply anything beyond the narrow literal-substitution case; broader corrections
  remain in `proposed` status pending a review mechanism not specified here.

**Acceptance Test:** Retrieve a corrected chunk; confirm the corrected text is returned, the
original is still recoverable, and the correction is attributed. Roll back a single
correction and confirm the original returns without a full rebuild.

**Spec References:** AC-8, AC-9, I-CKO7, I-CKO8.

---

# Phase F — Level 0 generalization

## F1 — **BLOCKED**

**Do not implement.** SPEC §7 blocks this phase until a second source type is actively being
built. Its contract is specified in SPEC §4.4 so it is ready when unblocked.

Building it now designs an abstraction from one example. The trigger to unblock is a
committed second source type, and the first task at that point is to attempt the new source
against the **existing** schema — if it lands without forking the retrieval path, Level 0
generalization was not yet needed.

---

## Known deferred items

Recorded so they are not lost. None are authorized for implementation.

- **≥1000-chunk filename ceiling** — latent; documented by A2's test, fixed when Phase F
  unblocks (a book-length source reaches it).
- **`source_type` silent default** — becomes wrong when a second source type exists; fix in
  Phase F.
- **Shared embedding model under threaded serving** — unguarded, unmeasured; revisit only if
  contention is observed.
- **`/reindex_all` has no progress or resumability** — acceptable at current corpus size;
  revisit before the corpus grows large, since A1's repair path depends on it.
- **Frame sampling rate for screencast sources** — likely the dominant quality constraint for
  course recordings; a VRAM/time tradeoff, not a CKO decision.
- **Dense retrieval switchability** — agreed in session, not yet scheduled; add as a Phase A
  task if it is wanted before Phase C.
- **Routing determinism in goclaw** — the legitimate kernel of "GoClaw as knowledge runtime";
  out of scope here and requires its own spec.
