# CKO Phase E — Corrections Overlay: Implementation Backlog

**Authority:** `CKO-SPEC.md` (AC-8, AC-9, I-CKO1/2/7/8). On any conflict, the SPEC wins.
**Refines:** `CKO-BACKLOG.md` Phase E (E1/E2/E3), informed by the pre-implementation simulation in
`eval/runs/e-sim/FINDINGS.md`. Where this file and `CKO-BACKLOG.md`'s Phase E skeleton differ, the
difference is a deliberate, simulation-grounded decision recorded below — not a re-scoping.
**Audience:** an implementing model that **must never make architectural decisions**.
**Date:** 2026-07-28

---

## Orientation — the load-bearing decisions the simulation settled

Read `eval/runs/e-sim/FINDINGS.md` before starting. Four decisions are already made; do not
re-open them:

1. **The `original_text` snapshot is the key, not the locator.** A correction record carries the
   exact substring being corrected. E3 applies it only when that substring is still literally
   present in the target chunk. The locator + content_type merely narrow to a candidate chunk. This
   makes the fuzzy transcript-locator problem non-load-bearing and makes corrections **self-
   invalidating** across a re-ingest (which shifts chunk boundaries; reindex does not).
2. **A correction is a literal substring swap** `{original_text → corrected_text}`, never a prose
   instruction (would need a model to interpret it — I-CKO6-adjacent) and never a whole-chunk
   rewrite (can't be a "literal substitution"; stays `proposed`, unapplied).
3. **Corrections are a separate sibling artifact + separate writer** — never woven into
   `_write_memory_entries.sh`, which is the universal ingest path. E1 must add zero risk to ingest.
4. **Application renders with attribution at the response layer** — never by overwriting
   `chunks.text` (that would strip attribution, violating I-CKO7/AC-9). Original stays underneath.

**Gate structure (agreed with the operator, one refinement):** exactly **one adoption gate, AC-8**,
run end-to-end after E3 — E1/E2 are inert until E3 applies, so one round-trip test exercises all
three. E3 additionally carries the standing I-CKO5 inert-default check (flag off ⇒ byte-identical
reads); that is the house rollback invariant, not a second decision gate.

---

## Global do-not-modify boundaries

- **Do not** key any correction on `chunks.id` (I-CKO2, SPEC §8 — rejected). Stable key is
  `(source_id, content_type, chunk_index)`, and the `original_text` snapshot is the applicability
  guard on top of it.
- **Do not** edit entry `.md` bodies or extracted sidecar records in place (I-CKO8). Corrections
  are a separate, additive artifact.
- **Do not** overwrite `chunks.text`, BM25, dense, or facts_fts content with corrected text — apply
  at the response layer with attribution (I-CKO7).
- **Do not** modify `_write_memory_entries.sh`, `index_source`'s indexing logic, retrieval ranking
  (BM25 params, RRF k, dense arm, slot quota), or the `CKO_LEVEL1A/1B` flags.
- **Do not** let the model invent a source id, locator, or snapshot — all must come from a prior
  tool result (enforced by the endpoint rejecting anything that does not resolve, per §E2).
- **Do not** auto-apply anything beyond the exact-snapshot literal-substitution case. Non-matching
  or whole-chunk corrections stay `proposed` and unapplied.
- **Do not** restart or rebuild production containers; report when a restart is required.

---

## E1 — Correction record and its own storage artifact

**Objective:** Durably record a correction as a separate, additive artifact, without touching the
ingest path or any existing record.

**Inputs:** SPEC §4.2, AC-8, I-CKO1/2/8; FINDINGS §"design", §1–3.

**Dependencies:** none (C5's sidecar pattern is the reference, not a code dependency).

**Files Touched:** a **new** helper `goclaw/tools/_write_correction.sh` (sibling to
`_write_memory_entries.sh`, not an edit to it); corrections stored at
`${MEM_DIR}/${source_id}-corrections.json`.

**Do-not-modify boundaries:** as global; additionally do **not** modify `_write_memory_entries.sh`
or the sidecar writer — this is a standalone sibling.

**Specification:** A corrections file is one JSON document per `source_id`, mirroring the sidecar's
atomic temp-plus-rename write. Each correction record carries:
`{ source_id, content_type, chunk_index, original_text, corrected_text, reason, status, created }`
where `status ∈ {active, proposed, rolled_back}` and `created` is an ISO-8601 timestamp. Appending
a correction never rewrites existing records (append-and-atomic-replace). Absence of the file is
valid and must break nothing.

**Acceptance Test:**
1. Write a correction for a known chunk directly via the helper; confirm the file parses as JSON
   with all fields and the stable key present, `chunks.id` absent.
2. Run `/reindex_all`; confirm the correction still resolves to the **same** `(source_id,
   content_type, chunk_index)` and the original chunk text is unchanged and still retrievable.
3. Confirm a source with no corrections file indexes, retrieves, and digests exactly as before.
4. Report all three.

**Spec References:** AC-8, I-CKO1, I-CKO2, I-CKO8.

---

## E2 — Correction tool (chat-facing)

**Objective:** Let the user submit a correction from chat, resolving safely to a stable key with
the exact snapshot, rejecting anything unresolvable rather than guessing.

**Inputs:** SPEC AC-8, I-CKO7; `reinspect.sh` conventions; FINDINGS §"design", §2, security note.

**Dependencies:** E1.

**Files Touched:** new `goclaw/tools/correction.sh`; `goclaw/goclaw.json5` allowlist (**exactly one**
new entry: `correction.sh`); `goclaw/workspace-default/IDENTITY.md`; a new
`media-worker/server.py` endpoint `/correct` (resolution + record write; no read-path change here).

**Do-not-modify boundaries:**
- Add **exactly one** allowlist entry; change nothing else in `security`.
- The tool accepts only `source_id`, `locator` (`[mm:ss]`), `content_type`, `original_text`,
  `corrected_text` — **never** a raw `chunks.id`. `content_type` and `original_text` come from the
  prior `retrieve.sh`/`digest.sh` result the user is correcting.
- Correction text reaches the endpoint only as `jq --arg` JSON values (as `reinspect.sh` does) —
  never interpolated into a shell string.
- The model must not invent any argument; `/correct` **rejects** a submission whose `original_text`
  does not literally occur in the resolved chunk (mirrors `/reinspect`'s "no candidate" failure).

**Specification:** `/correct` resolves by **snapshot first**: find the chunk(s) of the given
`content_type` in `source_id` whose text literally contains `original_text`. If exactly one, that is
the target. If more than one, disambiguate by the `locator` (the candidate whose `first_timestamp`
is nearest, reusing `parse_ts_seconds`). If zero, reject as snapshot-not-found — this makes the
fuzzy transcript-locator problem (a chunk stores only its *first* `[mm:ss]`, not its span)
non-load-bearing, because the exact substring, not the timestamp, selects the chunk. On success call
E1's writer with `status=active` (or `proposed` if `original_text` equals the whole chunk body).
Distinct, non-interchangeable failure states like `reinspect.sh`: snapshot-not-found,
ambiguous-unresolvable (matches multiple chunks the locator can't separate), media-worker
unreachable. IDENTITY.md gains a section telling the model to call `correction.sh` only with a
`source_id`, `content_type`, and verbatim `original_text` copied from a prior tool result, never
invented.

**Acceptance Test:**
1. Submit a correction end-to-end from chat for a real chunk; confirm the record lands with the
   correct stable key and exact snapshot.
2. Submit with an `original_text` present in no chunk → rejected as snapshot-not-found, not guessed.
3. Submit an `original_text` that occurs in multiple chunks with a locator that cannot separate them
   → rejected as ambiguous-unresolvable (never silently picks one).
4. Confirm the allowlist has exactly one new entry and nothing else in `security` changed.
5. Report all four.

**Spec References:** AC-8, I-CKO2, I-CKO7.

---

## E3 — Apply corrections at the response layer, behind a flag

**Objective:** Corrected text is returned by retrieve/digest, attributed, with the original intact
and single-correction rollback — all inert when the flag is off.

**Inputs:** SPEC AC-8, AC-9, I-CKO7, I-CKO8; FINDINGS §"design", §1, §4.

**Dependencies:** E2.

**Files Touched:** `media-worker/server.py` (retrieve and digest **response construction** only; a
`facts_for_source`-style `corrections_for_source` loader); `docker-compose.yml` +
`profile.*.env` for one new flag `CKO_CORRECTIONS` (default `0`); IDENTITY.md rendering note (may be
folded into E2's edit).

**Do-not-modify boundaries:**
- Apply **only** where `status=active` **and** `original_text` is literally present in the chunk
  text (self-invalidating on re-ingest per FINDINGS §1). Non-matching → skip, do not mutate.
- Never overwrite `chunks.text`, BM25, dense, or facts_fts (I-CKO7). Substitution + attribution
  happen in the returned payload only.
- Corrected output must be **attributed** (e.g. a `corrected: true` field carrying `original_text`
  and `reason`), never presented as original extraction (AC-9).
- Exactly **one** flag for Phase E; `0`/unset ⇒ retrieve and digest byte-identical to pre-E.
- Rollback: setting a correction's `status=rolled_back` (via a documented operator action) restores
  the original at the next read — **no corpus rebuild** (AC-8).

**Specification:** With `CKO_CORRECTIONS` on, retrieve and digest, after building each result,
overlay any `active` correction whose `original_text` occurs in that chunk's text: replace the
substring in the returned text and attach the attribution fields. Ordering, ranking, slot
reservation, and window segmentation are untouched.

**Acceptance Test (this is the AC-8 gate — run end-to-end):**
1. **Inert check (I-CKO5):** flag off, retrieve and digest for a corrected source are byte-identical
   to pre-E output. Report the diff (expected empty).
2. Flag on: retrieve the corrected chunk → corrected text returned, `original_text` still present in
   the record/attribution, correction visibly attributed.
3. Run `/reindex_all`; confirm the correction still applies to the same chunk (survives reindex).
4. Set the correction `rolled_back`; confirm the original returns at the next read with **no**
   corpus rebuild.
5. Confirm a `proposed` (whole-chunk) correction is **not** applied.
6. Report all five.

**Spec References:** AC-8, AC-9, I-CKO5, I-CKO7, I-CKO8.

---

## Known deferred items

- **Corrections across re-ingest.** By design a correction self-invalidates when re-ingest shifts
  chunk text (snapshot no longer matches). Re-proposing corrections after a re-ingest, or fuzzy
  re-attachment, is out of scope — the safe no-op is the intended behavior.
- **Review workflow for `proposed` corrections.** Whole-chunk and non-matching corrections are
  stored but never auto-applied; a human review/approval mechanism is unspecified and deferred.
- **Correction of Level 1 sidecar fields** (a wrong `on_screen_text`/`entities` value) vs chunk
  body text. This backlog corrects chunk **text**; correcting a structured field is a separate
  projection target, deferred until a real need appears.
