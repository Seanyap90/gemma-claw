# DD-BACKLOG — Decide & Diagnose

**Spec:** `DD-SPEC.md` (amended 2026-10-14: `decide` is a goclaw runtime stage, ADR-DD8; 2026-10-14b: structured `grounding` field ADR-DD9, sync/async split from latency measurements)  
**Authority on overlap:** `CR-SPEC.md` (capability-registry contracts), `NITRO-CKO-SPEC.md` (I-CKO*).  
**2026-10-16 — second topic KIV:** the operator approved building DD-1 onward on K8s data while Q-1/DD-0-3 is kept in view. Topic-agnostic criteria (AC-DD2, AC-DD8) stay open; the DD-0 gate is K8s-only and provisional; calibration must be refit on both topics before thresholds are final. The product is not K8s-only (I-DD9 unchanged).  
**Operator sign-off pending:** Q-1 (second topic, KIV), ~~Q-2~~ (signed off 2026-10-18), Q-3 (decision_log retention), Q-4 (snapshot exclusion), Q-5 (thresholds).  
**Working rules:** stop-and-report before every breaking change (BC-*). UI behaviour is verified manually by the operator. WS harnesses never send `chat.abort` after a terminal event. ADR-28 boundary tests stay green after every task.

**Global do-not-modify (all phases):** the capability executor (`_execute_capability`, `_capability_worker`, `_run_stage_with_budget`), `STAGE_KINDS`, `RENDER_OPS`, `ALLOWED_SCOPES`, the ingest lock semantics for capability runs, `chunks`/BM25/dense/`facts_fts` (I-CKO7), and `effective_status()` promotion logic.

Sizes: S ≤ ½ day, M ≈ 1–2 days, L ≈ 3–5 days. These are estimates, not commitments.

---

## Phase DD-0 — Fixtures, fair baseline, second topic (the crux; nothing else starts before DD-0-6 — DD-0-3 KIV, see header)

### DD-0-1 — `eval/diagnosis/` fixture harness  (M)
**Depends on:** nothing · **Blocks:** everything

Port this session's probes into committed fixtures:
- `lab_replay.py`: the 3-turn CKA lab, with and without the state block. Run it against raw llama-server **and** through goclaw `/ws` (the `eval/routing` precedent, no-abort rule).
- `interpret.py`: intent and `has_state` questions.
- `day9_context.py`: the Day 9 `ENV: demo` passage vs. the lab's `app=myapp` state.

Each run writes `eval/runs/diagnosis/<ts>/` (gitignored) with model_id from `/props`, settings, and per-item outputs.

**Acceptance:** `python3 eval/diagnosis/run_all.py` reproduces the §4 numbers within N=3 noise on today's E4B.

### DD-0-2 — Fair baseline: generated JSON with production settings  (S)
**Depends on:** DD-0-1 · **Resolves:** HA-1

Rerun interpretation through `call_text_llm`'s exact request shape (`enable_thinking:false`, strict schema), using **the same descriptive option text** the readout uses. Then run readout with both option orders.

**Deliverable:** AC-DD1 table. **If generation reaches ≥ 5/6 at p95 < 1.5 s, record that the readout advantage is latency and probability output only, not accuracy**, and update DD-SPEC §4.

### DD-0-3 — Second-topic ingest  (S, operator-gated by Q-1)
Ingest one formal course (e.g. Python or SQL) and one non-formal lecture set chosen by the operator. Record source_ids and chunk counts.

**Acceptance:** ≥ 2 non-K8s sources, each with ≥ 30 chunks, retrievable when scoped to them.

### DD-0-4 — Labelled set  (M)
**Depends on:** DD-0-3

- Seed from the 62 persisted note-chat user messages (`chat_turns`).
- Add ≥ 20 failure-report turns per topic, marked `synthetic: true`.
- Add ≥ 20 off-topic probes for sufficiency.
- Labels per item: `intent`, `has_state`, `sufficient` (given its top-8), and `gold_misconception` (free text, for DD-4).
- Store as `eval/diagnosis/labels/*.jsonl`. Two-pass labelling: label, then re-check 20%.

**Acceptance:** AC-DD2.

### DD-0-5 — Calibration fitter  (S)
**Depends on:** DD-0-4

A script that takes per-item probabilities and fits a temperature per `(question_type, backend, model_id)`. It reports ECE before and after, the rate of answers that flip between option orders, and accuracy. The output is a JSON file loadable by DD-1-4.

### DD-0-6 — STOP-AND-REPORT: DD-0 gate
Report AC-DD1 and AC-DD2 to the operator, with a go / re-scope recommendation for DD-1 and DD-2.

---

## Phase DD-0 — Live status (2026-10-14)

Branch `dd-0-fixtures` (uncommitted). Fixtures in `eval/diagnosis/` (README there); container runner `run_in_docker.sh`.

