# DE2E — Decoupling E2E Characterization Suite: Specification

**Status:** Authority document for the DE2E program
**Date:** 2026-08-16
**Derived from:** `DECOUPLING-IMPLEMENTATION.md` §4 (the E2E test standard) and
§5 (sequencing), plus a pre-implementation simulation run against the live
stack on 2026-08-16 (media-worker:9000, goclaw:18789, llama-server:8080;
59 sources, 2,908 chunks, 59 notes, 86 cards).
**Relationship to NITRO-CKO / CKO:** subordinate to both. On any conflict,
`NITRO-CKO-SPEC.md` wins, then `CKO-SPEC.md`. DE2E introduces **no change to
any product behavior**; it observes existing behavior and freezes it.
**Contains no code.** Implementation tasks live in `DE2E-BACKLOG.md`.

**Tags:** **[V]** verified against the repo or the live stack on 2026-08-16,
**[P]** projected, **[D]** decision recorded.

---

## 1. Purpose and scope

`DECOUPLING-IMPLEMENTATION.md` asserts that decoupling is a
**behavior-preserving** property, and that the only honest proof is an E2E
suite that is green before and after a change, **unedited**. That suite does
not exist. There is no CI, no Makefile, no pytest, and no browser test
anywhere in the repository **[V]**; what exists is two stdlib-`unittest` files
(`media-worker/test_retrieval_units.py`, `test_artifacts_units.py`, 183 tests)
that deliberately test pure functions only and never touch HTTP.

DE2E builds that suite. Its scope is:

- **In scope.** A three-layer characterization suite over the seams named in
  `DECOUPLING-IMPLEMENTATION.md` §1.3 — ingest (write), read, corrections
  overlay — plus the artifact store and the capability lifecycle; the test
  stack, fixtures and runner needed to make it reproducible; and a recorded
  baseline that later decoupling work is measured against.
- **Out of scope.** Any change to product behavior. Any new source type. The
  capability tier split. Axis-2 packaging. The Gemini oracle path, which
  audits *quality* and is not a behavior gate.

**The single deliverable that matters is the baseline record.** A suite that
has never been shown to fail is not a gate (AC-9).

---

## 2. Problem statement (measured, not inferred)

A dry-run of the §4.4 matrix against the live stack found that the standard is
buildable, that the read seam is in better shape than the source doc claims,
and that **four of seventeen rows describe behavior that does not exist**.

### 2.1 The ingest seam forks on configuration, and the live fork breaks the UI

**[V]** `POST /ingest` branches on `CKO_WRITER` (`media-worker/server.py:2378`).
The live container runs `CKO_WRITER=goclaw`, whose branch
(`server.py:2413-2428`) is **synchronous** and returns
`{metadata, transcript, source, visual}` — with **no `job_id`**. The frontend
calls `pollCkoJob(started.job_id, …)` unconditionally
(`frontend/src/lib/cko/ingest.ts:25-28`).

Seven historical job records exist (`memory/jobs/*.json`, 2026-08-03/04) with
full `transcript → enrichment → write → projection` stage arrays, so the async
branch has run and the configuration later drifted. Matrix row 1 is therefore
**not characterizable as written** under today's live settings.

### 2.2 The read contract has no locator, and there are three hardcodes, not one

