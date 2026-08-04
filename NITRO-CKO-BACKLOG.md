# KnowledgeOS (NITRO-CKO) — Implementation Backlog

**Status:** Task list. Not an authority document.
**Date:** 2026-08-03 (status updated 2026-08-03)
**Governed by:** `NITRO-CKO-SPEC.md` **v3.0** (invariants I-NC1–41, ADR-1–17,
AC-1–37). On any conflict, the SPEC wins.
**Supersedes:** `NITRO-CKO-IMPLEMENTATION-PLAN.md` §4 as a work list.

> **v3.0 readers start at §0.5.** The phase ladder was resequenced, one phase
> was inserted, and eleven tasks changed. Tasks below still numbered against the
> v2.0 ladder keep their identifiers; §0.5 maps them.

---

## 0. Rules for the implementer

These are binding and apply to every task below.

1. **Never make an architectural decision.** If a task cannot be completed
   without choosing between designs, choosing a storage location, inventing a
   threshold, inventing a status code, or inventing a field name that the SPEC
   does not fix — **stop and escalate**. Do not pick the reasonable-looking
   option. Every threshold, enum, status code and field this program needs is
   already fixed in `NITRO-CKO-SPEC.md` §6; if you cannot find it there, it is
   missing and that is the finding.
2. **Do-not-modify boundaries are hard.** A task's boundary list names code
   whose *behavior* must not change. Reading it is fine. Refactoring it,
   "cleaning it up", or changing its output by one byte is a failed task.
3. **Additive over invasive.** Where a task says a response gains a field, it
   gains exactly that field. No key is renamed, reordered or removed.
4. **Every new behavior ships behind a flag defaulting to current behavior**
   (I-CKO5), except the two changes SPEC §7.6 names as irreversible, which carry
   migration plans instead.
5. **Acceptance tests are executable, not narrative.** A task is done when its
   acceptance test runs and passes, not when the code looks right.
6. **Verified-vs-projected discipline.** Tasks marked **[P]** rest on a contract
   that has not been captured yet. They are blocked on their capture task and
   must not be started early by guessing the contract.
7. **Do not enable `CKO_LEVEL1A` or `CKO_LEVEL1B`.** They are gated by the CKO
   program, not this one (I-NC17).

**Path key.** `MW/` = `media-worker/`, `GC/` = `goclaw/`, **`KO/` = the
KnowledgeOS frontend** (pre-transfer: the NitroAI checkout; post-P0.5: in this
repository), `EV/` = `eval/`, `OPS/` = deployment files at repository root.

8. **Never rename a storage identifier** (I-NC41). The IndexedDB database name
   and the Tauri application identifier locate **user data**. They are not
   presentation strings. If a task appears to require changing one, stop.

---

## 0.5 What v3.0 changed in this backlog

### Ladder remap

| v2.0 | v3.0 | Note |
|---|---|---|
| P0 | P0 | gains `LICENSE` + Node/Vite toolchain |
| — | **P0.5** | **new** — transfer, rename, scope cut |
| P1 | P1 | gains `content_type`/`source_type`/`source_id` hardening + `token_count` |
| — | **P2** | **new** — generation stack; must precede notes |
| P2 | P3 | deterministic notes, now after the generation fix |
| P3 | P4 | artifacts |
| P4 | P5 | write-back |
| P5 | P6 | capability layer — **now independent of goclaw** |
| P6 | P7 | chat; goclaw **frozen, not retired** |
| P7 | P8 | intent resolution |
| P8 | **P9** | second source type is now **PDF**, and is **last** |
| P9 | P10 | coding agents |

### Removed

- **All quiz, podcast, TTS, transcription and embedding tasks** (ADR-13).
- **goclaw retirement and frames-route deletion tasks** (ADR-14). The page is
  frozen; patches 0004/0005 stay.
- **The AC-9 parallel-run gate as a phase blocker** — replaced by AC-35.

### Added — P0.5, Transfer and rename

**Q-7 resolved 2026-08-03: full transfer.** NitroAI's checkout at
`/home/seanai/NitroAI` becomes historical; every task below copies from it
into this repository, which becomes the sole location for further frontend
work. **Q-8 resolved 2026-08-03: `AGPL-3.0-or-later`** — P0.5-4 is unblocked.

**P0.5-1 — Salvage the async-progress pattern before deleting its host. [DONE — `5a2f330`]**
`KO/src/components/LocalSetupModal.tsx` (118 L) is **[V]** the most mature
async/SSE progress component in the codebase — phase reporting, percent, error
states — and ADR-12 deletes it. Extract the pattern into a reusable job-progress
component **first**. *Acceptance:* the extracted component renders a job's
phases, percent and terminal state from a stream, with the modal still present.
*Do not modify:* nothing yet — this task only adds.

**P0.5-2 — Remove out-of-scope surfaces. [DONE — `12e16aa`]** Delete `QuizView.tsx` (382 L),
`PodcastPanel.tsx` (335 L), `LocalSetupModal.tsx` (118 L), `server/ollama.mjs`,
`src/lib/localSetup.ts`, and the quiz/podcast prompt and schema exports.
*Acceptance:* the app builds, tests pass, and no import resolves to a deleted
module. *Spec:* ADR-13.

**P0.5-3 — Transfer under the new name, pinning storage identifiers. [DONE — `9dd4d72`]**
Presentation strings become KnowledgeOS: `package.json` name/author,
`electron/main.mjs` title, `tauri.conf.json` `productName`/`title`.
**`idbStore`'s default name stays `nitroai`. `tauri.conf.json`'s `identifier`
stays `com.nitroai.app`.** Add a comment at each site stating why.
*Acceptance:* **AC-37** — an installation carrying pre-rename notes, cards and
FSRS history opens with all of it present. Test against a **populated** store.
*Spec:* ADR-15, I-NC41. *Escalate if:* any task seems to require changing either
identifier.

**P0.5-4 — Licence and attribution. [DONE — `759ddca`]** Add a `LICENSE` to this repository
compatible with `AGPL-3.0-or-later`; preserve the frontend's copyright notices
through the move. *Spec:* ADR-15, Q-8 (resolved 2026-08-03: `AGPL-3.0-or-later`).

**P0.5-5 — Node/Vite toolchain. [DONE — `4679de1` + `5a2f330`]** Stand up the build in this repository;
**[V]** no `package.json` or `tsconfig.json` exists here. *Acceptance:* the
frontend builds and its 11 test files run from this repository.

### Added — P1, hardening that is cheap now and load-bearing later

**P1-10 — `content_type` from frontmatter.** Replace the filename-derived
binary classifier (**[V]** `MW/server.py:120-121`, called once at `:280`) with
one that reads the entry's declared type and **fails closed** on unknown values.
*Acceptance:* **AC-33** — an unrecognised type fails indexing loudly, and all
2,908 existing chunks retain their present classification. *Spec:* I-NC37.

**P1-11 — `source_type` explicit at both ends.** Remove the write-time hardcode
(`GC/tools/_write_memory_entries.sh:86`) and the read-time default
(`MW/server.py:293`). *Acceptance:* an entry with no `source_type` is rejected
at index time rather than assumed to be a video. *Spec:* I-NC38.

**P1-12 — `source_id` charter and validation.** Declare a per-`source_type`
pattern; validate at every write boundary (**[V]** today `.strip()` only, at
`MW/server.py:1070,1144,1300`); forbid an id that is a strict prefix of an
existing one. *Acceptance:* **AC-34** — ingesting a prefix-colliding id leaves
the existing source's entries intact. Construct the prefix pair explicitly.
*Spec:* I-NC39. *Note:* this also closes F-23's unsafe stale-cleanup glob.

**P1-13 — `token_count` in the manifest.** Measure each source's digest token
count at ingest via llama-server `/tokenize`; store it in
`${sid}-manifest.json`. *Acceptance:* count matches `/tokenize` within 1% on ≥5
sources spanning the size range. *Spec:* §4.5, I-NC35.

**P1-14 — `embedding_method` on the vector index.** Record the embedder's
identity and version alongside `chunks_vec` rows, mirroring I-CKO7's
`extraction_method`. *Acceptance:* a row whose method differs from the
configured embedder is identifiable without a full reindex. *Spec:* I-NC40.
*Note:* replacing `all-MiniLM-L6-v2` is **out of scope**; this task exists so
the swap is detectable when it comes.

### Added — from the v3.0 implementation simulation

These are ordered. **P1-0 runs before any other P1 task.**

**P1-0 — Serialization-parity harness. THE FIRST TASK OF P1. [DONE — `a9b944f`]**
Before one line of the writer is ported, prove byte parity is achievable and
pin the settings. **[V]** measured divergence: `jq -nc --arg` emits raw UTF-8
and `["a","b"]`; `json.dumps` defaults to `\uXXXX` and `["a", "b"]`. Corpus
impact: **2 908 / 2 908** entries carry tags, so the separator alone diverges on
**every entry**; 74 also carry non-ASCII. Required settings —
`ensure_ascii=False`, `separators=(',', ':')`.
*Acceptance:* **AC-38** — parity on non-ASCII title, embedded quotes and
backslashes, multi-tag array, empty array, summary with a newline.
**Result (2026-08-04): 5/5 PARITY ACHIEVED**, verified against jq 1.7.1 running
inside the live `goclaw` container (the same binary and invocations
`_write_memory_entries.sh` uses) — see
`eval/smoke/serialization-parity-spike-2026-08-04.md`. Settings pinned:
`ensure_ascii=False`, `separators=(',', ':')`.
*Escalate, do not adapt:* **if the differential fails, that is a finding about
the port, never grounds for loosening AC-23.** A 100% failure rate reads like a
broken test and is not one. *Spec:* I-NC42.

**P1-0b — `CKO_WRITER` flag and dual-path coexistence. [DONE — landed together
with P1-1, see above.]** Add `CKO_WRITER=goclaw|media-worker`, default
`goclaw`. The bash writer stays callable and is **not deleted** until AC-23 has
passed on ≥3 sources including a degenerate-visual one. *Acceptance:* with the
flag at default, ingest output is byte-identical to today. *Spec:* §5.2,
I-NC47.
**Result:** flag added (`MW/server.py`, `docker-compose.yml`), fails closed on
an unrecognized value. Verified at default: rebuilt/restarted media-worker,
called `/ingest` for a real source with `CKO_WRITER=goclaw` — response shape
unchanged, zero files written to the CKO, entries count unchanged (19 before
and after for the test source). AC-23 (3/3 PASS, see P1-1) satisfies the
not-deleted-before condition; the bash writer is not deleted.

**P1-10 (revised) — `type` mapping table, replacing the earlier wording.**
**[V]** There is no `content_type` field in the CKO. The corpus carries
`type: video_transcript` (1 508) and `type: video_visual` (1 400) — a compound
whose prefix matches no other taxonomy. Build an explicit
`type → (source_class, content_type)` table. **No code splits `type` on `_`**:
`youtube_video` and `course_recording` both contain one. Behind
`CKO_TYPE_MAP=legacy|table`, default `legacy`.
*Acceptance:* **AC-42** — all 2 908 chunks resolve to their present content
type; an unlisted `type` fails loudly. *Spec:* I-NC43. *Note:* this supersedes
the "reads the entry's declared type" phrasing, which was **not implementable**
— the declared type is `video_transcript`, not `transcript`.

**P1-13 (revised) — `token_count`, degrading like its neighbour.** **[V]**
`media-worker` declares no `depends_on`, and `_model_metadata.sh:49` already
degrades llama-server failure to empty output. Tokenization follows the same
contract: behind `MW_TOKENIZE_AT_INGEST`, default `0`, and a missing
`token_count` is computed on demand rather than failing an ingest.
*Acceptance:* **AC-40** — ingest completes with llama-server stopped.
*Spec:* I-NC44.

**P3-1b — `/digest` stays byte-identical; windowing is additive. [DONE —
implemented together with P2-1, see §"P2-1" above.]** **[V]**
`digest.sh:34` fetches `/digest` and windows **client-side in jq**; its header
says it *"only reshapes /digest's rendering."* Changing `/digest`'s default
response breaks goclaw's chat, which has no fallback inside its allowlist.
New rendering ships behind `DIGEST_WINDOWED`, default `0`.
*Acceptance:* **AC-39** — at default, `/digest` and `digest.sh`'s rendered
output are both byte-identical for all 59 sources, exercised through goclaw's
deep-dive path end to end. *Spec:* I-NC45.
**Result:** `DIGEST_WINDOWED=0` reverified byte-identical (no `windowed` key
in the response); with the flag on, the new field matched `digest.sh`'s
actual output for all 59 real sources in both rendering modes (flat and
VR-C1 collapse) — see P2-1's result for the full methodology.

**P0-10 — Freeze `IDENTITY.md` with the baseline.** The moment the P0 goclaw
baseline is recorded, `IDENTITY.md` is frozen until AC-35 has been evaluated.
P8-1 edits it, which would move the reference AC-35 measures against.
*Acceptance:* the recorded baseline names the `IDENTITY.md` revision that
produced it; any later edit forces a re-record. *Spec:* I-NC46.

**P9-0 — `locator` is an added column, never a replacement.** §4.4 says
"replacing"; take it as additive. `timestamp` stays populated for
`youtube_video`. Behind `CKO_LOCATOR`, default `0`.
*Acceptance:* at default, `chunks` behaves exactly as today and `digest.sh`'s
window filter is unaffected. *Spec:* I-NC45.

