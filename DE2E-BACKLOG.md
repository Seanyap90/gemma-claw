# DE2E — Implementation Backlog

**Authority:** `DE2E-SPEC.md`, subordinate to `NITRO-CKO-SPEC.md` and
`CKO-SPEC.md`. On any conflict, the higher SPEC wins.
**Audience:** an implementing model that **must never make architectural
decisions**.
**Date:** 2026-08-16

---

## How to use this backlog

Execute **one task at a time, in dependency order**. For each task:

1. Read the referenced SPEC sections before starting.
2. Change only the files listed under **Files Touched**.
3. Run the **Acceptance Test** and report its actual output.
4. **Stop and report** if the task cannot be completed exactly as written.

**If implementation requires a decision not specified here — stop and report.
Do not guess, do not pick a reasonable default, do not "improve" the design
while implementing.**

Path key: `MW/` = `media-worker/`, `GC/` = `goclaw/`, `KO/` = `frontend/`,
`EV/` = `eval/`, `OPS/` = repository root.

---

## Orientation — read this before Phase A

A pre-implementation simulation was run against the live stack on 2026-08-16
(`DE2E-SPEC.md` §2). Four things it found change how you must read the source
standard:

1. **`DECOUPLING-IMPLEMENTATION.md` §4.4's matrix is not all characterizable.**
   Rows 1, 10, 14 and 15 assert behavior that does not exist. `DE2E-SPEC.md`
   §5.5 gives each row's disposition. **Use §5.5, not the original table.**
2. **The suite's value is the baseline record, not the test count.** AC-9
   requires proving the gate can fail. A green suite that has never gone red
   proves nothing.
3. **Phase A is a kill-gate.** If re-embedding is not rank-stable, the fixture
   strategy in `DE2E-SPEC.md` §5.3 is wrong and Phase B changes shape. Do not
   pre-build fixtures during Phase A.
4. **You are forbidden from changing product behavior** (I-DE1). The only
   production-code edits this backlog authorizes are additive `data-testid`
   attributes in DE2E-D2, and only after ADR-25 is ratified.

---

## Global do-not-modify boundaries

These apply to **every** task below. Touching any of them is a failed task.

- **`media-worker/server.py` and `artifacts.py` behavior.** Reading is fine.
  DE2E adds no route, changes no response, renames no field. The one exception
  is Phase E, which is gated behind an ADR and behind the baseline being green.
- **`docker-compose.yml`.** The dev stack keeps today's behavior byte-for-byte
  (I-DE10). The test stack is a new file.
- **`MW/test_retrieval_units.py`, `MW/test_artifacts_units.py`** and their
  documented invocations (I-DE7). pytest is added alongside `unittest`.
- **`EV/routing/run_baseline.py`'s measured behavior.** The P7-1 routing
  baseline (21/22) must stay comparable after any extraction (DE2E-C1).
- **All rendered UI strings**, and every identifier in
  `frontend/STORAGE-IDENTIFIERS.md` (I-NC41, I-DE9).
- **Capability manifest files.** Promotion state belongs in `artifacts.db`;
  never edit a manifest to make a test pass.
- **The `.env` file and the live `goclaw-memory` / `knowledgeos-artifacts`
  volumes.** Every task works against fresh volumes.

---

# Phase A — Kill-gate: is the fixture strategy sound?

Gate for everything below. Do not start Phase B until DE2E-A2 records a verdict.

## DE2E-A1 — Measure re-embedding reproducibility

| | |
|---|---|
| **Objective** | Determine whether `POST /reindex_all` over a fixed `entries/` set reproduces the same retrieval behavior. In a throwaway container on a fresh volume, load a fixed entry set, reindex, capture `/retrieve` for a fixed query set plus the raw `chunks_vec` blobs; reindex again; compare. Vary nothing else. |
| **Dependencies** | None |
| **Files touched** | `EV/spike_reindex_determinism.py` (disposable) |
| **Do-not-modify** | Everything. This task is read-only against a throwaway container; it must not touch the live volumes |
| **Acceptance test** | Three artifacts reported: (a) whether `chunks_vec` blobs are byte-identical across reindexes; (b) whether `/retrieve` responses are byte-identical; (c) whether RRF **rank order** is identical even if scores differ. Run on both CPU-only and GPU stacks if both are available — `SentenceTransformer` falls back to CPU, and the two may differ |
| **Rollback** | Delete the script. Nothing else exists yet |
| **Spec refs** | AC-1, I-DE5 |

---

## DE2E-A2 — Verdict: confirm or replace the fixture strategy