**[V]** `DECOUPLING-IMPLEMENTATION.md` §3 names one leak, `server.py:463`
(`fm.get("source_type", "youtube_video")`). Two more are literal:
`server.py:2016` (`_render_entry` emits `source_type: youtube_video` into every
entry's frontmatter) and `server.py:2128` (the manifest).

The larger problem is on the read side. `/retrieve` results carry
`timestamp` (`"[15:27]"`), `chunk_index`, `frame_path` and `md_path`
(`server.py:2607`, `:2616`). **`locator` appears nowhere in the read seam** —
its only occurrence in `server.py` is inside `/correct` (`:3206`), as a
video-timestamp disambiguator. Invariant #2 of the source doc therefore
requires a *new field*, not a corrected default.

`md_path` additionally leaks a container-absolute filesystem path
(`/home/goclaw/.goclaw/memory/entries/…`) into the contract capabilities
consume.

### 2.3 The ingest seam is a shared volume, not an HTTP contract

**[V]** `index_source()` (`server.py:426`) derives `source_id` from the
filename (`SRC_RE`), `content_type` from `-visual-` in the basename
(`:209-210`), `chunk_index` from frontmatter, and `frame_path` by the
convention `frames/{sid}/{stem}.jpg` (`:452-459`). `POST /index` accepts only
`{source_id}` and globs `${ENTRIES}/{sid}-*.md`. goclaw writes those files into
the shared `goclaw-memory` Docker volume.

So the write seam is a **filesystem naming convention over a shared volume**.
`DECOUPLING-IMPLEMENTATION.md` §1.1's "because the seams are already HTTP
contracts, Axis 2 is a later lift-and-shift, not a redesign" holds for the
**read** seam only.

### 2.4 The capability layer and the substrate share a process-local lock

**[V]** Every capability run acquires the global ingest flock
`/spool/ingest.lock` via `_acquire_ingest_lock_bounded` (`server.py:1745`,
acquired `:1784`) and holds it for the entire run, releasing in the `finally`.
Two consequences: capability and ingest tests cannot run in parallel (they
terminate `cancelled / ingest_lock_wait_exhausted`), and a filesystem lock
cannot survive splitting the capability layer into its own process.

### 2.5 Nothing is runnable, so three rows deadlock

**[V]** `GET /capabilities` returns `runnable:false` for all three manifests
(`enrichment_example`, `generate_flashcards`, `generate_notes`); each is
`proposed`. `POST /capabilities/<n>/run` returns `409 not_runnable` unless
active (`server.py:3745`). The `trial:true` bypass exists for exactly this
bootstrapping deadlock — promotion requires citing a `succeeded` run, and
nothing can succeed while a manifest is `proposed` (docstring,
`server.py:3723-3735`).

### 2.6 Four rows assert behavior that does not exist

| Row | Asserts | **[V]** Reality |
|---|---|---|
| 14 | job states include `cancelled`; cancel | States are `queued\|running\|succeeded\|failed\|already_ingested` (`server.py:2243`). No `cancelled`, no cancel route. `grep cancel` hits only the capability executor |
| 10 | reinspect returns answer + frame | Needs GGUF + GPU; returns `503 unavailable` without (`server.py:3016-3018`), and `423 busy` when ingest holds the lock (`:3029-3031`). The `ok` path cannot run headless |
| 15 | "no fabricated citations" | A quality property of LLM prose, not a behavior contract. `_prov_for` (`server.py:1628`) *is* deterministic and testable; the prose claim is not |
| 1 | UI → `/ingest` → `/jobs/<id>` | See §2.1 |

### 2.7 What is measurably sound

- **[V] The read seam is byte-deterministic.** `/retrieve` ×3, `/digest` ×2,
  `/sources` ×2, `/artifacts/export` ×2 each returned identical sha256 against
  the live corpus. Golden-master hashing is viable.
- **[V] Invariant #3 genuinely holds.** The capability `retrieve` stage posts
  to `http://127.0.0.1:9000/digest` / `/retrieve` with `X-API-Key`
  (`server.py:1561`, `:1576`) — real loopback HTTP, never DB internals.
- **[V] Invariant #4 genuinely holds.** `capability_*` tables live in
  `artifacts.db`, outside the `TABLES` snapshot family (`artifacts.py:217`).
- **[V] P11 set-scoping works.** `source_ids` returns only in-set sources;
  `source_ids: []` returns zero results, never corpus-wide — the F1-corollary
  scope-inversion guard holds.
- **[V] A GPU-free media-worker is proven.** The 2026-08-03 restore drill
  (`corpus-backups/RESTORE-VERIFICATION-2026-08-03.md`) ran an isolated
  media-worker with `INGEST_VISUAL=0`, **no `--gpus`**, on a fresh volume, and
  completed `/reindex_all` (59 sources / 2,908 chunks) and `/retrieve`.

### 2.8 Two findings from executing Phase C (2026-08-16), not present anywhere else

**[V] `propose_capability` checks `runnable` before ever creating a
proposal — a `proposed` capability cannot be NL-proposed at all, only
reported as an error.** Live-verified against the real e2e goclaw
(`gemma-openclaw-e2e-goclaw`): asking the agent to propose
`generate_flashcards` while it was still `proposed` (not yet promoted)
produced a `tool_result` carrying `"error":"capability
\"generate_flashcards\" exists but is \"proposed\", not runnable yet (needs
promotion)"` — no `capability_proposal` WS event ever appeared; the model
only relayed the error in prose. `capability_proposal.go`'s `lookupCapability`
gates on `Runnable` before constructing any proposal. This means §2.5's
"nothing is runnable, so three rows deadlock" finding reaches one layer
further than documented there: it blocks NL proposal itself (row 12), not
just direct `/run` calls — every DE2E-C5 test that expects a real proposal
must promote the capability first via the same HTTP lifecycle §2.5/row 11
already characterizes. See `media-worker/tests_e2e/test_agent_proposal.py`.

**[V] The gpu-profile `llama-server`'s effective per-request context is set
by `--parallel`, not `-c` alone — a naive small `-c` wastes VRAM without
shrinking usable context.** `llama.cpp`'s server divides (or, observed here,
multiplies) KV-cache reservation across `n_slots` (default parallel count),
not across `-c`'s value alone: a bare `-c 4096` with no `--parallel` produced
`n_slots=4, n_ctx_slot=4096` — 4× 4096 tokens of KV cache reserved
(~7.4/8GB VRAM, most of the card) while the *effective* per-request context
was still only 4096, which truncated a 4046-token real prompt and produced
`empty_result` on every `llm` stage. Adding `--parallel 1` fixed both
problems at once: `-c 8192` with `--parallel 1` gave the genuine, full 8192
tokens to one request while using no more VRAM than the broken 4×4096
config did. `docker-compose.e2e.yml`'s gpu-profile `llama-server` command
carries this as `-c 8192 --parallel 1`; see its inline comment for the
measured before/after. Relevant to anyone sizing a second llama-server
instance against a VRAM-constrained card: `-c` alone is not the memory
knob to reason about.

