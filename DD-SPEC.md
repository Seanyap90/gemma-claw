# DD — Decide & Diagnose (topic-agnostic attempt diagnosis on a calibrated decision substrate)

_Session date: 2026-10-13. Status: **proposed** — nothing built. Simulation-derived; every
"verified" claim below was checked against the live stack or the code on this date._
_**Amendment 2026-10-14 (operator correction):** `decide` is a **goclaw runtime stage**, not a
capability and not a frontend call. The turn-time consumer moves from `noteChat.ts` into
goclaw's agent loop (ADR-DD8). The frontend `groundingContextRegistry` is deleted (ADR-DD3
revised). The media-worker `decide` core stays as the one implementation goclaw, ingest and
/review all call._
_**Amendment 2026-10-14b (simulation of the goclaw stage):** five corrections, all from
measurement or code reading.
(1) goclaw sessions are **per turn** (`noteChat.ts:187` suffixes `-${Date.now()}`), so
"episodes keyed by goclaw's session key" was false. The stable key now arrives in a structured
`grounding` field.
(2) That `grounding` field on `chat.send` is **promoted into v1**: Go ignores unknown JSON fields
(`websocket.go:254-262`), so it's additive. It deletes the delimiter parsing (old G-HA1/G-BC4).
(3) Measured cost: a decision is dominated by prompt prefill (~1.8k-token R1 envelope ≈ 1.3–2.3 s
for the first call, 0.17 s for each follow-up on the cached prefix). So **sufficiency moves off
the pre-model path** into an async decision that runs alongside generation (H1-async).
(4) has_state comes from parsers, not `decide` (I-DD4).
(5) The R1 envelope says "MUST NOT introduce … recommendations not in the passages", which
conflicts with pack-computed fixes → the evidence block must be framed as citable evidence
(G-HA3)._
_**Amendment 2026-10-16 (operator decision): the second topic (Q-1, DD-0-3) is KIV.** DD-1 onward proceeds on K8s data only. This does **not** relax I-DD9: the product is a general learning assistant, not a K8s tutor, and every criterion marked topic-agnostic (AC-DD2, AC-DD8) stays **open** until a non-K8s topic is ingested and labelled. Consequences: the DD-0 gate is reported as *K8s-only, provisional*; the calibration fitted in DD-0-5/DD-1-4 is K8s-fitted and must be refit on both topics before any threshold is treated as final (Q-5); DD-4-5 cannot pass until the second topic exists. Recommended pick when Q-1 is resumed: a **non-infrastructure** topic (e.g. statistics, a language, or something the operator is actually learning), since a second infra tool (RabbitMQ/Elasticsearch) would only show "works on another infra tool"._
_Backlog: `DD-BACKLOG.md`. Authority on overlap: `CR-SPEC.md` wins on capability-registry
contracts; `NITRO-CKO-SPEC.md` wins on CKO invariants (I-CKO*); this doc wins only on what it
introduces._

---

## 1. Problem statement

A learner stuck in a hands-on exercise (the motivating case: a CKA Service-selector lab
solved with Gemini, three turns) needs four things the librarian cannot do today:

1. **Interpret the attempt** — notice that the message contains YAML, commands, output, or an
   error, and that it reports a failure. Today: a regex (`noteChat.ts:422`) that misses
   "returns nothing" / "got nothing!" (verified by reading the patterns).
2. **Know what's missing** — ask for the observable state before guessing, and admit when the
   shelves don't cover the question. Today: `results.length === 0`, which is never true for
   corpus-wide retrieval (verified: "recipe for banana bread" → 8 passages).
3. **Diagnose from evidence, not parametric guesswork.** Measured 2026-10-12 against resident
   Gemma-4 E4B: without state it fixed turn 3 correctly 0 of 3 times; given three lines of state,
   3 of 3.
4. **Turn the mistake into learning** — a misconception record and a review card that survive
   note regeneration.

The design must be **topic-agnostic** (CKA is the current corpus, not the product) and
**model-agnostic** (Gemma E4B + Qwen3-VL today; larger or different models later).

### 1.1 Success condition (one sentence)

On any topic in the corpus, a learner who pastes a failed attempt gets one grounded answer that
names the cause from evidence (or explicitly asks for the missing evidence). The miss is filed
as a reviewable misconception. Every decision on the way is a typed, logged, calibrated
judgment that degrades to today's behaviour when unavailable.

## 2. Scope

**In:** a `decide` substrate primitive (Choice / Noul / Score with probabilities); its use in
the chat triggers that already exist; generic attempt interpretation; an episode store; a
check that flags values copied from a note's example; per-chunk ingest tagging; a failure
catalogue defined by retrieval; misconception → card; recall grading; an optional topic-pack
interface with one pack (CKA Services).

**Out (deferred, with re-entry condition in §10):** a Lab UI; screenshot input via Qwen-VL; a
`decide` *manifest stage kind*; an `explain_attempt` capability; a Von CPU sidecar; a
cross-encoder reranker; hosted Jev; 26B/31B tests.

## 3. Current state (verified 2026-10-13, not assumed)

