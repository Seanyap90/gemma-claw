# OpenRouter Integration — Specification & Backlog

**Status:** Approved for build (v1 = chat + structured output). Feasibility verified by code trace, official docs, and a passing 19-check simulation (`scratchpad/openrouter-sim.mjs`).
**Verdict:** Low-risk, high-compatibility. OpenRouter is an OpenAI-compatible `/chat/completions` provider; the engine layer already models exactly this shape (`AnthropicEngine` is a chat-only cloud engine). No architecture change required — this is an additive provider.

---

## 1. Feasibility & compatibility findings

| Concern | Finding | Source |
|---|---|---|
| Chat endpoint | OpenAI-compatible: `POST https://openrouter.ai/api/v1/chat/completions`, `Authorization: Bearer <key>`, identical SSE streaming (`choices[0].delta.content`, `[DONE]`) | OpenRouter Quickstart + sim |
| Key prefix | `sk-or-v1-...` (starts `sk-or-`) | Multiple (LibreChat, key-tester, blogs) |
| Structured output | `response_format: {type:"json_schema", json_schema:{name, schema, strict:true}}` supported on OpenAI (GPT-4o+), Gemini, Anthropic (Sonnet 4.5/Opus 4.1+), Fireworks, most OSS. **Unsupported model → request fails with an explicit error** (no silent degradation). | OpenRouter Structured Outputs docs |
| Model IDs | `provider/model` slugs, e.g. `openai/gpt-4o-mini`, `openai/gpt-4o`, `anthropic/claude-3.5-sonnet` | Quickstart |
| Optional headers | `HTTP-Referer` (site URL) + `X-Title` (app name) — attribution/leaderboards only, no functional effect | App Attribution docs |
| Embeddings / audio | **Recently added** (blog dated 2026-07-16) but newer, less battle-tested; request/response shape-parity with OpenAI **not yet verified**. **Out of v1 scope** — v1 declares these unsupported (same as Anthropic today). | OpenRouter blog (single source — treat as unconfirmed) |

**Bottom line:** the OpenRouter chat engine ≈ `OpenAIEngine`'s chat/structured paths + different base URL + `provider/model` default IDs + chat-only capabilities. It behaves like the existing `AnthropicEngine`: chat + structured work; transcription/TTS/embeddings are unsupported and already gracefully gated by `router.ts` / `capabilities()` (podcast TTS via `PodcastPanel.tsx:74`, embeddings via `resilient.ts`).

## 2. Design decision

**Chosen: a dedicated `OpenRouterEngine` class** mirroring `AnthropicEngine` (separate file, chat-only capabilities, `unsupported` throwers for the other three methods).

- *Rejected — parameterize `OpenAIEngine` with a base URL:* would turn `capabilities` into mutable instance state and risk exposing whisper/TTS/embeddings methods that 404 on OpenRouter, endangering the already-shipped OpenAI path for a ~40-line DRY gain.
- *Rejected — extract a shared `openaiCompatibleChat()` helper:* right move only at a third consumer; for two it's premature abstraction with more blast radius than the duplication it removes.

Duplication cost (~40 lines of well-understood SSE parsing) is the failure mode we can best afford; regressing the working OpenAI engine is not.

## 3. Integration points (verified in code)

- `src/lib/types.ts:16` — `Provider` union.
- `src/lib/engine/keys.ts` — `detectProvider()` prefix matching (**order-sensitive**).
- `src/lib/engine/index.ts:32` — `createEngine()` provider switch.
- `src/lib/app.tsx:49-56` — real generation-time wiring: `detectProvider(key)` → `createEngine({provider, apiKey, model: prefs.cloudModel || undefined})`. `cloudModel` already flows to the engine's model override.
- `src/pages/Settings.tsx` (lines 67, 159, 162-166) and `src/pages/Onboarding.tsx` (lines 87, 90-94) — provider badge/placeholder/error copy, currently a 2-way `anthropic ? … : "OpenAI"` ternary that would mislabel OpenRouter.
- `src/lib/engine/engine.test.ts` — test templates (OpenAI/Anthropic engine tests + `createEngine` describe block).

## 4. Risks (what-would-make-this-wrong / how-noticed / response)