---

## 3. Invariants

These bind every task in `DE2E-BACKLOG.md`.

- **I-DE1 — The suite observes; it never changes behavior.** No task in this
  program may alter a response byte, a status code, a stored field, or a
  rendered string. The only production-code changes DE2E authorizes are
  additive `data-testid` attributes (I-DE8).

- **I-DE2 — A test that must be edited is a specification question.** If a
  later change requires editing an existing assertion, that is a behavior
  change to be adjudicated in `NITRO-CKO-SPEC.md`, not a test to quietly fix.
  Adding a *new* assertion for a *new* field is not an edit.

- **I-DE3 — The characterized configuration is pinned and named.** The suite
  is meaningless without it. **[D]** The baseline configuration is:
  `CKO_WRITER=media-worker`, `CKO_CORRECTIONS=1`, `CKO_LEVEL1A=0`,
  `CKO_LEVEL1B=0`, `DIGEST_WINDOWED=1`, `MEDIA_WORKER_REQUIRE_AUTH=1`.
  Any row whose behavior depends on one of these must name it.

- **I-DE4 — Two tiers, and only one is a byte-gate.** The *deterministic core*
  (no model inference) is asserted by canonical-JSON sha256. The
  *model-dependent tier* (any `llm` stage, any goclaw chat turn) is asserted
  structurally only — schema conformance, run-record state machine, which tool
  ran with which arguments. **Model output prose is never hashed.**

- **I-DE5 — `retrieval.db` is never committed.** It is a derived projection
  (I-CKO1). Fixtures are entry files plus frames, projected by
  `POST /reindex_all`.

- **I-DE6 — Capability and ingest rows are serialized.** They contend on
  `/spool/ingest.lock` (§2.4). Parallelising them produces
  `ingest_lock_wait_exhausted`, which is contention, not a defect — the suite
  must not retry it away.

- **I-DE7 — The existing unit tests are untouched.** `test_retrieval_units.py`
  and `test_artifacts_units.py` keep their invocation and their behavior.
  pytest is added alongside `unittest`, not over it.

- **I-DE8 — UI selectors are test hooks or existing ARIA, never body copy.**
  Copy-based selectors turn a characterization guard into a tripwire for
  wording edits. `data-testid` attributes are additive and change no rendered
  output.

- **I-DE9 — Storage identifiers are never renamed** (I-NC41). Any browser test
  seeding local state uses the exact keys in `frontend/STORAGE-IDENTIFIERS.md`
  — `knowledgeos.ckoBaseUrl`, `knowledgeos.ckoApiKey`, `nitroai.prefs`.

- **I-DE10 — The dev stack is not modified.** The test stack is a separate
  compose file. `docker-compose.yml` keeps today's behavior byte-for-byte.

