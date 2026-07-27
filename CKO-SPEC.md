# CKO — Specification

**Status:** Authority document for the CKO program
**Date:** 2026-07-25
**Supersedes on conflict:** `CKO.md` (vision/design narrative)
**Derived from:** `CKO.md`, `CKO-implementation-review.md`, session findings
**Contains no code.** Implementation tasks live in `CKO-BACKLOG.md`.

---

## 1. Purpose and scope

Establish the Canonical Knowledge Object as the durable, provenance-carrying
representation of ingested knowledge, sufficient to support (a) retrieval-backed chat,
(b) whole-source deep dives, and (c) **agentic knowledge transformations** — flashcards,
quizzes, revision notes, labs — which are the workload that justifies compile-time
extraction.

**In scope:** foundation repair of the existing ingestion/retrieval path; formalization of
the existing entry format as the CKO; structured visual extraction (Level 1a); gated
transcript extraction (Level 1b); a corrections overlay; conditional Level 0
generalization for non-YouTube sources.

**Out of scope (specified only as consumer contracts):** the transformation generators
themselves; knowledge graph; MoE/multi-agent routing; vector-retrieval replacement;
per-user review state.

---

## 2. Architecture — as-built and as-intended

### 2.1 The CKO is the entry file

`entries/${source_id}-${NNN}.md` (and `${source_id}-visual-${NNN}.md`), each carrying YAML
frontmatter plus a body, together with `${source_id}-manifest.json`, **constitute the
Canonical Knowledge Object**. `retrieval.db` is a derived projection built from these files
and is fully reconstructible via `/reindex_all`.

This is as-built, not aspirational. Level 0 is therefore a **formalization** of an existing
format, not a greenfield build.

### 2.2 Two pipelines, separated by time

The system has two pipelines that share only the store. They must be reasoned about
separately; conflating them is the root cause of the contradictions in `CKO.md`'s diagrams.

**Compile time (once per source, at ingest):**

```
source → acquisition → transcript text
                     → frame extraction → Qwen3-VL → structured visual chunks   [Level 1a]
                     → chunking
                     → Gemma whole-source enrichment (summary, tags)            [exists]
                     → Gemma per-chunk extraction (facts)                       [Level 1b, gated]
                     → CKO write (entries + sidecar + manifest)
                     → projection into retrieval.db
```

**Query time (per user turn):**

```
user query → Gemma (router) → goclaw (exec + safety) → media-worker
                                                        ├─ /digest    whole-source, ordered
                                                        ├─ /retrieve  BM25 ⊕ dense → RRF
                                                        └─ /reinspect live Qwen on one frame
           → Gemma (synthesizer, provenance-preserving)
```

Gemma occupies three roles across both: query-time router, query-time synthesizer, and
compile-time enricher. The third already exists (`_model_metadata.sh`); Level 1b extends it.

### 2.3 Layer ownership (as-built, authoritative)

| Layer | Owner | Responsibility |
|---|---|---|
| Acquisition | media-worker | Source → text + frames |
| Visual extraction | media-worker (Qwen3-VL) | Frames → structured visual chunks |
| CKO write | goclaw `/tools` | Entries, sidecar, manifest |
| Projection | media-worker | Entries → `retrieval.db` |
| Retrieval + fusion | media-worker | BM25, dense, RRF, digest, reinspect |
| Execution + safety | goclaw | Allowlist, metacharacter rejection, turn limits |
| Routing + synthesis | Gemma | Tool choice, answer generation |

`CKO.md`'s assignment of query planning and evidence fusion to GoClaw does not describe the
deployed system. Routing is prompt-based judgment inside Gemma; fusion is inside
`/retrieve`. Any future move of routing into deterministic goclaw code is a separate,
explicitly-scoped change and is **not** authorized by this spec.

---

## 3. Invariants

Numbered for citation. A change that violates one is rejected regardless of its benefits.

- **I-CKO1 — The entry file is the source of truth.** No durable knowledge may exist only in
  `retrieval.db`. Anything that must survive must be reconstructible by `/reindex_all` from
  entries and sidecars alone.
- **I-CKO2 — `chunks.id` is unstable.** It is a rowid regenerated on every reindex, and
  SQLite reuses rowids. No artifact, table, file, or reference may key off it across time.
  Stable chunk identity is `(source_id, content_type, chunk_index)`.
- **I-CKO3 — Enrichment never blocks ingest.** Any model-derived field must degrade to empty
  on failure, with the deterministic content stored regardless. Retry at most once.
- **I-CKO4 — Extraction is re-runnable.** Sources and frames are retained so the CKO can be
  rebuilt with a better extractor. "Sources are temporary" is rejected; the CKO is the
  rebuildable derived artifact, and re-ingestion is the primary quality mechanism.