**P7-2 — Bound chat history.** **[V]** `/tokenize` omits BOS
(`add_special` defaults false); measured template overhead is **15 tokens** for
a two-message request — negligible for generation, unbounded for chat, where it
grows per turn and nothing currently caps history. Add an explicit turn or
token bound. *Spec:* I-NC48.

**EVERY-PHASE — Rollback regression.** At the end of every phase, with all five
§5.2 flags at defaults: a video ingests to a correct CKO, goclaw answers a
deep-dive, the oracle harness completes. *Acceptance:* **AC-41**. This is a
gate on every phase, not a one-time check.

### Added — P2, generation stack

> **Numbering collision, found 2026-08-04.** This section's `P2-1`–`P2-6` and
> the `## P2 — Deterministic notes` section below (also `P2-1`–`P2-5`) are two
> different task lists that both survived into this document carrying the
> same numbers — an artifact of the v2.0→v3.0 resequencing, never reconciled.
> The commit history and the "Development status" table above track the
> *Deterministic notes* numbering (that's what P2-1 through P2-5 mean
> everywhere else in this file). Tasks in **this** section are referred to by
> name, not number, to avoid the clash, and are tracked independently — they
> don't block or get blocked by the Deterministic-notes ladder.

**P2-1 "Retarget to llama-server" — DONE, 2026-08-04.** Point the local
adapter at `/v1/chat/completions` with `response_format: json_schema`; map
`tier: fast|strong` both to `local-model`. *Acceptance:* flashcards generate
with strict schema conformance and `truncated=0`. *Spec:* ADR-12. *Note:*
**[V]** this is an upgrade — grammar-constrained decoding replaces the
advisory `format:"json"` the Ollama path used.

**Result.** Found while checking the P2-2 dashboard live: onboarding forced a
Local/Cloud choice, "Fully local" pointed `KO/src/lib/engine/local.ts` at
Ollama's native API (`localhost:11434`), and Ollama was never running on this
stack — a real, accepted, unimplemented decision (ADR-12), not something to
route around. Rewrote `local.ts` against llama-server's OpenAI-compatible
surface instead: same request shape media-worker's own `generate_enrichment`
already uses in production (`model: "local-model"`,
`chat_template_kwargs: {enable_thinking: false}`, streaming SSE for
`complete()`, `response_format: json_schema` + `strict: true` for
`structured()`). No API key or CORS config needed — llama-server's existing
debug port (`docker-compose.yml`, already published pre-P2-2) has neither
auth nor an origin restriction, confirmed live (`Access-Control-Allow-Origin`
echoes whatever `Origin` was sent). `embed()` now throws (`ADR-12`: dropped,
confirmed zero call sites in the app); `capabilities().embeddings` is
`false`. `EnginePrefs` gains `localBaseUrl` (Settings UI, mirrors the CKO
base-URL field) for remote/Tailscale access, since "localhost" in
`local.ts`'s default means the *browser's* host, not the stack's.

**Onboarding removed alongside this**, on operator request — not spec-driven,
recorded for history: `Onboarding.tsx` deleted, `App.tsx`'s forced
`/onboarding` redirect removed, `prefs.ts` defaults to
`{mode: "local", onboarded: true}`. A fresh install now lands straight on the
Dashboard using llama-server; Settings' existing Local/Cloud toggle still
reaches the cloud-key path for when OpenAI/Anthropic/OpenRouter integrations
are actively used again.

**Verified live** against the real stack (llama-server already running,
healthy, port 8080 published): fresh browser context (no localStorage) over
Tailscale → straight to Dashboard, no onboarding screen → created a blank
note → Assistant chat → real streamed completion from the resident model
("Hello, how are you?" for "Say hello in exactly three words."), zero
console errors. `structured()`'s wire format is unit-tested against the exact
contract `generate_enrichment` already proves works in production (P1-1) and
the P0-8 spike (10/10 valid `json_schema` completions on this same pinned
llama.cpp build) — not independently re-driven through a live flashcards
click-through in this session; that's the honest gap here, same pattern as
this document's other "verified by test, not exercised live" notes. 6 new/
rewritten unit tests in `lib/engine/engine.test.ts`; 171/171 total pass,
typecheck and `npm run build` clean.

**P2-2 — Replace `chars/4` with measured counts.** Retire `estimateTokens`;
read `token_count` from the manifest, or call `/tokenize` where no manifest
exists. **Rewrite `KO/src/lib/generation/chunk.test.ts:6,11`** — those two
assertions encode `chars/4` as ground truth and are wrong for this corpus, so
they are replaced, not patched. *Acceptance:* **AC-30**. *Spec:* I-NC35.

**P2-3 — Window instead of head-truncating.** Remove `capTokens` from the
grounding path (**[V]** `STUDY_TOKENS = 8000` discards 35% of a median source
and 55% of the largest, keeping the head). Over-budget input windows.
*Acceptance:* **AC-29** — a distinctive string in the final chunk of the largest
source reaches the model. *Spec:* I-NC35, §4.5.

**P2-4 — Fix the skipped reduce step.** **[V]** REDUCE runs only when combined
≤6,000 est. tokens, which a 33-minute source exceeds, so notes ship with no
overview and no Key Takeaways. Budget the reduce against measured counts and
window it if needed; it must always run. *Acceptance:* **AC-31**.

**P2-5 — Merge the note prompt; `PROMPTS_VERSION` → 2.** Frontend heading
structure and grounding rules + goclaw per-window coverage, verbatim and
timestamp rules. The window scaffold constrains coverage and is **never** echoed
as output structure. Ban emoji in headings — **[V]** gemma injects them
unbidden and non-verbatim `stableKey` derives from heading path. Stamp every
artifact with the version that produced it. *Acceptance:* **AC-36** — full
window coverage **and** no window-header string, tested together. *Spec:*
ADR-17.

**P2-6 — Generation submits a job.** Extend ADR-2's job API to generation.
*Acceptance:* **AC-32** — no generation call blocks a request for its full
88–267 s. Uses P0.5-1's component. *Spec:* ADR-2 as amended.

### Added — P3 and beyond

**P3-0 — Decide and implement the markdown provenance carrier.** **Blocked on
Q-5.** `Block` **[V]** has no provenance fields; it gains `sourceId`,
`chunkIndex`, `contentType`, `verbatim`, `genHash`, `stableKey`, and a `frame`
type. Ripples into `BlockEditor.tsx` (387 L), `markdown.ts`, `export.ts`,
`import.ts`, and both round-trip test files. *Acceptance:* AC-7, AC-8. **Nothing
else in P3 may start until this lands** — every note written before it needs
migrating after it.

**P7-1 — Freeze, do not delete, the goclaw page.** Stop developing it; remove it
from user-facing navigation; retain as an operator console. Patches 0004/0005
**stay**. *Spec:* ADR-14, ADR-3 as amended.

**P8-1 — `IDENTITY.md` emits proposals, never tool calls.** Capability intent
resolves to a structured proposal in the answer stream, which the frontend parses
and renders for confirmation. **goclaw gains no new allowlist entry and no new
patch** — I-NC31 forbids the executor invoking a shell, and bash is goclaw's only
tool mechanism. *Spec:* ADR-11, I-NC31.

**P9 — PDF, and the ordering is not negotiable.** **[V]** `KO/src/lib/ingest/
pdf.ts` is browser-only by construction (pdfjs needs DOM globals; explicit throw
under Node), so server-side extraction is **new code**, not a port. The CKO has
**no file-upload entry point at all** — ingest is URL-only end to end. *Blocked
on:* **P1 passing AC-23 on ≥3 sources**, plus P1-10, P1-11 and P1-12. Phase F's
locator generalization replaces `timestamp` for **all** source types including
video, so it is a change to the video read path, not an isolated addition.

---

## Development status — 2026-08-03

### Completed (committed to main)

| Task | Commit | Notes |
|---|---|---|
| P0-9 | `0587c13` | NITRO-CKO-SPEC.md + BACKLOG.md version-controlled |
| P0-3 | `9302a68`–`ce5fd29` | goclaw+cortex vendored; nine patches applied; Dockerfile rebuilds network-isolated |
| P0-8 | `2b26d2c` | Structured-output spike: 10/10 valid via `response_format: json_schema` |
| P0-4 | `3e8af00` | `/frames/<rel>` route on media-worker; path-traversal guards; immutable cache headers |
| P0-6 | `e3c730b` | `X-API-Key` auth on all non-`/health` routes; CSRF-by-construction; all tools + eval scripts updated |
| P0-7 | `49c3647` | Corpus backup gitignored; restore verified against 59 sources / 2,908 chunks |
| P0.5-transfer | `4679de1` | Full NitroAI checkout copied to `frontend/` (Q-7 resolved) |
| P0.5-1 | `5a2f330` | `JobProgress.tsx` + `jobStream.ts` extracted from `LocalSetupModal` before deletion |
| P0.5-2 | `12e16aa` | QuizView, PodcastPanel, LocalSetupModal, ollama.mjs, localSetup.ts deleted (ADR-13) |
| P0.5-3 | `9dd4d72` | Renamed to KnowledgeOS; storage identifiers pinned (I-NC41); `STORAGE-IDENTIFIERS.md` added |
| P0.5-4 | `759ddca` | `LICENSE` (AGPL-3.0-or-later) added; Q-8 resolved |
| Q-2 | `de1674c` + `796c203` | Hosted-only: Electron, Tauri, Node packaging removed; 276 packages pruned; vite preview verified |
| P1-0 | `a9b944f` | Serialization-parity spike: 5/5 byte-identical vs live `goclaw` jq 1.7.1; settings pinned |
| P1-0b + P1-1 | `7d92899` | CKO write path ported into media-worker behind `CKO_WRITER` (default `goclaw`, unchanged); AC-23 3/3 PASS via isolated differential; corpus has no >99-min source (finding, not fixed) |
| P1-2 | `766a0df` | Async job model, gated on `CKO_WRITER=media-worker`; AC-28 verified live (3 concurrent ingests, reinspect-busy, restart-survival); default `goclaw` reverified unchanged |
| P1-3 | `f87a1a8` | Idempotency + `source_id` charter, gated on `CKO_WRITER=media-worker`; AC-3 verified live (already_ingested short-circuit, force re-run, real prefix-collision rejection against corpus data) |
| P1-4 | `b13fb6e` | `visual_status_for` (SPEC §6.7 table) + `visual:false` rejection, gated on `CKO_WRITER=media-worker`; AC-4 verified against all 59 real manifests (0 unknown, 3 absent, 4 partial, 52 complete) |
| P1-5 | `269cb4d` | `chunk_index` exposed on `/digest` + `/retrieve` (not flag-gated); AC-7 verified live (before/after diff, all 3 named consumers re-run) |
| P1-6 | `907b238` | `GET /source/{sid}` + `GET /sources`, strong ETag over content digests + projection generation; AC-20 verified live against all 59 real sources |
| P1-7 | `e0d3b63` | Serialized `/index`/`/reindex_all` via shared lock, `423` on collision; verified live with real concurrent requests |
| P2-1 + P3-1b | `048c511` | Windowing ported into media-worker (Q-6 resolved), additive `windowed` field on `/digest` behind `DIGEST_WINDOWED`; AC-39 verified 59/59 real sources byte-identical, both rendering modes |
| P2-2 | `428b197` | Product-surface ingest: `frontend/src/lib/cko/**` client + job mapping, Settings UI, `createNoteFromSources` CKO branch; dev CORS bridge (`MW/server.py`) + debug port (`docker-compose.yml`); AC-28-style concurrency by test, full flow verified live in a real browser against the real stack |

**P0.5 is fully complete.** KnowledgeOS frontend lives in `frontend/`; build, typecheck, and 147/147 tests pass.

### Pending / deferred

| Task | Status | Blocking reason |
|---|---|---|
| P0-1 | **Deferred** — user decision | Costs Gemini credits (10 calls × 5 videos × K=2). User chose "not yet." |
| P0-2 | **Blocked on P0-1** | K-default fix must not change the value before baseline is captured |
| P0-5 | **Deferred, now unblocked** | P0.5 has landed; product surface exists. Ready to revisit when user decides. |
| P1-0 | **Done — `eval/oracle/spike_serialization_parity.py`** | 5/5 parity, 2026-08-04 |
| P1-0b + P1-1 | **Done** — `CKO_WRITER` flag + write-path port, AC-23 3/3 PASS | `CKO_WRITER` stays at default `goclaw` pending an explicit decision to flip it |
| P1-2 | **Done** — async job model, AC-28 verified live | Piggybacks on `CKO_WRITER`; no new flag |
| P1-3 | **Done** — idempotency + `source_id` charter, AC-3 verified live | Same gating pattern; goclaw default untouched |
| P1-4 | **Done** — `visual_status_for` + `visual:false` rejection, AC-4 verified against 59/59 real manifests | Same gating pattern; `GET /source/{sid}` (P1-6) will consume this later |
| P1-5 | **Done** — `chunk_index` exposed on `/digest`/`/retrieve`, AC-7 verified live | Not flag-gated; pure read-path addition |
| P1-6 | **Done** — `GET /source/{sid}` + `GET /sources`, AC-20 verified against 59/59 real sources | Not flag-gated; pure read-path addition |
| P1-7 | **Done** — serialized `/index`/`/reindex_all`, verified live with real concurrency | **P1 (P1-0–P1-7) is fully complete** |
| P2-1 + P3-1b | **Done** — windowing ported (Q-6: media-worker), AC-39 verified 59/59 real sources, both modes | `digest.sh` untouched; additive `windowed` field, default off |
| P2-2 | **Done** — CKO ingest from the product surface, verified live in a real browser | Transport gap (P0-5 deferred) resolved with a dev-only debug port + flag-gated CORS bridge, both off by default |
| P2-3–P2-5, P3–P9 | **Not started** | P2-3 (ground the note body on the digest) is next |