| | |
|---|---|
| **Objective** | Record one of three verdicts and act on it. **byte-identical** → `DE2E-SPEC.md` §5.3 stands unchanged. **rank-stable but not byte-identical** → §5.3 stands, but DE2E-B3's golden-master helper must hash rank order and stable fields, never raw scores or vectors; record this as a binding constraint. **unstable** → I-DE5 is disproven; **stop**, and escalate `DE2E-SPEC.md` §4.3 (committed prebuilt `retrieval.db`) as the required fallback, which needs its own decision before Phase B |
| **Dependencies** | DE2E-A1 |
| **Files touched** | `EV/runs/de2e-a1/VERDICT.md` |
| **Do-not-modify** | `DE2E-SPEC.md` §5.3 — if the verdict contradicts it, escalate rather than edit |
| **Acceptance test** | A verdict file naming the measurement, the verdict, and the resulting constraint on DE2E-B3. Phase B is explicitly unblocked or explicitly blocked |
| **Rollback** | None — a recorded measurement |
| **Spec refs** | AC-1, §4.3 |

---

# Phase B — Stack, fixtures, harness

## DE2E-B1 — GPU-free test stack

| | |
|---|---|
| **Objective** | `OPS/docker-compose.e2e.yml`: media-worker only, `INGEST_VISUAL=0`, **no `gpus:` key**, fresh named volumes for the memory root and artifacts, a distinct host port and a distinct API key, and the I-DE3 flag matrix pinned literally (`CKO_WRITER=media-worker`, `CKO_CORRECTIONS=1`, `CKO_LEVEL1A=0`, `CKO_LEVEL1B=0`, `DIGEST_WINDOWED=1`, `MEDIA_WORKER_REQUIRE_AUTH=1`). Must be a standalone file, **not** an override of `docker-compose.dev.yml` — compose merges and cannot unset `gpus: all`. Must not carry `docker-compose.yml:185`'s hardcoded Tailscale bind. Plus `OPS/tools/e2e_stack.sh` (up/down/reset) |
| **Dependencies** | DE2E-A2 unblocked |
| **Files touched** | `OPS/docker-compose.e2e.yml`, `OPS/tools/e2e_stack.sh` |
| **Do-not-modify** | `docker-compose.yml`, `docker-compose.dev.yml` (I-DE10) |
| **Acceptance test** | On a host with no GPU: stack up → `GET /health` returns `200 {"status":"ok", …, "smolvlm":false}`; every non-`/health` route returns `401` without `X-API-Key` and `200`/`4xx` with it; the live dev stack is unaffected and still healthy |
| **Rollback** | Delete both files; nothing references them |
| **Spec refs** | AC-2, AC-4, I-DE3, I-DE10, §5.2 |

---

## DE2E-B2 — Seed corpus fixture

| | |
|---|---|
| **Objective** | `MW/tests_e2e/fixtures/` holding: `entries/` with a 2–3 source subset (one transcript-only source; one with visual chunks **and** their `frames/{sid}/*.jpg`; one carrying a seeded `-corrections.json`, because the live corpus has zero corrections and row 9 has nothing to observe without one), plus a minimal `artifacts.db` snapshot in `POST /artifacts/import` format. Add `OPS/tools/make_e2e_fixture.sh` to regenerate from a live corpus. Target under ~2 MB total. **Never commit `retrieval.db`** (I-DE5) |
| **Dependencies** | DE2E-B1 |
| **Files touched** | `MW/tests_e2e/fixtures/**`, `OPS/tools/make_e2e_fixture.sh` |
| **Do-not-modify** | `corpus-backups/`, and the live volumes. Fixtures are generated, never hand-edited — a hand-edited entry file will not match what `index_source` expects |
| **Acceptance test** | Fresh stack + fixture load + `POST /reindex_all` + `POST /artifacts/import` reproduces a recorded `GET /sources` and `GET /artifacts/stats` response exactly. Repeating from scratch reproduces it again. Fixture directory under 2 MB |
| **Rollback** | Fixtures are inert data; deleting them only disables the suite |
| **Spec refs** | AC-2, I-DE5, §5.3 |

---

## DE2E-B3 — Layer A harness skeleton