---

## 4. Rejected alternatives

### 4.1 Characterize the live `CKO_WRITER=goclaw` default — **REJECTED**
It is a rollback lever, not the product contract: under it the frontend's
ingest path cannot work at all (§2.1). Freezing it would pin a configuration
the product does not use, and row 1 would have to be written against a contract
no consumer calls.

### 4.2 Parametrize every ingest row over both `CKO_WRITER` values — **REJECTED for now**
Faithful to SPEC §5.2's rollback promise, but it roughly doubles fixture and
stack-restart cost for the ingest rows before any baseline exists. Deferred to
§8; the synchronous branch is characterized by a single smoke row instead.

### 4.3 Commit a prebuilt `retrieval.db` — **REJECTED unless AC-1 fails**
It violates I-CKO1's "derived projection" framing, puts a 15 MB binary in git,
and rots silently on schema migration. It remains the **named fallback** if the
kill-gate (AC-1) shows re-embedding is not rank-stable.

### 4.4 Reuse the 74 MB `corpus-backups/` tarball as the fixture — **REJECTED**
`corpus-backups/` is gitignored, so a fresh clone could never run the suite,
and 59 sources is far more corpus than characterization needs.

### 4.5 Build Layer C first, because it is the most product-like — **REJECTED**
The doc is right that Layer A is the backbone. Layer C depends on a working
stack, fixtures, GPU services and a selector strategy that does not exist yet
**[V]** (one `data-testid` in the entire `frontend/src` tree, and it is inside
a test file).

### 4.6 Write a fresh WS driver for Layer B — **REJECTED**
`eval/routing/run_baseline.py` already drives goclaw's
`ws://127.0.0.1:18789/ws` with per-case sessions and abort-on-decision. goclaw
exposes **no HTTP chat API** — `/chat` is the HTML page — so the WS JSON-RPC
surface is the only option, and it is already solved.

---

## 5. Interface contracts

### 5.1 The three layers

| Layer | Drives | Tier (I-DE4) | Needs |
|---|---|---|---|
| **A-core** | media-worker HTTP | deterministic, byte-gated | media-worker only, GPU-free |
| **A-model** | `/capabilities/<n>/run` | model-dependent, structural | + llama-server, GPU |
| **B** | goclaw WS JSON-RPC | model-dependent, structural | + goclaw, GPU |
| **C** | real browser | mixed | full stack + Playwright |

### 5.2 The test stack

**[D]** A separate `docker-compose.e2e.yml`: media-worker only for A-core, with
`INGEST_VISUAL=0`, no `gpus:`, fresh named volumes, a distinct port and API
key, and the I-DE3 flag matrix pinned. It must not inherit
`docker-compose.yml:185`'s hardcoded Tailscale bind
(`100.115.180.59:${GOCLAW_PORT}:18789`), which fails on any other host, and it
cannot be an override of `docker-compose.dev.yml`, because compose merges and
therefore cannot unset `gpus: all`.

**[V] Fixture injection is by volume remap, not configuration.** `MEMORY_ROOT`,
`ENTRIES`, `DB_PATH` (`server.py:133-135`), `FRAMES_ROOT` (`:583`) and
`JOBS_DIR` (`:2208`) are hardcoded module constants, several snapshotted at
import — patching `MEMORY_ROOT` alone is insufficient. Only `ARTIFACTS_DB` is
env-overridable (`artifacts.py:65`). Related trap: `SPOOL_DIR` is
env-overridable but `LOCK_PATH` hardcodes `/spool/ingest.lock`
(`server.py:48-49`).

### 5.3 The fixture

**[D]** `media-worker/tests_e2e/fixtures/entries/` holding a 2–3 source subset:
one transcript-only source, one with visual chunks and their frames, and one
seeded `-corrections.json` (the live corpus has **zero** corrections **[V]**,
so row 9 has nothing to observe without one). Plus a minimal `artifacts.db`
snapshot for `POST /artifacts/import`. Target under ~2 MB. Regenerated from the
live corpus by a script, never hand-edited.

### 5.4 Golden-master form

Canonical JSON (sorted keys, fixed separators) → sha256. The helper must
tolerate the conditional-key behavior below **[V]**, which is why a naive
whole-body hash is insufficient:

- `/digest` with an empty `source_id` omits `n_chunks` entirely.
- `facts` appears only under `CKO_LEVEL1A|CKO_LEVEL1B`.
- `corrected`/`corrections` appear only under `CKO_CORRECTIONS` **and** an
  applied correction.
- `windowed` appears only under `DIGEST_WINDOWED`.
- Invalid `/capabilities` entries omit `version`/`input`/`output`.
- `/promote` returns `name`/`version` on success but
  `manifest_name`/`manifest_version` on `already_promoted`.
- `_prov_for` misses omit `content_type`/`chunk_index`/`frame_path` rather than
  nulling them (`server.py:1628-1639`).
- `/artifacts/import` does not round-trip `capability_*` (excluded from
  `TABLES`, `artifacts.py:217`).

### 5.5 Row disposition

Rows are from `DECOUPLING-IMPLEMENTATION.md` §4.4.

| # | Journey | Layer | Disposition |
|---|---|---|---|
| 1 | Ingestion UI → server | A-core + C | **rewritten** — server half under `CKO_WRITER=media-worker` (§2.1) |
| 2 | CKO formation | A-core | as written |
| 3 | Note formation | A-model | **amended** — needs `trial:true` (§2.5); structural only |
| 4 | Per-note chat | B | **amended** — assert scope reached `retrieve.sh`, never the prose |
| 5 | Library chat | B | as row 4, unscoped |
| 6 | Folder/subfolder scope | A-core + B | server half as written; agent half advisory (ADR-21) |
| 7 | Flashcards | A-model + C | as row 3; `fsrs.ts` is pure and already unit-tested |
| 8 | Digest / deep dive | A-core | as written |
| 9 | Corrections | A-core + B | as written; **needs a seeded correction** (§5.3) |
| 10 | Reinspect | A-core + B | **rewritten** — `503`/`423` paths headless; `ok` path operator-run |
| 11 | Capability lifecycle | A-model | as written; mutates state → per-run reset |
| 12 | NL proposal + confirm gate | B | **amended** — structural; routing is ~21/22 per `eval/routing` |
| 13 | Regeneration / staleness | A-core + C | server half deterministic via `projection_generation` → ETag |
| 14 | Async job lifecycle | A-core | **rewritten** — no cancellation exists (§2.6) |
| 15 | Provenance integrity | A-core | **rewritten** — `_prov_for` only; prose claim moves to the oracle |
| 16 | Frame embedding & serving | A-core | as written; include the path-escape 404 guards |
| 17 | Artifacts export/import | A-core | as written; characterize the `capability_*` asymmetry |

### 5.6 ADRs this program would require before implementation

`DECOUPLING-IMPLEMENTATION.md` §6 and Backlog Rule 1 both require an ADR in
`NITRO-CKO-SPEC.md` before any behavior change. DE2E is observation-only
(I-DE1) **except** for Playwright and the test hooks. Recorded here as
proposals; **none is ratified, and this document ratifies nothing**:

- **ADR-23 — The E2E characterization suite is the decoupling gate.** Fixes
  I-DE2 ("a needed test edit is a SPEC question"), the I-DE3 configuration, and
  the I-DE4 two-tier split.
- **ADR-24 — Fixtures are a committed entry-file corpus, rebuilt on start.**
  I-DE5, with §4.3 named as the fallback if AC-1 fails.
- **ADR-25 — Playwright is the Layer C harness, and UI test hooks are
  additive.** The only ADR that touches product code (I-DE8, I-DE9).
- **ADR-26 — The read contract gains a `locator`; `md_path` leaves it.**
  Invariant #2's actual requirement (§2.2). **Gated behind the baseline being
  green** — this is the source doc's §5 step 2, not step 1.

---

## 6. Acceptance criteria

Scoped to this document; these are **not** `NITRO-CKO-SPEC.md` AC numbers.

### AC-1 — Kill-gate: the fixture strategy is proven before it is built
Reindexing a fixed `entries/` set twice in a throwaway container yields the
same RRF rank order for a fixed query set. Verdict is one of *byte-identical*,
*rank-stable*, or *unstable*; the third rejects I-DE5 and triggers §4.3.
**Nothing downstream starts until this verdict is recorded.**

### AC-2 — The deterministic core runs with no GPU
`docker compose -f docker-compose.e2e.yml up` on a host with no GPU reaches
`/health` `200` with `smolvlm:false`, and the A-core suite passes.