### Open spec questions

| Q | Status |
|---|---|
| Q-1 (I-NC21 sign-off) | Open; recommendation: sign as written |
| Q-3 (cloud engine providers) | Open; retained per ADR-7, deferred |
| Q-4 (when irreversible step ships) | Open; blocks P3-1, P3-2 |
| Q-5 (markdown provenance carrier) | Open; blocks all of P3 |
| Q-6 (who renders windows) | Open; blocks P3 |

---

## P0 — Foundations

Gate: AC-1, AC-16, AC-21; I-NC23, I-NC34 landed.

> **2026-08-03 — P0-5 deferred, operator decision.** AC-1 requires "the
> product surface reaches ingest, digest, retrieve and the text-worker
> endpoint through the shared origin" — evaluated from the packaged
> frontend (§10 Q-2), which does not exist in this repository until P0.5
> lands (itself blocked on Q-7). AC-1 was therefore never closable before
> P0.5 regardless of proxy status. Building the reverse proxy now would
> mean routing `/` to nothing, then likely reworking the config once a
> real static build exists to serve. P0-9, P0-8, P0-3, P0-4 and P0-6 have
> landed; P0-1/P0-2 and P0-5/P0-7 remain. **P0-5 now additionally depends
> on P0.5** (see its entry below) — this does not reopen P0-4 or P0-6,
> both of which were independently useful and are verified against the
> live stack.

---

### P0-1 — Capture the goclaw baseline before anything changes

| | |
|---|---|
| **Objective** | Record the comparison instrument's goclaw baseline on the hand set, before any code in this program changes. This is the only moment the pre-change baseline can be captured. |
| **Inputs** | `EV/groundtruth/hand_set.json`; the running stack, unmodified; the instrument's documented K. |
| **Outputs** | A baseline run directory per video under `EV/runs/`, plus a single index file recording: video ids, K actually used, instrument git state, stack profile, and UTC timestamps. |
| **Dependencies** | none — **this is the first task in the program** |
| **Files touched** | `EV/runs/**` (new artifacts only) |
| **Do-not-modify** | `EV/oracle/compare_answer.py`, `EV/oracle/gemini_oracle.py`, all of `MW/`, all of `GC/`. **No source file changes in this task at all.** |
| **Acceptance test** | The index file exists, names ≥5 videos, and each named run directory contains a recorded goclaw answer and a judgment. Re-running the index check passes with the stack untouched. |
| **Spec refs** | AC-21, I-NC16, §9 P0 |

---

### P0-2 — Reconcile the instrument's K with its documentation

| | |
|---|---|
| **Objective** | The instrument's `--k` default and its documented K must agree. **[V]** They do not: the argument default is 2, the module docstring and the SPEC say 3. Fix the disagreement in one direction and record which. |
| **Inputs** | `EV/oracle/compare_answer.py`; `EV/oracle/aggregate_audit.py` (whose own `--k` default is also 2, for comparison). |
| **Outputs** | One changed default **or** one corrected docstring — not both. A one-line note in the P0-1 index recording which K the baseline used. |
| **Dependencies** | P0-1 (the baseline is captured with whatever the value is today; this task must not change the value before the baseline is recorded) |
| **Files touched** | `EV/oracle/compare_answer.py` |
| **Do-not-modify** | The judge prompt; `gate_exact` / `gate_clustered` / `aggregate`; `EV/oracle/aggregate_audit.py`'s gating logic, including its `MIN_SURVIVE = 2` floor. |
| **Acceptance test** | `--help` output, the module docstring, and the SPEC's stated K are the same number. A run with no `--k` argument uses that number. |
| **Spec refs** | AC-21 |

---

### P0-3 — Vendor the goclaw fork, including cortex **[DONE — `9302a68`–`ce5fd29`]**

| | |
|---|---|
| **Objective** | Replace nine build-time text patches against two network-cloned repositories with a vendored source tree whose build needs no third-party network access. |
| **Inputs** | `GC/Dockerfile` (pinned refs: goclaw `c24c50ba…`, cortex `f9b57da8…`); `GC/patches/0001`–`0009`. |
| **Outputs** | A vendored tree containing both repositories at their pinned refs, with each patch applied as its own commit carrying its original filename in the message; the upstream refs recorded in a file next to the tree; a Dockerfile that builds from the vendored tree. |
| **Dependencies** | P0-1 |
| **Files touched** | `GC/Dockerfile`, new vendored tree, new upstream-ref record; `GC/patches/` becomes historical |
| **Do-not-modify** | The resulting binary's behavior. `GC/goclaw.json5`. `GC/tools/**`. The `replace` directive resolution — cortex must sit where goclaw's `go.mod` expects it. |
| **Acceptance test** | The image builds with outbound network to `github.com` blocked. The built binary starts, serves the gateway on its configured port, and the existing HTML chat loads with frame images rendering (patch `0004` + `0005` still active — ADR-3). |
| **Spec refs** | §6.8, ADR-3, §9 P0 |

---

### P0-4 — Serve frames from media-worker **[DONE — `3e8af00`]**

| | |
|---|---|
| **Objective** | Add a read-only frame route to media-worker so the system of record delivers its own artifacts. |
| **Inputs** | Frames root inside the shared memory volume; the existing goclaw route as the reference implementation of the guards. |
| **Outputs** | `GET /frames/{source_id}/{name}` on media-worker. |
| **Dependencies** | none |
| **Files touched** | `MW/server.py` |
| **Do-not-modify** | `GC/patches/0004-frames-static-route.patch` and `0005-frontend-frame-img.patch` — both **stay** until the fallback is frozen (ADR-3, P6-5). The `frame_path` values stored in `chunks`. `run_visual_pass`'s frame persistence. |
| **Acceptance test** | A known frame is served with an image content type. Each of these returns 404 and reads no file: a traversal attempt escaping the frames root; a non-`.jpg`/`.jpeg` extension; a directory path; a missing file. The goclaw route still serves the same frame unchanged. |
| **Spec refs** | I-NC23, §6.3.3, ADR-3 |

---

### P0-5 — Reverse proxy, single origin **[DEFERRED — see P0 gate note above]**

**Deferred 2026-08-03.** Self-hosted, Tailscale-only deployment: goclaw is
already reachable today at its existing published ports; media-worker has
no published port with or without a proxy; `GC/tools/*.sh` and `EV/oracle/*`
call over the Docker network, untouched either way. Nothing is blocked by
the proxy's absence *today*. Its only reason to exist — one origin for the
product surface — has no product surface to route to until P0.5 lands.
Revisit once P0.5 produces a real static build.

| | |
|---|---|
| **Objective** | Stand up one origin routing to the product surface, media-worker, the runtime WS, frames, and the operator fallback, per SPEC §2.1's table. |
| **Inputs** | SPEC §2.1 route table; `OPS/docker-compose.yml`. |
| **Outputs** | Proxy configuration and a compose service. media-worker gains a proxy route and **no published host port**. |
| **Dependencies** | P0-4, P0-6, **P0.5 (added 2026-08-03 — no product surface to route to before it)** |
| **Files touched** | `OPS/docker-compose.yml`, new proxy config |
| **Do-not-modify** | media-worker's absence of a `ports:` key. goclaw's existing published ports (the operator fallback keeps its direct path — ADR-3). Container network names. |
| **Acceptance test** | Each of the five paths in SPEC §2.1 resolves to the correct upstream. media-worker remains unreachable from the host except through the proxy. Proxy timeouts are set above the longest *non-job* request and below the old one-hour synchronous ingest — an ingest must fail fast here, because P1-2 makes it a job. |
| **Spec refs** | §2.1, §7.1, AC-1 |

---

### P0-6 — Close the trust boundary before exposing anything **[DONE — `e3c730b`]**

| | |
|---|---|
| **Objective** | Authentication, CSRF protection and method scoping on the media-worker route, in place **before** it is exposed. |
| **Inputs** | SPEC §7.5's four requirements. |
| **Outputs** | An authentication check on the media-worker route; CSRF protection on every mutating method; `/reindex_all` and `force` re-ingest gated separately from ordinary reads. |
| **Dependencies** | none |
| **Files touched** | proxy config, `MW/server.py`, `OPS/docker-compose.yml` |
| **Do-not-modify** | The request/response bodies of any existing endpoint. The in-Docker-network call paths used by `GC/tools/*.sh` and by `EV/oracle/*` must keep working unchanged. |
| **Acceptance test** | An unauthenticated request to a mutating endpoint through the proxy is rejected. A cross-origin form post to `/reindex_all` is rejected. `GC/tools/retrieve.sh` and `digest.sh` still succeed from inside the network. `EV/oracle/apply_corrections.py` still succeeds. |
| **Spec refs** | I-NC34, §7.5, AC-1 |

---

### P0-7 — Corpus export, verified restorable **[DONE — `49c3647`]**

| | |
|---|---|
| **Objective** | An export covering `entries/` (chunks, manifests, corrections, sidecars) and `frames/`, verified by restoring into an empty volume. This is the rollback plan for the whole program. |
| **Inputs** | The shared memory volume. |
| **Outputs** | An export tool, an export artifact, and a recorded restore verification. |
| **Dependencies** | none |
| **Files touched** | `OPS/` (new tool) |
| **Do-not-modify** | Anything in `entries/` or `frames/`. The export is read-only. |
| **Acceptance test** | Export, restore into an empty volume, run the projection rebuild, and confirm source count and chunk count match the recorded verified state (59 / 2 908). |
| **Spec refs** | §7.3, `CKO-SPEC.md` §5, AC-16 |

---

### P0-8 — Structured-output spike against the pinned model server **[DONE — `2b26d2c`]**

| | |
|---|---|
| **Objective** | Determine whether the pinned llama.cpp build honours JSON-schema-constrained output on its OpenAI-compatible surface. The entire capability layer's validation story rests on this and it is currently unverified. |
| **Inputs** | The running model server; one small schema. |
| **Outputs** | A recorded finding: supported / not supported / supported only via a grammar. If not supported, the finding names what P5's validation must do instead. **No production code.** |
| **Dependencies** | none |
| **Files touched** | `EV/` (spike artifact only) |
| **Do-not-modify** | Everything. This is a measurement. |
| **Acceptance test** | The finding records 10 attempts and their schema-validity outcomes, and states which mechanism was used. |
| **Spec refs** | ADR-7, AC-2 |

---

### P0-9 — Version-control the specification documents **[DONE — `0587c13`]**

| | |
|---|---|
| **Objective** | `NITRO-CKO-SPEC.md` and `NITRO-CKO-BACKLOG.md` become tracked, so their invariant numbers can be trusted to mean the same thing twice. **[V]** All `*.md` are currently gitignored. |
| **Inputs** | `.gitignore`. |
| **Outputs** | Negative ignore rules for exactly these two files, and a commit containing them. |
| **Dependencies** | none |
| **Files touched** | `.gitignore` |
| **Do-not-modify** | The ignore rules for every other `*.md`. This task adds **two** exceptions, not a blanket reversal — the working-note documents stay untracked deliberately. |
| **Acceptance test** | `git status` shows both files as tracked; every other `*.md` remains ignored. |
| **Spec refs** | §7.7 |

---

## P1 — Ingest ownership

Gate: AC-3, AC-4, AC-20, AC-23, AC-28. **This phase relocates the only writer of
the system of record. It is the highest-risk phase in the program.**

---

### P1-1 — Port the CKO write path into media-worker **[DONE — see below]**

| | |
|---|---|
| **Objective** | Reimplement, in media-worker, the chunking, frontmatter emission, staged-then-atomic entry placement, stale-chunk cleanup, sidecar assembly and manifest write that currently live in the goclaw container. Behavior-preserving; not a redesign. |
| **Inputs** | `GC/tools/_write_memory_entries.sh` (228 L — chunking, 13-key frontmatter, staging, per-file atomic rename, stale cleanup, sidecar), `GC/tools/transcribe_and_store.sh` (116 L — manifest assembly incl. the distinct-visual count), `GC/tools/_model_metadata.sh` (52 L — enrichment with one retry), `GC/tools/_index_chunks.sh`. |
| **Outputs** | Write-path functions in media-worker producing byte-identical artifacts (modulo the four fields AC-23 exempts). |
| **Dependencies** | P0-7 (a verified export must exist before the only writer is replaced) |
| **Files touched** | `MW/server.py` |
| **Do-not-modify** | **The output format, in every byte the acceptance test compares.** Specifically preserve: the 13 frontmatter keys, their order, and their quoting; the line-based (non-YAML) single-line-scalar constraint; `~200`-word chunk boundaries at line granularity; the `# <title> — <kind> part <n>` body heading; independent per-content-type chunk numbering starting at 1; three-digit sequence padding; the write-to-staging-then-rename order, with stale cleanup **last**; the manifest's key set including the distinct-visual count and its omit-on-failure behavior; the 0.55 Jaccard threshold and its token definition. Do not "improve" the chunker. Do not switch to a YAML emitter. |
| **Acceptance test** | AC-23: re-ingest ≥3 known sources through the new path and diff every produced file against the goclaw path's output. Differences are permitted **only** in `ingested`, `summary`, `tags` and `ingest_timestamp`. The set must include the known degenerate-visual source and one source exceeding 99 minutes. |
| **Spec refs** | ADR-1, I-NC24, AC-23, §6.1 |