| | |
|---|---|
| **Objective** | `MW/tests_e2e/` with pytest + httpx. `conftest.py` provides: a stack-readiness gate; an authenticated client; a per-test artifacts reset; a **configuration assertion that refuses to run and states why** if the stack's flag matrix does not match I-DE3 (AC-4); and a golden-master helper (canonical JSON, sorted keys, fixed separators → sha256) honoring the conditional-key list in `DE2E-SPEC.md` §5.4 and any constraint recorded by DE2E-A2. Two pytest markers: `model` (needs llama-server) and `gpu`. Capability and ingest tests are serialized explicitly — no `pytest-xdist` across them (I-DE6). Add `MW/requirements-test.txt` |
| **Dependencies** | DE2E-B2 |
| **Files touched** | `MW/tests_e2e/conftest.py`, `MW/tests_e2e/_golden.py`, `MW/requirements-test.txt` |
| **Do-not-modify** | The two existing `unittest` files and their invocations (I-DE7). Do not convert them to pytest |
| **Acceptance test** | `pytest MW/tests_e2e -q` collects and passes a single `/health` test against the e2e stack; run with a deliberately wrong flag (e.g. `DIGEST_WINDOWED=0`) it refuses with a stated reason rather than characterizing the wrong configuration |
| **Rollback** | New directory; deleting it removes the suite and nothing else |
| **Spec refs** | AC-3, AC-4, I-DE4, I-DE6, I-DE7, §5.4 |

---

# Phase C — The suite

## DE2E-C1 — Layer A-core: the deterministic backbone (rows 2, 6, 8, 9, 16, 17)

| | |
|---|---|
| **Objective** | Golden-master the read seam and the artifact store: `/source/<sid>` (including `If-None-Match` → `304`), `/sources`, `/retrieve` (unscoped, scalar `source_id`, `source_ids` set, and `source_ids: []` → zero results **never** corpus-wide), `/digest` (including the empty-`source_id` shape that omits `n_chunks`), the corrections overlay under `CKO_CORRECTIONS=1`, `/frames/<rel>` (including the non-jpg and path-escape `404` guards), and the `/artifacts/export` → `/artifacts/import` round-trip **including the `capability_*` exclusion asymmetry** |
| **Dependencies** | DE2E-B3 |
| **Files touched** | `MW/tests_e2e/test_read_seam.py`, `test_frames.py`, `test_artifacts_roundtrip.py` |
| **Do-not-modify** | `server.py`, `artifacts.py` |
| **Acceptance test** | Every row passes twice consecutively with identical hashes; the whole file runs GPU-free; total runtime under ~60 s |
| **Rollback** | Test-only |
| **Spec refs** | AC-3, §5.4, §5.5 rows 2, 6, 8, 9, 16, 17 |

---

## DE2E-C2 — Layer A-core: staleness and provenance (rows 13-server, 15) **[rewritten row 15]**

| | |
|---|---|
| **Objective** | Characterize `projection_generation` bump → `etag_parts.generation` change → `/source/<sid>` ETag change, and confirm **nothing else in the response moves**. Characterize `_prov_for` hit/miss field shapes via the `provenance_for_cards` deterministic stage, explicitly asserting that a miss **omits** `content_type`/`chunk_index`/`frame_path` rather than nulling them. Row 15's "no fabricated citations" claim is **not** implemented here — it is a quality property of model prose and belongs to the oracle (`DE2E-SPEC.md` §5.5) |
| **Dependencies** | DE2E-C1 |
| **Files touched** | `MW/tests_e2e/test_staleness.py`, `test_provenance.py` |
| **Do-not-modify** | `server.py` |
| **Acceptance test** | A reindex changes `generation` and the ETag and no other field; hit and miss provenance shapes match exactly, including omitted keys |
| **Rollback** | Test-only |
| **Spec refs** | AC-6, §5.5 rows 13, 15 |

---

## DE2E-C3 — Layer A-core: ingest and job lifecycle (rows 1-server, 14) **[rewritten row 14]**

| | |
|---|---|
| **Objective** | Under `CKO_WRITER=media-worker`: `/ingest` → `202 {job_id, source_id, state:"queued"}`; the `already_ingested` idempotency path; `source_id` charter rejection; the I-NC2 `visual:false` rejection; queue-full `503`; and `/jobs/<id>` returning the five states that exist — `queued\|running\|succeeded\|failed\|already_ingested`. **Record the absence of cancellation as a characterized fact.** Real yt-dlp/whisper stays out of headless CI: use a pre-seeded or stubbed acquisition path. Add one smoke assertion that under `CKO_WRITER=goclaw` the response is the synchronous shape with no `job_id`, so the rollback lever stays documented |
| **Dependencies** | DE2E-B3 |
| **Files touched** | `MW/tests_e2e/test_ingest_jobs.py` |
| **Do-not-modify** | `server.py`. Do **not** add a cancel route to make row 14 match the source doc |
| **Acceptance test** | All five states reachable deterministically; the state-set assertion **fails if a `cancelled` state appears**; flipping `CKO_WRITER` to `goclaw` fails this file loudly — that failure is the intended rollback signal per `NITRO-CKO-SPEC.md` §5.2, not a bug |
| **Rollback** | Test-only |
| **Spec refs** | AC-6, I-DE3, §2.1, §2.6, §5.5 rows 1, 14 |