### AC-3 — The deterministic core is byte-stable
Every A-core row produces identical canonical-JSON sha256 on two consecutive
runs. A mismatch means the harness introduced nondeterminism — the live server
is already byte-deterministic (§2.7).

### AC-4 — The configuration is pinned and self-declaring
The suite refuses to run, with a stated reason, if the stack's flag matrix does
not match I-DE3. It never silently characterizes a different configuration.

### AC-5 — Contention is asserted, not retried
Two concurrent capability runs are observed to serialize on the ingest lock.
The suite contains no retry that would mask `ingest_lock_wait_exhausted`.

### AC-6 — Rewritten rows characterize reality
Row 14 asserts the five states that exist and **would fail if a `cancelled`
state appeared** without an ADR. Row 10 asserts `503`/`423`. Row 15 asserts
`_prov_for` hit/miss shapes, including omitted-not-nulled keys.

### AC-7 — Model-dependent rows never hash prose
No assertion in A-model, B or C compares generated text. Grep-checkable.

### AC-8 — Layer C selects on hooks, not copy
Every Playwright selector is a `data-testid` or an existing `aria-label`. No
rendered string changes; no storage identifier changes (I-DE9).

### AC-9 — The gate can fail
A deliberate no-op refactor in `server.py` leaves the suite green; a deliberate
one-byte response change turns it red. **A suite that has never been shown to
fail is not a gate.** The baseline record states both results.

### AC-10 — The baseline record is complete
`BASELINE-<date>.md` names the commit, the configuration, every row's status,
and every skipped row with its reason (no GPU, operator-run, blocked).

---

## 7. Sequencing and gates

Each step's gate is the previous step's acceptance criteria.

1. **Kill-gate (AC-1).** Prove the fixture strategy. May change §5.3 before
   anything is built.
2. **Stack + fixtures (AC-2).** GPU-free test stack, seed corpus.
3. **Layer A-core (AC-3, AC-4, AC-6).** The backbone, and the only byte-gate.
4. **Layer A-model + Layer B (AC-5, AC-7).** Requires the GPU stack.
5. **Layer C (AC-8).** Requires ADR-25 ratified.
6. **Baseline record (AC-9, AC-10).** *This is the deliverable.* The
   `DECOUPLING-IMPLEMENTATION.md` §5 sequence cannot start before it exists.
7. **Then, and only then**, the source doc's §5 step 2 — invariant #2
   hardening (`locator` in, `md_path` out, three `source_type` hardcodes
   removed) — under ADR-26, with the suite required to stay green unedited.

Steps 1–6 are DE2E. Step 7 is the first thing DE2E guards, and is listed in
`DE2E-BACKLOG.md` Phase E only to make the gate's purpose concrete.

---

## 8. Known deferred items

- **Axis-2 packaging.** Severing the shared-volume write seam (§2.3) and the
  shared flock (§2.4) is a redesign, not a lift-and-shift. Needs its own ADR
  and its own program; DE2E only records the finding.
- **Job cancellation** (§2.6) — a feature, not a characterization.
- **Text-mode `/index`.** **[D, operator, 2026-08-16]** Deferred. It remains the
  shared precondition for `INGESTION-PDF-WEBPAGE-DOC.md` and P1-11, and it is a
  *new seam* — adding it before the baseline exists would mean writing
  substrate behavior with nothing to protect it.
- **`CKO_WRITER` parametrization** (§4.2).
- **The capability tier split** (default notes/chat vs use-case pack) — source
  doc §5 step 3, untouched by this simulation.
- **Capabilities cannot be folder-scoped.** **[V]** The capability `retrieve`
  stage passes only the scalar `source_id`, never the P11 `source_ids` set
  (`server.py:1576`). Not a defect today — manifest `input.scope` is fixed
  `"source"`, with `"corpus"` singled out for its own rejection
  (`server.py:1322-1325`) — but it means a folder-scoped capability is
  currently unrepresentable.
- **The Gemini oracle path** stays a gated quality suite, never a behavior gate.
- **CI.** DE2E delivers a runner, not a pipeline. There is no CI in this
  repository **[V]** and adding one is a separate decision.

See also: `DECOUPLING-IMPLEMENTATION.md` (the standard this implements),
`INGESTION-PDF-WEBPAGE-DOC.md` (new source types over the same seams),
`corpus-backups/RESTORE-VERIFICATION-2026-08-03.md` (the GPU-free stack
precedent).