- **I-CKO5 — Inert defaults, one-variable rollback.** Every new behavior ships behind a flag
  defaulting to current behavior. Rollback is a single environment variable.
- **I-CKO6 — Visual structure originates in the visual model.** Structured visual fields must
  be emitted by Qwen3-VL directly. Gemma must never post-process Qwen prose into structure —
  that stacks a second model's inference on the first's and reopens the confabulation surface
  the QV program closed.
- **I-CKO7 — Provenance survives to the user.** Every extracted item retains its source,
  locator, and extraction method, and these must remain renderable in the final answer.
- **I-CKO8 — Corrections are overlays.** A correction never mutates extracted content
  in place. The original is retained; the correction is a separate, attributed record.
- **I-CKO9 — The frozen gate governs visual changes.** Any change to the visual extraction
  prompt or output contract re-runs the existing HD/QV evaluation before adoption, scored by
  the broad confabulation scorer only. Eval fixtures and adjudications are immutable.
- **I-CKO10 — Comparability.** A/B measurements change exactly one variable. Provenance
  fields must truthfully name the model that produced each artifact.

---

## 4. Interface contracts

### 4.1 CKO entry frontmatter

**Required, deterministic (never model-derived):** `type`, `source_type`, `source_id`,
`chunk`, `ingested`, `source`.
**Required, source-descriptive:** `title`, `url`.
**Optional, model-derived (I-CKO3 — may be empty):** `summary`, `tags`.
**Reserved for Level 0 generalization:** `locator` (see §4.4).

`video_id` is retained for backward compatibility but is deprecated in favor of `source_id`.
The frontmatter parser is line-based and **not** a YAML parser; frontmatter values must
remain single-line scalars. Structured data does not go here (see §4.2).

### 4.2 Level 1 sidecar

Structured extraction is stored as **one JSON sidecar per source**, adjacent to the entries,
mirroring the existing manifest pattern. Rationale: real JSON parsing rather than the
line-based frontmatter parser; a proven atomic-write idiom; zero blast radius on the
existing parse path for the whole corpus.

Contract:

- One file per `source_id`.
- Every record carries the stable chunk key `(source_id, content_type, chunk_index)` —
  never `chunks.id` (I-CKO2).
- Every record carries `extraction_method` (model identity + version) and `evidence`
  (the locator it was drawn from) per I-CKO7.
- `confidence` is **omitted** until a calibration procedure exists (§6.3).
- Written atomically (temp file + rename), never in place.
- Absence of the sidecar is valid and must not fail indexing or retrieval (I-CKO3).

### 4.3 Retrieval projection

Level 1 facts are projected into `retrieval.db` at index time. Requirements:

- The projection is rebuilt from the sidecar on every `index_source` run.
- Facts must be searchable by exact match (verbatim on-screen text is the primary target).
- Facts must be **excluded from `/digest`'s timeline output** — digest synthesizes from
  transcript and visual chunks only; injecting facts duplicates content the model already has.
- Facts must not displace transcript or visual chunks in `/retrieve`'s existing visual
  slot-reservation logic.

Whichever storage shape is chosen for the projection, these three behaviors are the contract.

### 4.4 Locator (Level 0 generalization, conditional)

A source-type-tagged position string replacing the video-specific `timestamp`:

| source_type | locator form |
|---|---|
| `youtube_video` | `[mm:ss]` (minutes unbounded) |
| `course_recording` | `[mm:ss]` (minutes unbounded) |
| `pdf` | page + paragraph reference |
| `article` | section anchor |
| `repo` | path + line range |

Ordering within a source is defined by a locator-type-aware comparison. This contract is
**not authorized for implementation** until a second source type is being built (§7).

### 4.5 Transformation consumer contract (out of scope, stated for stability)

Transformation generators consume Level 1 records and must be able to rely on:
stable chunk keys, per-record provenance, deterministic enumeration of all records for a
source, and correction overlays already applied. Transformations must not read
`retrieval.db` rowids (I-CKO2) and must not write to the CKO.

Per-user state (review history, scheduling, scores) is **not** CKO data and must not be
stored in the CKO or its sidecars.

---

## 5. Operational policy

- **Concurrency.** Compile-time model passes serialize on the existing ingest lock. Indexing
  is not lock-protected today; an indexing failure must be surfaced to the user rather than
  swallowed, because an ingest that is unqueryable must not report success.
- **Serialization budget.** The chat model server runs a single slot. Any per-chunk
  compile-time pass multiplies model calls by chunk count and must be justified by measurement
  before adoption (§6.4).
- **Atomicity.** Entry writes must not destroy prior content before replacement content is
  durable. Manifest and sidecar writes use temp-file-plus-rename.