| Task | Status | Result |
|---|---|---|
| DD-0-1 harness | **done** | `run_all.py` + lab replay arms `raw` / `ws` / `ws-r1` / `ws-r1 --evidence`; Day 9 fixture PASS (chunk 12) |
| DD-0-2 fair baseline | **done (K8s)** | Generation ≈ readout on accuracy (intent 0.931 vs 0.958; observation 0.958 vs 0.986; sufficiency 1.0 vs 1.0). Readout wins on probabilities and tail latency (gen p95 6.6–13 s from ~400-token hidden outliers vs 0.6–2.9 s). HA-1 confirmed |
| DD-0-3 second topic | **KIV (2026-10-16)** | Deferred by the operator; DD-1+ proceeds on K8s. Re-enter before DD-4-5 (AC-DD8) and before thresholds are finalised. Prefer a non-infra topic |
| DD-0-4 labels | **K8s part drafted** | 92 items (52 real, 20 synthetic failures, 4 lab, 20 off-topic); `claude-draft`, needs the operator's review pass; the sufficiency probes are too easy (add near-miss in-domain gaps) |
| DD-0-5 calibrator | **done** | `calibration.json`; intent ECE-CV 0.098 and real-message flip 0.135 (marginal vs AC-DD3); with abstain at p > 0.8 intent keeps 88% at 95.2% accuracy, 0 flips |
| Lab replay | **done** | Note-chat path (goclaw + R1) 0/3 → **3/3 with an evidence block**; raw model 3/3 with state; goclaw without R1 refuses (VideoAgent) |
| DD-0-6 gate | **re-reported 2026-10-16, K8s-only / provisional** | Rerun `eval/runs/diagnosis/20261015T162334Z-all` on the reworked labels (114 items: sufficiency checked against real passages, +14 near-miss, +10 `check`, 5 off-topic intents fixed, real-98 → no observation, real-34/82 dropped). Readout vs generation: intent 0.936 vs 0.883 (flip 12.8%, ECE-CV 0.100; real 14% / 0.129); has_observation 1.0 vs 0.979; sufficiency 0.957 vs 0.957 (ECE-CV 0.086). **Both sufficiency misses are confident (p = 1.00) "covered topic, missing specifics" items** (real-92 probes, near-5 HPA formula); 8/10 near-misses are correct. Abstaining at p ≤ 0.8 keeps 81/94 intent at 0.938 with 0 flips; it does not catch the sufficiency misses. `check` is weak (7/10 synthetic). AC-DD2 open (KIV). Operator approved DD-1 onward |

---

## Phase DD-1 — `decide` core (substrate)