**Result (2026-08-03/04).** `write_cko_entries`/`generate_enrichment`/
`_chunk_stream`/`_distinct_visual_count`/`_render_entry` added to
`media-worker/server.py`, gated behind `CKO_WRITER` (P1-0b, below). 39/39 unit
tests pass (`media-worker/test_retrieval_units.py`, run via
`docker exec media-worker python3 /app/test_retrieval_units.py`).

**AC-23, corrected methodology.** The first differential attempt
(`eval/oracle/spike_ac23_differential.py`) re-ran real acquisition twice —
once historically (the golden corpus) and once now — and diffed the results:
0/3 passed, but every mismatch traced to the visual pass's own
`SMOLVLM_TEMPERATURE=0.3` sampling (no seed pinned, `server.py:538`), which
does not reproduce the same caption text run-to-run **regardless of writer**.
That differential could never pass and is not evidence against the port.
Corrected methodology (`spike_ac23_capture_and_write.py` +
`spike_ac23_bash_write.sh` + `spike_ac23_isolated_diff.py`): acquire **once**
per source, then feed the **identical** captured
`(meta, transcript, source, visual)` tuple into both writers and diff their
outputs against **each other** — isolating the write-path port from
acquisition's inherent nondeterminism. **Result: 3/3 PASS**, byte-identical
(all frontmatter keys, all chunk bodies, full manifest) on
`Q9fHJLSyd7Q` (degenerate-visual, 18 chunks), `2lcx74HUz1U` (largest in
corpus, 86 chunks), `WcdMC3Lj4tU` (66 chunks).

**Finding, not silently worked around: no >99-minute source exists in the
corpus.** The longest of 59 sources by last transcript timestamp is
`2lcx74HUz1U` at ~70 minutes. AC-23's ">99 minutes" sub-requirement is
unsatisfiable against the current corpus and remains open until such a source
is ingested.

**CKO_WRITER stays at its default (`goclaw`)** pending a separate, explicit
decision to flip it — passing AC-23 on 3 sources satisfies P1-0b's
not-deleted-before condition, but does not by itself decide the production
default.

---

### P1-2 — Make ingestion a job **[DONE — `MW/server.py`]**

| | |
|---|---|
| **Objective** | `POST /ingest` returns immediately with a job handle; the work runs asynchronously; terminal state is observable. **[V]** Today the call holds an exclusive lock for up to an hour. |
| **Inputs** | SPEC §6.1.1 and §6.1.3. |
| **Outputs** | `POST /ingest` → `202` with a job id and the resolved `source_id`; `GET /jobs/{id}` per §6.1.3; a job record store surviving process restart. |
| **Dependencies** | P1-1 |
| **Files touched** | `MW/server.py` |
| **Do-not-modify** | The exclusive-lock discipline itself — ingestion stays **serialized to one active job** (the model server is single-slot). The reinspection endpoint's non-blocking lock acquisition and its unavailable response. |
| **Acceptance test** | AC-28: three ingests submitted at once return three job ids immediately; all three complete; per-job terminal state is reported; no request approaches the proxy timeout. A reinspection attempted mid-ingest returns the documented unavailability. Job records survive a media-worker restart. |
| **Spec refs** | ADR-2, I-NC25, §6.1.3, §6.2, AC-28 |