- **Backup.** A corpus export must exist before Level 1 work begins. It is the rollback plan
  for the entire program; re-ingestion is not a rollback plan, because ASR output is not
  reproducible and sources can disappear.
- **Recovery.** Because of I-CKO1, parser and projection defects are repaired by fixing the
  parser and re-running `/reindex_all` — never by re-ingesting.
- **3am operator.** The person on call must be able to: run the corpus export; run
  `/reindex_all` to rebuild all derived state; and disable any Level 1 behavior with one
  environment variable (I-CKO5). Nothing in this program may require understanding the
  extraction internals to restore service.

---

## 6. Acceptance criteria

### AC-1 — Long-source timestamps (blocking)

Timestamps with unbounded minute values parse correctly at every stage that consumes them.
A source exceeding 99 minutes must produce non-null locators for all chunks, a digest whose
windows contain content, and a working targeted re-inspection. **Threshold: sources of 100
minutes and above must behave identically to shorter ones.**

### AC-2 — Pure-function regression coverage

Every locator-parsing, filename-parsing, frontmatter-parsing, fusion, and chunking function
has unit tests covering its boundary cases, including the AC-1 case and the ≥1000-chunk
filename case. Tests run without containers, models, or network.

### AC-3 — Ingest integrity

An indexing failure results in a user-visible failure, not a success message. An interrupted
entry write does not leave the source's prior content destroyed. A corpus export exists and
has been verified restorable.

### AC-4 — Design record accuracy

`CKO.md` contains no claim contradicted by the codebase. Specifically: the CKO's identity
(§2.1), Gemma's existing compile-time role, the two-pipeline split, the storage decision, and
the rejection of "sources are temporary" are all recorded.

### AC-5 — Level 1a visual structure

Structured visual fields are emitted by Qwen3-VL directly (I-CKO6), stored per §4.2, and
projected per §4.3. Verbatim on-screen text is retrievable by exact match where the
pre-change prose blob was not. The HD/QV gate re-run shows broad-scorer confabulation no worse
than the current 4B adoption baseline (I-CKO9).

### AC-6 — Level 1a is inert by default

With the feature flag unset, ingestion, retrieval, digest, and reinspect behavior are
byte-identical to pre-change behavior (I-CKO5).

### AC-7 — Level 1b decision gate

Level 1b is adopted only if measurement shows a capability the existing index does not
provide. The decisive test is **enumeration**, not ranking: queries of the form "every
definition in this source" must be answerable from Level 1b records and unanswerable from
BM25 over raw transcript. If retrieval ranking is unchanged and no enumeration capability is
demonstrated, Level 1b is rejected and the code is removed, not tuned.

### AC-8 — Corrections

A correction is recorded against a stable chunk key, survives `/reindex_all` without
re-attaching to different content, leaves the original retrievable, and is visibly attributed.
Rollback of a single correction is possible without rebuilding the corpus.

### AC-9 — Provenance to the user

For any answer drawn from a Level 1 record, the user-visible output retains the locator and
the frame reference where one exists (I-CKO7).

---

## 7. Sequencing and gates

| Phase | Content | Gate to proceed |
|---|---|---|
| A | Foundation repair | AC-1, AC-2, AC-3 |
| B | Design record truth-up | AC-4 |
| C | Level 1a — visual structure | AC-5, AC-6 |
| D | Level 1b — transcript extraction | AC-7 (may reject) |
| E | Corrections overlay | AC-8 |
| F | Level 0 generalization | **Blocked** until a second source type is being implemented |

Phase A is worth completing whether or not any later phase is built. Phase D is explicitly
permitted to terminate in rejection. Phase F must not begin speculatively — its value is
realized only against a real second source, and building it earlier risks designing the
wrong abstraction from one example.

---

## 8. Rejected alternatives

Recorded so they are not silently revisited.

- **Level 1 in SQL only** — rejected: destroyed by reindex, and rowid reuse makes
  mis-attachment silent (I-CKO1, I-CKO2).
- **Level 1 in frontmatter** — rejected: the frontmatter parser is line-based, not YAML;
  upgrading it puts the entire existing corpus's parse path at risk to gain a format weaker
  than JSON.
- **Corrections keyed on `chunks.id`** — rejected: violates I-CKO2; failure mode is silent
  re-attachment to unrelated content.
- **Gemma structuring Qwen's visual prose** — rejected: violates I-CKO6.
- **"Sources are temporary, the CKO is permanent"** — rejected: inverts the actual quality
  mechanism (I-CKO4).
- **Removing dense retrieval** — rejected as a default; it is made switchable instead, so the
  question can be settled by measurement rather than by assumption.
- **Moving retrieval orchestration into goclaw to match `CKO.md`** — rejected for now: high
  cost, and it separates the store from the extractor, which would make targeted
  re-inspection a cross-service operation.
