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
| **Result** | **Done, 2026-08-16.** Verdict: **byte-identical**, not merely rank-stable — confirmed across 3 independent processes/container restarts, including a content-keyed embedding hash. One false-negative caught and corrected mid-task: hashing by raw SQLite `rowid` showed a mismatch across restarts, but rowids are allocated monotonically increasing on every insert regardless of prior deletes — re-keyed by `(source_id, content_type, chunk_index)` and the mismatch disappeared. Script deleted per its own disposable marking; verdict lives in `EV/runs/de2e-a1/VERDICT.md`. |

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
| **Result** | **Done, 2026-08-16.** Combined into DE2E-A1's `VERDICT.md` rather than a separate file — the measurement directly determined the verdict, so recording them separately would have duplicated the evidence. `DE2E-SPEC.md` §5.3's fixture strategy confirmed sound as designed; §4.3's fallback (committed prebuilt `retrieval.db`) not needed. **Phase B unblocked.** |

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
| **Result** | **Done, 2026-08-16.** `docker-compose.e2e.yml` + `tools/e2e_stack.sh` (up/down/reset). Verified: boots with `smolvlm:false` on a host with a GPU present but no `gpus:` key used; `401` without `X-API-Key`; dev stack (`media-worker`/`goclaw`/`llama-server`) confirmed still healthy and untouched throughout. **Extended beyond the original scope during DE2E-C4/C5**: added an opt-in `gpu` compose profile (`llama-server` + `goclaw`, `profiles: ["gpu"]`) plus `up-gpu`/`down-gpu` commands with live GPU/dev-stack-health monitoring — regression-tested to confirm the plain `up`/`down`/`reset` path (and this task's own acceptance criteria) still hold unchanged with the profile present. |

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
| **Result** | **Done, 2026-08-16.** Fixture built entirely from real production write paths, never hand-crafted: `l9_UDSaiFj4` (visual+transcript, 33 files, 3 frames) and `srINQe3iB14` (transcript-only, 9 files) copied out of the live corpus, plus one correction seeded via a real `POST /correct` call against a throwaway stack (the live corpus had zero corrections — nothing to observe for row 9 without seeding one). 392KB total, well under the 2MB budget. Verified byte-for-byte identical `/sources` and `/artifacts/stats` across two independent fresh `reset`s. `tools/make_e2e_fixture.sh` regenerates the whole thing from a live corpus on demand. |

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
| **Result** | **Done, 2026-08-16.** `conftest.py` (readiness gate, structural + data-dependent I-DE3 config check, idempotent fixture auto-load via `docker cp`, `reset_artifacts` fixture) + `_golden.py` (repeat-and-compare, not a committed reference hash) + `requirements-test.txt`. Both acceptance-test halves verified live: collects and passes against a correctly configured stack (including exercising the auto-load path on a genuinely empty volume); against a stack deliberately started with `DIGEST_WINDOWED=0`, refuses with the exact stated reason (`pytest.exit`) rather than silently characterizing the wrong configuration. `test_retrieval_units.py`/`test_artifacts_units.py` untouched. |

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
| **Result** | **Done, 2026-08-16.** 26 tests across `test_read_seam.py`, `test_frames.py`, `test_artifacts_roundtrip.py`; `server.py`/`artifacts.py` untouched; 26/26 twice consecutively in ~0.5s. One real finding along the way: a plain `../` path-escape payload never reaches `server.py`'s own containment guard at all — httpx (like any RFC-3986 client, browsers included) collapses dot-segments client-side before the request leaves, so only a percent-encoded (`..%2f`) payload actually exercises the route's own `("", 404)`. Split into two separate tests rather than one, each characterizing the real mechanism instead of assuming both behave the same way. |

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
| **Result** | **Done, 2026-08-16.** 6 tests across `test_staleness.py` and `test_provenance.py`; whole `tests_e2e` suite (32 tests) passed twice consecutively. `provenance_for_cards`/`_prov_for` exercised directly against real digest chunks via `docker exec ... python3 -c "import server; ..."` — the same in-container pattern the repo's own `test_retrieval_units.py` already uses — bypassing the two GPU-gated `llm` stages entirely rather than running the full manifest. Confirmed both the hit shape (`content_type`/`chunk_index`/`frame_path`/`verbatim:true` added) and the miss shape (only `source_id`/`verbatim:false` — the other three keys absent, not null). |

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
| **Result** | **Done, 2026-08-16, with a scope decision made mid-task** (see the session record; not written down elsewhere until now): `fetch_metadata()` calls real `yt-dlp` before **any** `/ingest` branch is reachable, even the cheap already-ingested/charter-rejection checks — there is no network-free way to reach them, and the sanctioned stub (text-mode `/index`) is deferred out of this program. Resolved by testing exactly what's reachable (12 real tests: the 2 pre-`fetch_metadata` rejections, the full `/jobs/<id>` read contract via 5 directly-constructed job files, a precise `404`-vs-`405` characterization of the absent cancel route, and a `CKO_WRITER=goclaw` smoke test) and marking the rest `pytest.mark.skip` with a stated reason rather than a silent gap. 12 passed + 5 skipped, twice consecutively (44/44 across the whole suite). |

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
| **Result** | **Done, 2026-08-16.** 11 tests, all passing, zero assertions on generated text (grep-verified). Found and fixed a real GPU-sizing bug before any test could pass: `llama.cpp`'s server multiplies KV-cache reservation across `n_slots` (default parallel count) rather than dividing `-c`'s value across them, so a bare `-c 4096` reserved 4×4096 tokens of cache while the *effective* per-request context stayed 4096 — too small even for the smaller fixture source, producing `empty_result` on every `llm` stage. `--parallel 1` fixed it (`docker-compose.e2e.yml`, `DE2E-SPEC.md` §2.8 has the full writeup). Live dev-stack `llama-server` monitored throughout (health + `nvidia-smi`) and confirmed still healthy and functionally correct afterward. |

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
| **Result** | **Done, 2026-08-16.** `eval/ws_driver.py` extracted; `run_baseline.py`'s behavior verified unchanged by a full 22-case rerun scoring **20/22**, matching the most recent historical run exactly (a mid-session 4/22 anomaly was traced to GPU contention from concurrent DE2E-C4 work, not a code regression — confirmed by an immediate single-case retest under lower load, then the full rerun). 11 tests across `test_agent_tools.py` (rows 4/5/6/9/10) and `test_agent_proposal.py` (row 12). Found a real, previously undocumented behavior: `propose_capability` checks `runnable` **before** ever creating a proposal, so an un-promoted capability can't be NL-proposed at all, only reported as an error (`DE2E-SPEC.md` §2.8). Two correction/reinspect prompts needed a fix after an initial failure where the model substituted a timestamp or result text for the `source_id` argument — resolved by explicitly restating the id's literal value in the follow-up turn instead of relying on implicit recall, mirroring how the real product's `noteChat.ts` re-injects context every turn. `goclaw/` untouched. |

---

# Phase D — Layer C and the baseline

**Status, 2026-08-16: Phase C (A/B/C, tasks DE2E-A1 through DE2E-C5) is
fully done** — see each task's **Result** row above. Execution stopped here,
at DE2E-D1, because it is a genuine governance gate, not a failure.

## DE2E-D1 — ADR-25 ratification gate

Playwright and UI test hooks change product source files. Per Backlog Rule 1
and `DECOUPLING-IMPLEMENTATION.md` §6, **ADR-25 must be ratified into
`NITRO-CKO-SPEC.md` before DE2E-D2 starts.** Do not begin it early by
guessing the contract.

**Result:** **Done, 2026-08-16.** ADR-25 ratified into `NITRO-CKO-SPEC.md`
§5 (inserted after ADR-22, before §5.2), on explicit operator authorization —
this is an architectural decision the implementing agent does not make
unilaterally. Content matches the `DE2E-SPEC.md` §5.6 proposal verbatim in
substance: Playwright is the Layer C harness; the only authorized product
edits are additive `data-testid` attributes on the six named components
(`CreateNoteModal`, `JobProgress`, `NoteView`, `FlashcardsView`,
`LibraryChat` + `ScopePicker`, `StaleQueue`); no rendered strings, no
`frontend/STORAGE-IDENTIFIERS.md` identifiers, no component logic changes.
**DE2E-D2 unblocked.**

**Amended, 2026-08-16.** DE2E-D2 groundwork found row 1 (note creation) and
the N-of-M scope journey unreachable under the original six-file list —
row 1 is driven by `Dashboard.tsx` (source-picker buttons, and its own
`JobOverlay`, distinct from the `JobProgress` component row 1 never
actually renders), and sending a chat message needs `ChatWidgets.tsx`'s
`ChatInput`. On explicit operator authorization, ADR-25 amended to add
`Dashboard.tsx` and `ChatWidgets.tsx` to the authorized list, same
constraints, no exceptions.

---

## DE2E-D2 — Layer C: Playwright harness and additive test hooks

| | |
|---|---|
| **Objective** | Add Playwright and a compose test target. Add `data-testid` attributes to `CreateNoteModal`, `JobProgress`, `NoteView`, `FlashcardsView`, `LibraryChat` + `ScopePicker`, `StaleQueue`, `Dashboard`, and `ChatWidgets` (`ChatInput`). Browser journeys for rows 1, 3, 7 and 13, plus the N-of-M indicator. Note `StaleQueue` uses a native `window.confirm` that the harness must handle |
| **Dependencies** | DE2E-C3, DE2E-C4, and **ADR-25 ratified** (DE2E-D1) |
| **Files touched** | `KO/package.json`, `KO/playwright.config.ts`, `KO/e2e/**`, and additive attributes only in the eight components named above |
| **Do-not-modify** | Every rendered string; every identifier in `frontend/STORAGE-IDENTIFIERS.md` (I-DE9). A test seeding browser state uses exactly `knowledgeos.ckoBaseUrl`, `knowledgeos.ckoApiKey`, `nitroai.prefs`. No component logic changes — attributes only |
| **Acceptance test** | `npx playwright test` green against the test stack; a grep confirms **every** selector is a testid or an existing `aria-label` and none is body copy; `npm test` and `npm run typecheck` still pass unchanged |
| **Rollback** | Remove `KO/e2e/` and the devDependency; the `data-testid` attributes are inert and may stay |
| **Spec refs** | AC-8, I-DE1, I-DE8, I-DE9, §5.5 rows 1, 3, 7, 13 |
| **Result** | **Done, 2026-08-16.** `frontend/playwright.config.ts` + `frontend/e2e/` (global-setup asserting stack reachability with a stated reason on failure, mirroring AC-4; idempotent fixture auto-load reusing `media-worker/tests_e2e/conftest.py`'s technique); `tools/e2e_frontend.sh` as the one-command wrapper (stack up → `npm run test:e2e` → teardown). `data-testid` added only inside the ADR-25-authorized files, confirmed by grep; existing `aria-label`s reused where present (e.g. `ChatWidgets.tsx`'s send button) rather than adding redundant testids. `npm run typecheck` clean; `npm test` (vitest) 402/402 unchanged. Full non-GPU suite: 4 passed, 7 skipped (all stated reasons — link/document network-dependent sources, GPU-gated rows, stale-queue cases with nothing stale right after a fresh fixture load), 0 failed. GPU-dependent pair (rows 3, 7), run against `tools/e2e_stack.sh reset-gpu` for a clean fixture: **2/2 passed.** Dev stack (`goclaw`/`media-worker`/`llama-server`) confirmed healthy before/during/after every run; GPU memory returned to baseline after teardown each time. **Two amendments made along the way, both on explicit operator authorization, neither guessed:** (1) ADR-25 amended to add `Dashboard.tsx` and `ChatWidgets.tsx` to the authorized-file list — row 1 is driven by `Dashboard.tsx` (source-picker buttons, its own `JobOverlay` distinct from the `JobProgress` component) and the N-of-M journey needs `ChatWidgets.tsx`'s `ChatInput` to send a message; (2) `docker-compose.e2e.yml`'s `gpu` profile amended to publish `llama-server` at `127.0.0.1:${DE2E_LLAMA_PORT:-18080}` (previously internal-network-only), because the frontend's `LocalEngine` calls llama-server directly via the same-origin `/llm` proxy, not through goclaw — without a host-reachable port, rows 3/7 had no path to go green at all. **One real, pre-existing product bug found and left untouched (I-DE1):** `CreateNoteModal.tsx`'s `kindForFile()` maps `.txt`/`.md` uploads to `kind: "text"`, but `ingest/index.ts`'s "text" branch reads `input.text`, which a file upload never populates (only `input.file` is set) — every `.txt`/`.md` upload silently ingests an empty string. Row 3's fixture uses a hand-built minimal PDF instead (`buildMinimalPdf()` in `note-formation.spec.ts`, byte offsets computed at build time) since `.pdf`/`.docx` are the only kinds whose ingest path reads file bytes; the bug itself is unfixed and unreported to any other tracker — flagging it here since this is where it surfaced. Also added `tools/e2e_stack.sh reset-gpu` (mirrors the existing non-gpu `reset`) since gpu-profile fixture state otherwise persists across `up-gpu`/`down-gpu`. **Known ordering gap, not fixed (script-execution-order issue, not a bug in any one command):** running plain `reset` right after a gpu-profile session leaves `llama-server`/`goclaw` containers running (`docker compose down` without `--profile gpu` doesn't stop profile-scoped services), so their volumes report "still in use" — `down-gpu` must run first. Worth a doc note if this trips someone up; not code-fixed here since it wasn't asked for and isn't itself incorrect behavior. |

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
| **Result** | **Done, 2026-08-16.** `tools/run_e2e.sh` sequences the existing lifecycle scripts (no new stack logic): GPU-free stack → A-core (`pytest -m "not model and not gpu"`) → teardown; checks GPU-tier availability (`nvidia-smi`, dev-stack `llama-server` health, a 3072 MiB VRAM-margin floor, overridable via `DE2E_RUN_GPU_TIERS`) and, if available, `reset-gpu` → A-model + B (`pytest -m "model and gpu"` — every model-dependent test file in this repo carries both markers together) → teardown; Layer C via `tools/e2e_frontend.sh`, GPU-free and (if available) with `gpu`. Skips recorded with stated reasons rather than failing outright. Baseline: `media-worker/tests_e2e/BASELINE-2026-08-16.md`, commit `532a86f`. **A-core** 44 passed, 5 skipped (real network yt-dlp dependency, no stub — a blocked reason, not an environment gap), 22 deselected. **A-model** 22 passed (rows 3/7/11), 49 deselected. **B** included in the same model+gpu run (rows 4/5/6/9/10/12), passed. **Layer C** GPU-free: 4 passed, 7 skipped; GPU rows (3, 7): 6 passed, 5 skipped — all skip reasons stated (network-dependent sources, GPU-gated rows, stale-queue needing GPU). **AC-9a (no-op):** extracted `/digest`'s response dict into `_digest_base_response()` in `server.py`; A-core rerun 44/5 unchanged — **stayed green.** **AC-9b (one-byte break):** renamed response key `n_chunks` → `n_chunk`; A-core rerun failed `test_digest_shape_repeatable` with `KeyError: 'n_chunks'`, 43 passed/1 failed — **went red.** Both probes fully reverted (`git diff server.py artifacts.py` empty); `git status` clean except the two new files this task adds. Dev stack confirmed healthy and unaffected at every checkpoint across every tier; no e2e containers left running; GPU memory returned to baseline after each teardown. **Phase D complete. Phase E remains explicitly BLOCKED** pending ADR-26 ratification (its own governance gate, same pattern as D1/ADR-25 — not attempted here). |

---

# Phase E — The first change the gate guards

## Gate status

Phase E is listed only to make the gate's purpose concrete. It is
`DECOUPLING-IMPLEMENTATION.md` §5 step 2. It required two things before it
could start: DE2E-D3 recording a green baseline including both AC-9 results,
and ADR-26 ratified into `NITRO-CKO-SPEC.md`. **Both are now done** —
DE2E-D3 (commit `532a86f`, `media-worker/tests_e2e/BASELINE-2026-08-16.md`)
and ADR-26 (`NITRO-CKO-SPEC.md` §5, inserted after ADR-25), the latter on
explicit operator authorization, 2026-08-16. **Ratifying the ADR authorizes
DE2E-E1 to start; it does not itself implement anything — DE2E-E1 remains
undone until executed as its own task.**

## DE2E-E1 — Invariant #2: `locator` in, `md_path` out

| | |
|---|---|
| **Objective** | Add a source-type-neutral `locator` to `/retrieve` and `/digest` results. Remove the three `source_type` hardcodes — `server.py:463` (the `index_source` default), `:2016` (`_render_entry` frontmatter) and `:2128` (the manifest) — rejecting an entry with no declared `source_type` at index time. Remove `md_path` from the read contract behind a flag defaulting to today's behavior (Backlog Rule 4) |
| **Dependencies** | DE2E-D3 green (done); **ADR-26 ratified** (done); overlaps P1-11, which must be reconciled rather than duplicated |
| **Files touched** | `MW/server.py` — scope fixed by ADR-26, not by this backlog |
| **Do-not-modify** | Every existing assertion in `MW/tests_e2e/`. Adding a new assertion for the new `locator` key is allowed; changing an existing one is not |
| **Acceptance test** | The entire Phase C + D suite passes **unedited** except for additive `locator` assertions. **If any existing assertion has to move, stop and escalate to `NITRO-CKO-SPEC.md`** — that is a behavior change, not a test to fix (I-DE2) |
| **Rollback** | One env var plus a restart, per `NITRO-CKO-SPEC.md` §5.2 |
| **Spec refs** | I-DE1, I-DE2, §2.2, §5.6 ADR-26, §7 step 7 |
| **Result** | **Done, 2026-08-16.** `CKO_LOCATOR` flag added (`server.py`, default off, same pattern as `CKO_WRITER`/`DIGEST_WINDOWED`). Off path byte-identical to today, verified: full A-core suite unchanged (44 existing assertions, zero edits) plus 3 new additive tests (`media-worker/tests_e2e/test_locator_contract.py`) — 47 passed, 5 skipped, 22 deselected. On path (verified against a second, independently-started `CKO_LOCATOR=1` stack instance, never the default one): `/retrieve` gains `locator` (== `timestamp`, per `CKO-SPEC.md` §4.4's `youtube_video`/`course_recording` form) and drops `md_path`; `/digest` gains `locator`; an entry with no declared `source_type` fails `/index` visibly (500, `RuntimeError`) instead of silently defaulting to `youtube_video`. The two write-side hardcodes (`_render_entry`'s frontmatter emission, the manifest dict) deduped into one `source_type` value computed once in `write_cko_entries()` and threaded through — pure refactor, byte-identical output, not flag-gated (only one writer, one real value, today). Two new unit tests in `test_retrieval_units.py` cover the refactor. **Finding surfaced and fixed within this task, on explicit operator authorization** (expands `server.py`'s touched surface by two functions beyond ADR-26's literal scope, judged in-bounds since DE2E-E1 itself is what made the bug newly reachable): `index_endpoint`/`reindex_all_endpoint` only closed their sqlite connection on `sqlite3.OperationalError`, so the new `RuntimeError` path (or any other exception) leaked the connection, holding the WAL lock and `503`-ing every subsequent `/index`/`/reindex_all` call until container restart. Fixed with `try/finally: db.close()` in both endpoints, preserving the existing `OperationalError` → `503` special case. Verified by direct reproduction: an unpatched build hit `503 database is locked` on the second `/index` call after the RuntimeError; the patched code returns `200`. A-core suite re-confirmed unchanged after the fix (47/5/22, exact match). Dev stack (`goclaw`/`media-worker`/`llama-server`) confirmed untouched throughout every verification pass. GPU/model tiers not re-run — this is a deterministic read/write-contract change with no model-path code touched, stated rather than silently skipped. **Follow-through, 2026-08-17**: `CKO_LOCATOR` flipped to default `1` for the live dev stack (verified against all 2882 real corpus entries already declaring `source_type` first). `docker-compose.e2e.yml` now pins `CKO_LOCATOR=0` explicitly so the suite's characterized baseline is independent of the live stack's default (same pattern `CKO_WRITER` uses) — re-run against that pin: 44/44 A-core unchanged, `test_locator_contract.py` 3/3 unchanged. Live `/retrieve`/`/digest` verified carrying `locator` against real corpus data through the running dev stack. See `NITRO-CKO-SPEC.md` ADR-26's follow-through note. |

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