1. **User picks a `cloudModel` that lacks structured-output support** → `structured()` (flashcards, quiz, notes, title) fails. *Noticed:* clean `EngineError` at first generation, not corrupt data. *Response:* default to `openai/gpt-4o*` (structured-capable); document the constraint; surface the error message.
2. **`detectProvider` ordering bug** (`sk-` checked before `sk-or-`) → OpenRouter keys silently routed to OpenAI and fail auth. *Noticed:* T9 ordering test; auth error on save. *Response:* `sk-or-` branch precedes `sk-` (enforced by test).
3. **Embeddings/audio assumed available** → search/podcast break. *Response:* v1 declares them unsupported; identical to current Anthropic behavior, already gated.

**Earliest failure signal:** if the design is wrong, the first observable is either (a) the T9/T10 unit tests failing at build time, or (b) an OpenRouter key saving successfully but chat returning a 401/model error on first message — visible immediately in the Settings "Save & validate" step. Pre-committed response: fix ordering / default model; do not ship past a red `engine.test.ts`.

---

## 5. Backlog — focused functional tasks (for Haiku, in dependency order)

Each task is independently verifiable. `npm run build` (tsc) and `npx vitest run src/lib/engine` must stay green.

### T1 — Add `"openrouter"` to the `Provider` type
- **File:** `src/lib/types.ts:16`
- **Change:** `export type Provider = "openai" | "anthropic" | "openrouter";`
- **Done when:** tsc surfaces missing switch cases in `index.ts` and the badge ternaries (expected; fixed in T4–T6).

### T2 — Detect OpenRouter keys
- **File:** `src/lib/engine/keys.ts`, inside `detectProvider()`
- **Change:** add `if (k.startsWith("sk-or-")) return "openrouter";` **before** the `if (k.startsWith("sk-")) return "openai";` line.
- **Critical:** ordering — `sk-or-` must precede the bare `sk-` fallback.
- **Done when:** T9 passes.