---

## DE2E-C4 — Layer A-model: capability lifecycle (rows 3, 7, 11) **[needs GPU]**

| | |
|---|---|
| **Objective** | Behind the `model` marker: `trial:true` run → `succeeded` → `POST /promote` citing that run → `runnable:true` → `POST /demote` → `409 not_runnable`. Plus the `evidence_mismatch` and `evidence_not_succeeded` rejections, the run-record state machine, and the `stages[]` array shape. Output assertions are **structural only** (I-DE4): schema conformance and `provenance_for_cards` correctness. **Never hash generated prose.** Reset promotion state per run |
| **Dependencies** | DE2E-B3; llama-server + GPU |
| **Files touched** | `MW/tests_e2e/test_capabilities.py` |
| **Do-not-modify** | Capability manifest files — promotion state lives in `artifacts.db`, and `trial:true` exists precisely so no manifest needs editing |
| **Acceptance test** | Full lifecycle green; a second concurrent run is **observed to serialize** on `/spool/ingest.lock` rather than fail arbitrarily; no assertion in the file compares model text |
| **Rollback** | Test-only; the per-run reset must restore promotion state to `proposed` |
| **Spec refs** | AC-5, AC-7, I-DE4, I-DE6, §2.4, §2.5, §5.5 rows 3, 7, 11 |

---

## DE2E-C5 — Layer B: agent harness (rows 4, 5, 6-agent, 9-agent, 10, 12) **[needs GPU]**

| | |
|---|---|
| **Objective** | Extract the WebSocket driver from `EV/routing/run_baseline.py` into a reusable module and drive the six shell tools plus the `propose_capability` → `handleChatConfirm` gate. Assertions are structural: **which** script ran with **which** arguments, and the degrade path — never the model's prose. Include row 10's `503 unavailable` and `423 busy` paths, which run without a GGUF; the `ok` path is operator-run |
| **Dependencies** | DE2E-B3; goclaw + llama-server + GPU |
| **Files touched** | `EV/ws_driver.py` (extracted), `MW/tests_e2e/test_agent_tools.py`, `test_agent_proposal.py` |
| **Do-not-modify** | `EV/routing/run_baseline.py`'s measured behavior — the P7-1 routing baseline must stay comparable after the extraction; `GC/` entirely |
| **Acceptance test** | A folder-scoped question is observed reaching `retrieve.sh` with the full comma-separated set; an empty scope **never reaches the model at all**; a confirmed proposal produces exactly one `/capabilities/<n>/run` call and a replayed `proposalId` is rejected; `run_baseline.py` still reports its prior score |
| **Rollback** | Test-only; the extraction must leave `run_baseline.py` behaving identically |
| **Spec refs** | AC-7, I-DE4, §4.6, §5.5 rows 4, 5, 6, 9, 10, 12 |

---

# Phase D — Layer C and the baseline

## DE2E-D1 — **BLOCKED** on ADR-25

Playwright and UI test hooks change product source files. Per Backlog Rule 1
and `DECOUPLING-IMPLEMENTATION.md` §6, **ADR-25 must be ratified into
`NITRO-CKO-SPEC.md` before DE2E-D2 starts.** Do not begin it early by
guessing the contract.

---

## DE2E-D2 — Layer C: Playwright harness and additive test hooks

| | |
|---|---|
| **Objective** | Add Playwright and a compose test target. Add `data-testid` attributes to `CreateNoteModal`, `JobProgress`, `NoteView`, `FlashcardsView`, `LibraryChat` + `ScopePicker`, and `StaleQueue`. Browser journeys for rows 1, 3, 7 and 13, plus the N-of-M indicator. Note `StaleQueue` uses a native `window.confirm` that the harness must handle |
| **Dependencies** | DE2E-C3, DE2E-C4, and **ADR-25 ratified** (DE2E-D1) |
| **Files touched** | `KO/package.json`, `KO/playwright.config.ts`, `KO/e2e/**`, and additive attributes only in the six components named above |
| **Do-not-modify** | Every rendered string; every identifier in `frontend/STORAGE-IDENTIFIERS.md` (I-DE9). A test seeding browser state uses exactly `knowledgeos.ckoBaseUrl`, `knowledgeos.ckoApiKey`, `nitroai.prefs`. No component logic changes — attributes only |
| **Acceptance test** | `npx playwright test` green against the test stack; a grep confirms **every** selector is a testid or an existing `aria-label` and none is body copy; `npm test` and `npm run typecheck` still pass unchanged |
| **Rollback** | Remove `KO/e2e/` and the devDependency; the `data-testid` attributes are inert and may stay |
| **Spec refs** | AC-8, I-DE1, I-DE8, I-DE9, §5.5 rows 1, 3, 7, 13 |