| # | Fact | Evidence | Consequence for DD |
|---|---|---|---|
| CS-1 | Stage vocabulary is fixed: `STAGE_KINDS = (retrieve, llm, deterministic, render)`; `RENDER_OPS` fixed; `ALLOWED_SCOPES = {source, passage_set, answer, knowledge}` | `server.py:1540,1554,1564` | Any new stage kind or scope is a validator, executor, test and gap-drafting change (BC-1). |
| CS-2 | Every capability run goes through **one serialized worker** (queue max 10 → 503), and **holds the ingest flock** for the whole run (bounded wait = `wall_clock_sec`, then `cancelled: ingest_lock_wait_exhausted`) | `server.py:2200-2291, 5027-5032` | Turn-time decisions **cannot** go through `/capabilities/*/run`. |
| CS-3 | The frontend polls runs every **3 s**, max 300 s | `client.ts:420-421` | The capability path has a ≥3 s floor even when idle. |
| CS-4 | `call_text_llm` already sends `enable_thinking: false` and strict `json_schema` | `server.py:1462-1475` | Production generation is **not** the thinking-on config of my 2026-10-12 interpretation test → that baseline is unfair to generation (HA-1). |
| CS-5 | llama-server has **4 slots** (`/props total_slots=4`); `call_text_llm`'s docstring still says "single generation slot" | live `/props`; `server.py:1458` | The lock's "single model slot" rationale is stale for text LLM calls (ADR-DD2). |
| CS-6 | The Gemma-4 template injects `<|think|>` unless `chat_template_kwargs.enable_thinking=false`; `/apply-template` + `/completion` with `n_probs` returns per-token logprobs | live probes 2026-10-12 | The readout backend is feasible with zero new model. |
| CS-7 | `_run_stage_deterministic` calls `fn(context, source_id)`; a non-`source` fn must read `context["input"]` | `server.py:2001-2008` | Keep the signature (changing it breaks `provenance_for_cards`). |
| CS-8 | Note chat chains `claim_verify` (passages > 0), `general_reference` (`results.length === 0`), `synthesize_with_knowledge` (`wantsTroubleshooting` regex) — client-decided, never model-decided | `noteChat.ts:515-538, 422-431` | DD hooks into exactly these two decisions, additively. |
| CS-9 | Retrieval is deterministic (3/3 identical runs). Corpus-wide always returns *n*. A scoped query returns 0 only because the vec pool is corpus-wide (`k=200`) and filtered by source *after* fusion | live: "banana bread" corpus → 8; "python decorators" scoped to Day 9 → 0; `server.py:3641-3700` | ADR-CR9's "zero passages = corpus doesn't cover it" is an artifact, not a relevance signal (HA-2). |
| CS-10 | ADR-28 boundaries: nothing outside `lib/learning/**` imports it (`boundary.test.ts`); substrate functions in `server.py` may not mention card/flashcard/fsrs (`test_substrate_boundary_units.py`). Verticals extend via `chatActionRegistry`, `noteViewRegistry`, `register_deterministic_fn` | the test files | DD's vertical code lives in `lib/diagnosis/` + `capabilities/diagnosis/`; substrate gets registries only. |
| CS-11 | `Flashcard.origin?: "chat"` (a literal type); regeneration's `mergeCards` preserves **only** `origin === "chat"` | `types.ts:203`, `generation.ts:210-215` | A new origin would be **retired on the next note regeneration** (BC-3). |
| CS-12 | Capture-to-review generates cards client-side through the frontend `Engine` (`engine.structured`, tiers fast/strong), not the capability API | `generation.ts:50-75` | The misconception → card step reuses this path. |
| CS-13 | `Engine` has local and cloud modes (anthropic / openai / openrouter) | `lib/engine/*` | Logprobs aren't available on every provider → `decide` always targets local llama-server, else degrades (HA-11). |
| CS-14 | Promotions are keyed `(manifest_name, version)` + `manifest_hash`; **no model identity** anywhere in runs or promotions | `artifacts.py:161-205` | Promotions are model-blind (HA-5). |
| CS-15 | `worker_context: ["gemma"]` is only validated as a list of strings; nothing routes on it | `server.py:1680` | Decorative, not a real model binding. |
| CS-16 | Browser snapshot export covers folders / notes / blocks / cards / chat_turns only; card `raw_json` round-trips unknown fields | `artifacts.py:526-560` | Card-borne misconception metadata survives backup and restore; new tables don't (HA-9). |
| CS-17 | Corpus: 3,090 chunks, 70 sources, **all K8s/CKA**; 62 persisted user chat messages (note chat only; library chat is ephemeral); 318 cards, 18 with `origin: chat` | live DB queries | Topic-agnostic acceptance needs a second-topic ingest (HA-7); the labelled set seeds from these 62 messages. |
| CS-18 | GPU: RTX 4060 Laptop 8 GB, ~4.3 GB used idle (E4B + q8 KV, 32k ctx); Qwen3-VL-4B is spawned with full GPU offload during visual ingest under `ingest.lock`. CPU: i7-14650HX, 24 threads; WSL RAM ~8 GB free | `nvidia-smi`, `free`, compose | No second GPU model; CPU encoder-class only if ever needed. |
| CS-19 | Retrieval invariants I-CKO7/8: `chunks.text`, BM25, dense and `facts_fts` are never mutated | `server.py:394, 3745` | Chunk tags must be a sidecar table. |
| CS-21 | goclaw `Runtime.Run` is a think-act loop that **re-assembles the system prompt on every loop iteration** (skills, memory, Cortex injection) before each `ChatStream` call | `goclaw/vendor/goclaw/internal/agent/runtime.go:96-147` | A pre-model decide stage fits the existing injection pattern, but must run **once per user message** and be cached across tool iterations (G-BC1) |
| CS-22 | Typed agent events already reach the client: `EventCapabilityProposal` / `EventCapabilityGap` → `gateway/websocket.go:438` → `goclawClient.ts:47-50` union | those files | A `decision` event has a direct precedent (G-BC2) |
| CS-23 | goclaw sees R1 passages only as text: the frontend assembles `r1GroundedQuestion` and sends it as the user message; `chat.send` carries text + images, no structured grounding | `noteChat.ts:515-520`, `runtime.go:71-89` | ~~Parse passages back out of the text~~ → structured `grounding` field (ADR-DD9) |
| CS-24 | goclaw's vendored source is edited in place (F-1 added `capability_request.go`); the learner agent's tools are `allow: ["bash"]`, the operator agent's are `bash, propose_capability, request_capability` | `goclaw.json5:29-80` | Stage config can be per agent: learner on, operator later (scope gate) |
| CS-25 | `Runtime.Run` already accepts image attachments (`UserMessageWithImagesEntry`) | `runtime.go:78-86` | A screenshot path (HA-12) has a runtime entry point already |
| CS-26 | Every grounded turn uses a **fresh goclaw session key** `${sessionKey}-${Date.now()}`; recent turns are baked into the message text as a "Recent conversation:" prefix (`formatRecentHistory`, `TURN_WINDOW`) | `noteChat.ts:168-187, 245` | goclaw's session holds one turn; the stable conversation key exists only in the frontend |
| CS-27 | `chatSendParams{agentId,text,sessionKey}` is decoded with `json.Unmarshal`, which ignores unknown fields; the `Runtime` is constructed per `chat.send` with `agentCfg` in scope | `websocket.go:254-351` | A structured `grounding` field and per-agent decide config are both additive |
| CS-28 | Three R1 envelopes exist (note / corpus / scope), each with different prose around the passages; the learner's question is the text after the final `Question: ` | `noteChat.ts:282-330` | Parsing passages out of prose is fragile → use the structured field (ADR-DD9) |
| CS-20 | Eval precedent: `eval/routing/*` drive real goclaw `/ws`; WS harness rule: never send `chat.abort` after a terminal event (panics goclaw) | `eval/routing/cr45_*.py`, memory | DD fixtures live in `eval/diagnosis/` and follow the same no-abort rule. |

## 4. Measured basis (2026-10-12, raw llama-server, E4B, N = 3 unless noted)