### T3 — Create `OpenRouterEngine`
- **File:** new `src/lib/engine/openrouter.ts`
- **Model it on `src/lib/engine/anthropic.ts` (class shape) + `src/lib/engine/openai.ts` (chat/structured bodies):**
  - `readonly mode = "cloud"`, `readonly provider = "openrouter"`.
  - `BASE_URL = "https://openrouter.ai/api/v1"`.
  - `constructor(apiKey, modelOverride?)`.
  - `capabilities()` → `{ chat: true, transcription: false, tts: false, embeddings: false }`.
  - `headers()` → `Content-Type`, `Authorization: Bearer <apiKey>`, plus optional `"HTTP-Referer": "https://knowledgeos.app"` and `"X-Title": "KnowledgeOS"`.
  - `resolveModel(tier)` → `modelOverride` if set, else `tier === "strong" ? "openai/gpt-4o" : "openai/gpt-4o-mini"`.
  - `complete()` → **copy `OpenAIEngine.complete()` verbatim** (identical SSE parse); only base URL/headers differ.
  - `structured()` → **copy `OpenAIEngine.structured()` verbatim** (`response_format` json_schema, `strict: true`, parse `choices[0].message.content`).
  - `transcribe()`, `tts()`, `embed()` → `throw new EngineError(UNSUPPORTED_MESSAGE, "unsupported")` (copy Anthropic's pattern + message wording, s/Anthropic/OpenRouter/).
  - `validate()` → mirror `OpenAIEngine.validate()`, but note OpenRouter's `GET /models` may be unauthenticated. Prefer `GET https://openrouter.ai/api/v1/key` (auth-gated) and map 401→`auth`; if unverified, fall back to a minimal `POST /chat/completions` with `max_tokens:1` like `AnthropicEngine.validate()`. Leave a `// TODO: confirm cheapest auth-gated endpoint` comment.
  - `toNetworkError()` / `mapError()` → copy from `openai.ts`, swap "OpenAI"→"OpenRouter", drop the OpenAI-project-Limits wording.
- **Done when:** T10 passes.

### T4 — Route `"openrouter"` in `createEngine`
- **File:** `src/lib/engine/index.ts`
- **Change:** import `OpenRouterEngine`; add `case "openrouter": return new OpenRouterEngine(opts.apiKey, opts.model);`. Update the `default` error string to `"A provider (openai, anthropic, or openrouter) is required for cloud mode."`.
- **Done when:** T11 passes.

### T5 — `providerLabel` helper (DRY the UI badge)
- **File:** `src/lib/engine/keys.ts`
- **Change:** `export function providerLabel(p: Provider): string` → `{ openai: "OpenAI", anthropic: "Anthropic", openrouter: "OpenRouter" }[p]`.
- **Done when:** unit test asserts all three labels.

### T6 — Settings.tsx provider UI
- **File:** `src/pages/Settings.tsx`
- **Changes:** (a) line ~67 error → `"Key must start with sk- (OpenAI), sk-ant- (Anthropic), or sk-or- (OpenRouter)."`; (b) line ~159 placeholder → add "or sk-or- (OpenRouter)"; (c) lines ~162-166 badge → use `providerLabel(provider)` instead of the 2-way ternary.
- **Done when:** badge shows "OpenRouter" for an `sk-or-` key; tsc green.

### T7 — Onboarding.tsx provider UI
- **File:** `src/pages/Onboarding.tsx`
- **Changes:** line ~87 placeholder add `sk-or-...`; lines ~90-94 badge → `providerLabel(provider)`.
- **Done when:** badge shows "OpenRouter"; tsc green.

### T8 — Onboarding/Settings capability copy
- **Files:** `src/pages/Onboarding.tsx` (cloud ModeCard body), `src/pages/Settings.tsx` (cloud helper text)
- **Change:** mention OpenRouter as a supported key. Note that (v1) OpenRouter covers chat/notes/quiz/flashcards; audio (podcast voices, transcription) and embeddings-backed search need an OpenAI key or local mode — same limitation as an Anthropic key today.
- **Done when:** copy is accurate; no capability over-promise.

### T9 — Unit tests: `detectProvider`
- **File:** `src/lib/engine/engine.test.ts` (new `describe("detectProvider")`) or new `keys.test.ts`
- **Cases:** `sk-or-v1-x`→"openrouter"; `sk-ant-x`→"anthropic"; `sk-proj-x`→"openai"; `sk-x`→"openai"; `""`/`"nope"`→null; **ordering:** `sk-or-v1-x` is NOT "openai".

### T10 — Unit tests: `OpenRouterEngine`
- **File:** `src/lib/engine/engine.test.ts` (mirror the OpenAI + Anthropic blocks; reuse `streamResponse`/`jsonResponse`/`mockFetch` helpers)
- **Cases:** complete() parses an OpenRouter SSE stream → concatenated text + ordered deltas; request URL is `https://openrouter.ai/api/v1/chat/completions`; `Authorization` header is `Bearer <key>`; default model `openai/gpt-4o-mini` (fast) / `openai/gpt-4o` (strong); constructor override flows to `body.model`; structured() sends `response_format {type:"json_schema", json_schema:{name, strict:true}}` and parses content; `capabilities()` chat-only; transcribe/tts/embed reject with `kind:"unsupported"`; validate() maps 401→`auth`.

### T11 — Update `createEngine` test
- **File:** `src/lib/engine/engine.test.ts` (`describe("createEngine")`)
- **Add:** `createEngine({mode:"cloud", provider:"openrouter", apiKey:"sk-or-x"})` is `instanceof OpenRouterEngine`.

### T12 (follow-up, NOT v1) — Evaluate OpenRouter embeddings/audio
- **Blocked on:** verifying `/api/v1/embeddings` and `/api/v1/audio/*` request/response shape-parity with OpenAI's. If confirmed, flip the relevant `capabilities()` flags and add real method bodies + tests. Keep separate from v1 so the chat path ships clean.

---

## 6. Simulation

`scratchpad/openrouter-sim.mjs` reproduces the proposed `detectProvider` ordering and a minimal `OpenRouterEngine` against a mocked OpenRouter SSE stream. Run: `node scratchpad/openrouter-sim.mjs` → **19 passed, 0 failed**. Covers detection ordering (incl. no-regression for OpenAI/Anthropic), createEngine routing, SSE parse, default/override model IDs, auth header, structured `response_format`, chat-only capabilities, and unsupported-method throwing.