---

## DE2E-D3 — Suite runner and baseline record **[the deliverable]**

| | |
|---|---|
| **Objective** | One entry point `OPS/tools/run_e2e.sh` that brings up the stack and runs A-core → A-model → B → C, skipping model/GPU tiers by marker when unavailable, and writes `MW/tests_e2e/BASELINE-<date>.md`. **Then prove the gate can fail (AC-9):** make a no-op refactor in `server.py` (extract a helper, change nothing observable) and confirm the suite stays green; then make a deliberate one-byte response change and confirm it goes red. Revert both. Record both results |
| **Dependencies** | DE2E-C1..C5, DE2E-D2 |
| **Files touched** | `OPS/tools/run_e2e.sh`, `MW/tests_e2e/BASELINE-<date>.md` |
| **Do-not-modify** | `server.py` — the AC-9 probes are made and **reverted** within this task; `git status` must be clean afterwards except for the two new files |
| **Acceptance test** | A single command reproduces a green run from a clean clone; the baseline record names the commit, the I-DE3 configuration, every row's status, every skipped row with its reason, and **both AC-9 results**. Without both AC-9 results the task is not done |
| **Rollback** | Script-only |
| **Spec refs** | AC-9, AC-10, §7 step 6 |

---

# Phase E — The first change the gate guards

## **BLOCKED**

Phase E is listed only to make the gate's purpose concrete. It is
`DECOUPLING-IMPLEMENTATION.md` §5 step 2, and it **must not start** until
DE2E-D3 records a green baseline including both AC-9 results, and until ADR-26
is ratified into `NITRO-CKO-SPEC.md`.

## DE2E-E1 — Invariant #2: `locator` in, `md_path` out **[BLOCKED]**

| | |
|---|---|
| **Objective** | Add a source-type-neutral `locator` to `/retrieve` and `/digest` results. Remove the three `source_type` hardcodes — `server.py:463` (the `index_source` default), `:2016` (`_render_entry` frontmatter) and `:2128` (the manifest) — rejecting an entry with no declared `source_type` at index time. Remove `md_path` from the read contract behind a flag defaulting to today's behavior (Backlog Rule 4) |
| **Dependencies** | DE2E-D3 green; **ADR-26 ratified**; overlaps P1-11, which must be reconciled rather than duplicated |
| **Files touched** | `MW/server.py` — scope fixed by ADR-26, not by this backlog |
| **Do-not-modify** | Every existing assertion in `MW/tests_e2e/`. Adding a new assertion for the new `locator` key is allowed; changing an existing one is not |
| **Acceptance test** | The entire Phase C + D suite passes **unedited** except for additive `locator` assertions. **If any existing assertion has to move, stop and escalate to `NITRO-CKO-SPEC.md`** — that is a behavior change, not a test to fix (I-DE2) |
| **Rollback** | One env var plus a restart, per `NITRO-CKO-SPEC.md` §5.2 |
| **Spec refs** | I-DE1, I-DE2, §2.2, §5.6 ADR-26, §7 step 7 |

---

## Known deferred items

Carried from `DE2E-SPEC.md` §8; **no task exists for any of these.**

- **Axis-2 packaging** — the shared-volume write seam (§2.3) and the shared
  flock (§2.4) make it a redesign, not a lift-and-shift. Own ADR, own program.
- **Job cancellation** (§2.6) — a feature, not a characterization.
- **Text-mode `/index`** — deferred by operator decision 2026-08-16; still the
  shared precondition for `INGESTION-PDF-WEBPAGE-DOC.md` and P1-11.
- **`CKO_WRITER` parametrization** across both branches (§4.2).
- **The capability tier split** — source doc §5 step 3.
- **Folder-scoped capabilities** — the capability `retrieve` stage passes only
  a scalar `source_id` (`server.py:1576`).
- **CI.** DE2E delivers a runner, not a pipeline.