| Probe | Result | Caveat |
|---|---|---|
| Lab replay, no state | T1 hazard flagged 1/6; T2 committed diagnosis 0/6; T3 correct fix 0/3 (1/3 wrong fix) | Prior turns were reconstructed; not via goclaw |
| Lab replay, + 3 lines of state | T3 diagnosis 3/3; clean fix 2/3; named the key-vs-value misconception 2/3 | The state was idealized |
| Interpretation via generated JSON | intent 3/9; `has_live_state` wrong on T3 2/3; 6–16 s per call | **Thinking ON (≠ production)** → rerun required (DD-0-2) |
| Interpretation via logprob readout | intent 6/6 across both option orders; state 5/6 (one order flip); 0.3–0.5 s | 1 sample at temp 0; descriptive options (confounded with the JSON test's bare enums); probabilities overconfident (0.79 on a wrong answer) |
| Retrieval determinism | 3/3 identical result hashes | — |
| **Decision latency, short prompt (~300 tokens)** (2026-10-14) | p50 0.28 s sequential; one cold outlier 3.0 s | Cold-slot outlier → pin a decision slot |
| **6 decisions concurrently** (3 questions × 2 orders) | 1.53 s wall idle; 1.71 s during a streaming generation | The 4 slots don't parallelize prefill well; concurrency ≠ speed-up |
| **Chat generation under concurrent decisions** | 35.8 → 32.1 tok/s (−10%) | Below the ADR-DD2 20% threshold |
| **6 sequential decisions on a ~1.8k-token R1 envelope, `cache_prompt:true`, shared prefix (question last)** | First 2.30 s (unpinned) / 1.27 s (`id_slot` pinned); each follow-up 0.17–0.18 s | **Prefill of the message dominates**; ordering for the shared prefix is mandatory |

### 4.1 DD-0 fair baseline (2026-10-14, `eval/diagnosis/`, run `20261014T144104Z-all`)

92 labelled items: 52 real note-chat messages, 20 synthetic failure reports, 4 lab turns, 20
off-topic probes. Labels are `claude-draft`, pending your review pass. Generation uses
production `call_text_llm` settings (thinking off, strict schema, max_tokens 2000) and the
**same option text** as readout.

| Question | n | Generation acc | Readout acc (2 orders) | Flip | ECE raw / CV | Gen p95 | Readout p95 |
|---|---|---|---|---|---|---|---|
| intent | 72 | 0.931 | 0.958 | 0.097 (real 0.135) | 0.089 / 0.098 | 0.96 s | 0.66 s |
| has_observation | 72 | 0.958 | 0.986 | 0.000 | 0.016 / 0.032 | 6.6 s | 0.56 s |
| sufficient | 32 | 1.000 | 1.000 | 0.000 | 0.000 / 0.000 | 13.2 s | 2.9 s |

- **HA-1 confirmed: readout's accuracy advantage is small (~3 points, inside the noise for n = 72).** The earlier 6/6-vs-3/9 gap was an artifact of thinking being on. Readout wins on **probability output and tail latency**. Generation's median is 17–19 tokens, but its outliers spend ~300–400 hidden tokens (p95 6.6–13 s); readout costs one token.
- **Low confidence marks ambiguity.** Every intent flip had p ≤ 0.75, on genuinely ambiguous messages ("tell me about X": concept or how-to?). With the abstain band at p > 0.8, intent keeps 88% of items at 95.2% accuracy with **0 flips kept**. The remaining confident "errors" are disputable labels (a feature request read as how-to; "can you fix this" read as diagnose).
- **The one case that matters for the evidence gate:** on lab T2/T3 (commands but no output), generation said `has_observation = yes` on both; readout said no on both. In the design, parsers decide this anyway (I-DD4).
- **The sufficiency set is too easy.** The off-topic probes are far from the corpus, so both backends hit 1.0. AC-DD5 needs near-miss probes (in-domain questions the corpus doesn't cover) before it means anything.
- **Calibration gate (AC-DD3):** intent is marginal on real messages (flip 0.135 vs ≤ 0.15; ECE-CV 0.098 vs ≤ 0.10). has_observation and sufficient pass comfortably.

### 4.2 DD-0 lab replay, three paths (2026-10-14, n = 3 each, hand-graded)

| Path | T3 fix `app: myapp`, no state | T3 fix, with state | Failure mode |
|---|---|---|---|
| Raw llama-server, multi-turn (`--arm raw`) | 0/3 committed (2/3 conditional; all 3 also blame the firewall) | **3/3** (2/3 name the key) | Hedging without evidence |
| goclaw, no R1 envelope (`--arm ws`) | 0/3 | 0/3 | **Refusal**: "As VideoAgent … outside of my area" (G-HA5) |
| **goclaw + R1, as note chat sends it** (`--arm ws-r1`) | 0/3 | **0/3** | **Context dominance + grounding rule.** Without state it blames "Kind clusters don't expose NodePort" (the instructor's environment, from Day 9 passages) or ClusterIP vs NodePort. With state it sees `endpoints <none>` and still says the selector "appears correct": "MUST NOT fall back on general world knowledge" blocks the ENV-vs-app comparison, and the learner's own pasted output isn't treated as citable |

| **goclaw + R1 + evidence block on T3** (`--arm ws-r1 --evidence`, block appended to the user text) | 2/3 name the likely fix and **ask for `--show-labels` + `get endpoints`**; 1/3 ignore the block | **3/3 fix, 3/3 name the key** | No refusals; no firewall blame; Kind blame drops to 1 secondary mention |

**This is the strongest result of DD-0.** The production librarian path does *worse* than the
bare model on a diagnosis it could solve: 0/3 vs 3/3 with identical state. The binding
constraint is not model capacity. It's the grounding contract (retrieved passages describe the
course's environment, and the learner's evidence has no standing). This confirms ADR-DD3/DD5's
premise and makes G-HA3 (evidence must be explicitly citable) load-bearing, not cosmetic.
The evidence probe closes the loop: an explicitly citable evidence block turns 0/3 into 3/3 on
the production path, **without** amending the VideoAgent identity (G-HA5: no refusals under R1 +
evidence).

**Re-scope implication (for the DD-0 gate):** the evidence block needs **no `decide` at all**.
It comes from parsers, the generic checks, and packs. The biggest measured win (DD-3) therefore
doesn't depend on DD-1's calibration work. The calibrated decisions (DD-1/2) add the trigger,
sufficiency and catalogue layers on top. *Untested:* system-prompt placement (the fixture
appended to the user message), and a non-K8s topic.

**Bin key:** everything in this table is *verified-here* for these inputs only. The
generalisation to other topics or messages is *assumed* until DD-0 says otherwise.

## 5. Hidden assumptions surfaced by the simulation

| ID | Assumption we were carrying | Reality | Resolver |
|---|---|---|---|
| HA-1 | "Readout beats generation (6/6 vs 3/9)" | The baseline ran with thinking on, and the option wording differed | DD-0-2 reruns generation with production settings and identical option text |
| HA-2 | "0 passages = the shelves don't cover it" | False corpus-wide; accidental when scoped | Sufficiency Noul (DD-2-2), OR'ed with the old rule |
| HA-3 | "A decision is 0.3 s" | Only off the capability path (CS-2/3) | A synchronous `/v1/systemone` route that skips the queue (ADR-DD2) |
| HA-4 | "Decisions come with usable probabilities" | E4B is overconfident; position-biased | Permutation averaging + per-(question type, backend, model) temperature + abstain band; uncalibrated decisions may only *add*, never *gate* (I-DD3) |
| HA-5 | "Swapping the model re-validates capabilities" | Promotions are model-blind | Record `model_id` on runs, decisions and promotions; warn on mismatch (ADR-DD6) |
| HA-6 | "Per-topic failure lists" | There is no topic entity in the schema | Catalogue = retrieval over tagged chunks within the current scope (ADR-DD4) |
| HA-7 | "Topic-agnostic is testable now" | The corpus is 100% K8s | A second-topic ingest is a hard gate (DD-0-3) |
| HA-8 | "We have learner data to calibrate on" | 62 note-chat messages, single topic; library chat not persisted | Seed from the 62 + synthesized second-topic messages; `decision_log` grows labels (DD-1-5) |
| HA-9 | "New learning state is backed up" | Snapshots only cover the 5 tables | Misconception metadata lives in card `raw_json`; episodes are excluded from the browser snapshot (documented, Q-4) |
| HA-10 | "A diagnosis card is just another card" | Regeneration retires any card whose origin isn't `"chat"` | BC-3 fix |
| HA-11 | "decide works in every engine mode" | Cloud providers may not expose logprobs | Always target local llama-server; if it's unreachable, return `unavailable` → today's behaviour |
| HA-12 | "Learners paste text" | The motivating session was **screenshots** | Out of scope v1; re-entry via Qwen-VL OCR (§10) |
| HA-13 | "Two answers are fine" (grounded answer + a separate diagnosis card) | Raw E4B said "firewall most likely" while the rules would say "key missing" → contradictory advice | Inject the findings into the grounded prompt, so there's one answer (ADR-DD3) |
| G-HA2 | "goclaw's session carries the conversation" | Sessions are per turn (CS-26) | Stable `conversationKey` in the `grounding` field (ADR-DD9) |
| G-HA3 | "Findings in the prompt will be used" | The R1 envelope forbids recommendations not in the passages; a pack-computed fix (`app: myapp`) isn't in them, so E4B may withhold it | The evidence block is labelled as verified evidence from the learner's own attempt that may be cited and stated; AC-DD6 checks the fix appears |
| G-HA4 | "Concurrency on 4 slots makes H1 ≈ one decision's latency" | 6 concurrent calls take 1.5–1.7 s (measured) | Only short-prompt decisions run before the first token; long-prompt ones go async (ADR-DD8) |
| G-HA5 | "The learner agent will act on evidence about the learner's own lab" | Its identity is **VideoAgent** (`goclaw/workspace-default/IDENTITY.md`): "no general knowledge about any video beyond what is retrieved". Measured 2026-10-14 (`lab_replay --arm ws`, no R1 envelope): it refused lab help with "As VideoAgent … outside of my area" in most turns, **with or without the state block** | The evidence block alone isn't enough. DD-3 must check (AC-DD6, faithful note-chat arm `ws-r1`) whether R1 + evidence is accepted. If the agent still refuses, the identity needs a scoped amendment ("you may reason about the learner's own pasted attempt and the verified evidence block"), which is a **prompt change to the learner agent → stop-and-report** |
| HA-14 | "Ingest-time tagging is free" | Visual ingest shares the GPU with resident E4B | Tagging is a post-index step; backfill is a separate locked job; budget measured in DD-4 |

## 6. Design decisions

### ADR-DD1 — `decide` is a substrate primitive with pluggable backends; the contract is modelled on Jev's `/v1/systemone`
Primitives: **Choice** (pick 1 of ≤255 labelled options; v1 caps at 20), **Noul** (P(statement
true)), **Score** (position on an ordered, described scale). Request = `state` (text/JSON) plus
typed questions. Response = per question `{answer, probabilities, confidence, calibrated:
bool, abstained: bool, backend, model_id, latency_ms}`.

Backends, in preference order:
1. `logprob_readout` — llama-server `/apply-template` (thinking off) + `/completion` with
   `n_probs`. Single-letter labels A–T; softmax over option tokens only.
2. `constrained_enum` — strict `json_schema` enum generation through `call_text_llm`;
   `probabilities = null`, `calibrated = false`.
3. `systemone_http` — any external server speaking the protocol (Von / Kev / openJev), for
   later.

The exact Jev wire schema is **unverified** (only the endpoint path and the three primitives
are). DD-1 implements a documented subset and adds a conformance test against Von's open
implementation when a sidecar is adopted.

*Rival rejected:* hosted Jev — data leaves the machine, contradicts the local/institutional
librarian premise. *Rival rejected:* a dedicated encoder now — no GPU room (CS-18) and no
evidence yet that readout is insufficient.

### ADR-DD2 — Turn-time decisions use a synchronous route that does not enter the capability queue or take the ingest lock
`POST /v1/systemone` runs in the request thread with a hard 5 s budget. Justification: the
lock protected "the single model slot" (P5-3); llama-server now has 4 slots (CS-5), and a
decision is a ~300–2,500-token prompt evaluation with 1 generated token. **This is an explicit
amendment of P5-3's rationale for decisions only.** Generation capabilities keep the lock
unchanged.

**Amendment 2026-10-16 (DD-1-6 load check, measured):** (a) decisions are admitted one request
at a time by a semaphore whose wait counts against the budget — without it 8 concurrent
requests interleave on one slot and all miss the budget; (b) **decisions are unpinned by
default**: a request pinned to a slot that is generating a chat cut that chat short (4/6,
`finish_reason=stop`), and llama-server places unpinned chat on the most similar cached slot,
which in DD-2 is the decide slot. llama-server's similarity-based slot choice still gives most
of the prefix reuse (follow-up 0.76 s vs 0.55 s pinned). Pinning stays opt-in (`DECIDE_SLOT`)
with a busy check. (c) An async ~1.8k-token decision costs ~1.1 s of chat time on this GPU
wherever it is placed — DD-2-3 must budget for it.

*Earliest failure signal:* p95 decision latency > 2 s, or chat generation tokens/s drops > 20%
while decisions run (measured in DD-1-6) → put decisions behind a dedicated slot (`--parallel`
reservation) or a lightweight semaphore. **Measured 2026-10-14: −10% tok/s** under 6 concurrent
decisions, so within the threshold.

**Prefix discipline (measured):** a request sends `state` first and the question plus options
last, with `cache_prompt:true` and a configurable pinned `id_slot` (default: the last slot).
Questions over the same state are issued **sequentially on that slot**, so one prefill is shared;
concurrency across slots doesn't help (CS §4).

### ADR-DD3 (revised 2026-10-14) — One answer: attempt findings enter the model's context as an evidence block, injected by goclaw's decide stage
Rivals considered:

| Option | Wins when | Dies when |
|---|---|---|
| A. Register a `ChatTurnAction` that diagnoses and renders a card under the answer | Zero substrate change | The two answers contradict (HA-13); the action has no recent turns or passages; library chat only works when grounded |
| B. Post-answer enrichment, like `claim_verify` | Familiar pattern | Same contradiction problem; two LLM calls |
| C. Frontend `groundingContextRegistry` appended by `r1GroundedQuestion` | One answer | Only works for clients that build R1 prompts; puts turn logic in the browser; duplicates goclaw's own context-injection mechanism (CS-21) |
| **D. goclaw pre-model decide stage** appends a fenced, budgeted evidence block to the system prompt, exactly where skills/memory/Cortex are injected | One answer; one mechanism for every client and agent; deletes the frontend registry **and** the `explain_attempt` capability | Adds ~0.5 s before the first token on every grounded turn and ~1.5–2.5 s on attempt turns (measured basis §4); needs a goclaw change (vendored fork) |

D wins: it is C's correctness without a second injection mechanism (count of mechanisms that
inject context: C = 4, D = 3 + one more data source in the existing one). When the stage is
disabled or contributes nothing, the assembled system prompt must be **byte-identical** to
today (I-DD5). Compatible with the ADR-CR6 reversal: it adds grounding evidence, not menus or
proposals. **Needs operator sign-off (Q-2).**

**Amendment 2026-10-19 (measured live): placement.** The evidence block is appended to the
**current user message** of the model request, not the system prompt. With note chat's R1
envelope in the user message, E4B used system-prompt evidence 2/3 (asked for state 0/9);
in the user turn 3/3 (9/9). The block is request-only: goclaw's persisted session is
unchanged, and an empty block leaves the request byte-identical (I-DD5).

### ADR-DD8 — `decide` is a goclaw runtime stage; the media-worker core is its backend
goclaw is the runtime that owns the turn (design-principles statement 2), so decisions about
the turn live there. New package `internal/decide`, wired into `Runtime.Run` at named hook
points:

| Hook | When | v1 decisions | Output |
|---|---|---|---|
| **H1 pre-model (sync)** | Once per user message, before the first `ChatStream`; the result is cached across tool iterations | **intent** (Choice) over `grounding.question` only (short prompt, ~0.3 s + 0.17 s for the second order). In parallel: call the context provider (media-worker `/diagnosis/interpret`), which parses deterministically (has_state = parser output, no model) and returns empty fast when there's no artifact | Evidence block appended to the system prompt; a `decision` event |
| **H1-async** | Started at H1 as a goroutine, running alongside generation; emitted **before `EventDone`**, never delaying it by more than `async_grace_ms` (default 500) | **sufficiency** (Noul) over `grounding.passages` (~1.8k-token prefill ≈ 1.3–2.3 s, far shorter than a ~20–30 s answer) | A `decision` event that drives the frontend's `general_reference` chain |
| H2 post-tool | After a tool result | (later) is the escalated `retrieve.sh` output relevant? (Noul) | `decision` event |
| H3 pre-proposal | Before `propose_capability` / `request_capability` executes (operator agent) | (later) scope gate | Allow, or ask to confirm |

- **Agent-agnostic configuration:** per-agent `decide` block in `goclaw.json5` (`enabled`, `sync_questions[]` and `async_questions[]` as data, `context_providers[]` as URLs, `budget_ms` default 1,500, `async_grace_ms` default 500). H1 runs only when the turn carries a `grounding` field (ADR-DD9); with no field (operator chat, old frontend) the stage is a no-op. Learner agent on after the gates pass; operator agent off in v1.
- **Model-agnostic:** the stage never calls the chat model itself. It calls the media-worker `/v1/systemone` core (ADR-DD1/DD2), the same one ingest tagging and /review grading use. One implementation, one calibration store, one decision log.
- **Generic, not a vertical:** goclaw knows question ids, probabilities and opaque evidence blocks only. Parsers, checks, catalogue and episodes live in the media-worker diagnosis vertical behind the context-provider URL (ADR-28 preserved: I-DD6).
- **The frontend stops deciding.** `noteChat.ts` consumes `decision` events to drive its existing chain: troubleshooting → `synthesize_with_knowledge`, insufficient → `general_reference`. Its regex and `length===0` checks remain as the fallback when no event arrives (I-DD2).

### ADR-DD9 — The frontend passes grounding as structured data on `chat.send`
`chat.send` gains an optional `grounding: {conversationKey, scope: {kind, sourceIds[]},
question, passages: [{source_id, chunk_index, text}]}`. The R1 text envelope is still sent
unchanged (I-DD5), so the model sees exactly what it sees today. goclaw passes `grounding` into
`Runtime` as a new optional field.

Why now and not deferred: the alternative (parsing three prose envelopes, stripping a
`"Recent conversation:"` prefix and a `-<epoch ms>` session suffix) counted **5 special cases**
for the same information. The structured field has 0, plus one additive protocol field that both
sides already tolerate: Go ignores unknown fields (CS-27), and the frontend sends it only when
the stage is enabled.

*Checked:* the gateway read limit is 1 MB (`websocket.go:157`). The duplicated passages add
~10–20 KB (8 passages × ~0.9 KB average chunk, plus the question), so they don't approach it.
*Earliest failure signal:* a `chat.send` rejected for size → cap `grounding.passages` text
before raising the limit.

*Rival rejected:* putting the decide core itself in Go inside goclaw. Ingest tagging and
/review would then need goclaw for a non-chat job, reversing the existing goclaw →
media-worker dependency direction and duplicating calibration state.

### ADR-DD4 — The failure catalogue is a retrieval query, not a maintained data structure
At ingest, `decide` tags each chunk (sidecar table, I-CKO7-safe): role ∈ {definition,
procedure, worked_example, common_mistake, troubleshooting, aside}, plus
`example_context_bound` (Noul). For the small tagged subset (`common_mistake ∪
troubleshooting`) a one-line "failure statement" is generated once. At diagnosis time:
retrieve those statements within the current scope using the attempt text → top ≤12 + "none of
these" → `decide` Choice with abstain. No topic entity, no hand curation; a second topic works
the moment it's ingested.

### ADR-DD5 — Exact checks are code and are optional topic packs; the generic path never depends on them
Generic, topic-free checks (always on): artifact parsing; **copied-from-example**
(identifiers in the learner's artifact that appear verbatim in a retrieved note example but not
in the learner's observed state). Topic packs register `applies(parsed) → bool` and
`check(parsed, state) → findings[]`, each with a computed fix and a re-check. First pack: CKA
Services. The substrate never imports a pack.

### ADR-DD6 — Model identity becomes recorded data, warn-only in v1
`model_id` (from llama-server `/props.model_path`) goes on `capability_runs`, the new
`decision_log` and `capability_promotions` (additive nullable columns). `effective_status`
**does not** change; the Capabilities page shows a warning when the current model differs from
the promoting run's. Hard enforcement is a later decision, after one real model swap has shown
what breaks.

### ADR-DD7 — Uncalibrated probabilities may widen a rule, never narrow it
Until a `(question_type, backend, model_id)` triple has a fitted temperature that meets
AC-DD3, its decisions combine with today's rule as **OR**, which can only add triggers. A
calibrated triple may gate, with an abstain band (default 0.2–0.8) that routes to the
conservative path.

## 7. Invariants

- **I-DD1** — Every `decide` call writes one `decision_log` row (inputs hash, question id, options hash, probabilities, backend, model_id, latency, abstained), including failures.
- **I-DD2** — `decide` never blocks a chat turn longer than its budget (5 s hard); on timeout or unavailability it returns `unavailable`, and callers fall back to today's code path.
- **I-DD3** — Uncalibrated decisions only OR-widen existing rules (ADR-DD7).
- **I-DD4** — Exact matching (parsing, rule checks, fix re-checks) is never delegated to a model.
- **I-DD5** — With the goclaw decide stage disabled, or contributing nothing, goclaw's assembled system prompt and messages are byte-identical to today (Go golden test); `r1GroundedQuestion` is not modified at all.
- **I-DD6** — ADR-28 holds: substrate (`lib/chat`, `server.py` substrate functions, the `decide` core, goclaw `internal/decide`) never imports or names the learning or diagnosis verticals; goclaw only sees question ids, probabilities and opaque evidence blocks.
- **I-DD11** — The goclaw stage runs H1 at most once per user message; tool-loop iterations reuse the cached result.
- **I-DD7** — Chunk tags live in a sidecar; `chunks.text`/BM25/dense/`facts_fts` are untouched (I-CKO7).
- **I-DD8** — Cards with any non-generated origin survive note regeneration.
- **I-DD9** — No acceptance criterion marked *topic-agnostic* passes on K8s data alone.
- **I-DD10** — Each turn-time feature has an `EnginePrefs` kill switch, default on only after its gate passes. **Operator override 2026-10-24:** the decide stage is on for every browser ("the system should be smart enough to differentiate" -- per-turn decisions, not a user toggle, choose what changes). The opt-in `decideStageEnabled` is retired (stored `false` values ignored); `decideStageDisabled` is a per-browser emergency opt-out, and the global switch is server-side (`decide.enabled` in goclaw.json5, hot-reloaded). The finer DD-2-6 kill switches are unchanged.

## 8. Simulation — implementing it as written, end to end

### 8.1 Walkthrough by phase (what a senior engineer hits)

**DD-0 (fixtures).**
- Rerunning the JSON baseline with `enable_thinking:false` and identical option text could erase most of the readout advantage. If generation then scores ≥5/6 at <1.5 s, `decide` is a latency and calibration play, not an accuracy one. Phase 1 still pays for its probability output, but the chat triggers' gain shrinks. **This is the crux; it runs first.**
- Labelling: 62 real messages exist, but few are failure reports. Expect to synthesize ~20 failure turns per topic. Mark synthetic items so ACs report real and synthetic separately.

**DD-1 (decide core).**
- Readout parsing: Gemma tokenizes "A" as a standalone token (verified id 236776), but a leading-space variant may also carry mass. Sum over both, and fail closed if the option mass is < 0.9 (seen: 0.985–1.0).
- Permutation averaging doubles calls: 2 × ~0.35 s.
- The route must not import `artifacts` card helpers (substrate boundary test).
- `decision_log` goes in `artifacts.db` (decisions are evidence, like runs).
- **Break found:** the content-hash promotion guard (`_capability_content_hash`) only hashes manifest-referenced files. A decide *stage* referencing question files would reopen the §2 promotion bypass. → That's one more reason the manifest stage kind is deferred.

**DD-2 (goclaw decide stage H1 + chat triggers), revised 2026-10-14.**
- **Break found (G-BC1):** `Runtime.Run` rebuilds the system prompt on *every* loop iteration (CS-21). A naive hook would re-run decisions after each tool call. H1 must run before the loop, with the result cached for the whole run (I-DD11).
- **Hidden assumption found (G-HA1, resolved by ADR-DD9):** goclaw doesn't receive passages as data (CS-23), and its session is per turn (CS-26). Parsing them back out of three prose envelopes was 5 special cases → structured `grounding` field instead.
- **Latency (re-simulated with measurements, §4):** the first version assumed three decisions × 2 orders run concurrently in ≤ 1 s. Measured: 6 concurrent = 1.5–1.7 s, and any decision over the ~1.8k-token envelope costs a 1.3–2.3 s prefill. Re-cut:
  - before the first token: intent over the short question only (≈ 0.3 + 0.17 s);
  - has_state: no model (parsers);
  - sufficiency: async alongside generation (H1-async), finished long before a 20–30 s answer ends.

  Expected added time to first token ≈ 0.5 s on ordinary turns. On attempt turns it's ≈ 0.5 s + the provider's catalogue Choice (≈ 1 s prefill of ~900 tokens, DD-4) ≈ 1.5–2.5 s.
- **Break found (G-BC2):** a new `decision` WS event. `goclawClient.ts` forwards unknown event types to the stream handler and only terminates on done / error / aborted (verified), so older consumers ignore it. The `eval/` WS drivers that assert event sequences must allow it.
- `noteChat.ts` consumes `decision` events; the regex and `length===0` stay as the fallback.
- **Behaviour change found:** with the new trigger, `general_reference` will start firing in library chat on off-topic questions, where today it never fires (CS-9). Users will see "not from your shelves" blocks for the first time. Intended, but visible; it's behind `generalReferenceFallbackEnabled`.

**DD-3 (attempt interpretation + evidence block), revised 2026-10-14.**
- Parsers move from TS to **Python in the media-worker diagnosis vertical** (`capabilities/diagnosis/`), behind `POST /diagnosis/interpret`. That is goclaw's H1 context provider: input = the `grounding` object (question, passages, conversationKey) + the raw user text (for the recent-turns prefix); output = an opaque evidence block plus structured findings.
- **Break found (G-HA3):** the R1 envelope says "MUST NOT introduce … recommendations that are not in the retrieved passages". A pack-computed fix (`app: myapp`) or a copied-from-example finding isn't in the passages, so E4B may suppress the most useful line. The evidence block opens with a fixed header: "Verified evidence from the learner's own attempt (computed, not retrieved). You may cite and state it." AC-DD6 asserts the fix text appears in the answer.
- The frontend `groundingContextRegistry` is **not built** (deleted by ADR-DD3 revised). `r1GroundedQuestion` is untouched.
- Episode store keyed by **`grounding.conversationKey`** (the frontend's stable key: `note-<id>`, the scope key, or the per-conversation corpus key). **Not** goclaw's session key, which is per turn (CS-26).
- The evidence request ("paste the output of …") is a sentence in the evidence block telling E4B to ask for the state; no new UI.
- **Break found:** the prompt budget. Recent turns + 8 passages + an evidence block containing pasted YAML/JSON can be large. Cap the block at 1,500 tokens and truncate pasted state middle-out, the same 60/40 head/tail rule Von uses.
- **Break found (G-BC3):** goclaw → media-worker is a new runtime dependency on the chat path. If media-worker is down or busy, H1 must time out (budget_ms) and inject nothing (I-DD2). Today chat survives a media-worker outage except for the frontend's R1 pre-fetch; this keeps that true.

**DD-4 (ingest tags + catalogue).**
- The backfill of 3,090 chunks × 2 questions × 2 orders × ~0.35 s ≈ **1.2 h** under the ingest lock: an explicit job, not boot-time.
- Failure-statement generation for the tagged subset (estimated 5–10% ≈ 150–300 chunks × ~10 s) ≈ **25–50 min**.
- Tags carry `model_id` and `tagger_version`, so a model swap marks them stale rather than silently mixing.
- **Break found:** visual ingest of a new video now does VLM pass + E4B tagging on the same 8 GB GPU. E4B is already resident, so there's no extra VRAM, but ingest wall-clock grows ~55 chunks × 1.4 s ≈ 77 s per video. Acceptable; measured in AC-DD7.

**DD-5 (misconception → card, recall grading).**
- Widen `origin` to `"chat" | "diagnosis"` and preserve every card where `origin !== undefined` in `mergeCards` (**BC-3**; regeneration tests must change in the same commit).
- Recall grading is a Score question with an abstain band (falls back to self-grade). The FSRS grade mapping lives in the learning vertical.

**DD-6 (CKA Services pack).**
- The pack registers via the vertical bootstrap. Its rules compute the fix and re-check it. Rules must not run unless parsers produced structured state (I-DD4).

### 8.2 Trace A — the motivating CKA lab, after DD-0…DD-5 (simulated)

| Turn | Interpretation | Decisions | Evidence block → answer | Learning |
|---|---|---|---|---|
| T1 "same as patching?" + Service YAML | Parser: YAML (Service `myapp`, selector `ENV: demo`); earlier commands parsed from the episode | intent=comparison (Choice, H1 sync); has_state=no (parser); sufficiency (H1-async) | Generic check: `ENV`/`demo` appear in the Day 9 example and are absent from any observed state → "copied from note example". The CKA pack (DD-6) adds: `create deployment myapp` ⇒ `app=myapp` ⇒ the selector will match nothing. E4B answers apply vs patch **and** warns. | — |
| T2 "wget returns nothing" | Parser: shell commands, no output | intent=diagnose (Noul catches what the regex misses); has_state=no | Block: "No state shown — ask for `<pack collector>` or 'the output of the commands that show labels and endpoints'"; prior finding from T1 restated | — |
| T3 `ENV: myapp`, "got nothing!" | Parser: YAML; diff vs T1 in the episode: value changed, key unchanged | (with the pack) a rule finding; (without it) a catalogue Choice over tagged chunks from Day 9 / Day 13 / Day 33 "selector must match labels" | E4B explains, gives `app: myapp` (pack-computed and re-checked), and asks the check-question | Misconception "selector matches key and value; the key name matters" → card `origin: diagnosis` |

### 8.3 Trace B — topic-agnostic (simulated; requires DD-0-3's second topic, e.g. a Python course)

The learner pastes code copied from a note plus `TypeError: 'NoneType' object is not
subscriptable`.
- **Parsers:** code block plus a traceback.
- **Decisions:** intent=diagnose.
- **Catalogue:** retrieval over tagged `common_mistake` chunks in the Python scope returns "functions without `return` return None", "in-place list methods return None", and others. A Choice picks one with P=0.7 after calibration.
- **Generic check:** the note example's variable names match the learner's code, but the note's example used `sorted()` where the learner used `.sort()`, so the check flags `.sort` as differing from the example.
- **Answer:** one grounded answer, citing the note.
- **Learning:** a misconception card.

No pack is involved. **If the catalogue abstains on more than half of such failures, ADR-DD4 is wrong for that topic** (§9).

### 8.4 Breaking changes (consolidated)

| ID | Change | Blast radius | Mitigation |
|---|---|---|---|
| BC-1 | (Deferred) a `decide` manifest stage kind | Validator, `_run_stage_with_budget` None semantics, `_draft_manifest_for_gap`, content-hash promotion guard, tests | **Not in v1.** Ingest calls the core directly; chat uses the route |
| BC-2 | P5-3 lock rationale amended for decisions | Concurrency during ingest | ADR-DD2 signal + semaphore fallback |
| BC-3 | `Flashcard.origin` widened; `mergeCards` preserves any origin | Regeneration behaviour, `generation.test.ts` | Same-commit test update; I-DD8 |
| BC-4 | ~~`r1GroundedQuestion` gains an optional block~~ → **superseded**: goclaw's system-prompt assembly gains the evidence block | Every turn of agents with decide enabled | I-DD5 Go golden test; per-agent `enabled` flag |
| G-BC1 | H1 hook in `Runtime.Run` | All goclaw agents | Run once before the loop (I-DD11); off by default per agent |
| G-BC2 | New `decision` WS event | Frontend, `eval/` WS drivers | Additive; the client ignores unknown types (verified) |
| G-BC3 | goclaw → media-worker call on the chat path | Chat availability | Hard `budget_ms`; inject nothing on failure |
| ~~G-BC4~~ | ~~Sufficiency depends on R1 delimiters~~ → superseded by ADR-DD9 | — | — |
| G-BC5 | `chat.send` gains optional `grounding`; `Runtime` gains an optional `Grounding` field | Gateway, `goclawClient.ts`, `eval/` WS drivers | Additive (unknown fields ignored); sent only when the stage is enabled |
| G-BC6 | A pinned decision slot (`id_slot`) | Chat requests that might land on that slot | llama-server assigns free slots; measure chat p95 time to first token with the slot pinned (DD-1-6) |
| BC-5 | `general_reference` trigger widened | Visible new fallback blocks in library chat | Existing kill switch; announce in release notes |
| BC-6 | Nullable `model_id` columns on runs and promotions | Migrations | `ADDED_COLUMNS` (additive, NULL for old rows) |
| BC-7 | New tables `decision_log`, `decision_calibrations`, `diagnosis_episodes` (artifacts.db); `chunk_tags` (retrieval.db) | Backups | Volume backups cover them; the browser snapshot does not (Q-4) |

## 9. Acceptance criteria

| AC | Criterion | Phase |
|---|---|---|
| AC-DD1 | Production-config generated-JSON baseline vs readout on the labelled set, identical option text, both orders: report accuracy, the rate of answers that flip between option orders, ECE, p50/p95 latency, separately for real and synthetic items | DD-0 |
| AC-DD2 | The labelled set has ≥ 50 items per topic, ≥ 2 topics (≥ 1 non-K8s); ≥ 20 failure reports per topic. **Open — second topic KIV (2026-10-16)** | DD-0 |
| AC-DD3 | `decide` readout on E4B: rate of answers that flip between option orders ≤ 15%; ECE ≤ 0.10 after temperature fit; p95 for a 2-order Noul ≤ 0.6 s on a ≤ 400-token state and ≤ 2.5 s on a ≤ 2k-token state (pinned slot, prefix discipline); logs on 100% of calls (I-DD1); returns `unavailable` within 5 s with llama-server stopped | DD-1 |
| AC-DD4 | Troubleshooting trigger: recall on labelled failure turns ≥ 0.9 (includes "returns nothing" / "got nothing!"); added false triggers on non-failure turns ≤ 10% | DD-2 |
| AC-DD5 | Sufficiency: on off-topic probes (≥ 20, e.g. "banana bread") the fallback fires ≥ 90%; on covered questions it fires ≤ 10%. Added time to first token: 0 ms (it runs in parallel) | DD-2 |
| AC-DD6 | Attempt turns, **driven through goclaw `/ws`**: trace A T3 answer names the key mismatch and **contains `app: myapp`** 3/3 with the pack (G-HA3), and names the selector-label concept 3/3 without it; with the stage disabled, goclaw's assembled prompt is byte-identical to golden (I-DD5); H1 runs once per user message under a tool loop (I-DD11); **added time to first token p95 ≤ 0.8 s on ordinary grounded turns, ≤ 2.5 s on attempt turns**; the async sufficiency decision arrives before `done` on ≥ 95% of turns and never delays `done` by more than 500 ms; with media-worker stopped, chat still answers and H1 injects nothing | DD-2/DD-3 |
| AC-DD7 | Tagging: the backfill completes; tags exist for 100% of chunks with `model_id`; a hand-checked sample of 50 role tags has ≥ 80% agreement; added visual-ingest wall-clock ≤ 2 min per video | DD-4 |
| AC-DD8 | **Topic-agnostic:** on the non-K8s topic's labelled failures, the catalogue Choice picks a correct entry ≥ 60% and abstains ≤ 50%, with no pack installed (I-DD9) | DD-4 |
| AC-DD9 | Misconception cards survive a note regeneration (test) and backup/restore (snapshot round-trip); recall-grading Score agrees with self-grade within ±1 grade on ≥ 75% of 40 reviews, abstaining otherwise | DD-5 |
| AC-DD10 | Pack: trace A deterministic findings 100% (no model); pre-flight flags T1; the fix re-check passes the computed fix and fails the learner's T3 YAML | DD-6 |
| AC-DD11 | ADR-28 boundary tests green at every phase; each feature has a kill switch (I-DD10) | all |

## 10. Risks and re-entry conditions

| Risk | Earliest signal | Response |
|---|---|---|
| The readout advantage disappears against fair generation (HA-1) | AC-DD1, day 1 | Keep `decide` for its probability output (needed to abstain); drop the "readout is more accurate" claim; DD-2 still ships if AC-DD4/5 pass with either backend |
| Calibration not reachable on E4B | AC-DD3 fails after fitting | Try Von on CPU behind `systemone_http` (DD-X-1); if that also fails, decisions stay OR-only (ADR-DD7) |
| Catalogue too thin on a new topic | AC-DD8 abstain > 50% | Fall back to E4B with hedging; grow the catalogue from the learner's own episodes (each `none of these` + resolved episode → a candidate entry) |
| Evidence block confuses E4B | AC-DD6 < 3/3 | Shrink the block to findings only (drop raw state); if still failing, revive `explain_attempt` (deferred) |
| Decision traffic slows chat | ADR-DD2 signal | Reserve a slot; semaphore |
| Learners paste screenshots (HA-12) | ≥ 3 screenshot pastes logged in 2 weeks | Start the Qwen-VL OCR path → parser input |
| Model swap silently changes behaviour | First swap: AC-DD1/3 rerun shows > 10 pt change | Make ADR-DD6 enforcing |

Deferred-item re-entry: **Lab UI** — when an episode exceeds 6 turns regularly. **Manifest
`decide` stage** — when a capability needs a decision mid-pipeline (fix BC-1 then).
**Reranker** — when fixture failures trace to retrieval, not reasoning. **26B/31B** — when
hardware or an approved endpoint exists; rerun AC-DD1/3/6.

## 11. Open questions requiring operator sign-off

- **Q-1** — Which second topic(s) to ingest for DD-0-3 (recommend one formal: Python or SQL; one non-formal: a concepts lecture)? **KIV 2026-10-16:** operator deferred the choice and approved DD-1 onward on K8s only; AC-DD2/AC-DD8 stay open (see the 2026-10-16 amendment). Prefer a non-infrastructure topic when resumed.
- **Q-2** — ADR-DD3/DD8: may goclaw's learner agent inject an evidence block into its system prompt (grounding, not menus)? **SIGNED OFF 2026-10-18** by the operator ("sign off and execute DD-3").
- **Q-7 — DECIDED 2026-10-18: option A″** (not in the list below, found by simulation): on `diagnose` turns the frontend passes the learner's own message to claim_verify as an extra passage (`learner-message`). Unsupported claims on correct lab diagnoses 74% → 10%; a wrong answer stays fully flagged. See DD-BACKLOG DD-3 status. Original question: `claim_verify` runs over the grounded answer against the retrieved passages. The evidence block is *computed* (pack fixes, copied-from-example findings), not retrieved, so claim_verify will mark those lines `unsupported` and warn. Options: (a) pass the evidence block to claim_verify as an extra passage labelled `computed-evidence` (recommended: one-line frontend change, no capability change); (b) accept the warning; (c) skip claim_verify on attempt turns. AC-DD6 gains: on trace A T3, claim_verify's warnings do not include the computed fix.
- **Q-6** — ADR-DD8: H2 (tool-output relevance) and H3 (operator-agent proposal scope gate) are specified but deferred. Confirm v1 is H1 only?
- **Q-3** — `decision_log` retention: keep indefinitely locally (recommended — it becomes labels), or cap?
- **Q-4** — Accept that `diagnosis_episodes` / `decision_log` are excluded from the browser snapshot (volume-backup only)?
- **Q-5** — Default abstain band 0.2–0.8 and trigger thresholds: accept defaults, revisit after AC-DD1?