**Live status (2026-10-16): DD-1-1..DD-1-6 LIVE** (operator approved DD-1-5/DD-1-6 and "intent uncalibrated").
- `media-worker/decide.py` (+ `test_decide_units.py`, 33 tests; in the image, Dockerfile COPYs added); ADR-28 boundary test extended to `decide.py`, `systemone_endpoint`, `_current_model_id` (green).
- **DD-1-5 migrated** (backup `.backups/artifacts.db.pre-dd1-5-20261015T173721.bak`; rehearsed on a copy first: row counts identical, idempotent): `decision_log`, `decision_calibrations`, nullable `model_id` on `capability_runs`/`capability_promotions` (never backfilled). Runs are stamped in the route handler (`artifacts.create_run(model_id=)`), not the executor; promotions copy the evidence run's model. Live runs since restart carry `gemma-4-E4B-it-Q4_K_M.gguf`. Q-3: kept indefinitely; Q-4: excluded from the snapshot by construction (explicit table list).
- **Calibrations seeded** with the worst-split rule (stored ECE = max ECE-CV over all/real/synthetic): has_observation calibrated (0.002); **intent uncalibrated (0.129)**; **sufficiency uncalibrated (0.157, real n=12)** — both may only OR-widen (ADR-DD7).
- **DD-1-6 `POST /v1/systemone` live**: API key, ≤ 8 questions, ≤ 64k-char state, every question logged (tests tagged `caller=dd1-smoke|dd1-loadcheck`, 206 rows). No production caller until DD-2.
- **Load check findings (changed the design, see DD-SPEC ADR-DD2 amendment 2026-10-16):**
  1. No admission control → 8 concurrent requests interleave and ALL miss the 5 s budget. Fixed with a 1-permit semaphore (`slot_gate`): 8 concurrent now all answer (0.3–3.7 s, FIFO); beyond that, fast `budget` abstains that never reach llama.
  2. **A request pinned (`id_slot`) to a slot that is generating a chat cut that chat short** (4/6 chats ended at 10–190 of 300 tokens, `finish_reason=stop`; 0/6 alone). llama-server puts unpinned chat on the most similar cached slot, i.e. the decide slot in DD-2. → **default is now unpinned** (`DECIDE_SLOT=-1`): 6/6 chats complete, 18/18 decisions answer; cache reuse mostly kept (1.29 s → 0.76 s follow-up vs 0.55 s pinned). Pinning remains opt-in with a `/slots` busy check.
  3. Stress (20 concurrent for 5 s): chat −40% tok/s, chats complete, 5–6/20 answer. Realistic turn (1 sync intent + 1 async 1.8k-token sufficiency): chat tok/s −6%, intent 0.5 s, **but the async prefill costs ~1.1 s of chat time** — +1.1 s TTFT if started with the chat, or a ~1.2 s mid-stream stall if started at the first token. **Input for DD-2-3** (AC-DD6's ≤ 0.8 s added TTFT cannot hold with a ~1.8k-token async state on this GPU; options: shorter sufficiency state, run it after `done`, or accept the stall).
  4. Budget overrun: route p95 5.1–5.7 s under stress (in-flight call + Flask overhead); goclaw's own 1.5 s `budget_ms` bounds the turn anyway.
  5. Unexplained once: a forced chat on slot 3 stalled at 11 tokens for 120 s with ~34k task ids churned and a prompt-cache eviction flood; not reproducible in 3 clean reruns. Watch llama-server logs for `making room for prompt cache entry` floods.
- **Next: DD-1-8 STOP-AND-REPORT** (AC-DD3: flip ✓ 12.8%; ECE ✓ has_observation, ✗ intent/sufficiency on real; latency ✓ short state 0.6 s, ✗ long state p95 2.76 s vs 2.5 s; logs on 100% ✓; `unavailable` < 5 s with llama down ✓; AC-DD11 ✓).

**Gate invariants:** I-DD1, I-DD2, I-DD6 · **New files:** `media-worker/decide.py`, `media-worker/test_decide_units.py`

### DD-1-1 — Contract and types  (S)
Request/response dataclasses for Choice / Noul / Score (DD-SPEC ADR-DD1). Option limit 20 in v1. Labels are A–T. Each response field is documented. The Jev wire format is **only modelled on, not claimed compatible** (unverified).

### DD-1-2 — `logprob_readout` backend  (M)
**Depends on:** DD-1-1
- `/apply-template` with `chat_template_kwargs.enable_thinking=false`, then `/completion` with `n_predict:1, n_probs:20, temperature:0, cache_prompt:true, id_slot:<DECIDE_SLOT>` (default: the last slot; measured: pinned first call 1.27 s vs 2.30 s unpinned on a 1.8k-token state).
- **Prefix discipline:** state first, question and options last. Questions over the same state run **sequentially on the pinned slot** (each follow-up measured at 0.17 s); never concurrently across slots (6 concurrent measured at 1.5–1.7 s).
- Sum the probability mass over the bare and leading-space variants of each label.
- **Fail closed** when mass on the option labels is < 0.9 → `abstained:true, reason:"off_option_mass"`.
- Permutation averaging (forward + reversed order) for Choice and Noul.
- Score = expected value over ordinal labels.

**Tests:** unit tests with a stubbed llama response (both token variants, low mass, reversed order).

### DD-1-3 — `constrained_enum` fallback backend  (S)
Via `call_text_llm`, with a strict enum schema. `probabilities:null, calibrated:false`. Used when readout is unavailable (e.g. a future non-llama.cpp backend).

### DD-1-4 — Calibration store  (S)
**Depends on:** DD-0-5

Table `decision_calibrations(question_type, backend, model_id, temperature, ece, fitted_at)` in artifacts.db (additive). Apply the temperature at response time; set `calibrated` = (row exists and its ECE ≤ 0.10).

### DD-1-5 — `decision_log` table + model identity  (S) — **BC-6, BC-7: stop-and-report before migrating**
- `decision_log` (append-only; fields per I-DD1).
- `model_id` read from llama-server `/props` and cached with a 60 s TTL.
- `ADDED_COLUMNS`: `capability_runs.model_id`, `capability_promotions.model_id` (nullable). The executor writes `model_id` on run creation.
- `effective_status` stays unchanged.

**Tests:** migration round-trip (the existing `test_artifacts_roundtrip.py` pattern).

### DD-1-6 — `POST /v1/systemone` synchronous route  (S) — **BC-2: stop-and-report (ADR-DD2 amends the P5-3 rationale)**
- Runs in the request thread, **not** through `_capability_run_queue`, **no** ingest flock.
- 5 s hard budget, then `unavailable`.
- Requires the API key, like the other routes.
- Add the substrate function name to `test_substrate_boundary_units.py`'s guarded set.

**Load check:** run 20 decisions concurrently with a streaming chat generation and record decision p95, chat tokens/s (the ADR-DD2 signal; baseline measured −10%), and chat time to first token with the decision slot pinned (G-BC6).

### DD-1-7 — ~~Frontend client~~ → removed (2026-10-14)
The frontend no longer calls `decide` for chat (ADR-DD8). Only `/review` grading (DD-5-3) calls the route from the browser, and it adds its own thin wrapper there.

### DD-1-8 — STOP-AND-REPORT: verify AC-DD3, AC-DD11

**Reported 2026-10-17 (K8s-only, provisional); operator: proceed to DD-2.**

| AC-DD3 part | Result | Verdict |
|---|---|---|
| Order flip ≤ 15% | intent 12.8% (real 14%); has_observation 0%; sufficiency 0% | pass |
| ECE ≤ 0.10 after temperature fit | has_observation 0.002 ✓; intent 0.100 all / **0.129 real**; sufficiency 0.086 all / **0.157 real (n=12)** | **partial** — intent & sufficiency stored uncalibrated (worst-split rule) → OR-only per ADR-DD7 |
| p95 2-order Noul ≤ 0.6 s on ≤ 400-token state | intent 0.60 s, has_observation 0.51 s (eval harness, pinned) | pass (at the limit) |
| p95 ≤ 2.5 s on ≤ 2k-token state | sufficiency 2.76 s (eval, pinned); unpinned route measures ~1.3 s per long-state noul at low load | **fail on the eval run**; recheck under DD-2 traffic |
| Logs on 100% of calls (I-DD1) | one decision_log row per question incl. invalid/budget/unavailable (unit-tested; live rows present) | pass |
| `unavailable` within 5 s with llama-server stopped | < 0.1 s with llama-server unreachable (tested via an unreachable URL, not by stopping the live server) | pass |
| AC-DD11 | ADR-28 boundary tests green (extended to decide.py + the route); kill switch = route unused until DD-2's per-agent `decide.enabled` (default false) | pass |

Not topic-agnostic evidence (I-DD9): every number above is K8s data only.

---

## Phase DD-2 — goclaw decide stage, hook H1 (substrate, additive) — revised 2026-10-14

**Gate invariants:** I-DD2, I-DD5, I-DD6, I-DD11 · **Do-not-modify:** `r1GroundedQuestion`, the claim_verify chain, agent tool allowlists, existing WS event shapes · **New:** `goclaw/vendor/goclaw/internal/decide/`

**Live status (2026-10-17):** DD-2-1 and DD-2-2 **built, inert** (nothing calls the stage; the live goclaw binary is unchanged). `internal/decide` (client, `Stage.RunSync` / `StartAsync` / `Await`, questions batched per state so they share a prefix, providers in parallel, every failure → empty result) + `internal/config` `DecideConfig` (an invalid block disables the stage with a warning instead of failing config load). `go vet` clean; `go test ./internal/decide ./internal/config` green (stub server: timeout, 5xx, partial results, provider join, async grace drop, cancel). Full suite: only `internal/agent TestAssembleSystemPromptDefault` fails, and it **fails identically on HEAD** (pre-existing; the default prompt lists `web_fetch`). Async decisions are bound to the turn's ctx (an aborted turn cancels them).

**DD-2-3 built 2026-10-18, not deployed** (operator chose **option A**: async questions start at the first answer token). `Runtime.Decide` + `Runtime.Grounding`; H1 runs once per user message before the loop; evidence block appended after Cortex; `EventDecision` emitted after the sync questions and, if ready within `async_grace_ms`, before `EventDone`; a late async request is cancelled when the run ends. Gateway: the WS loop now skips event types it doesn't render instead of sending `result: null` (guard for `EventDecision` until DD-2-5). Tests (`internal/agent/decide_hook_test.go`, 3× stable): golden request byte-identical with stage-without-grounding / grounding-without-stage / stage-on-but-media-worker-failing (I-DD5); sync once per message across a 3-iteration tool loop, evidence in every iteration (I-DD11); event order decision → text → decision → done; `done` within grace of the last token with a 2 s async (late result dropped and cancelled); no token → no async. Inert in production: nothing sets `Grounding` until DD-2-4. **Next: DD-2-4 (G-BC5) + DD-2-5 (G-BC2) — stop-and-report; propose shipping them together.**

**DD-2-3 + DD-2-4 + DD-2-5 DEPLOYED 2026-10-18** (operator approved; goclaw rebuilt + restarted 06:22 UTC).
- goclaw: `chatSendParams.Grounding *decide.Grounding` → `Runtime.Grounding`; `Runtime.Decide = decide.NewStage(agent.Decide, MEDIA_URL, key)` (nil unless the agent enables decide); `EventDecision` → `{type:"decision", decisions:[...]}`; the WS loop never sends a null result. Tests: `internal/gateway/decide_ws_test.go` over a real `/ws` (decision → text → decision → done with grounding; no grounding → unchanged and 0 media-worker calls; grounding with decide off/nil → ignored; payload with 8×4 KB passages ≪ 1 MB read limit), 3× stable; full suite green except the pre-existing `TestAssembleSystemPromptDefault`.
- frontend: `EnginePrefs.decideStageEnabled` (default **false**, localStorage like the other kill switches; no Settings UI); `ChatSendParams.grounding` / `ChatGrounding`; `ChatEvent` `decision` + `Decision`; `runGroundedChat` sends grounding (un-suffixed conversation key, scope note/corpus/scope, question, passages trimmed to source_id/chunk_index/text) only when the pref is on, and collects decisions into `NoteChatResult.decisions` (nothing reads them until DD-2-6). 4 new vitest cases; 441/441 pass; tsc clean.
- Compatibility verified live: new-style `chat.send` with `grounding` against the OLD binary → normal turn, no error; same against the NEW binary with no agent enabling decide → normal turn, 0 decision events, 0 `caller=goclaw` decision_log rows.
- `eval/` WS drivers (`ws_driver.py`, `lab_replay.py`, `oracle/compare_answer.py`, `routing/*`) branch on known types only, so they already tolerate `decision`; sending `grounding` from the lab replay is deferred to when DD-2-7 enables the stage.
- **Next: DD-2-6 (BC-5, visible behaviour) and DD-2-7 (enable on the learner agent) — stop-and-report.**

**DD-2-6 + DD-2-7 LIVE 2026-10-18** (operator approved). Frontend changes are served by the running vite dev server; **inert per browser until `decideStageEnabled` is set**.
- DD-2-6 (`noteChat.ts`): troubleshooting blend = regex **OR** `intent == diagnose`; when not blending, general_reference also runs if P(sufficient=yes) < τ = 0.3 (`SUFFICIENCY_TAU`; reads `yes`, or `true` for a noul form). Abstained / missing decisions → today's behaviour. Blend wins over general_reference when both fire (the blend already includes general knowledge; avoids a second serial capability run). Kill switches `troubleshootingDecideEnabled`, `sufficiencyDecideEnabled` (default on; the master switch `decideStageEnabled` defaults off). 6 new vitest cases; 447/447 green; tsc clean (448 after the chit-chat fix).
- DD-2-7 (`goclaw/goclaw.json5`, hot-reloaded 06:30 UTC, backup in the session scratchpad): default agent `decide.enabled: true`; sync `intent` (state question), async `sufficient` as a yes/no **choice** (state passages) — wording/options/state forms byte-identical to `eval/diagnosis/questions.py` (asserted), so the fitted temperatures apply as measured. Operator agent untouched. has_state deferred to DD-3 parsers.
- Live end-to-end over `/ws` with grounding: "service account" → concept 0.98 / P(yes) 0.96 (no add-on); "wget to NodePort returns nothing" → **diagnose 0.999** (blend; regex would miss) / P(yes) 0.40; HPA formula → concept/howto 0.50/0.50, P(yes) 0.86 (**the known confident sufficiency miss**); "banana bread" → howto, **P(yes) 0.004** (general_reference). Sync intent decision 0.74–1.12 s (**AC-DD6's ≤ 0.8 s added TTFT: borderline/over**); async sufficiency 1.6–3.0 s, always in before `done`. A/B TTFT (n=8 each, stage off vs on): 21.9 s vs 23.9 s mean, but baseline spread is 11.6–26.7 s (model tool calls + generation), so the A/B cannot resolve ~1 s.
- **Fix 2026-10-18 (operator-approved):** chit-chat false trigger — "hi" / "thanks" scored P(yes) 0.13/0.20 and ran general_reference. `decidedInsufficient` now returns false when intent (non-abstained) is `other`. +1 vitest case.
- Operator manual test so far (2026-10-18): 4/4 correct — note "2 of 3 pods" → blend (new); note maxSurge → general_reference (new); library combined failures → blend only (both fired, blend wins); library IPVS → general_reference (new). Seen, not DD-caused: `synthesize_with_knowledge` suggested `kubeadm reset` for restarting pods (prompt pulls unrelated setup passages; destructive advice); claim_verify shows "1 unsupported" on an honest "not covered" answer.
- **Next: DD-2-8 STOP-AND-REPORT** — needs the operator's manual note-chat + library-chat test with the pref on.

### DD-2-1 — `internal/decide` package  (M)
A Go client for media-worker `/v1/systemone` (reusing the BaseURL/APIKey pattern of `capability_request.go`).
- Questions are data loaded from per-agent config. Sync questions are issued in order (shared prefix on the pinned slot), hard `budget_ms` (default 1,500). Async questions run in a goroutine (see DD-2-3).
- Returns `{decisions[], evidence_block}`. Any error → empty result, never an error event.

**Tests:** a stub server for timeout, 5xx, and partial results.

### DD-2-2 — Per-agent config  (S)
Add `agents.<id>.decide = {enabled, sync_questions[], async_questions[], context_providers[], budget_ms, async_grace_ms}` to `goclaw.json5` and the config loader. Default `enabled:false` for every agent.

### DD-2-3 — H1 hook in `Runtime.Run`  (M) — **G-BC1: stop-and-report**
Before the `for turn` loop, and only when `Runtime.Grounding != nil`:
- **sync:** intent over `grounding.question`, plus the context provider called in parallel. The cached evidence block is appended to `systemPrompt` inside the loop, after the Cortex injection (I-DD11).
- **async:** start a goroutine for the sufficiency Noul over `grounding.passages`. Emit its `decision` event before `EventDone`. If it isn't ready, wait at most `async_grace_ms`, then drop it (the frontend falls back to `length===0`).

**Tests:**
- Go golden: decide disabled or no `grounding` → the `ChatRequest` is byte-identical to today (I-DD5).
- A tool-loop run calls the stage exactly once.
- The async decision never delays `done` by more than `async_grace_ms`.

### DD-2-4 — Structured `grounding` field on `chat.send` (ADR-DD9)  (S) — **G-BC5: stop-and-report**
- **Frontend:** `goclawClient.chatSend({text, sessionKey, grounding?})`. `runGroundedChat` and the note, corpus and scope callers pass `{conversationKey: <the un-suffixed sessionKey>, scope, question, passages}`, only when a learner pref `decideStageEnabled` is on.
- **goclaw:** `chatSendParams.Grounding *GroundingParams` (`json:"grounding,omitempty"`) → `Runtime.Grounding`.
- The R1 text envelope is unchanged.

**Tests:** old frontend → new goclaw (no field: stage no-op); new frontend → old goclaw (field ignored; verify with the current binary); payload size well under the 1 MB read limit (`websocket.go:157`).

### DD-2-5 — `decision` WS event  (S) — **G-BC2: stop-and-report**
`EventDecision` → `gateway/websocket.go` → `{type:"decision", decisions:[...]}`. Add it to the `ChatEvent` union in `goclawClient.ts`. Update the `eval/` WS drivers to tolerate it, and to send `grounding` in DD-0 fixtures that exercise the stage.

### DD-2-6 — Frontend consumes decisions  (S) — **BC-5: stop-and-report (visible behaviour change in library chat)**
In `noteChat.ts` (note, corpus and scope variants):
- troubleshooting = regex **OR** the decision's `intent == diagnose`;
- run general_reference if `length===0` **OR** P(sufficient) < τ (0.3 while uncalibrated, I-DD3).

No decision event → exactly today's behaviour. Kill switches: `troubleshootingDecideEnabled`, `sufficiencyDecideEnabled`.

### DD-2-7 — Enable for the learner agent  (S)
Turn on `decide.enabled` for the default agent with the intent, has_state and sufficiency questions. The operator agent stays off.

### DD-2-8 — STOP-AND-REPORT: verify AC-DD4, AC-DD5 via goclaw `/ws` (labelled set + operator manual note/library chat test); added time to first token p95 ≤ 0.8 s on ordinary turns; async decision arrives before `done` on ≥ 95%; chat tokens/s under decisions (ADR-DD2 signal)

**Reported 2026-10-18 (K8s-only, provisional).**

| Criterion | Result | Verdict |
|---|---|---|
| AC-DD4 troubleshooting recall ≥ 0.9 on labelled failure turns (incl. "returns nothing"/"got nothing!") | regex alone **0.64** → regex OR intent **1.00** (n=28; lab T2/T3/T3+state all caught) | **pass** |
| AC-DD4 added false triggers ≤ 10% on non-failure turns | **0.000** on the labelled set (n=66); live: one redundant trigger ("deleted a pod, it came back") → fixed by the P(yes) ≥ 0.9 skip below | **pass** |
| AC-DD5 off-topic probes fire ≥ 90% | **1.00** (n=20, temperature applied as live) | **pass** |
| AC-DD5 covered questions fire ≤ 10% | **0.00** (n=15) | **pass** |
| Near-misses (not an AC; the real risk) | 8/10 fire; HPA-formula and real-92 (probes) stay confident "yes" | known gap |
| Added TTFT p95 ≤ 0.8 s on ordinary turns | sync intent live n=21: p50 0.64 s, **p95 1.05 s**, max 1.09 s | **fail (marginal)** — intent prefill on a cold slot; candidate fix: shorter intent options or skip intent when the regex already fires |
| Async decision before `done` ≥ 95% | 21/21 live sufficiency decisions logged, 0 abstained/late | pass |
| Chat tok/s under decisions (ADR-DD2 signal) | realistic turn −6% (DD-1 load check) | pass |
| Operator manual test (note + library chat) | **9/9 turns behaved as specified**: note "2 of 3 pods" → blend (new); note maxSurge → GR (new); library combined failures → blend only; IPVS → GR (new); `hi` → nothing (after the chit-chat fix); banana bread → GR (new); service account → nothing; "deleted a pod" → blend (redundant, now skipped); Day-8 NodePort check → GR, which also corrected the grounded answer's misquoted range "30001-31767" that claim_verify flagged | pass |

Fixes made during the gate (operator-approved, frontend only, 450/450 vitest, tsc clean):
1. Chit-chat: `intent=other` never triggers the sufficiency fallback.
2. Blend tweak: the intent trigger adds the blend only when P(sufficient=yes) < 0.9 (`SUFFICIENT_ENOUGH`); the regex rule is untouched (ADR-DD7).
3. claim_verify is skipped on chit-chat (`intent=other`; kill switch `chitChatSkipClaimVerifyEnabled`).

Not topic-agnostic evidence (I-DD9): K8s only.

### Follow-ups found during DD-2-8 (not DD-caused; separate items)
- **FU-1 Add-on cards are lost on reload.** Note chat keeps claim-verification / general-reference / blend cards in component state only (`components/Assistant.tsx:62-70`); `ChatTurn` persists role/content/at. Persisting them changes the chat_turns raw_json and the snapshot → its own stop-and-report.
- **FU-2 `synthesize_with_knowledge` gave destructive advice** (`kubeadm reset` for restarting pods): its prompt pulls an unrelated cluster-setup passage into "From your notes". DD-2 makes the blend fire more often, so this matters more now.
- **FU-3 claim_verify warns on honest "not covered" answers** (IPVS turn: "1 unsupported" whose own text agrees with the answer). Consider exempting meta-statements about passage coverage.

---

## Phase DD-3 — Attempt interpretation as goclaw's H1 context provider — revised 2026-10-14

**Gate invariants:** I-DD4, I-DD5, I-DD6 · **Requires:** Q-2 sign-off · **New vertical:** `media-worker/capabilities/diagnosis/` (backend only; the frontend `lib/diagnosis/` is only needed for DD-5's card capture)

**Live status (2026-10-18): DD-3-1, DD-3-3 (code), DD-3-4, DD-3-5 (logic + blueprint) BUILT, NOT WIRED** (Q-2 signed off). `media-worker/capabilities/diagnosis/` (`parse.py`, `checks.py`, `interpret.py`, `episodes.py`, `routes.py`, `__init__.py`) + `test_diagnosis_units.py` (27 tests, K8s lab + Python traceback + docker-compose/Django fixtures; green in the image). Not imported by `server.py`, no table created, goclaw config unchanged.
- Generic checks (topic-free, I-DD4): `same_value_other_key` (file pairs V with key K, observed output pairs V with another key -- the lab's `ENV: myapp` vs `app=myapp`), `copied_from_example` (pair in the file appears in exactly one course source -- written OR spoken in a transcript, "ENV equal to demo" -- and not in observed output), error/traceback echo, and "ask for the observable state" when a file/commands came without output. Cross-referenced pairs: nested (depth ≥ 2) or key seen in output; fixed schema fields are skipped.
- On the lab fixtures the generated block reproduces DD-0's two GENERIC findings automatically (key mismatch with state; copied `ENV: demo` traced to Day 9 chunk 12), across turns too (file in T3, output in the next turn). The pack-only line (computed fix `app: myapp`) is DD-6.
- Noise over all 114 labelled messages (real corpus retrieval): 103 empty (nothing injected), 5 verbatim error echoes, 4 lab findings, 1 ask-for-state, **1 noise** (`image: nginx` caution on chk-3, retrieval returned one source). Max 2 ms.
- Episodes reused only within 2 h (`EPISODE_TTL_S`), so a later unrelated question never inherits stale evidence.
- **AC-DD6 pre-deploy replay** (`eval/runs/diagnosis/20261018T100125Z-lab_replay-ws-r1-evidence-generated`, note-chat path goclaw+R1, GENERATED block appended to the user text every turn, n=3, manually graded): with state, T3 **3/3 committed correct diagnosis** (selector key `ENV` vs pod label `app=myapp` → no endpoints) — DD-0's same path without evidence was 0/3 — so AC-DD6's no-pack target ("names the selector-label concept 3/3") is met; without state, **9/9 T2/T3 turns ask the learner to paste output** instead of guessing; **0 refusals** (one keyword hit was "videoagent" inside a frame URL) → G-HA5 identity amendment NOT needed; the T1 copied-from-example caution was ignored 0/6 (pre-flight is AC-DD10/pack territory). Caveat: production injects into the system prompt, not the user text — re-verify live after wiring.
- **Q-7 simulated 2026-10-18** (real claim_verify, 3 correct lab answers + 1 adversarial wrong answer): unsupported claims on the correct answers — B passages only **35/47 (74%)**; A +evidence block 17/47 (36%); A′ +evidence +learner message 5/72 (7%, two runs); **A″ +learner message only 4/39 (10%)**; the wrong answer stayed **5/5 unsupported** under every option (no rubber-stamping). Operator chose **A″**, gated on intent = `diagnose` (a self-check never gets its own assumption confirmed). claim_verify itself is noisy (claim counts vary run to run; it garbles text).
- **DEPLOYED 2026-10-18/19** (operator approved): backup `.backups/artifacts.db.pre-dd3-20261018T155749.bak`, migration rehearsed on a copy (row counts identical, idempotent, snapshot unchanged); `diagnosis_episodes` in `artifacts.SCHEMA` (DDL equality asserted against the vertical); `server.py` registers `capabilities.diagnosis` like `capabilities.learning`; boundary test extended (substrate functions and `decide.py` never name the vertical's module/route/table — it caught a stale `decide.py` docstring); Dockerfile ships `test_diagnosis_units.py`. media-worker rebuilt (healthy in 18 s); live route smoke: lab → both findings in 12 ms, plain → empty, 401/400 on bad auth/body. `goclaw.json5` learner agent `context_providers: ["http://media-worker:9000/diagnosis/interpret"]` (hot-reloaded). Frontend Q-7 A″: `verificationPassages()` adds the learner's message as passage `learner-message` on `diagnose` turns (kill switch `verifyAgainstLearnerMessageEnabled`); 451/451 vitest, tsc clean.
- **Live re-verification 2026-10-19** (`eval/runs/diagnosis/20261018T160348Z-lab_replay-ws-r1-grounding`; goclaw calls the provider itself — 20/20 calls 200, findings stored per conversation — evidence in the SYSTEM prompt): with state **2/3** committed correct diagnoses (1 hedged behind generic steps + Kind caveats) vs **3/3** when the same block was in the user message pre-deploy; without state **0/9** turns ask for output (vs **9/9**), one Kind-cluster blame returned; 0 refusals. **AC-DD6 no-pack 3/3 NOT met live.** Cause: placement — the R1 envelope (strict "passages only") sits in the user message next to the question; the long system prompt (identity/tools/skills/Cortex) is weighted less by E4B. Proposed (pending operator): append the evidence block to the CURRENT USER MESSAGE of the model request (not the persisted session), an ADR-DD3 placement amendment; I-DD5 golden stays (empty block → byte-identical).
- **Placement fix APPLIED 2026-10-19** (operator approved): `runtime.go` `appendToCurrentUserMessage` adds the block to the user message that started the run (tool results / older turns skipped; `msgs` is rebuilt from the session each iteration, so nothing is persisted). Tests: evidence on the current user message only, never in the system prompt, never in session history, exactly one copy per request across a tool loop; golden I-DD5 unchanged; full suite green except the pre-existing `TestAssembleSystemPromptDefault`. goclaw rebuilt 16:24 UTC.
- **Live re-verification #2** (`eval/runs/diagnosis/20261018T162454Z-lab_replay-ws-r1-grounding`, manually graded): with state **3/3 committed correct diagnoses** (selector `ENV: myapp` vs pod labels `app=myapp` → endpoints `<none>`); without state **9/9** turns ask for output (2/3 T3 answers still mention Kind port mapping as a possible cause, but ask rather than commit); 0 refusals. **AC-DD6 no-pack target met live.** Next: operator manual test in note chat.
- **Operator test 2026-10-19 (own init-container Pod, note 45fd508e):** the YAML turn worked as designed (2 files parsed, no output → evidence asked for state → answer explained Init:0/2 and asked for `get pods`/`describe`). Two gaps found and FIXED (operator-approved):
  1. *Prompt-less pasted output* (`kubectl describe` pasted without `$ `) produced nothing. Parser now recognises value-aligned `Key:   value` blocks, colon-aligned key runs (systemctl), column tables incl. 2-line all-caps-header tables, section headers and indented continuations; a bare command line just above becomes the command. New `status_lines` finding quotes Status/State/Reason/Ready/Active/... with their section (`init-myservice > State: Running`; `web-0 > STATUS: CrashLoopBackOff`) — generic CLI conventions, no topic knowledge. Error lines already quoted as status are not repeated. 33 tests (describe, systemctl, short table, YAML-not-output); noise over 114 labels: 102 empty, the only new block is syn-1 (correct). media-worker redeployed.
  2. *"Here are my YAML files" read as intent `check`* → claim_verify lacked the learner's message → "5 unsupported". Frontend `hasPastedMaterial()` (≥ 3 pasted-looking lines) now also adds the learner message, whatever the intent; a one-line self-check still never counts. 452 vitest, tsc clean.
- **Regression replay after the fixes** (`20261018T185004Z-lab_replay-ws-r1-grounding`): with state 3/3 name the selector/label mismatch (keyword: fix 3/3, key 3/3); without state 6/9 turns ask for output. The evidence for those turns is byte-identical to the previous run (verified), so the 9/9 → 6/9 drop is sampling variance: in the misses E4B leans on the Day 9 Kind port-mapping passages (DD-0's context dominance). **Pooled over both live runs since the placement fix: with state 6/6; ask-for-state 15/18 (83%).**
- **Operator retest on the phone 2026-10-24 (Day 19 ConfigMap scenario) did NOT exercise DD:** 0 `/v1/systemone` / `/diagnosis/interpret` calls — the opt-in pref lived only in the desktop browser. Useful as a no-DD baseline: turn 2 answered "I do not have information … why your pod is failing" despite `couldn't find key DATABASE_HOST`.
- **Operator decision 2026-10-24: ON FOR EVERY BROWSER** (I-DD10 override, see DD-SPEC). Frontend always sends grounding unless `decideStageDisabled` (new, default false) is set; the old opt-in key is ignored so previously saved `false` values can't keep it off. Global kill switch = `decide.enabled` in goclaw.json5. Decision ids/option keys now named constants (`DECISION` in noteChat.ts) with a contract test (`noteChatContract.test.ts`) asserting goclaw.json5's learner agent still defines them. Frontend ADR-28 boundary already guarded by `lib/learning/boundary.test.ts`. 456 vitest, tsc clean.

### DD-3-1 — Generic artifact parsers (Python)  (M)
`capabilities/diagnosis/parse.py`. Detects:
- fenced and unfenced YAML/JSON;
- shell transcripts (`user@host:path[#$]`, `$ `);
- command output blocks;
- error lines and tracebacks (Python, Java, Go, `error:`);
- code blocks with a language guess.

Output: `{artifacts[], commands[], outputs[], errors[], kv_pairs[]}`. **No topic knowledge.**

**Tests:** fixture messages from ≥ 2 topics, including the three CKA turns and a Python traceback.

### DD-3-2 — ~~Frontend `groundingContextRegistry`~~ → removed
Superseded by goclaw H1 (ADR-DD3 revised).

### DD-3-3 — Episode store  (M) — **BC-7: stop-and-report**
`diagnosis_episodes(id, conversation_key, note_id NULL, created_at, updated_at, raw_json)` in artifacts.db, keyed by **`grounding.conversationKey`**. Not goclaw's session key, which is per turn (`noteChat.ts:187`). It holds parsed attempts, observed state, findings and decision ids. Routes in `capabilities/diagnosis/routes.py`. Excluded from the browser snapshot (Q-4).

### DD-3-4 — Copied-from-example check (generic)  (S)
Pure function: identifiers in the learner's artifact ∩ those in example passages, minus those seen in observed state → `findings[{kind:"copied_from_example", token, passage_ref}]`.

**Tests:** the Day 9 case flags `ENV`/`demo`; a non-K8s fixture flags a copied name.

### DD-3-5 — `POST /diagnosis/interpret` context provider  (M) — **G-BC3**
- **Input:** `{grounding, user_text}`. Recent turns come from the `Recent conversation:` prefix of `user_text`.
- **Steps:** parse → generic checks → load and update the episode → (DD-4) catalogue Choice → (DD-6) packs.
- **Output:** `{evidence_block (≤ 1,500 tokens, 60/40 middle-out truncation), findings[]}`.
- **Evidence block content:** a fixed header ("Verified evidence from the learner's own attempt (computed, not retrieved). You may cite and state it." — G-HA3, which overrides the R1 'not in passages' rule for this block only), the findings, a "no state shown → ask for the observable state" line when has_state=no, and the prior finding from the episode.
- Returns quickly with an empty result when no artifact is detected; `has_state` is decided by the parsers, not a model. Its own time budget (1,200 ms) is less than goclaw's `budget_ms`.

### DD-3-6 — Register the provider on the learner agent  (S)
Add `context_providers: ["<media-worker>/diagnosis/interpret"]`. H1 calls the provider **in parallel with** the intent decision on every grounded turn; the provider returns empty in milliseconds when there's no artifact (cheaper than serializing intent → provider).

### DD-3-7 — STOP-AND-REPORT: verify AC-DD6 through goclaw `/ws` (fixtures + operator manual trace A in note chat and library chat; media-worker-down test)

---

## Phase DD-4 — Ingest tags + retrieval-defined catalogue

**Gate invariants:** I-DD7, I-DD9

### DD-4-1 — `chunk_tags` sidecar  (S) — **BC-7**
Table `chunk_tags(source_id, content_type, chunk_index, role, role_p, context_bound_p, failure_statement NULL, model_id, tagger_version, tagged_at)` in retrieval.db. Keyed by the stable chunk key (I-CKO2), **never** `chunks.id`.

### DD-4-2 — Post-index tagging step  (M)
After `index_source`, for each new chunk: Choice (role) + Noul (example_context_bound) via the `decide` core, in-process. Generate a failure statement (via `call_text_llm`) only for `common_mistake ∪ troubleshooting`.

The step degrades to "untagged" on any failure and never fails the ingest.

**Measure:** the added wall-clock per video (AC-DD7).

### DD-4-3 — Backfill job  (S)
An explicit, resumable job under the ingest lock (the `backfill.py` precedent). Estimated ~1.2 h tagging + 25–50 min statements for 3,090 chunks. Progress is reported per source.

### DD-4-4 — Catalogue Choice  (M)
**Depends on:** DD-4-3, DD-3-5 (runs inside `/diagnosis/interpret`)
1. Retrieve failure statements within the current scope using the attempt text (top ≤ 12).
2. Choice with a "none of these" option.
3. Abstain band 0.2–0.8 when calibrated; while uncalibrated, show only P ≥ 0.9, labelled "possible cause".

The result feeds the DD-3-5 evidence block.

### DD-4-5 — STOP-AND-REPORT: verify AC-DD7, **AC-DD8 (the topic-agnostic gate)**

---

## Phase DD-5 — Misconception → card, recall grading (learning vertical)

### DD-5-1 — Widen card origin  (S) — **BC-3: stop-and-report**
- `Flashcard.origin?: "chat" | "diagnosis"`.
- `mergeCards` preserves every card with `origin !== undefined`.
- Update `generation.test.ts` in the same commit.

**Test:** a regenerated note keeps both `chat` and `diagnosis` cards (I-DD8).

### DD-5-2 — Misconception capture  (M)
**Depends on:** DD-5-1, DD-3-3

When an episode resolves (the learner's follow-up shows success, or they confirm), offer "Save misconception" through `chatActionRegistry`. Cards are generated via `generateFlashcardsFromText` from the finding + explanation, with `raw_json` fields `misconceptionId`, `episodeId`, `origin:"diagnosis"`. Filed under the dominant grounding note (e225268 behaviour).

### DD-5-3 — Recall grading (Score)  (M)
In `/review`, an optional typed answer → Score (FSRS grade scale, described labels) with an abstain band falling back to self-grade. Kill switch `recallGradingEnabled`.

### DD-5-4 — STOP-AND-REPORT: verify AC-DD9 (including snapshot round-trip and operator manual review session)

---

## Phase DD-6 — Topic-pack interface + CKA Services pack (optional)

### DD-6-1 — Pack interface  (S)
`registerAttemptCheck({name, applies(parsed), check(parsed, state) → findings[] (each with fix + recheck)})` in the diagnosis vertical. The substrate is untouched.

### DD-6-2 — CKA Services pack  (M)
Rules: `selector.key_missing`, `selector.value_mismatch`, `endpoints.not_ready`, `port.target_mismatch`, `nodeport.out_of_range`, `namespace.mismatch`. Plus a collector-command hint and the `create deployment NAME ⇒ app=NAME` inference.

### DD-6-3 — STOP-AND-REPORT: verify AC-DD10

---

## Deferred (re-entry conditions in DD-SPEC §10)

| ID | Item | Re-entry |
|---|---|---|
| DD-X-1 | Von CPU sidecar behind `systemone_http` | AC-DD3 fails on E4B, or AC-DD7 ingest budget exceeded |
| DD-X-2 | `decide` manifest stage kind (fix BC-1: validator, None semantics, gap drafting, content-hash guard) | A capability needs a decision mid-pipeline |
| DD-X-3 | `explain_attempt` capability (`attempt` scope) | AC-DD6 fails with the evidence block |
| DD-X-4 | Screenshot paste → Qwen-VL OCR → parsers | ≥ 3 screenshot pastes in 2 weeks |
| DD-X-5 | Lab UI | Episodes regularly > 6 turns |
| DD-X-6 | Cross-encoder reranker | Fixture failures traced to retrieval |
| DD-X-7 | Rerun AC-DD1/3/6 on a 26B/31B model | Hardware or an approved endpoint |
| DD-X-8 | Enforce model-identity on promotions | First model swap shows > 10 pt fixture change |
| ~~DD-X-10~~ | ~~Structured `grounding` field~~ → promoted to DD-2-4 (ADR-DD9) | — |
| DD-X-11 | goclaw H2 (tool-output relevance) and H3 (operator proposal scope gate) | Q-6; after DD-2 latency is known |
| DD-X-9 | Retire `diagnose_error` | After DD-3 passes; check goclaw/menu references first |

## Critical path

DD-0-1 → DD-0-2 → (Q-1, KIV) DD-0-3 → DD-0-4 → DD-0-5 → **DD-0-6 gate** → DD-1 → DD-2 (goclaw H1) → (Q-2) DD-3 (context provider) → DD-4 → DD-5; DD-6 can run any time after DD-3-1. DD-3-1/3-4 (pure Python) may start in parallel with DD-2.