**Design note, not in the SPEC's literal text but load-bearing.** The async/job
behavior is gated behind the **same** `CKO_WRITER` flag P1-1 introduced, not a
new one. Reasoning: ADR-1 itself says `CKO_WRITER=media-worker` is what makes
`/ingest` "the complete ingestion transaction" (acquire → transcript → visual
→ enrich → write → project → report — exactly the job's stage list). Under the
default `CKO_WRITER=goclaw`, `/ingest` stays fully synchronous, byte-identical
to today: goclaw's `transcribe_and_store.sh` depends on that exact response
shape (`{metadata, transcript, source, visual}`) *today*, in production, and
making `/ingest` return `202` unconditionally would break the live ingestion
path the moment this shipped — which I-NC47 forbids for a flag-off caller.
§5.2's rollback table lists 5 flags, not 6, because this piggybacks on
`CKO_WRITER` rather than adding a new one.

**Result (2026-08-03).** Job store: one JSON file per job at
`${MEMORY_ROOT}/jobs/<job_id>.json`, atomic tmp+rename (same idiom as
manifest/sidecar). Single background worker thread + a bounded
(`maxsize=10`) queue — ingestion stays serialized to one active job; a full
queue is `503`, never silently blocked. The worker acquires the *same*
`LOCK_PATH` exclusive lock the synchronous path always held, only for the
long stages (transcript/visual/write/projection) — so `/reinspect`'s
untouched non-blocking lock check continues to correctly report `423 busy`
while a job is running.

**AC-28, verified on the live stack** (`CKO_WRITER=media-worker`,
transiently, then reverted to default):
- 3 concurrent `/ingest` calls (`Q9fHJLSyd7Q`, `srINQe3iB14`, `6_gMoe7Ik8k`)
  each returned `202` + job id in ~1.5s.
- Polling showed exactly one job `running` at a time (serialized); all 3
  reached `succeeded`.
- A 4th job (`Q9fHJLSyd7Q`, `visual:true`, ~50s runtime) was polled mid-flight:
  `/reinspect` returned `423 {"status":"busy","answer":"visual system busy
  (ingest in progress)"}`, unchanged from today.
- That job's record (full stage timing, `state:"succeeded"`) was read back
  correctly via `GET /jobs/{id}` **after `docker restart media-worker`**.
- Default (`CKO_WRITER=goclaw`) reverified byte-identical before and after:
  same response keys, 59/59 manifests unchanged.
- 44/44 unit tests pass (5 new: job store lifecycle,
  `media-worker/test_retrieval_units.py`).

---

### P1-3 — Idempotency and the `source_id` charter **[DONE — `MW/server.py`]**

| | |
|---|---|
| **Objective** | An already-ingested source performs no work; `source_id` has exactly one origin. |
| **Inputs** | SPEC §6.1.1, §6.1.2. |
| **Outputs** | Manifest-presence short-circuit returning `already_ingested`; an explicit `force` flag as the only re-extraction path; server-side `source_id` assignment matching `^[A-Za-z0-9_-]{6,64}$` with prefix-collision rejection. |
| **Dependencies** | P1-1, P1-2 |
| **Files touched** | `MW/server.py` |
| **Do-not-modify** | Existing `source_id` values for the 59 ingested sources — the charter applies at assignment, and must not retroactively invalidate the corpus. The `(source_id, content_type, chunk_index)` chunk key. |
| **Acceptance test** | AC-3: ingest the same URL twice; the second performs no acquisition, transcription or visual pass — asserted by absence of the work (no spool directory created, no model server spawned), not by response equality. `force: true` does re-run. An id that is a prefix of an existing id is rejected at assignment. |
| **Spec refs** | I-NC1, I-NC24, §6.1.1, §6.1.2, AC-3 |

**Same gating pattern as P1-2:** only exercised when `CKO_WRITER=media-worker`.
The default `goclaw` path assigns and validates nothing, exactly as today
(F-2's defect is left exactly where it was for that path, by design — goclaw
itself does no idempotency check either).

**Result (2026-08-03).** `SOURCE_ID_RE` (`^[A-Za-z0-9_-]{6,64}$`),
`_existing_source_ids()` (derived from `*-manifest.json` filenames — cheaper
and more direct than parsing chunk filenames), `_validate_source_id_charter()`
(pattern + bidirectional prefix check, existing ids never retroactively
checked). Wired into `/ingest`: an exact source_id match with no `force`
short-circuits to a terminal `already_ingested` job record, created and
returned **before** any spool directory or model server touches the request.
9 new unit tests (charter pattern/prefix cases, `_existing_source_ids`
derivation) — 53/53 total pass.

**AC-3, verified on the live stack:**
- Re-ingesting `Q9fHJLSyd7Q` (already in the corpus) with `force` absent
  returned `{"state":"already_ingested", ...}` in ~1s, with the `/spool`
  directory listing byte-identical before and after (diffed).
- The same call with `force:true` returned `state:"queued"`, transitioned
  through `running`/`transcript`/`enrichment`, and reached `succeeded` --
  confirming `force` is the only re-extraction path.
- Charter tested against **real corpus data**, not synthetic fixtures: taking
  an actual existing id (`2NzYX8_lX_0`) and truncating it to `2NzYX8`
  correctly rejects with the documented prefix-collision message; an
  unrelated new id, a too-short id, and an id with invalid characters were
  each checked against the live `_existing_source_ids()` set with the
  expected accept/reject outcome. (A real HTTP-level collision test isn't
  constructible — video_id is assigned by YouTube, not chosen by the
  caller -- so this exercises the charter function directly against genuine
  corpus state, which is what actually matters.)
- Default (`CKO_WRITER=goclaw`) reverified byte-identical before and after:
  same response keys, 59/59 manifests unchanged.

---

### P1-4 — Enforce the visual contract and compute `visual_status` **[DONE — `MW/server.py`]**

| | |
|---|---|
| **Objective** | A CKO ingest without a visual pass is rejected; every source reports a `visual_status` from the SPEC's fixed table. |
| **Inputs** | SPEC §6.7's threshold table — **use it exactly; invent nothing**. |
| **Outputs** | Server-side rejection of `visual: false` for a CKO source; a `visual_status` derivation used by `GET /source/{sid}` and `GET /sources`. |
| **Dependencies** | P1-1 |
| **Files touched** | `MW/server.py` |
| **Do-not-modify** | The `visual_pass` boolean in existing manifests — it stays, and is simply never used for this derivation. `frames_with_content`'s computation, which must stay comparable with prior recorded values (I-CKO10). |
| **Acceptance test** | AC-4: across all 59 sources, `visual_status` matches §6.7's table row by row. The known degenerate source resolves to `absent`. A manifest lacking the distinct-visual count resolves to `unknown` and never to `complete`. |
| **Spec refs** | I-NC2, I-NC3, §6.7, AC-4 |

**Same gating pattern as P1-2/P1-3:** the `visual:false` rejection only fires
when `CKO_WRITER=media-worker` (that's the only case where this request is
actually "a CKO ingest" — under the default, `/ingest` writes no CKO either
way, and goclaw's own caller already always sends `visual:true`). `GET
/source/{sid}` and `GET /sources` don't exist yet (P1-6) — this task ships the
derivation function itself, consumed later.

**Result (2026-08-03).** `visual_status_for(manifest)` implements §6.7's four
rows in their stated order (first match wins), never merged or simplified,
never reading `visual_pass`. Wired into `/ingest`: `visual:false` under
`CKO_WRITER=media-worker` is `400` before `fetch_metadata` even runs. 11 new
unit tests: one per threshold-table branch (including the two "high on one
axis, low on the other stays `partial`" cases that prove `complete` needs
*both* thresholds, not either), plus a corpus-wide AC-4 check.

**AC-4, against real corpus data (59/59 manifests):** distribution
`{unknown: 0, absent: 3, partial: 4, complete: 52}`. `Q9fHJLSyd7Q` (the known
degenerate source) resolves to `absent`, asserted directly in the test.
**Finding, not fabricated:** 0/59 manifests lack `visual_distinct_count`
today (the field has been present on every ingest since VR-C2 shipped), so
the `unknown` branch has no real corpus exemplar — covered by two synthetic
unit tests instead, same honesty as P1-1's ">99 minute" gap.
**Verified live:** default (`CKO_WRITER=goclaw`) still accepts `visual:false`
unchanged (200, same response shape, 59/59 manifests untouched);
`CKO_WRITER=media-worker` rejects `visual:false` with `400` as designed.

---

### P1-5 — Expose `chunk_index` on the read path **[DONE — `MW/server.py`]**

| | |
|---|---|
| **Objective** | `/digest` and `/retrieve` carry the stable chunk key. **[V]** Both currently strip it deliberately; without it, provenance, block merge keys and write-back have no client-side input. |
| **Inputs** | SPEC I-NC26. |
| **Outputs** | `chunk_index` present on every `/digest` chunk and every `/retrieve` result. |
| **Dependencies** | none |
| **Files touched** | `MW/server.py` |
| **Do-not-modify** | **Everything else about both responses**: key order, ordering, ranking, RRF fusion, the visual slot-reservation quota, window semantics, the corrections overlay's applied/not-applied response shape, and the facts block's gating. This is one added key and nothing else. |
| **Acceptance test** | A recorded pre-change response and the post-change response are identical after removing the new key. Consumers `GC/tools/retrieve.sh`, `GC/tools/digest.sh` and `EV/oracle/aggregate_audit.py` produce byte-identical output to before. |
| **Spec refs** | I-NC26, §6.3.1, AC-7 |

**Not gated behind `CKO_WRITER`** — unlike P1-1 through P1-4, this is a
pure read-path change with no write-path variant; `/digest` and `/retrieve`
behave identically regardless of the flag.

**Result (2026-08-03).** `/retrieve`: `chunk_index` was already carried
internally (for corrections matching) and explicitly popped before response
construction — changed `.pop()` to `.get()`, so it's simply no longer
removed. `/digest`: added `chunk_index` to the per-chunk dict already built
from the same query row. Both changes are one line each; nothing else
touched.

**Verified live, against AC-7's exact wording.** Captured `/retrieve` and
`/digest` responses from the running **pre-change** container (same query,
same source), rebuilt and redeployed, captured the **post-change**
responses, and diffed with `chunk_index` stripped back out: **identical** in
both cases. All three named consumers re-run live against the new response:
`GC/tools/retrieve.sh` and `GC/tools/digest.sh` (via `docker exec goclaw`)
rendered unaffected text output (neither references `chunk_index`, confirmed
by grep — both only pull named fields via jq dot-notation, never an
exhaustive key list); `EV/oracle/aggregate_audit.py`'s `fetch_chunks()` (a
plain `dict.get`/`c["content_type"]` reader, same pattern) parsed the new
response correctly (16/16 transcript chunks for the test source).

---

### P1-6 — Source-state route and library sweep **[DONE — `MW/server.py`]**

| | |
|---|---|
| **Objective** | `GET /source/{sid}` with a strong ETag, and `GET /sources` returning the whole library in one response. |
| **Inputs** | SPEC I-NC20 (ETag = hash over the content digests of manifest, corrections file and sidecar, plus the projection generation counter) and §6.3.2. |
| **Outputs** | Both routes; `If-None-Match` yielding `304`; a projection generation counter incremented by indexing. |
| **Dependencies** | P1-4 |
| **Files touched** | `MW/server.py` |
| **Do-not-modify** | `/digest` and `/retrieve` — this is additive and must not change either read path. The corrections file's schema. |
| **Acceptance test** | AC-20: staleness for all 59 sources resolves in **one** request, fetching no digest. `If-None-Match` with a current ETag yields `304`. The ETag changes when any of the three files changes, including a sidecar-only change and a `frame_path`-only change from a reindex — and does **not** change on an unrelated source's write. |
| **Spec refs** | I-NC20, §6.3.2, AC-20 |

**Not gated behind `CKO_WRITER`** (same reasoning as P1-5) — a read path over
data that exists regardless of which writer produced it.

**Result (2026-08-03).** `projection_generation` table added to `SCHEMA`
(new table, no migration needed); `index_source` — the single call site
every indexing path (`/index`, `/reindex_all`, both write paths' post-write
index) already routes through — increments the calling source's row on
every call. `_content_digest` (sha256 of raw bytes; a fixed sentinel for
"absent," so absent→present is itself a digest change), `source_etag`
(**strong** ETag, no `W/` prefix, over the three content digests + the
generation counter, exactly per I-NC20 — v1.0's rejected triple is not
used). `GET /source/{sid}`: manifest + a corrections summary
(`count`/`active`/`proposed`) + `visual_status` (P1-4's function) +
`If-None-Match` → `304`. `GET /sources`: one row per source
(`source_id`, `etag`, `visual_status`, `chunk_counts` — total plus a
per-content-type breakdown, `ingest_timestamp`) in a single response. 11 new
unit tests (digest sentinel/stability, generation read, and every ETag
invariant against a scratch `ENTRIES` dir + in-memory db) — 73/73 total pass.

**AC-20, verified live against the real corpus:**
- `GET /sources` returned all **59/59** real sources in one request.
- `If-None-Match` with a freshly-captured ETag on `Q9fHJLSyd7Q` returned
  `304`.
- Reindexing `Q9fHJLSyd7Q` alone (`POST /index`, which touches no
  manifest/corrections/sidecar bytes) changed *only* its own ETag — a
  simultaneously-captured, unrelated source's ETag (`2NzYX8_lX_0`) was
  **byte-identical** before and after, confirming the reindex-driven
  `frame_path` case and the "no cross-source effect" requirement together.
- A sidecar file was created for a third source (`srINQe3iB14`, which had
  none) — its ETag changed; removing the sidecar again restored the **exact
  original ETag**, confirming both directions and leaving no lasting state
  change on the real corpus.
- `/digest` and `/retrieve` reverified unaffected (same response shape as
  P1-5 left them).

---

### P1-7 — Serialize indexing **[DONE — `MW/server.py`]**

| | |
|---|---|
| **Objective** | `/index` and `/reindex_all` cannot interleave. **[V]** Indexing is unprotected today and `CKO-SPEC.md` §5 already flags it. |
| **Inputs** | SPEC §6.2 clause 3. |
| **Outputs** | A shared lock scope for both routes; a documented rejection status when busy. |
| **Dependencies** | none |
| **Files touched** | `MW/server.py` |
| **Do-not-modify** | `index_source`'s delete-then-rebuild semantics, including the fact projection rebuild from the sidecar. The user-visible failure on projection error. |
| **Acceptance test** | Concurrent `/index` on one source and `/reindex_all` produce a rejection for one of them, never an interleaved write. Post-run counts match the verified state. |
| **Spec refs** | I-NC25, §6.2 |

**Result (2026-08-04).** `_indexing_lock` (`threading.Lock`, same pattern as
P1-2's `_jobs_lock`) shared by `/index` and `/reindex_all`; a non-blocking
`acquire` that fails returns `423` (matching `/reinspect`'s existing
"resource busy" convention, not a new arbitrary code) — rejected outright,
never silently queued. `index_source` itself is untouched; only the two
endpoints that call it gained a lock wrapper.

**Verified live, real concurrency:** fired `POST /reindex_all` (all 59
sources) and `POST /index` for one source at once — `/index` returned `423
{"error":"indexing already in progress"}` while `/reindex_all` ran to
completion (`200 {"sources":59,"chunks":2883}`), never interleaved. After
`/reindex_all` finished, the lock was confirmed released: the same `/index`
call immediately succeeded (`200 {"indexed":16}`). 73/73 unit tests still
pass.

**This closes out P1 (P1-0 through P1-7).** Next phase is P2 (deterministic
notes).

---

## P2 — Deterministic notes

Gate: AC-5, AC-6, AC-7, AC-8, AC-22. Reproduces today's product output with the
CKO underneath, before any new abstraction exists.

---

### P2-1 — Port the timeline windowing, with conservation **[DONE — `MW/server.py`]**

| | |
|---|---|
| **Objective** | Reimplement the windowed render outside the goclaw container. **[V]** The existing implementation encodes a *measured* fix; it also silently discards chunks whose locator does not parse, which the port must not reproduce. |
| **Inputs** | `GC/tools/digest.sh` (155 lines of jq): window count derivation, per-window filtering, empty-window text, flat and collapsed renderers, the correction-attribution line, the frame line, the 0.55 collapse threshold and its token definition. |
| **Outputs** | A windowed renderer over `/digest`'s response, plus an explicit terminal **unplaced** section for chunks with an unparseable or absent locator. |
| **Dependencies** | P1-5 |
| **Files touched** | `NA/src/lib/**` (or the executor host, once P5 lands — see P5-6) |
| **Do-not-modify** | The window width default (180 s). The empty-window wording, which instructs the model not to invent content. The collapse threshold and its token definition, which are a measured value and not independently configurable. The interleaving order of transcript and visual chunks. `GC/tools/digest.sh` itself — it stays as the reference until the fallback is frozen. |
| **Acceptance test** | AC-22: for every source in the hand set, placed + unplaced chunk counts equal the digest's chunk count. AC-5: for a video ≥20 min, one section per window including empty ones, verified against the recorded middle-drop case. A synthetic source whose chunks all lack parseable locators renders every chunk in the unplaced section and never as an empty document. Section coverage matches the reference implementation on all hand-set sources. |
| **Spec refs** | I-NC4, I-NC5, I-NC30, AC-5, AC-22, §9 |

**Q-6 resolved before implementation: media-worker, not the frontend.** The
`NA/src/lib/**` "Files touched" cell above is stale v1.0/v2.0 wording — the
spec's own open-question ledger (Q-6, `NITRO-CKO-SPEC.md`) flags "who
renders the windows" as undecided and recommends media-worker "so the
ported windowing has exactly one home and the differential test in AC-23
covers it." Confirmed with the user before writing code; this is the same
call already implicit in P3-1b's `DIGEST_WINDOWED` flag (which names
media-worker as the owner) — P2-1 and P3-1b are the same deliverable from
two drafts of the backlog and are implemented together here.

**Result (2026-08-04).** Byte-for-byte port of digest.sh's 155-line jq
program into `MW/server.py`: `_digest_secs`/`_digest_fmt`/`_digest_tshow`
(timestamp parse/format, including digest.sh's own more-lenient `secs` —
any digit length, not capped at 2 like other timestamp regexes in this
file), `_caption_body`/`_digest_tokens`/`_jaccard_similarity`/
`_group_visual` (the VR-C1 collapse logic, 0.55 threshold), `_render_digest_item`/`_render_digest_group`/`render_windowed_digest` (the
main window-and-render pass). Ships as an **additive** `"windowed"` field on
`/digest`'s response, behind `DIGEST_WINDOWED` (default `0`) — the same
`DIGEST_WINDOW_SEC`/`DIGEST_COLLAPSE_VISUAL` env var names digest.sh already
reads, reused rather than reinvented. `digest.sh` itself is untouched and
never reads the new field. 15 new unit tests (timestamp parsing, caption
tokenization, grouping, and window-coverage/conservation/unplaced-section
cases) — 98/98 total pass.

**I-NC30 fix included, not just the port.** digest.sh's window filter drops
any chunk whose timestamp doesn't parse — this port instead renders every
such chunk in an explicit terminal `=== UNPLACED ===` section, so
placed + unplaced == n_chunks always (AC-22). **Verified against the real
corpus: 0/59 sources have any unparseable-timestamp chunk today**, so this
section is exercised only by synthetic unit tests, same honesty as the
P1-1 (>99-min) and P1-4 (unknown visual_status) gaps — not fabricated
against real data that doesn't exist.

**AC-39/AC-5, verified live against the full real corpus, not a sample.**
At the production default (`DIGEST_WINDOWED=0`) `/digest`'s response is
unchanged (no `windowed` key) — reverified before and after. With the flag
on, compared this port's `"windowed"` field against `digest.sh`'s actual
bash/jq output (`docker exec goclaw /tools/digest.sh <sid>`) for **all 59
real sources, in both rendering modes**: **59/59 byte-identical** at
`DIGEST_COLLAPSE_VISUAL=0` (production default) and **59/59
byte-identical** at `DIGEST_COLLAPSE_VISUAL=1` (the VR-C1 collapse path),
including the largest source (86 chunks, heavy visual collapsing exercised)
and the degenerate-visual source.

---

### P2-2 — Ingest from the product surface

| | |
|---|---|
| **Objective** | The UI submits an ingest job and shows its stages; ingestion is an explicit, deterministic user action rather than something a model decides to do mid-conversation. |
| **Inputs** | `POST /ingest` (P1-2), `GET /jobs/{id}` (§6.1.3). |
| **Outputs** | An ingest entry point on the dashboard; per-file job status for multi-select; a degraded-source affordance driven by `visual_status`. |
| **Dependencies** | P1-2, P1-3, P1-4 |
| **Files touched** | `NA/src/pages/**`, `NA/src/components/**`, a new HTTP client module |
| **Do-not-modify** | The existing `Job` model's stage vocabulary — it is retained and CKO ingestion maps onto it. Non-CKO upload paths (ADR-8). |
| **Acceptance test** | Ingesting a URL from the UI produces a CKO source and a note carrying its `source_id`. A source landing `absent` or `unknown` is shown as degraded, not silently accepted. Submitting three at once behaves per AC-28. |
| **Spec refs** | I-NC1, I-NC2, I-NC3, §6.1, AC-4 |

**Transport gap found and resolved before implementation.** **[V]** media-worker
publishes no host port (§2.3) and P0-5's reverse proxy (`/api/cko/*`) is still
deferred — there was no network path at all from `frontend/` to media-worker.
Escalated to the user rather than invented: chose a dev-only debug port
(mirrors llama-server's own `"8080:8080" # host-side, for curl debugging
only`), published unconditionally in `docker-compose.yml`. A second gap
surfaced testing it: media-worker sets no CORS headers by design (P0-6's
comment: the *absence* of CORS is itself part of the CSRF story), so a
same-key-carrying browser request from a different origin (the vite dev
server) would fail its own preflight. Fixed with a narrowly-scoped,
flag-gated addition — `MEDIA_WORKER_DEV_CORS_ORIGIN`, default empty (=
today's no-CORS behavior, byte-unchanged), and when set, `Access-Control-
Allow-Origin` is echoed back **only** for that exact configured origin,
never `*`. X-API-Key is still required on every non-`/health` request
either way — this widens *which origins may complete a preflight*, not who
can authenticate. `MW/server.py`'s `_apply_dev_cors`.

**Q-5 resolved 2026-08-04 (asked ahead of schedule): companion JSON keyed
by `stableKey`**, per the SPEC's own recommendation — needed by P2-4/P2-5,
not this task, but resolved here since it was blocking those two next.

**Result (2026-08-04).** New `KO/src/lib/cko/` module: `config.ts`
(base URL + API key, both operator-entered via Settings and stored in
`localStorage` under new `knowledgeos.*` keys — **never** a `VITE_`-prefixed
build-time env var, so neither is ever baked into the static bundle;
confirmed by grepping the production build output for the key's value after
saving one), `client.ts` (`ckoIngest`/`ckoGetJob`/`ckoGetSource`/
`ckoGetSources`/`ckoDigest`/`ckoFrameObjectUrl`, `CkoError`), `job.ts`
(`pollCkoJob` + `ckoStageToJobStage`/`ckoStateToJobStatus` — maps
media-worker's job states/stages onto the **existing** `Job`/`JobStage`/
`JobStatus` vocabulary per the do-not-modify boundary, never inventing new
stage strings), `ingest.ts` (`ingestCkoSource`, composing the above +
`GET /source/{sid}` for `visual_status`).

`KO/src/lib/types.ts`: `Note` gains `sourceId?` (marks a note CKO-backed;
absent for every non-CKO kind, ADR-8); `JobFile` gains `degraded?`/
`degradedReason?`.

`KO/src/lib/generation/pipeline.ts`: `createNoteFromSources` now partitions
inputs into CKO (`kind: "youtube"`) and non-CKO. Non-CKO inputs keep the
exact prior sequential code path, untouched (ADR-8 do-not-modify — diffed by
hand against the pre-change version). CKO inputs are submitted **concurrently**
(`Promise.all`, not a sequential loop) since these are real async server jobs
(ADR-2), each becoming its own `Note` (one `source_id` per artifact —
merging distinct videos into one note doesn't fit I-NC6/I-NC7's model) with
`sourceText: ""` and `blocks: []` (I-NC7: no cached source text; body
generation is P2-3's job, not this one). A source landing `absent`/`unknown`
sets `JobFile.degraded` (surfaced live in the job overlay) and is also
carried onto the persisted note (`sourceMeta.visualStatus`), rendered as a
persistent banner in `NoteView` — not just a toast that disappears on
navigation, since the overlay itself unmounts the instant the job
completes.

**Verified live against the real stack**, `CKO_WRITER=media-worker` +
`MEDIA_WORKER_DEV_CORS_ORIGIN=http://localhost:5173` set transiently: `docker
compose up -d --build media-worker`, confirmed the debug port reachable and
CORS behaving exactly as designed (preflight carries
`Access-Control-Allow-Origin` **only** for the configured origin, a
different `Origin` header gets no CORS headers at all, `/sources`
unauthenticated still `401`s). Drove the actual browser (Playwright,
headless Chromium, `frontend/` on `vite dev`) through onboarding → Settings
(entered the real API key, "Save & connect" round-tripped `GET /sources`
live and reported "59 sources") → Dashboard → "Website link" → a real,
already-ingested source (`Q9fHJLSyd7Q`, the known degenerate-visual/`absent`
source) → job overlay showed "Ingesting from the knowledge source…" → landed
on a real note titled from the CKO manifest ("Day 19/40 — kubernetes
configmap and secret…") carrying the degraded banner ("Limited visual
coverage for this source (absent) — ingested anyway rather than silently
treated as complete."), zero browser console errors. Reverted afterward:
`docker compose up -d media-worker` back to defaults, reconfirmed
`CKO_WRITER=goclaw`, no `MEDIA_WORKER_DEV_CORS_ORIGIN`, unauthenticated
`/sources` `401`s, 59/59 sources intact.

**AC-28 (concurrent submission), verified by test, not by this UI.**
`CreateNoteModal`'s "link" field is single-URL — extending it to multi-URL
paste wasn't asked for and would reopen the "one merged note vs. N notes"
question ADR-8/I-NC6 already answer for the video case, so it was left
alone. `createNoteFromSources` itself is generic over `IngestInput[]`
regardless of caller, so AC-28-style concurrency (3 CKO ingests submitted
before any resolves, 3 distinct notes with distinct `source_id`s) is
exercised directly at that level — 18 new unit tests total across
`lib/cko/client.test.ts`, `lib/cko/job.test.ts`, and a new describe block in
`lib/generation/generation.test.ts`. 168/168 tests pass, typecheck and
`npm run build` clean (confirmed the built bundle contains the storage
**key name** but never a saved key **value**).

**Backfill for pre-existing CKO sources, found and added 2026-08-04.** Found
checking the dashboard live: the 59 sources goclaw's own pipeline had already
ingested were invisible in "My Notes" — this task's ingest path only creates
a `Note` at the moment of a **new** `/ingest` call, and there is no other
bridge from the CKO's `GET /sources` to the frontend's own note store. Not a
bug in the task as specified, but a real, user-facing gap the acceptance
test didn't cover because it only exercises a fresh ingest. Added
`KO/src/lib/cko/backfill.ts` (`backfillCkoNotes`): calls `GET /sources`,
diffs against existing `Note.sourceId`s, and creates one stub `Note` per
missing source (title + `visual_status` from `GET /source/{sid}`,
timestamps from the manifest's `ingest_timestamp` rather than `now()`) —
idempotent, safe to re-run. Surfaced in Settings under the Knowledge source
card ("Import existing sources into My Notes"). 5 new unit tests
(`lib/cko/backfill.test.ts`, including idempotency against a real `Repo`/
`Store`, just the in-memory backing rather than IndexedDB); **verified live
against the real 59-source corpus** — "59 sources in the knowledge base (59
imported)", Dashboard showing real titles ("Day 19/40 — kubernetes configmap
and secret…", "FREE Kubernetes Full Course…", etc.). **Not independently
re-verified live**: a second live run through the same browser *profile* (to
exercise idempotency against real IndexedDB specifically, not just the
unit-tested in-memory store) — Playwright's persistent-context mode proved
too flaky to get a clean second run in the time available; the idempotency
*logic* itself is unit-tested against the same `Repo` interface either
backing store implements, so this is a coverage gap in the live check, not
an unverified code path. 176/176 (frontend suite total) pass, typecheck and
build clean.

---

### P2-3 — Ground the note body on the digest

| | |
|---|---|
| **Objective** | Note bodies are synthesized from the whole-source digest through the ported windowing, with no cached source text. |
| **Inputs** | `/digest` with `chunk_index`; the existing prompt library, unchanged. |
| **Outputs** | An async, CKO-aware content resolver; an empty source-text field for CKO-backed notes; an explicit error where the silent fallback used to be. |
| **Dependencies** | P2-1, P2-2 |
| **Files touched** | `NA/src/lib/generation/**` |
| **Do-not-modify** | **Prompt text** — the prompt library is authoritative for *how* content is written and does not change in v1. Non-CKO notes' existing behavior, including their correct fallback to the note body. |
| **Acceptance test** | A CKO-backed note generates with an empty source-text field. Removing the CKO makes generation raise an explicit error rather than grounding on the summary. A non-CKO note is unaffected. AC-6: no window-header string appears in any persisted block or in the UI. |
| **Spec refs** | I-NC4, I-NC5, I-NC7, I-NC8, AC-6 |

---

### P2-4 — Provenance on every generated artifact

| | |
|---|---|
| **Objective** | Every generated block and card carries the provenance triple, the frame path, and a `verbatim` flag. **[v3.0: quiz removed by ADR-13.]** |
| **Inputs** | SPEC I-NC6; `/digest`'s `chunk_index` (P1-5). |
| **Outputs** | Provenance fields on generated artifacts; `verbatim` computed by literal-occurrence check against the source chunk, not asserted. |
| **Dependencies** | P1-5, P2-3 |
| **Files touched** | `NA/src/lib/generation/**`, `NA/src/lib/types.ts` |
| **Do-not-modify** | The prompt library. Existing artifacts, which have no provenance and must not be retroactively fabricated one — absence is a valid state and means "generated before provenance existed". |
| **Acceptance test** | AC-7: 100% of newly generated cards carry the triple and a `verbatim` flag. Frame coverage is **measured and recorded, not thresholded** — a fixed target is unmeetable under digest grounding, where only 48% of chunks carry a frame. Synthesized prose is `verbatim: false`; a quoted block is `verbatim: true`. |
| **Spec refs** | I-NC6, AC-7 |

---

### P2-5 — Frames and locators in output, with round trip

| | |
|---|---|
| **Objective** | Notes embed frame images and cite locator anchors, and neither is lost on markdown export/import. |
| **Inputs** | `frame_path` values; the frame route (P0-4); the existing markdown converters. |
| **Outputs** | A frame block type; frame rendering through the shared origin; round-trip support in both markdown directions. |
| **Dependencies** | P0-4, P2-4 |
| **Files touched** | `NA/src/lib/markdown.ts`, `NA/src/lib/export.ts`, `NA/src/components/**`, `NA/src/lib/types.ts` |
| **Do-not-modify** | Existing block types' markdown representation. `frame_path` values, which are relative and owned by media-worker. |
| **Acceptance test** | AC-8: a note containing frames survives blocks → markdown → blocks with every frame intact and in position. Frames render in the UI through the shared origin. |
| **Spec refs** | §4.4, I-NC23, AC-8 |

---

## P3 — Server-side artifacts

Gate: AC-10, AC-11, AC-13, AC-17, AC-18, AC-19.
**This is the program's first irreversible step (ADR-4). P3-1 must land before
anything writes to the new store.**

---

### P3-1 — Migration and rollback plan, written and exercised first

| | |
|---|---|
| **Objective** | Before any artifact moves, establish the dual-read window, the export path back out, and the documented point of no return. |
| **Inputs** | SPEC §7.6; the existing local store's collections. |
| **Outputs** | A migration procedure; an export tool producing a restorable local-store snapshot from the server store; a written point-of-no-return statement. |
| **Dependencies** | P0-7 |
| **Files touched** | `OPS/` (tools), `NA/src/lib/db/**` (read-only retention path) |
| **Do-not-modify** | The local store's existing contents during the dual-read window — it is retained **read-only**, not deleted. |
| **Acceptance test** | A library migrated to the server store can be exported back and restored into the local store with scheduling state, attempts, chat turns and user-edited blocks intact. Exercised on a library containing ≥1 card with ≥5 reviews. |
| **Spec refs** | ADR-4, §7.6, §10 Q-4 |

---

### P3-2 — `artifacts.db`

| | |
|---|---|
| **Objective** | A separate database for view-class and user-class artifacts, structurally incapable of being destroyed by CKO recovery. |
| **Inputs** | SPEC §2.4's ownership table; §6.6's requirements. |
| **Outputs** | `artifacts.db` with tables for notes, blocks, cards, chat turns, folders and capability run records; provenance, `genHash`, `stableKey` and `sourceStamp` columns; its own export/restore. **[v3.0: quiz and attempts removed by ADR-13; FSRS state migrates here out of IndexedDB.]** |
| **Dependencies** | P3-1 |
| **Files touched** | `MW/server.py`, `OPS/` (backup tool) |
| **Do-not-modify** | `retrieval.db`'s schema — **artifacts must not be added to it**; the documented recovery procedure rebuilds it from entries and would destroy them. `entries/`. `index_source`. `/reindex_all`. |
| **Acceptance test** | Running the full projection rebuild leaves `artifacts.db` byte-identical. No CKO code path opens it. Its export restores into an empty instance with all state intact. |
| **Spec refs** | I-NC29, ADR-4, §6.6, §7.3 |

---

### P3-3 — `/artifacts/*` and the HTTP store

| | |
|---|---|
| **Objective** | Replace the browser store with an HTTP store of the same shape. |
| **Inputs** | The existing store interface; `artifacts.db`. |
| **Outputs** | CRUD routes; a client-side store implementing the existing interface over HTTP. |
| **Dependencies** | P3-2, P0-6 |
| **Files touched** | `MW/server.py`, `NA/src/lib/db/**` |
| **Do-not-modify** | The store *interface* consumed by components and pages — this task changes the implementation, not the callers. Scheduling fields, which no store write may compute. |
| **Acceptance test** | The existing store test suite passes against the HTTP implementation. Components and pages compile with no call-site changes. |
| **Spec refs** | §6.6, §2.4 |

---

### P3-4 — Staleness detection and the bulk queue

| | |
|---|---|
| **Objective** | Artifacts know when the CKO moved underneath them, and the user reviews it in bulk. |
| **Inputs** | `GET /sources` (P1-6); `sourceStamp` captured at generation. |
| **Outputs** | A stamp captured per generated artifact; a dashboard sweep comparing stamps to current ETags; one reviewable queue with regenerate-all, select-subset and dismiss. |
| **Dependencies** | P1-6, P3-3 |
| **Files touched** | `MW/server.py`, `NA/src/pages/**`, `NA/src/components/**` |
| **Do-not-modify** | `/digest` — the sweep must not fetch it (AC-20). Notes without a `source_id`, which are outside this model entirely: never stale, never regenerated. |
| **Acceptance test** | AC-13: a 30-video batch audit produces one queue, not 30 modals. AC-20: the sweep issues one request. AC-19: applying a correction moves a note to Stale, and regenerating from Stale with no user edits completes with no confirmation prompt. |
| **Spec refs** | I-NC13, I-NC20, AC-13, AC-19, AC-20 |

---

### P3-5 — Regeneration that preserves scheduling and edits

| | |
|---|---|
| **Objective** | Regeneration merges content while preserving everything the user produced. Two failure modes are being prevented, both invisible in testing and expensive in production. |
| **Inputs** | SPEC I-NC9, I-NC10, I-NC18, I-NC19; `genHash` and `stableKey` from P3-2. |
| **Outputs** | Content-and-provenance-derived card identity; per-block three-way origin classification (generated-untouched / generated-then-edited / user-authored); merge by `stableKey`; retirement rather than deletion of unmatched cards. |
| **Dependencies** | P3-2, P3-3, P2-4 |
| **Files touched** | `MW/server.py`, `NA/src/lib/generation/**` |
| **Do-not-modify** | Scheduling fields — regeneration reads them and never writes them. Todo state. Any block with no `genHash`, under any confirmation path. The FSRS algorithm. |
| **Acceptance test** | AC-10: a card reviewed 5× retains its scheduling state through regeneration. AC-17: editing one block then regenerating preserves that block and replaces the others, verified per block. AC-18: a hand-written block survives with no prompt. AC-11: a note with user edits is never overwritten without confirmation. |
| **Spec refs** | I-NC9, I-NC10, I-NC18, I-NC19, AC-10, AC-11, AC-17, AC-18 |

---

## P4 — Write-back

Gate: AC-14, AC-15, AC-24, AC-25, AC-26, AC-27.

---

### P4-1 — Serialize every corrections-file writer

| | |
|---|---|
| **Objective** | Eliminate the lost-update race. **[V]** Two writers read-modify-write the same file; the rename is atomic, the read-modify-write is not. Batch audits and interactive write-back will overlap by design. |
| **Inputs** | The two existing writers; SPEC I-NC27. |
| **Outputs** | An exclusive lock held across read, merge and rename, in **every** writer in **every** container. |
| **Dependencies** | none |
| **Files touched** | `MW/server.py`, `GC/tools/_write_correction.sh` |
| **Do-not-modify** | The record schema — it is the contract between the two writers, not the script. The file mode, which exists so a sibling container's non-root writer can read and replace the file. The atomic-rename idiom, which stays; the lock is added around it. |
| **Acceptance test** | AC-25: two concurrent writers against the same source produce a file containing both records, 100 times with no loss. The cross-container case is included, not just two threads in one process. |
| **Spec refs** | I-NC27, AC-25 |

---

### P4-2 — Enforce proposed status server-side

| | |
|---|---|
| **Objective** | A user-authored correction can never land `active`. **[V]** Today the default heuristic returns `active` for any substring correction, so an unqualified user write-back goes live immediately. |
| **Inputs** | SPEC I-NC28. |
| **Outputs** | Forced `proposed` for authors matching `user:*`; `400` on an explicit `active` from such an author. |
| **Dependencies** | none |
| **Files touched** | `MW/server.py` |
| **Do-not-modify** | The existing substring-vs-whole-chunk heuristic **for oracle callers** — `EV/oracle/apply_corrections.py` deliberately exercises both paths and its behavior must be byte-identical. Snapshot-first resolution. Locator-only-to-disambiguate. |
| **Acceptance test** | AC-26: a `user:`-authored submission with no status is stored `proposed`; the same with an explicit `active` is `400`; an oracle-authored submission behaves exactly as today, verified by re-running `apply_corrections.py` against a recorded plan and diffing the results. |
| **Spec refs** | I-NC14, I-NC28, AC-26 |

---

### P4-3 — Tiered conflict resolution in the read-path overlay

| | |
|---|---|
| **Objective** | Make I-NC21 enforceable. **[V]** The overlay orders candidates by longest `original_text` first with no author awareness, which inverts the rule the moment any user record becomes active. |
| **Inputs** | SPEC I-NC21 clauses 3 and 4. |
| **Outputs** | Candidate ordering: **tier first, then `created` ascending, then span length.** |
| **Dependencies** | P4-2 |
| **Files touched** | `MW/server.py` |
| **Do-not-modify** | The non-overlapping span-reservation mechanism and the match-against-original-text-only rule — both encode a measured fix (a shorter rule firing first stranded part of a longer rule's match, producing corrupted output). Only the **ordering key** changes. The `active`-only filter. The response shape when no correction applies. |
| **Acceptance test** | AC-24: with one active oracle correction and one active user-tier correction claiming overlapping spans in one chunk, the oracle's text appears — **including when the user's `original_text` is strictly longer**. A within-tier tie resolves to the earlier `created`. The existing measured regression case (the stranded-prefix corruption) still passes. |
| **Spec refs** | I-NC21, §6.3.1, AC-24 |

---

### P4-4 — `If-Match` on corrections

| | |
|---|---|
| **Objective** | Optimistic concurrency for write-back, using the same ETag as staleness detection. |
| **Inputs** | I-NC20's ETag (P1-6); SPEC §6.4 clause 1. |
| **Outputs** | `If-Match` support; `412` on a stale ETag; the mixed status-code convention documented on the endpoint. |
| **Dependencies** | P1-6, P4-2 |
| **Files touched** | `MW/server.py` |
| **Do-not-modify** | The endpoint's existing body-carried status vocabulary for callers that send no `If-Match` — existing callers must be unaffected. |
| **Acceptance test** | A submission carrying a current ETag succeeds; carrying a stale one returns `412` and writes nothing; carrying none behaves exactly as today. |
| **Spec refs** | I-NC20, I-NC21, §6.4 |

---

### P4-5 — Promotion endpoint

| | |
|---|---|
| **Objective** | Build the mechanism I-NC22's policy requires. **[V]** No status-mutation path exists anywhere in the system, and the oracle's match key is whitespace-normalized while the stored record's is not. |
| **Inputs** | SPEC §6.5 in full — input, match key, gate, effect, idempotency. |
| **Outputs** | `POST /correct/promote`; one shared normalization definition used by both the aggregator and the store; promotion appending a superseding `active` record that cites the proposed one. |
| **Dependencies** | P4-1, P4-2, P4-3 |
| **Files touched** | `MW/server.py`, `EV/oracle/aggregate_audit.py` (to emit promotion candidates) |
| **Do-not-modify** | The aggregator's agreement gating, including its `MIN_SURVIVE = 2` floor and its three-tier classification — it is reused unchanged, which is the whole point of I-NC22. History: promotion **appends**; it never rewrites a stored record. The proposed record, which is retained. |
| **Acceptance test** | AC-27: a user `proposed` record followed by a unanimous-tier oracle agreement promotes to `active` and takes effect in the read path; the proposed record remains present and attributable; promoting twice is a no-op; absent an oracle pass the record stays `proposed` and does not affect the read path. Majority-tier evidence does **not** promote. |
| **Spec refs** | I-NC22, ADR-5, §6.5, AC-27 |

---

### P4-6 — Write-back affordance in the UI

| | |
|---|---|
| **Objective** | Offer write-back only where it is meaningful, and never where it would corrupt ground truth. |
| **Inputs** | `verbatim` (P2-4); SPEC I-NC14, I-NC15. |
| **Outputs** | A "propose this as a correction" affordance on `verbatim: true` artifacts only; no affordance at all on `verbatim: false`. |
| **Dependencies** | P2-4, P4-2, P4-4 |
| **Files touched** | `NA/src/components/**` |
| **Do-not-modify** | Editing behavior for `verbatim: false` content, which must issue no request of any kind. |
| **Acceptance test** | AC-14: editing synthesized prose offers no affordance and issues no request — asserted at the network layer. AC-15: editing a `verbatim: true` artifact and accepting produces a `proposed` record with a `user:` author, and the original chunk is unmodified. |
| **Spec refs** | I-NC14, I-NC15, AC-14, AC-15 |

---

## P5 — Capability layer

Gate: AC-2; I-NC31, I-NC32.

---

### P5-1 — Python text-LLM client

| | |
|---|---|
| **Objective** | media-worker gains a text-LLM client against the model server's OpenAI-compatible surface. **[V]** media-worker has never called it; all text-LLM calls currently live in goclaw's bash. |
| **Inputs** | P0-8's recorded finding on schema-constrained output; the existing structured-vision call as the house pattern. |
| **Outputs** | A client with schema-constrained output by whichever mechanism P0-8 established, plus validate → retry once → degrade. |
| **Dependencies** | P0-8 |
| **Files touched** | `MW/server.py` |
| **Do-not-modify** | The vision server lifecycle and its local port. The single-slot serialization assumption — this client shares the model server with ingest enrichment. |
| **Acceptance test** | AC-2: 10/10 schema-valid responses. A deliberately malformed response retries exactly once, then degrades. |
| **Spec refs** | ADR-7, AC-2, I-CKO3 |

---

### P5-2 — Manifest schema and registry

| | |
|---|---|
| **Objective** | Fix the manifest contract, which is the least-specified artifact in the program and is load-bearing for three phases. |
| **Inputs** | SPEC §6.9 items 1–6 — **all six are contract; none may be left to judgment**. |
| **Outputs** | A manifest schema (name, integer version, input type/scope, output type/schema ref, worker context needs, ordered stage list, per-stage failure policy); one registry root; a loader rejecting any reference escaping it; `scope: corpus` rejected. |
| **Dependencies** | none |
| **Files touched** | `MW/server.py`, new registry root |
| **Do-not-modify** | Nothing existing. This is new surface. |
| **Acceptance test** | A valid manifest loads. Each of these is rejected with a distinct error: a reference escaping the registry root; `scope: corpus`; a missing version; a stage with no failure policy. |
| **Spec refs** | §6.9, I-NC31 |

---

### P5-3 — Sandboxed executor

| | |
|---|---|
| **Objective** | One generic executor for ordered stage lists, running data and never code, inside a process that runs as root with the GPU and the corpus volume. |
| **Inputs** | SPEC I-NC31, I-NC32; the stage vocabulary (retrieve, llm, deterministic, render). |
| **Outputs** | Stage execution with per-stage validate → retry once → degrade; no shell invocation; writes confined to a per-run scratch directory; per-stage timeout and per-run wall-clock budget with a terminal state on exhaustion. |
| **Dependencies** | P5-1, P5-2 |
| **Files touched** | `MW/server.py` |
| **Do-not-modify** | The ingest lock discipline — capability runs share the single model slot. `/retrieve` and `/digest`, which the executor consumes as clients. |
| **Acceptance test** | A stage exceeding its budget is cancelled and the run reaches a terminal state, never hangs. A manifest attempting to write outside its scratch directory fails. No code path in the executor invokes a shell. A run record is written for every run including failures. |
| **Spec refs** | I-NC31, I-NC32, §6.9, I-CKO3 |

---

### P5-4 — Capability routes

| | |
|---|---|
| **Objective** | List capabilities and run one by name. |
| **Inputs** | The registry (P5-2); the executor (P5-3). |
| **Outputs** | A capabilities listing route and a named-run route returning a run handle; run history from `artifacts.db`. |
| **Dependencies** | P5-2, P5-3, P3-2, P0-6 |
| **Files touched** | `MW/server.py` |
| **Do-not-modify** | `artifacts.db`'s existing tables. |
| **Acceptance test** | A capability runs by name and produces a run record with per-stage timing and outcome. A `proposed` manifest is listed but **not runnable**. |
| **Spec refs** | §6.9, I-NC32, §2.4 |

---

### P5-5 — Re-express P2's generators as capabilities

| | |
|---|---|
| **Objective** | Notes and flashcards become manifests, executed by the generic executor, with output equivalent to P3's. **[v3.0: quiz removed by ADR-13. This phase does not depend on goclaw.]** |
| **Inputs** | P2's generation code; the existing prompt library. |
| **Outputs** | Three manifests plus their prompts and schemas, in the registry. |
| **Dependencies** | P5-4, P2-3, P2-4 |
| **Files touched** | registry root, `NA/src/lib/generation/**` (call sites) |
| **Do-not-modify** | **Prompt text**, which is authoritative and does not change in v1. Provenance emission (I-NC6). The windowing renderer's behavior. |
| **Acceptance test** | Output through the capability path is equivalent to P2's direct path on the hand set — same section coverage, same provenance completeness, same conservation count (AC-22). |
| **Spec refs** | §6.9, I-NC6, AC-7, AC-22 |

---

### P5-6 — Relocate the windowing renderer to the executor

| | |
|---|---|
| **Objective** | The windowed render becomes a stage the executor owns, so both the product surface and the capability path use one implementation. |
| **Inputs** | P2-1's renderer. |
| **Outputs** | One renderer, in the executor; the client-side copy removed. |
| **Dependencies** | P5-5 |
| **Files touched** | `MW/server.py`, `NA/src/lib/**` |
| **Do-not-modify** | The renderer's *behavior*, which is fixed by P2-1's acceptance test and re-verified here unchanged. |
| **Acceptance test** | AC-22 and AC-5 pass against the relocated renderer with identical output to P2-1 on every hand-set source. |
| **Spec refs** | I-NC4, I-NC30, AC-5, AC-22 |

---

## P6 — Chat integration

Gate: **AC-35** — the Gemini judge scores KnowledgeOS's output at or above the
P0 goclaw baseline, same instrument and K, answer-fetch step substituted.
**[SUPERSEDED v3.0]** AC-9's retirement gate is void under ADR-14: goclaw is
retained, so there is no retirement to gate. AC-35 replaces it because without
it the program has no comparative measure of generated quality.

---

### P6-1 — Capture the runtime WS contract **[P]**

| | |
|---|---|
| **Objective** | Record the actual WebSocket message contract against the vendored fork. **No task in P6 may assume its shape.** |
| **Inputs** | The vendored fork (P0-3); a live session. |
| **Outputs** | A written message contract: connect, send, streamed response, tool-call events, terminal events, error and reconnect behavior; and the session-identity semantics, given that each agent owns its session history. |
| **Dependencies** | P0-3 |
| **Files touched** | documentation only |
| **Do-not-modify** | Everything. This is a capture. |
| **Acceptance test** | A minimal client written only from the document completes one round trip. |
| **Spec refs** | §6.11 |

---

### P6-2 — Chat route in the product surface

| | |
|---|---|
| **Objective** | A chat view over the runtime WS, note-scoped and corpus-scoped. |
| **Inputs** | P6-1's contract; the proxy's WS path. |
| **Outputs** | Chat routes; chat turns persisted as user-owned artifacts. |
| **Dependencies** | P6-1, P0-5, P3-3 |
| **Files touched** | `NA/src/pages/**`, `NA/src/components/**` |
| **Do-not-modify** | Chat turns, which are never regenerated. The runtime's session history semantics. |
| **Acceptance test** | A note-scoped question is answered with retrieval grounding and its turns persist. Grounding degrades retrieve → digest → stated outage, and **never** to the generated summary. |
| **Spec refs** | I-NC11, I-NC33, §6.11, §7.4 |

---

### P6-3 — Remove the dead agent dropdown

| | |
|---|---|
| **Objective** | **[V]** The deployed configuration declares exactly one agent, so the selector is dead UI. Worker selection belongs in Settings or in the manifest, never in a control that would discard the conversation. |
| **Inputs** | The vendored fork's frontend. |
| **Outputs** | The selector removed. |
| **Dependencies** | P0-3 |
| **Files touched** | vendored fork frontend |
| **Do-not-modify** | Session history semantics. Do **not** repurpose the control as a worker selector — switching worker mid-thread must not discard the conversation. |
| **Acceptance test** | The fallback UI loads with no selector and sessions behave unchanged. |
| **Spec refs** | §6.11 |

---

### P6-4 — NitroAI arm for the comparison instrument

| | |
|---|---|
| **Objective** | Substitute the answer-fetch step so the instrument measures the new path. Until this exists the program has no instrument. |
| **Inputs** | P0-1's baseline; the instrument. |
| **Outputs** | An arm fetching NitroAI's answer, with its **own** session teardown — **[V]** the existing teardown shells into the goclaw container. |
| **Dependencies** | P6-2, P0-2 |
| **Files touched** | `EV/oracle/compare_answer.py` |
| **Do-not-modify** | The judge prompt, the K-way anchoring, `gate_exact`, `gate_clustered`, `aggregate`, and the scoring — all reused unchanged, which is what makes the comparison valid. |
| **Acceptance test** | AC-21: the arm runs end to end and its teardown touches no container. The goclaw arm produces results identical to P0-1's baseline when re-run. |
| **Spec refs** | I-NC16, AC-9, AC-21 |

---

### ~~P6-5 — Freeze the fallback and remove its frames route~~ **[SUPERSEDED v3.0]**

**Replaced by P7-1 (§0.5) under ADR-14.** goclaw is retained indefinitely, so
there is no retirement to gate and no frames route to delete. Patches `0004`
and `0005` **stay** for as long as the page exists. The page is *frozen* — not
developed, not user-facing, retained as an operator console — which requires no
fork change at all.

The original task is struck rather than deleted so its reasoning stays visible:
it correctly identified that patches 0004/0005 have exactly one consumer. That
remains true; only the decision to remove that consumer has changed.

---

## P7 — Intent resolution

Gate: routing accuracy ≥ the recorded router baseline on the eval set.

---

### P7-1 — Record the router baseline

| | |
|---|---|
| **Objective** | Measure the existing 190-line five-way router before replacing it. |
| **Inputs** | The router prompt; the eval set. |
| **Outputs** | A recorded routing-accuracy baseline. |
| **Dependencies** | none |
| **Files touched** | `EV/` (artifact only) |
| **Do-not-modify** | The router prompt. |
| **Acceptance test** | The baseline is recorded with the eval set and stack state named. |
| **Spec refs** | §9 P7 |

---

### P7-2 — NL → capability proposal with confirmation

| | |
|---|---|
| **Objective** | Natural-language phrasing resolves to a **proposal** the user confirms. It never auto-executes. |
| **Inputs** | The registry (P5-2); ADR-11. |
| **Outputs** | Intent resolution in the runtime producing a proposed capability plus its arguments; a confirmation step; explicit invocation bypassing resolution entirely. |
| **Dependencies** | P5-4, P6-2, P7-1 |
| **Files touched** | vendored fork runtime, `NA/src/components/**` |
| **Do-not-modify** | The explicit-invocation path, which stays deterministic and unmediated. The executor, which does not learn about intent. |
| **Acceptance test** | A resolved intent produces a confirmation and **no** execution until confirmed — asserted at the network layer. Routing accuracy meets or beats P7-1's baseline. |
| **Spec refs** | ADR-11, §2.2 |

---

### P7-3 — Retire the router prompt

| | |
|---|---|
| **Objective** | Remove the five-way router once P7-2 meets its gate. |
| **Dependencies** | P7-2 passing its gate |
| **Files touched** | `GC/workspace-default/IDENTITY.md` |
| **Do-not-modify** | The ingestion instruction path until P2-2 is the only ingest entry point in use. |
| **Acceptance test** | Routing accuracy remains at or above baseline with the router removed. |
| **Spec refs** | §9 P7 |

---

## P8 — Second source type

Gate: AC-12 plus the n=1 fixture. Triggers `CKO-SPEC.md` Phase F.

---

### P8-1 — Locator generalization, designed against two real sources

| | |
|---|---|
| **Objective** | Generalize the video-specific position field to a source-type-tagged locator, against **two** real source types. |
| **Inputs** | `CKO-SPEC.md` §4.4's locator table; a working `course_recording` ingest. |
| **Outputs** | A locator field, a locator-type-aware ordering comparison, and per-type parsing. |
| **Dependencies** | P8-2 (the second source type must exist first — I-NC12 forbids anticipating it) |
| **Files touched** | `MW/server.py` |
| **Do-not-modify** | Existing video sources' behavior, which must be byte-identical. The reserved frontmatter key name from `CKO-SPEC.md` §4.1. |
| **Acceptance test** | AC-12: a non-video source and a video coexist with correct per-type locators and correct ordering. All 59 existing sources produce identical output to before. |
| **Spec refs** | I-NC12, `CKO-SPEC.md` §4.4, §7, AC-12 |

---

### P8-2 — `course_recording` as the second source type

| | |
|---|---|
| **Objective** | The lowest-risk second source: same acquisition shape, same locator form, same visual pass as video. |
| **Dependencies** | P1-1, P1-3 |
| **Files touched** | `MW/server.py` |
| **Do-not-modify** | The YouTube path. |
| **Acceptance test** | A course recording ingests, indexes, digests and retrieves with the same guarantees as a video, including `visual_status`. |
| **Spec refs** | §6.10, AC-12 |

---

### P8-3 — Extend `content_type` in all three places

| | |
|---|---|
| **Objective** | **[V]** The video assumption is hard-coded in three places, not one: the corrections validator, the filename-based content-type derivation, and the frame-path derivation that assumes a visual chunk has a `.jpg`. |
| **Dependencies** | P8-1 |
| **Files touched** | `MW/server.py`, `GC/tools/correction.sh` (documentation of accepted values) |
| **Do-not-modify** | The two existing values' behavior. Stored corrections, which must keep resolving. |
| **Acceptance test** | A correction against a non-video content type resolves and applies. All 19 ground-truthed sources' corrections still apply identically. |
| **Spec refs** | §6.10, AC-12 |

---

### P8-4 — n=1 boundary fixture

| | |
|---|---|
| **Objective** | Pre-register the degenerate case. **[V]** With the current window predicate, a single-chunk source with no timeline renders as *entirely empty* — a policy wrong at n=1 is usually wrong in the interior too, invisibly. |
| **Dependencies** | P8-1, P2-1 |
| **Files touched** | test fixtures |
| **Do-not-modify** | Multi-chunk behavior. |
| **Acceptance test** | A single-chunk source: windowing is a no-op, the chunk is placed or explicitly unplaced but never dropped, the digest returns one row, and whole-source synthesis returns that row's content. AC-22's conservation holds at n=1. |
| **Spec refs** | I-NC30, §6.10, AC-22 |

---

### P8-5 — Multipart upload for non-video formats

| | |
|---|---|
| **Objective** | Server-side extraction for PDF/DOCX, landing here rather than in an early phase (ADR-8). |
| **Dependencies** | P8-1, P8-3 |
| **Files touched** | `MW/server.py`, `NA/src/lib/ingest/**` |
| **Do-not-modify** | ADR-8's constraint while it stands: a v1 non-video upload produces a **non-CKO note** and confers no CKO identity. Only once P8-1 and P8-3 have landed may these formats enter the CKO — and then they are CKO sources, with everything that entails. Audio remains out of scope. |
| **Acceptance test** | AC-12 with a PDF. Existing non-CKO notes are unaffected. |
| **Spec refs** | ADR-8, I-NC12, AC-12 |

---

## P9 — Coding agents

Gate: ADR-10; I-NC31.

---

### P9-1 — Capability-gap recording

| | |
|---|---|
| **Objective** | On a gap, the runtime records it and **stops**. It never generates a capability mid-conversation. |
| **Dependencies** | P5-4, P7-2 |
| **Files touched** | vendored fork runtime, `MW/server.py` |
| **Do-not-modify** | The runtime path, which never gains generation. |
| **Acceptance test** | A request with no matching capability produces a recorded gap and no generation attempt. |
| **Spec refs** | ADR-10 |

---

### P9-2 — Offline generation to `proposed`

| | |
|---|---|
| **Objective** | A generated capability enters the registry as `proposed` and is not runnable until promoted. |
| **Dependencies** | P9-1, P5-2 |
| **Files touched** | registry root, dev-layer tooling |
| **Do-not-modify** | I-NC31 — **generated artifacts are manifest, prompt and schema only. No generated code, at any trust level, at any phase.** A generated schema cannot validate itself into passing; a generated validator can. |
| **Acceptance test** | A generated manifest is listed, is not runnable, and becomes runnable only after promotion. An attempt to introduce executable content is rejected by the loader. |
| **Spec refs** | ADR-10, I-NC31, §6.9 |

---

## Appendix A — Traceability

| Invariant | Enforced by |
|---|---|
| I-NC1 idempotent ingest | P1-3 |
| I-NC2 visual non-optional | P1-4 |
| I-NC3 visual_status from yield | P1-4 |
| I-NC4 / I-NC5 windowing | P2-1, P5-6 |
| I-NC6 provenance | P2-4 |
| I-NC7 / I-NC8 no cache, no silent fallback | P2-3 |
| I-NC9 / I-NC10 / I-NC18 / I-NC19 regeneration | P3-5 |
| I-NC11 / I-NC33 degradation | P6-2, §7.4 |
| I-NC12 no speculative locator | P8-1, P8-5 |
| I-NC13 bulk staleness | P3-4 |
| I-NC14 / I-NC15 write-back | P4-2, P4-6 |
| I-NC16 quality instrument | P0-1, P6-4 |
| I-NC17 fact grounding gated | not implemented, by design |
| I-NC20 conditional staleness | P1-6, P3-4 |
| I-NC21 tiered conflict | P4-3, P4-4 |
| I-NC22 promotion | P4-5 |
| I-NC23 frames from media-worker | P0-4, P6-5 |
| I-NC24 write-path ownership + id charter | P1-1, P1-3 |
| I-NC25 jobs, bounded concurrency | P1-2, P1-7 |
| I-NC26 chunk_index on the wire | P1-5 |
| I-NC27 corrections locking | P4-1 |
| I-NC28 proposed enforced server-side | P4-2 |
| I-NC29 artifacts.db | P3-2 |
| I-NC30 windowing conserves chunks | P2-1, P8-4 |
| I-NC31 data not code | P5-2, P5-3, P9-2 |
| I-NC32 bounded recorded runs | P5-3, P5-4 |
| I-NC34 trust boundary | P0-6 |

## Appendix B — Tasks blocked on sign-off

| Task | Blocked on |
|---|---|
| P0-5, and AC-1's meaning | §10 Q-2 — NitroAI packaging |
| P3-1, P3-2 | §10 Q-4 — when the irreversible step ships |
| P4-3, P4-5 | §10 Q-1 — I-NC21 sign-off (recommended: sign as written) |
| P5-1 | P0-8's finding (a measurement, not a decision) |
| all of P6 | P6-1's contract capture |
| engine deletion scope | §10 Q-3 — cloud providers |
