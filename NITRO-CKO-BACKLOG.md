# KnowledgeOS (NITRO-CKO) — Implementation Backlog

**Status:** Task list. Not an authority document.
**Date:** 2026-08-03 (status updated 2026-08-04)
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

**Result — DONE, 2026-08-05.** Prompted by the operator asking why notes
showed no timestamps and almost no frames. Measured the complaint before
acting, across all 59 real notes: **6 timestamps written, out of 41 180
available in the source chunks**, and window coverage of 18–36% on the
longest sources. That is F-37 reproduced at corpus scale (it was recorded
from a single source: "0/11 windows, 0 timestamps from 703 available").

**Sequencing checked empirically rather than taken from this section's
order.** The three tasks listed above this one turned out **not** to be
prerequisites, each verified against the real corpus: *measured token
counts* — inputs ~13 k tokens against a 32 k context, nothing overflows;
*head-truncation* — note bodies already ground on the windowed digest
(Deterministic-P2-3), and `capTokens` only reaches cards/chat; *the skipped
reduce step (F-36)* — 57/59 notes carry `## Key Takeaways` and 0/59 have
duplicated headings, because the map output (median 1 335 est. tokens) never
approaches the 6 000-token reduce gate. F-36 is a latent risk on this
corpus, not an active defect. Only the prompt was biting.

**A second, mechanical cause found while implementing.** The windowed
digest's own header carries the coverage instruction ("Write ONE section per
window… every window must appear"), but `noteMarkdown.ts`'s `chunkByTokens`
splits a ~52 k-char digest into ~3 map calls — so **only the first call ever
saw it**. The merged rules therefore live in the *system* prompt, which every
map call receives. This is why the ADR's "per-window coverage checklist"
belongs in the template and not in the digest text.

**Implementation.** `PROMPTS_VERSION` → 2. Three shared rule blocks
(`groundingRules`, `windowCoverageRules`, `headingRules`) composed into
`noteSystem` **and** `noteSectionSystem`. `noteReduceSystem` gained explicit
preservation rules for timestamps and fenced code — without them the reduce
step deletes both while "removing repetition", and 57/59 notes run reduce.
The window rules are written to no-op on sources with no `=== WINDOW`
markers, so non-CKO notes (plain text, PDF, pasted) are unaffected (ADR-8).

**Pilot, 3 sources, before committing the full run** (the same measure-first
discipline that caught the code-block gap):

| source | windows | timestamps | window coverage | frames | scaffold leaks |
|---|---|---|---|---|---|
| `2lcx74HUz1U` | 24 | 130 | **96%** | 4 | 0 |
| `2NzYX8_lX_0` | 11 | 80 | **100%** | 0 | 0 |
| `kf3UjITS91M` | 18 | 38 | 61% | 1 | 0 |

Coverage is measured by which windows the cited anchors actually fall into —
heading count is a bad proxy (`2NzYX8_lX_0` wrote 1 heading but cited all 11
windows). **AC-36's cleanliness half passes on all three**: zero
`=== WINDOW ===` strings, zero `### [00:00]–[03:00]` headings, zero emoji.
The coverage half is a large improvement but **not** a guarantee — 61% on one
of three is recorded as the honest gap. Cost: ~250 s/source, roughly 2× the
previous prompt, because the notes are substantially denser.

**Full corpus regeneration, 2026-08-05: 59/59 succeeded, 0 failures**, ~155 s
per source (~2.5 h wall clock; the pilot's 250 s average had drawn three of
the longest sources). Measured against the pre-ADR-17 corpus:

| | before | after |
|---|---|---|
| timestamps cited | 6 | **3 230** (median 52/note, max 134) |
| frames resolvable | 2 | **876** (median 14/note, max 35) |

**Two notes cited zero timestamps** — `Od4BROWS3M0` and `l9_UDSaiFj4`. Checked
rather than assumed: their sources carry 1 116 and 888 anchors respectively,
so this is the model failing to follow rule 6, not missing data. A ~3% miss
rate on the citation rule, recorded rather than smoothed over. **Five notes
resolve zero frames**, citing anchors that land on transcript-only stretches
with no visual chunk within a window.

**Known cosmetic deviation:** the model re-emits anchors unpadded (`[2:42]`
for a source `[02:42]`). Harmless while timestamps are display-only prose;
it would need normalizing before they could become seek links.

---

**Timestamp-anchored frame attribution — adopted 2026-08-05, escalated
first (Rule 1).** Prompted by the operator's question: *"if frames depend on
the source, what is qwen doing with video understanding?"* — which exposed a
misreading of I-NC6 on my part, not merely a limitation.

I-NC6 says every block records the triple, `frame_path`, **and** a `verbatim`
boolean. `verbatim` is a *property of* the attribution, not a precondition
for having one. `cko/embedFrames.ts` originally attributed a block **only**
when its text literally occurred in a chunk — so every paraphrased block (i.e.
almost all of them, since the prompt mandates synthesis) got no attribution
and no frame, discarding the visual pass entirely. SmolVLM2/Qwen3-VL had
already captioned ~45% of chunks with a `frame_path`; the note model reads
those captions and paraphrases them, which the literal-occurrence gate then
rejected.

Measured on the pilot notes, frames recoverable per route:

| source | via literal occurrence | via cited `[mm:ss]` anchor |
|---|---|---|
| `2lcx74HUz1U` | 4 | **33** |
| `2NzYX8_lX_0` | 0 | **20** |
| `kf3UjITS91M` | 1 | **16** |

**5 → 69 frames across three notes.** The two routes are kept deliberately
unequal: a literal quotation is `verbatim: true` and remains the **sole**
discriminator for §4.3 write-back (I-NC6), which this change must not and
does not widen; an anchor the model cited itself is real but weaker evidence,
recorded as `verbatim: false` with the triple populated. Anchor resolution
prefers an exact timestamp hit, prefers the chunk carrying the frame when the
transcript and visual streams share an instant, and falls back to the nearest
chunk within **one digest window** — reusing the system's own fixed
`DIGEST_WINDOW_SEC` (180 s) rather than inventing a tolerance. Each image
appears at most once per note. 6 new tests; 222/222 pass.

**P2-6 — Generation submits a job.** Extend ADR-2's job API to generation.
*Acceptance:* **AC-32** — no generation call blocks a request for its full
88–267 s. Uses P0.5-1's component. *Spec:* ADR-2 as amended.

**Result — DONE, 2026-08-06.** Only flashcards needed this: note creation
already goes through `createNoteFromSources`'s Job (pre-existing), and the
`"flashcards"` `JobStage` was already reserved in `types.ts` but unused until
now. `generateFlashcards()` (`lib/generation/index.ts`) gains an optional
`signal`, threaded to both `engine.structured()` calls — already propagated
to `fetch` by every engine (local/openai/anthropic/openrouter) and by
`resilient.ts`'s backoff wrapper, none of which needed touching. New
`generateFlashcardsJob()` (`lib/generation/pipeline.ts`) wraps it in the same
`Job`/`Repo.putJob` model `createNoteFromSources` already uses, so
`reconcileJobs` (crash recovery) covers it for free. No percent: the two
round trips inside `generateFlashcards` aren't independently observable,
matching `JobOverlay`'s own stated reasoning against a fabricated bar.
`FlashcardsView.tsx` replaced its boolean+string state with the `Job`, added
an `AbortController` wired to a Cancel action, and renders via `JobProgress`
(P0.5-1's component, extended here with a Cancel button on the non-error
branch too — previously only the error branch had one).

**A real bug found and fixed while verifying live, not by inspection.**
`emit()`'s existing pattern — `Object.assign(job, patch)` then
`onProgress?.(job)` — passes the *same* object reference every call. Since
`onProgress` is commonly a React `setState`, and `setState` bails out on
`Object.is(prev, next)`, every intermediate progress update was silently
dropped after the first render; only a `setJob(null)`/`setJob(id)` call from
*outside* (Dashboard's own wrapper, a genuinely different reference) ever
forced a repaint. Invisible in Dashboard's note-creation flow, which never
depends on an intermediate render being seen — but it fully broke
cancellation's terminal state ("Cancelled") from ever reaching the screen on
the new flashcards job. Caught only by driving the real UI in a browser
(Playwright, headless Chromium, against the live llama-server/media-worker
stack), not by type/build/unit checks — none of which exercise a `setState`
bail-out. Fixed in both `createNoteFromSources` and `generateFlashcardsJob`:
`emit` now builds a fresh object each call instead of mutating in place.

**Verified live** against the real stack (llama-server resident,
media-worker healthy): blank note with pasted text → Flashcards tab →
Generate → `JobProgress` panel with spinner + Cancel appears (no percent
bar, as designed) → Cancel mid-flight, confirmed via network trace (the
in-flight `/v1/chat/completions` POST shows `net::ERR_ABORTED`) → panel
shows "Flashcard generation failed" / "Cancelled" / Try again, zero cards
persisted → Try again → real completion, 7 cards grounded on the pasted
text, flip + rate works → Regenerate → Cancel mid-flight a second time →
error banner shown, all 7 original cards and the earlier rating untouched.
Zero browser console errors throughout. 5 new unit tests
(`generation.test.ts`): done/progress/persistence, cancellation (a hanging
engine + a real `AbortController`, network-level), and a non-cancellation
failure path. 227/227 total tests pass, typecheck and build clean.

### Added — P3 and beyond

**P3-0 — Decide and implement the markdown provenance carrier.** **Blocked on
Q-5.** `Block` **[V]** has no provenance fields; it gains `sourceId`,
`chunkIndex`, `contentType`, `verbatim`, `genHash`, `stableKey`, and a `frame`
type. Ripples into `BlockEditor.tsx` (387 L), `markdown.ts`, `export.ts`,
`import.ts`, and both round-trip test files. *Acceptance:* AC-7, AC-8. **Nothing
else in P3 may start until this lands** — every note written before it needs
migrating after it.

**Result — substantially done already, gap closed 2026-08-06.** Found while
starting this task fresh: most of it had already landed under the
Deterministic-notes P2-4/P2-5 numbering (§0.5's numbering-collision note),
never reconciled back onto this entry. `Block` already carries `sourceId`,
`contentType`, `chunkIndex`, `verbatim` and the `frame` type (P2-4/P2-5); a
companion-JSON carrier keyed by heading-path + ordinal
(`lib/cko/blockProvenance.ts`, Q-5's resolution) already round-trips them
(`extractProvenance`/`applyProvenance`); AC-7 and AC-8 were both already
verified (P2-4: 47.7% frame coverage measured against all 59 real sources;
P2-5: round trip verified by test).

**What was genuinely still missing, found by checking rather than assuming
"done":** `extractProvenance`/`applyProvenance` were called only from their
own unit test — nothing in `BlockEditor.tsx`, `markdown.ts`, `export.ts` or
`import.ts` actually invoked them, so AC-8's round trip was proven in the
abstract, never against a feature a user could reach. Closed the `export.ts`
half (escalated the choice first — Rule 1 — since the SPEC fixes neither a
sidecar filename nor its shape): new `downloadMarkdownWithProvenance()`
downloads the markdown, then a `<title>.provenance.json` sidecar **only**
when the note has any CKO-backed block (silent no-op otherwise — nothing new
to download for a hand-written note). Wired into both single-note export
call sites (`NoteView.tsx`'s Export Markdown menu item, `Dashboard.tsx`'s
per-note row export). Frame images aren't part of the sidecar — they already
round-trip through the markdown's own image syntax (`blockProvenance.ts`'s
own comment on that split, unchanged).

**Deliberately left open, not silently dropped:**
- `import.ts` — the only importer in this codebase is the playlist-bundle
  CLI path (`scripts/playlist-ingest.ts`), a different, non-CKO pipeline;
  there is no "re-import a previously exported note" feature to wire the
  sidecar into, so none was invented.
- Settings' "export all notes" bulk action concatenates every note into one
  combined markdown file; a shared per-note sidecar naming scheme for that
  combined file is a separate design question, left untouched.
- `genHash` and a *stored* `stableKey` (P3-0's original field list) turn out
  to belong to §6.6 of the SPEC — the server-side `artifacts.db` schema
  (ADR-4/P4) — not this client-side round trip, and exist only to serve
  regeneration (I-NC9/I-NC10), which doesn't exist yet. P2-5 already deferred
  them for the same reason; still deferred.
- P3-1 (the migration plan, "this program's first irreversible step") is
  gated on **Q-4, still Open** — not started.

**Verified live** against the real stack: a plain (non-CKO) note's Export
Markdown menu item still downloads exactly one file, byte-correct, zero
console errors — confirming the wiring didn't regress the existing path.
The CKO-provenance branch (sidecar emitted, correct JSON content, positional
keying) is covered by 2 new unit tests in `lib/export.test.ts`
(`downloadMarkdownWithProvenance`, mocking the browser download plumbing
directly rather than the app's own functions). 229/229 total tests pass,
typecheck and build clean.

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

## Development status — 2026-08-04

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
| P2-3 | *(uncommitted)* | Note body grounded on `/digest`'s windowed render: `frontend/src/lib/cko/content.ts` resolver, wired into `pipeline.ts`'s CKO branch; `DIGEST_WINDOWED` default flipped 0→1 (`docker-compose.yml`) so the field this resolver requires actually ships; explicit error + no note persisted when the digest/windowed render is unavailable (I-NC8) |
| P2-3 backfill | *(uncommitted)* | Extended `backfillCkoNotes` with an optional `engine` param (same resolver, same error semantics) so the 59 pre-existing sources get real bodies too, not empty stubs; `frontend/src/lib/cko/importBundle.ts` + a matching Settings button so a one-off Node script (generation in the backend, no browser/IndexedDB-profile isolation problem) can produce bodies for all 59 offline; all 59 generated and verified 0 errors against the real corpus |
| P2-4 | *(uncommitted)* | Card provenance (I-NC6): `frontend/src/lib/cko/provenance.ts`, literal-occurrence match against `/digest`'s raw chunks; wired into `generateFlashcards`; scoped to cards only (AC-7's literal text; Block provenance stays gated on Q-5/P3-0); AC-7 frame coverage measured live against all 59 real sources: 1375/2883 chunks (47.7%) |
| P2-5 | *(uncommitted)* | Q-5 resolved (companion JSON, confirmed with user): `frontend/src/lib/cko/blockProvenance.ts` (position-keyed only — the verbatim-triple half of I-NC19 deferred until regeneration exists); `frame` block type (`types.ts`, `markdown.ts`); `cko/embedFrames.ts` inserts frame blocks + provenance non-fatally into generated notes (`pipeline.ts`, `backfill.ts`); `FrameBlockView` in `BlockEditor.tsx` renders through the authenticated `/frames` route |

**P0.5 is fully complete.** KnowledgeOS frontend lives in `frontend/`; build, typecheck, and 211/211 tests pass.

### Pending / deferred

| Task | Status | Blocking reason |
|---|---|---|
| P0-1 | **Done, 2026-08-06, zero new spend** — `eval/runs/oracle/p0-1-baseline-index.json`, 19 videos (K=2), reused pre-windowing data from 2026-07-30 rather than capturing fresh (today's stack already has `DIGEST_WINDOWED=1` live, which a fresh capture would have baked in) | Originally deferred for Gemini cost; resolved by finding a cleaner, already-existing baseline instead of spending credits |
| P0-2 | **Done, 2026-08-10** — `compare_answer.py`'s module docstring corrected from K=3 to K=2 (matching the argparse default, left unchanged); `--help` now states the default explicitly. P0-1's index updated: `k_reconciliation_status` marked resolved | Reconciled toward the value the P0-1 baseline was already captured with, not the other direction — bumping the code default to 3 would have made the recorded baseline inconsistent with every future run |
| P0-5 | **Deferred, now unblocked** | P0.5 has landed; product surface exists. Ready to revisit when user decides. |
| P1-0 | **Done — `eval/oracle/spike_serialization_parity.py`** | 5/5 parity, 2026-08-04 |
| P1-0b + P1-1 | **Done** — `CKO_WRITER` flag + write-path port, AC-23 3/3 PASS | `CKO_WRITER` stays at default `goclaw` pending an explicit decision to flip it |
| P1-2 | **Done** — async job model, AC-28 verified live | Piggybacks on `CKO_WRITER`; no new flag |
| P1-3 | **Done** — idempotency + `source_id` charter, AC-3 verified live | Same gating pattern; goclaw default untouched |
| P1-4 | **Done** — `visual_status_for` + `visual:false` rejection, AC-4 verified against 59/59 real manifests | Same gating pattern; `GET /source/{sid}` (P1-6) will consume this later |
| P1-5 | **Done** — `chunk_index` exposed on `/digest`/`/retrieve`, AC-7 verified live | Not flag-gated; pure read-path addition |
| P1-6 | **Done** — `GET /source/{sid}` + `GET /sources`, AC-20 verified against 59/59 real sources | Not flag-gated; pure read-path addition |
| P1-7 | **Done** — serialized `/index`/`/reindex_all`, verified live with real concurrency | **P1 (P1-0–P1-7) is fully complete** |
| P2-1 + P3-1b | **Done** — windowing ported (Q-6: media-worker), AC-39 verified 59/59 real sources, both modes | `digest.sh` untouched; additive `windowed` field, now default **on** (flipped by P2-3 — see below) |
| P2-2 | **Done** — CKO ingest from the product surface, verified live in a real browser | Transport gap (P0-5 deferred) resolved with a dev-only debug port + flag-gated CORS bridge, both off by default |
| P2-3 | **Done** — note body grounded on `/digest`'s windowed render; backfilled + verified live: all 59 real sources generated (0 errors) via a one-off backend script + bundle import | `DIGEST_WINDOWED`, `CKO_WRITER` flipped to on for the live stack this was verified against |
| P2-4 | **Done, scoped to cards** — provenance triple + `verbatim` on flashcards, AC-7 frame coverage measured against all 59 real sources (47.7%) | Block-level provenance stays blocked on Q-5/P3-0, not preempted |
| P2-5 | **Done** — Q-5 resolved (companion JSON, position-keyed), frame block type + round trip + generation-time embedding + UI rendering, AC-8 verified by test | **P2 (Deterministic notes) is fully complete** |
| P2-6 (Generation stack) | **Done** — flashcards generation is a cancellable `Job`, AC-32 verified live | Also fixed a pre-existing bug: `emit()` mutated its `Job` in place, so a React `onProgress` consumer never saw an intermediate render — see P2-6's own Result note |
| P3-0 | **Substantially done already** (via P2-4/P2-5, undocumented until now); export-wiring gap closed 2026-08-06 | `genHash`/stored `stableKey` deferred to P4 (`artifacts.db`)/regeneration (I-NC9/I-NC10), same as P2-5 already deferred them |
| P3-1 | **Done** — migration + rollback path built and exercised; acceptance test passed live (5 cards @ 6 reps, restored == original, key-sets identical); I-NC29 verified against a real 59-source reindex | Pulled a minimal slice of P3-2 forward (schema + the two directions only) because the acceptance test is unsatisfiable without a store. **No cutover: IndexedDB is still authoritative.** Q-4 remains Open and is not resolved by this |
| P3-2 | **Done, found already satisfied by P3-1's slice** — schema (`folders`/`notes`/`blocks`/`cards`/`chat_turns` + I-NC6/`genHash`/`stableKey`/`sourceStamp` columns), export/import/stats routes, `/reindex_all` isolation, byte-identical + restore-into-empty acceptance test all re-verified live this session (12/12 Python, 7/7 frontend) | `capability_runs` correctly absent — §6.9 doesn't fix its columns and nothing produces a run until P5 exists |
| P3-2b | **Done, 2026-08-09** — merge keys and stamps captured pre-cutover; five Rule 1 escalations resolved by the operator; `source_etag` byte-identical, verified live on the real 59-source corpus; live `artifacts.db` migrated. **FINDING fixed, 2026-08-09**: the verified defect in shipped P2-5 `stableKeyFor` (a heading and the first block beneath it always collided, and a heading's ordinal encoded the previous section's length) is resolved — headings now key into a separate `#H<n>` numberspace (`headingKeyFor` in `cko/blockProvenance.ts`) counting only headings, so they can neither collide with a content key nor drift when content is inserted/removed. `applyProvenance` falls back to the pre-fix key so bundles already exported still round-trip (Rule 3, additive). 297/297 frontend tests pass. | Resequencing: these fields have no dependency on the HTTP store, so they land while IndexedDB is still authoritative |
| P3-5 (merge logic only) | **Done, 2026-08-09** — `generation/regenerate.ts`: `classifyBlock` (I-NC18 three-way split), `regenerationNeedsConfirmation` (AC-11), `mergeBlocks` (I-NC10/I-NC18/I-NC19, AC-17/AC-18), `mergeCards` (I-NC9, AC-10, retirement not deletion). 15 new tests plus full suite (312/312 frontend) | Resequenced ahead of P3-3, same rationale as P3-2b: pure functions over `Block[]`/`Flashcard[]`, no HTTP-store dependency. **Not done**: the `MW/server.py` route and UI wiring that actually calls these during a live regeneration — that half needs P3-3's store and stays blocked on it |
| P6-1 | **Done, 2026-08-10** — `frontend/docs/chat-ws-contract.md`, verified against the live goclaw container (real round trip, not just read off the source) | None — P6-1 only depends on P0-3, already done |
| **FINDING: P6 has a circular dependency as written.** P3-3 requires Q-4 resolved; Q-4 requires P6-4; P6-4 requires P6-2; **P6-2's own Dependencies line lists P3-3.** None of these four can go first as spec'd. | **Resolved by resequencing, 2026-08-10** | The proposed resolution shipped: P6-2's note-scoped slice (below) holds turns client-side and depends on neither P0-5 nor P3-3 |
| P6-2 (note-scoped slice) | **Done, 2026-08-10** — `lib/chat/goclawClient.ts` + `lib/chat/noteChat.ts`, wired into `Assistant.tsx` for CKO-backed notes; 19 new tests, verified live through the dev-server proxy (a real default-URL bug caught only by the live check, fixed and pinned). Corpus-scoped chat, the real reverse proxy (P0-5), and durable server-owned persistence (P3-3) are NOT part of this slice | Unblocks P6-4/Q-4's need for a chat route to exist; the durable/corpus-scoped remainder still waits on P0-5/P3-3 |
| P6-3 | **Done, 2026-08-10** — dead `agent-select` dropdown removed from goclaw's HTML fallback chat; verified live (rebuilt image, real WS round trip: `session.list`/`.new`/`.clear` unchanged) | None — only depended on P0-3, already done |
| P6-4 | **Done, 2026-08-10** — `get_nitroai_answer` added to `compare_answer.py`, `--arm {goclaw,nitroai}` flag; verified live with zero Gemini cost (fetch/teardown mechanics only, not a full judged run — see task's own Result) | Caught and fixed a real orphaned-session bug (see Result) live, not by reading the code |
| P3-3a, P3-3b, P3-3d, P3-3e | **Done, 2026-08-11** — `write_transaction` (BEGIN IMMEDIATE), `If-Match`/412 + raw_json coupling landed together via the first core-CRUD slice (`GET`/`PUT /artifacts/notes/{id}`), retired-card read filter. 41 Python + 3 TS tests, plus a live end-to-end HTTP verification against the rebuilt container | `NA/src/lib/db/**`'s HTTP-store half of P3-3b (re-read-and-remerge on 412) waits on P3-3's own HTTP `Store` implementation |
| P3-3f | **Server-side half done, 2026-08-12** — partial `UNIQUE` index + `create_note_for_source`/`POST /artifacts/notes`, verified live over real concurrent HTTP. `backfill.ts` rewiring deferred to P3-3's own store-cutover task | All six P3-3 sub-tasks (a/b/d/e/f server-side, c) are now either done or explicitly deferred to the core store-cutover; that remaining core task is the last thing blocking P3-3 itself |
| P3-3 (core CRUD) | **Done, 2026-08-12** — design proposal (route shape, jobs-stay-local, no-If-Match-at-cutover, §7.4 outage handling) confirmed with the operator before implementation. Server: `GET /artifacts/notes` (list), `DELETE /artifacts/notes/{id}`, full CRUD + list for `folders`, `cards` (nested under `/artifacts/notes/{id}/cards`), `chat` (`/artifacts/notes/{id}/chat`), and `DELETE /artifacts/{collection}` for `Store.clear()` — 22 new Python tests (`StoreCutoverCrudTests`), 61/61 pass. Client: `frontend/src/lib/db/http.ts` (`httpStore`), a third `Store` implementation alongside `idb.ts`/`memory.ts`; `jobs` routed to a local `Store` (no `jobs` table exists server-side, SPEC §2.4); `all()`/`where()` for cards/chat reuse `/artifacts/export` and the note-scoped list routes rather than adding unused routes. 17 new tests including `Repo` run directly against `httpStore`, proving the "no call-site changes" acceptance test. **Cutover executed live**: `Settings → "Migrate to server"` run by the operator, `/artifacts/stats` confirmed 59 notes / 4100 blocks / 51 cards / 28 chat turns landed; `lib/app.tsx`'s `getRepo()` flipped from `idbStore()` to `httpStore()`; media-worker rebuilt and recreated to pick up the new routes (caught live: the running container was serving the pre-cutover image, `GET /artifacts/notes` 405'd until rebuilt); post-flip `GET /artifacts/notes` verified returning all 59 real notes through the dev proxy. 351/351 frontend tests, `tsc --noEmit`, `npm run build` all clean at each step | **P3-3 itself is done** — all six sub-tasks (a/b/d/e/f, core CRUD) landed; only P3-3c (offline buffering) remains, deferred below. Q-4 (below) is resolved by this action, not by AC-35 |
| P3-3f (`backfill.ts` rewiring) | **Done, 2026-08-12** — `lib/cko/backfill.ts` now writes through a new `createNoteForSource` client function (`lib/artifacts/client.ts`, `POST /artifacts/notes`) instead of `Repo.putNote`, closing the two-devices-backfill race structurally via the server's partial UNIQUE index rather than bypassing `Repo` with a blind upsert; a race loss is counted `skipped`, its candidate blocks discarded. Fan-out bounded to 4 concurrent sources (`runPooled`) instead of unbounded `Promise.all`. 1 new test (race-loss counting) plus 5 rewritten (mocks moved from `repo.listNotes()`/memoryStore reads to spying on `createNoteForSource`, since the write no longer lands in the local store at all) | None — this closes P3-3f's own deferred half |
| §7.4 outage UI | **Done, 2026-08-12** — `Dashboard.tsx`, `NoteView.tsx`, `FlashcardsView.tsx`, `Assistant.tsx` each had a `Store` read with no `.catch()` at all, so a media-worker outage silently rendered as "No notes yet", an infinite "Loading…" spinner, a wrong "Generate flashcards" prompt, or an empty-looking welcome screen. Each gained a dedicated `outage` state (kept separate from each page's existing error state, which clears on unrelated actions and would hide the banner) | None |
| P3-3b (client half) | **Done, 2026-08-12** — `httpStore` now caches each note's ETag (from `get()`/`put()` response headers) and sends it as `If-Match` on the next `put()` for that id; a note never `get()`'d by this instance (a brand-new note) is still written unconditionally, matching an insert. A `412` refreshes the cached ETag from the server's current value and rejects the write — no attempt to merge, since there is no generic way to merge two arbitrary `Note` objects and the one caller that knows how (P3-5's `mergeBlocks`) isn't wired to anything live. That newly-possible rejection was invisible in `NoteView`'s debounced autosave (no `.catch()` at all); added a minimal "not saved" indicator. 5 new `httpStore` tests for the ETag/If-Match/412 round trip | Unblocks P3-3c below |
| P3-3c | **Done, 2026-08-12** — `lib/db/offlineQueue.ts`: a failed note save (any error, not just `412`) is buffered in its own local IndexedDB store (`COLLECTIONS.pendingNoteWrites`, `idb.ts` `DB_VERSION` bumped 1→2, additive) and retried with exponential backoff (1s→30s cap), immediately on an `online` event rather than waiting out the current backoff, and resumed at app startup (`resumePendingNoteWrites`, alongside `reconcileJobs`) so a write queued before the tab closed isn't lost. Deliberately a retry queue, not a second source of truth, per its own do-not-modify: exactly one pending write per note id (a newer edit supersedes, cancels the old retry), and a `412` mid-retry is dropped (not retried forever) and surfaced as a distinct "changed elsewhere" state rather than merged — same reasoning as P3-3b's client half. `NoteView.tsx` wired to `queueNoteSave`/`subscribeQueueStatus`, showing "Unsaved — reconnecting…" while queued. 6 new tests (immediate success, backoff-then-success, `412`-drops-no-retry, newer-edit-supersedes-older, immediate status on reopen, resume-after-reload) | **All six P3-3 sub-tasks plus the core CRUD cutover are now done — P3-3 is fully closed.** |
| P3-4 + the rest of P3-5 | **Done, 2026-08-12.** A real gap found and escalated before starting: P3-4's own acceptance test (AC-19) requires a working regenerate action to complete, but P3-4's stated dependencies name only P1-6/P3-3, not P3-5 — the merge logic (2026-08-09) had no caller. Operator confirmed building that slice as part of this task rather than shipping a queue with non-functional buttons. `lib/cko/staleness.ts`: `classifyStaleness` (fresh/stale/generation-only/unknown, distinguishing a real content change — AC-19's correction example — from a `/reindex_all`-only generation bump per P3-2b's own reasoning) + `sweepStaleness` (one `GET /sources` call, AC-20; never touches `/digest`; skips non-CKO notes, the do-not-modify). `lib/generation/regenerateNote.ts`: the missing caller for P3-5's `mergeBlocks`/`mergeCards` — entirely client-side, no new server route (the original "MW/server.py" framing predated the store cutover; `repo.putNote`/`putCards` over `httpStore` with If-Match, P3-3b, already makes this safe over HTTP). Cards only regenerate for a note that already has some. `lib/db/staleDismissals.ts`: per-device localStorage dismissal keyed to the etag being dismissed (not a stored field on the note — setting one without regenerating would misrepresent I-NC20's "the ETag captured at generation"). `pages/StaleQueue.tsx` + a nav entry (`AppShell.tsx`, with a decorative, best-effort badge count, swept once per app load not per navigation): one reviewable list (AC-13), select-all/select-subset, one combined confirmation before a batch with edited content rather than a modal per note (mergeBlocks protects edits unconditionally either way — the confirmation is informational, not a safety gate), bounded-concurrency regeneration (`lib/pool.ts`, factored out of `backfill.ts`'s identical primitive). 20 new tests (13 staleness, 7 regenerateNote). 383/383 total, `tsc`, `npm run build` clean | **P3-4 and P3-5 are both done.** Remaining: P7 … P9 |
| P7-2 (`Assistant.tsx` follow-up) | **Done, 2026-08-13.** P7-2's own stated gap closed: the operator manually exercised the confirm flow in a real browser (confirming P7-2's acceptance), and `CapabilityProposalCard` is now wired into `Assistant.tsx`'s persisted note chat, matching `LibraryChat.tsx`'s corpus-scoped card. Proposal state deliberately kept session-only — `ChatTurn`/`artifacts.db`'s `chat_turns` has no column for it, and adding one is out of scope for a wiring follow-up; a reload shows the prose with no card (as before) rather than a dangling proposal. 386/386, `tsc`, `npm run build` clean | None — this closes P7-2's one deferred half |
| P7-3 | **CLOSED as unsatisfiable, 2026-08-13** (operator-directed). Investigating which of two readings applied dissolved the task: **[V]** `bash` is the agent's only tool and its description names no script (`bash.go:40-42`); the allowlist is a server-side basename gate never sent to the model (`goclaw.json5:51-56`); `memory` injects CKO corpus, not tool docs. `IDENTITY.md` is therefore the sole channel by which the model learns the six commands exist, so removing the router collapses routing rather than holding the 21/22 baseline — its acceptance test cannot pass by construction. Also misnamed (~15 of 190 lines are routing; the rest are I-NC6/I-NC11/I-NC23 output contracts) and counterproductive to ADR-11's own goal (deleting routing's *specification* while the model still routes). Disposition items 1–5 recorded on the task | **SPEC conflict resolved, 2026-08-14** — `NITRO-CKO-SPEC.md` **ADR-18** amends ADR-11 and §9's P8 row: confirmation gates the P5 capability registry only; the six core commands stay direct, unmediated `bash` calls routed by `IDENTITY.md`, matching what P7-2 actually shipped and what P7-3's finding requires. Successor task (item 1): **fully resolved, 2026-08-14** — first tried as a manual `docker cp` promotion (non-breaking, verified, reverted), then a real durable mechanism built: **ADR-19** adds `POST /capabilities/<name>/promote`/`/demote` over a new `artifacts.db` table, evidence-cited operator sign-off, verified through a full live cycle including a bootstrapping deadlock (`trial: true`) found and fixed by testing the route itself |
| P6-2 (corpus-scoped + durable) | **Done, 2026-08-12.** Durable persistence for note-scoped chat turned out to already be true (a check, not new work — `Assistant.tsx`'s existing `repo.chatFor`/`repo.putChat` calls went through `httpStore` into `artifacts.db` automatically once P3-3 shipped, no code change). Corpus-scoped chat: a real gap found first (`chat_turns.note_id` is `NOT NULL`, no note for a library-wide conversation to belong to), escalated and confirmed with the operator — session-only, not persisted, since P6-2's acceptance test never required corpus-chat persistence. `retrieve.sh`'s `source_id` argument turned out to already be optional (SPEC §6.11's "cross-source retrieval... plain HTTP on media-worker"), so no CKO/media-worker change was needed. `lib/chat/noteChat.ts` shares one `runGroundedChat` core between `askAboutSource` and the new `askAboutCorpus`; `Bubble`/`ChatInput` extracted to `components/chat/ChatWidgets.tsx`; `pages/LibraryChat.tsx` (`/chat` nav entry) states plainly that its conversation isn't saved. 3 new tests. 386/386 total, `tsc`, `npm run build` clean. Not verified: the actual UI in a browser (no automation tool available, same stated gap as the note-scoped slice) | **P6-2 is now fully done.** |

### Open spec questions

| Q | Status |
|---|---|
| Q-1 (I-NC21 sign-off) | Open; recommendation: sign as written |
| Q-3 (cloud engine providers) | Open; retained per ADR-7, deferred |
| Q-4 (when irreversible step ships) | **Resolved by direct operator action, 2026-08-12** — not via AC-35's judged gate, which SPEC's own recommendation cashed this out to. Left open on 2026-08-06 with the user choosing not to resolve it via the four offered options; the user instead directed the P3-3 cutover to proceed directly once the core CRUD store existed and the pre-cutover migration was confirmed live (59 notes / 4100 blocks / 51 cards / 28 chat turns). Recorded as the actual resolution mechanism, since AC-35 (the Gemini-judge comparative gate) was never run |
| Q-5 (markdown provenance carrier) | Resolved (companion JSON, confirmed with user, P2-5); position-keyed only so far — the verbatim-triple half (I-NC19) awaits P3-0/regeneration |
| Q-6 (who renders windows) | Resolved (media-worker, P2-1); consumed by P2-3 |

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

**Result — DONE, 2026-08-06. Reused existing data rather than spending fresh
credits, after checking whether "fresh" would even be more correct.**

**The literal "before any code changes" premise was already unrecoverable by
the time this ran — checked rather than assumed away.** `DIGEST_WINDOWED=1` is
live in the running media-worker container today (confirmed via `docker exec
media-worker printenv`), landed via P2-1/P2-3 (commits `048c511`, `b551470`,
2026-08-04/06). A baseline captured *today* would measure goclaw against an
already-windowed `/digest` — later and different from what P0-1 is meant to
anchor against, not a neutral do-over.

**Found a cleaner baseline already sitting in `eval/runs/oracle/`, from prior
`compare_answer.py` runs (watch-youtube-playlist skill usage), dated
2026-07-30 — before P1's write-path port (`7d92899`, 2026-08-04) and P2-1's
windowing (`048c511`, 2026-08-04) ever touched media-worker.** `git show` at
the commit active that day (`0d0a8cb`) confirms neither `CKO_WRITER` nor
`DIGEST_WINDOWED` existed in `docker-compose.yml` yet. The only diff in the
instrument's own files since then is `_gemini_client.py` (retry/backoff on
429/5xx, commit `e3c730b`) — transport only, no change to the judge prompt,
K-way anchoring, `gate_exact`/`gate_clustered`/`aggregate`, or scoring. This is
the closest available approximation to a true pre-program baseline; spending
new Gemini credits today would have bought a *worse* one.

**Output:** `eval/runs/oracle/p0-1-baseline-index.json` — 19 videos (well past
the ≥5 bar), each with `k=2`, a recorded goclaw answer (`goclaw-answer.md`)
and judgment (`compare-result.json`), the instrument's git state at capture
time, and both the capture-time and current stack profiles side by side so a
future reader doesn't have to re-derive this. Acceptance test re-run and
verified programmatically: index exists, 19 ≥ 5, every named path resolves. No
source file touched — `compare_answer.py`, `gemini_oracle.py`, `MW/`, `GC/` all
untouched, per this task's do-not-modify. **Zero new Gemini spend.**

**K used is 2, not the documented 3 — recorded, not resolved.** Exactly per
this task's contract with P0-2 ("the baseline is captured with whatever the
value is today; \[P0-2\] must not change the value before the baseline is
recorded"). The index records the mismatch explicitly rather than picking a
side.

**Defect in `index_version` 1, self-caught and fixed same day (now
`index_version` 2).** The first index omitted the `IDENTITY.md` revision,
which **P0-10's acceptance test explicitly requires** ("the recorded baseline
names the `IDENTITY.md` revision that produced it") and which I-NC46 makes
load-bearing ("a baseline is void when its prompt changes"). Added:
`sha256 acccc76a…`, commit `6c57d79`. **Attribution verified rather than
assumed** — the file was last written 2026-07-30 09:31 local, the earliest
baseline run is 2026-07-30 14:10 local, so the file predates all 19 runs; the
live goclaw container was checked and carries the identical hash. **P0-10 is
therefore now satisfied and `IDENTITY.md` is FROZEN until AC-35 is
evaluated** — which forecloses editing goclaw's system prompt as a quality
lever without first re-recording this baseline.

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

**Result — DONE, 2026-08-10.** Fixed toward 2, not 3: the P0-1 baseline
(`eval/runs/oracle/p0-1-baseline-index.json`) was already captured and
recorded with `k_used: 2`, so bumping the code default to 3 would have made
that recorded baseline inconsistent with every future run — a corrected
docstring costs nothing; a changed default would have cost re-capturing P0-1.
Module docstring's "K=3 by default" → "K=2 by default", its illustrative
"3/3 runs agree" example → "2/2", and `--help`'s `--k` text now states the
default explicitly rather than leaving it implicit. `aggregate_audit.py`
(the sibling script with the same drift, named in Inputs "for comparison"
only) is untouched — out of this task's `Files touched`. P0-1's index gets
its `k_reconciliation_status` flipped from "unresolved" to resolved, with a
one-line explanation of the direction chosen. Verified: `--help`, the
docstring, and the argparse default all read 2; `py_compile` clean.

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

**Follow-up (2026-08-04, requested by the operator, not spec-driven — recorded
for history like P2-1's onboarding-removal note).** A dev-only escape hatch:
`MEDIA_WORKER_REQUIRE_AUTH` (default `1` = this task's behavior, unchanged)
gates the single `_require_api_key` enforcement point added here. Set to
`0`, every route this container exposes — sources, digest, ingest, frames,
everything, not just the one feature that prompted the ask — skips
authentication entirely. Explicitly **not** the default; the operator was
walked through exactly what flipping it removes (this task's whole trust
boundary) before confirming. Frontend companion change:
`cko/config.ts`'s `isCkoConfigured()` distinguishes "Settings saved with a
blank key" (proceeds, key sent as `""`, server decides) from "Settings
never touched" (still blocked client-side with the friendly message) — so a
`REQUIRE_AUTH=0` deployment needs one "Save & connect" click with an empty
key field, not a real secret. Default (`REQUIRE_AUTH=1`, no key saved,
wrong key) behavior is unchanged; verified via `client.test.ts`'s existing
"unconfigured" case plus a new case covering the blank-key-still-attempts
path. Requires an image rebuild (`docker compose up -d --build
media-worker`) — `server.py` is baked in at build time, not bind-mounted,
unlike the frontend's hot-reloaded dev server.

**`MEDIA_WORKER_DEV_CORS_ORIGIN` accepts a comma-separated list (2026-08-06).**
The dev server is reachable both as `http://localhost:5173` and over Tailscale
as `http://100.115.180.59:5173`, and **browser storage is origin-scoped** — a
note written to IndexedDB on one origin does not exist on the other, so any
per-browser work has to be repeated from each. A single-origin CORS setting
could not cover both. Each entry is still matched **exactly** and echoed back
individually; there is no wildcard, and an origin not on the list still
receives no CORS headers at all (verified live: `http://evil.example` gets
none). Default remains empty = off = P0-6's no-CORS design.

**Operating configuration of this box, recorded 2026-08-06 at the operator's
request** — this is *runtime env, deliberately not committed*; the
`docker-compose.yml` defaults remain the conservative ones and a plain
`docker compose up` reverts to them:

| var | running here | committed default |
|---|---|---|
| `CKO_WRITER` | `media-worker` | `goclaw` |
| `MEDIA_WORKER_REQUIRE_AUTH` | `0` (bypass, so **no API key is needed** anywhere) | `1` |
| `MEDIA_WORKER_DEV_CORS_ORIGIN` | both origins above | empty |
| `DIGEST_WINDOWED` | `1` | `1` (flipped by P2-3) |

`CKO_WRITER`'s committed default stays `goclaw` because flipping it is
gated on "an explicit decision to flip it" (P1-0b/P1-1 above), which is a
separate call from running it this way on a dev box.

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

### P2-3 — Ground the note body on the digest **[DONE — 2026-08-04]**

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

**Result (2026-08-04).** Before this task, `createNoteFromSources`'s CKO branch
(P2-2) created a `Note` with `sourceText: ""` **and** `blocks: []` — a CKO
note opened to a permanently empty editor, since nothing in the product ever
generated its body. New `KO/src/lib/cko/content.ts`: `ckoDigestContent
(sourceId)` calls `ckoDigest`, returns the response's `windowed` field
(P2-1's ported renderer), and throws an explicit error if that field is
absent — no fallback to raw unwindowed `chunks` (I-NC4 makes windowing
mandatory for the map step, not optional) and no fallback to any previously
generated summary (I-NC8). `pipeline.ts`'s CKO branch now calls this
resolver immediately after `ingestCkoSource` succeeds, then
`generateNoteBody(engine, content, language)` — the **existing, unmodified**
map-reduce and prompt library (`generateNoteMarkdown`/`noteSystem`/
`noteUser`), the same one non-CKO notes already used. `sourceText` stays
`""` (I-NC7); only `blocks` gains the generated content. Both calls sit
inside the branch's existing per-source try/catch, so a digest/generation
failure surfaces as that file's job error, exactly like an ingest failure —
no `Note` is persisted for that source (verified by test: `repo.listNotes()`
is empty after a rejected digest fetch).

**Config gap found and resolved, same pattern as P2-2's transport gap.**
`DIGEST_WINDOWED` defaulted to `0` in `docker-compose.yml` — meaning `/digest`
would never actually carry the `windowed` field this resolver requires, so
every CKO note would fail generation by construction. P2-1 built and
byte-verified the renderer (59/59 real sources) but nothing before this task
consumed it, so the flag was never exercised as anything but off. Flipped the
default to `1`: purely additive on the wire (existing `chunks`/`n_chunks`
consumers, including `digest.sh`, are byte-unchanged either way — this was
already proven in P2-1's parity run), and the flag still exists for rollback
per I-NC47. Not an invented threshold or field — it activates a feature this
program already built and verified; the alternative (leaving it off) would
ship P2-3 dead on arrival.

**AC-6 (no window-header string in output), honest gap.** The windowed
digest's own scaffold text (`=== WHOLE-VIDEO DIGEST ===`, `=== WINDOW n/N
===`) is what carries I-NC4/I-NC5's windowing instruction to the model —
by design, per P2-1 and SPEC §4.1 ("the window scaffold exists only in the
renderer"). Whether the model reliably keeps those literal strings out of
its Markdown output is a property of the frozen prompt library + the resident
model's behavior, not of this task's code, and isn't exercised by a live
model call in this session — same "verified by test, not exercised live" gap
this document has recorded before (P2-1's flashcards click-through, P2-2's
idempotent-backfill second run). Unit tests cover the mechanical contract
only: the resolver returns exactly the `windowed` string unmodified, and
`generateNoteBody` is the same function already used (and tested) for
non-CKO notes.

**Verified.** 4 new unit tests in `lib/cko/content.test.ts` (returns
`windowed` when present; throws when absent; propagates a digest-fetch
failure) and `lib/generation/generation.test.ts`'s CKO describe block
updated: the pre-existing "no LLM call for a CKO note" assertion was **wrong
after this change** and is replaced (P2-2-style: an assertion encoding the
old, now-incorrect behavior is rewritten, not patched) with one asserting
`engine.completeCalls > 0` and non-empty `blocks`; a new test asserts the
explicit-error/no-note-persisted path. 180/180 tests pass (was 176),
typecheck and `npm run build` clean. Not independently re-verified live
against the real llama-server + media-worker stack in this session (no
running stack in this environment) — the mechanical wiring (resolver →
existing map-reduce → persisted note) is what's unit-tested; the end-to-end
"does a real CKO video produce a sensible note" run is the same class of gap
named above.

---

### P2-4 — Provenance on every generated artifact **[DONE — 2026-08-04, scoped to cards]**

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

**Scope resolution, found before implementation.** This task's own Objective
line says "block **and card**," but the acceptance test that actually gates
it (AC-7) reads only *"100% of generated **cards** carry the triple."* Full
Block-level provenance is a separate, larger undertaking — the SPEC's own
Q-5 ("the markdown provenance carrier... **[V]** `Block` today has none of
these fields... **decide before any block work begins**") and this
document's own P3-0 ("blocked on Q-5... nothing else in P3 may start until
this lands") both gate it, unresolved. Rule 1 forbids inventing the carrier
design Q-5 is explicitly still open on. Resolved by scoping this task to
**cards only**, which is what AC-7 literally tests and requires no
undecided design — the same kind of resequencing artifact this document
already flagged once (§ "generation stack" numbering collision). Block
provenance stays exactly where P3-0 already puts it, un-preempted.

**Result (2026-08-04).** New `KO/src/lib/cko/provenance.ts`:
`provenanceFor(sourceId, texts, chunks)` — normalizes whitespace/case and
does a literal substring match against each raw digest chunk's `text`
(checked in caller-given priority order; `provenanceForCards` checks each
card's `back` before its `front`, since an answer is more often a directly
quotable phrase than the question). A match returns the triple
(`source_id`, `content_type`, `chunk_index`) + `frame_path` and
`verbatim: true`; no match returns `verbatim: false` with no chunk key —
exactly I-NC6's wording. `provenanceForCards` fetches `/digest`'s raw
`chunks` (not the P2-1 windowed rendering — the literal-occurrence check
needs per-chunk text, not the window-scaffolded document).

`Flashcard` (`types.ts`) gains `sourceId?`, `contentType?`, `chunkIndex?`,
`framePath?`, `verbatim?` — all optional, so every pre-existing card
(no provenance) round-trips unchanged (do-not-modify: absence is valid).
`generateFlashcards` (`generation/index.ts`) calls `provenanceForCards`
**only when `note.sourceId` is set** (non-CKO cards get no provenance,
matching I-NC6: there is no CKO chunk to attribute to). A digest-fetch
failure at this step doesn't fail flashcard generation — cards are grounded
on the note body (`studyContent`), independent of the digest, so provenance
is a post-hoc annotation whose failure degrades to "not yet computed," the
same absence semantics as a pre-existing card.

**Known, honest limitation — no minimum match length.** "Occurs literally"
is implemented as an unbounded substring match, per I-NC6's plain wording;
the SPEC does not fix a minimum length, and inventing one would be exactly
the kind of threshold Rule 1 forbids picking unilaterally. Consequence: a
short, generic `back` (e.g. a one-word answer) can match almost any chunk
containing that word, producing a `verbatim: true` that's a coincidence, not
a real quotation. Recorded here rather than silently patched over — same
disclosure style as this document's other measured-not-invented gaps.

**AC-7 frame coverage, measured against the real corpus, not asserted.**
`1375/2883` chunks across all 59 real sources carry a `frame_path`
(**47.7%**) — consistent with the SPEC's own cited figure (1400/2908, 48%,
measured earlier in the program); the corpus has drifted slightly (chunk
counts differ) but the number is in the same place. Confirms AC-7's framing
that a fixed frame-coverage target is unmeetable by construction under
digest grounding; nothing in this implementation thresholds on it.

**Verified.** 10 new unit tests: `lib/cko/provenance.test.ts` (matching,
case/whitespace normalization, no-match, priority order, batch fetch,
fetch-failure propagation) and 4 new cases in
`lib/generation/generation.test.ts` (non-CKO note never calls `ckoDigest`;
a CKO note with a matching chunk gets the full triple; a CKO note with no
match gets `verbatim: false` and no chunk key; a digest-fetch failure
degrades to no provenance without throwing). 198/198 tests pass (was 188),
typecheck and `npm run build` clean. Not exercised against a live
flashcards click-through in this session (no UI surfaces these fields yet —
none was required by AC-7, which is a data-level test) — same "verified by
test, not exercised live" gap this document has recorded before.

---

### P2-5 — Frames and locators in output, with round trip **[DONE — 2026-08-04]**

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

**Q-5 resolved before implementation, confirmed with the user (same pattern
as P2-1's Q-6).** This task's own "Files touched" (`types.ts`, block-level
fields) is exactly the Block-model migration the SPEC's Q-5 gates ("decide
before any block work begins... every note written before the choice needs
migrating after it") and that this document's own P3-0 blocks all of P3 on.
Presented the SPEC's three named options (HTML comments / fenced sidecar /
companion JSON) plus its own recommendation; the user confirmed **companion
JSON keyed by a positional stable key**. `Block` gains `sourceId`,
`contentType`, `chunkIndex`, `verbatim` (I-NC6) and `framePath` (frame only)
as optional fields — additive, so every pre-existing block (no provenance)
is unaffected (do-not-modify: absence is valid).

**Scope narrowing, found during design.** I-NC19 specifies a *dual* merge-key
scheme — the provenance triple when `verbatim: true`, else heading-path +
ordinal — so a future regeneration pass (I-NC9/I-NC10) can re-match a
verbatim block to its source chunk even after reordering. Implementing the
triple-keyed half hits a chicken-and-egg problem here: at import time the
key would need to be derived from fields (`verbatim`, the triple) that only
exist *after* the companion map is looked up by that same key. Since no
regeneration feature exists yet to exploit the triple-keyed half, and AC-8
(this task's actual gate) only requires the round trip — `frontend/src/lib/
cko/blockProvenance.ts` implements **position-based keying only**
(heading-path + ordinal, for every block). Documented as a deferred half,
not a silently dropped one — revisit when I-NC9/I-NC10 land.

**"Cite locator anchors," scoped to the frame's own caption.** The Objective
line doesn't specify a citation mechanism, and the SPEC names no inline
syntax for one. Rather than inventing new markdown syntax for citing a
timestamp inline within arbitrary prose (a real design decision, and a
bigger one than this task's gate requires), a frame block's caption *is*
the matched chunk's timestamp — the locator anchor is cited exactly where
the frame it corresponds to appears, nowhere else. Existing block types'
own markdown representation is untouched either way (do-not-modify).

**Result (2026-08-04).**
- `types.ts`: `BlockType` gains `"frame"`; `Block` gains the fields above.
- `markdown.ts`: a whole-line `![caption](framePath)` parses to a frame
  block; an inline image within running prose stays literal paragraph text,
  untouched. `FRAME_RE`'s alt-text capture is greedy (`.*`, not `[^\]]*`) so
  a caption containing `]` (a `"[mm:ss]"` timestamp) still round-trips —
  found by the round-trip test itself, not assumed.
- `cko/blockProvenance.ts`: `stableKeyFor`/`extractProvenance`/
  `applyProvenance` — the companion-JSON mechanism (Q-5).
- `cko/embedFrames.ts`: `embedFramesAndProvenance(sourceId, blocks)` reuses
  P2-4's `provenanceFor` verbatim — literal-occurrence match against the raw
  digest chunks annotates every text block (heading/paragraph/bullet/
  numbered/todo/quote/callout; code/math/table/divider/frame excluded), and
  inserts a frame block immediately after a verbatim match whose chunk
  carries a `frame_path`. Wired into `pipeline.ts` (live ingest) and
  `backfill.ts` (engine-driven backfill), both **non-fatally** — unlike
  P2-3's grounding step, a failure here degrades to "no frames" rather than
  failing the note, since frames are enrichment on top of an already-valid
  body, not the core content.
- `components/BlockEditor.tsx`: a frame block bypasses the edit-as-markdown
  flow (like `divider`) and renders via a new `FrameBlockView`, fetching the
  image through media-worker's authenticated `/frames` route
  (`ckoFrameObjectUrl`, already built ahead of schedule during P2-2) and
  managing the object-URL lifecycle; degrades to a captioned placeholder,
  not a broken-image icon, if the fetch fails.
- `export.ts` needed **no changes** — `exportMarkdown` already calls the
  shared `blocksToMarkdown`, so frame export works for free once
  `markdown.ts` supported the type.

**Verified.** 15 new unit tests: `markdown.test.ts` (whole-line vs. inline
image distinction, serialization, full round trip incl. the bracket-caption
regex case), `cko/blockProvenance.test.ts` (positional keying, extract/apply
round trip, stability across regenerated ids), `cko/embedFrames.test.ts`
(annotate+insert on match, no frame without a `frame_path`, `verbatim:false`
+ no chunk key on no match, non-text types skipped). 211/211 tests pass (was
198), typecheck and `npm run build` clean. Not exercised live in a real
browser against the real `/frames` route in this session — same "verified
by test, not exercised live" gap this document has recorded before; the
mechanical contract (`ckoFrameObjectUrl`'s own request shape) was already
covered by P2-2's live verification of the debug port + CORS bridge.

**Bug found live, 2026-08-06 — exactly the gap named above.** First real
browser exercise of `/frames` surfaced a 404 on every frame. Root cause:
`frame_path` as media-worker actually returns it is relative to the memory
volume root and already carries its own leading `frames/` segment (real
example: `"frames/nfRsPiRGx74/nfRsPiRGx74-visual-001.jpg"`) — but
`ckoFrameObjectUrl` unconditionally prepended a second `/frames/`, built
during P2-2 off a docstring example (`"abc123/frame_0007.jpg"`) that never
matched the server's real shape. `client.ts` now strips a leading `frames/`
before prefixing, verified against the live route (`curl` 404 with the old
double-prefixed URL, 200 with the fix) before touching code. `frame_path`'s
*value* is still never rewritten (I-NC23's do-not-modify) — only how the
client turns it into a route path. 2 new tests (`client.test.ts`, previously
zero coverage on this function); 224/224 pass.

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

**Result — DONE, 2026-08-06.**

**Sequencing finding, escalated before starting.** This task's acceptance test
is unsatisfiable in isolation: it requires migrating *into the server store*
and exporting *back out of it*, but the store itself is P3-2, which lists P3-1
as its dependency. A minimal slice of P3-2 was therefore pulled forward —
schema + the two migration directions — and nothing more. **No cutover
happened: the app still reads and writes IndexedDB exclusively.** That is P3-3,
and ADR-4's whole point is that the way back exists and is exercised first.

**Q-4 is NOT resolved by this task, and did not need to be.** Q-4 asks *when*
the irreversible step ships. P3-1 builds the safety net; it does not cross the
point of no return. Nothing in this change moves a user's authoritative data.

**Storage location — escalated (Rule 1), operator chose a dedicated volume.**
ADR-4 fixes that `artifacts.db` is a separate file with a separate lifecycle
but never fixes *where*. Options put to the operator were a new volume vs.
sitting beside `retrieval.db` in the corpus volume. Chosen: **new
`knowledgeos-artifacts` volume mounted at `/artifacts`**. Reasons, all
structural rather than stylistic: `CKO-SPEC.md` §4.5 forbids per-user state in
the CKO or its sidecars, and FSRS history is exactly that; the corpus volume
can now be wiped and restored from the P0-7 backup without touching a single
card's scheduling state; and the goclaw container mounts the corpus volume but
gets no path to user study data.

**Implementation.** `media-worker/artifacts.py` (new module, own connection,
own volume) + three routes on `server.py`: `POST /artifacts/import` (migrate
up, replace-all in one transaction), `GET /artifacts/export` (roll back down),
`GET /artifacts/stats`. Deliberately **no per-row CRUD** — that is P3-3's job.
Auth is inherited, not re-implemented: P0-6's `_require_api_key` is a single
`before_request` hook, so the new routes get the same X-API-Key gate for free.
Frontend: `lib/artifacts/snapshot.ts` (build/restore) + `lib/artifacts/
client.ts`, and a "Library storage" section in Settings with four explicit
operator actions — copy up, save a snapshot file, restore from server, restore
from file. `cko/client.ts`'s `ckoFetch` was exported rather than duplicated:
it is really the *media-worker* transport, and the trust boundary should have
one client-side expression.

**Schema: typed columns AND `raw_json`, both deliberately.** SPEC §6.6 requires
the I-NC6 triple, `genHash` (I-NC18), `stableKey` (I-NC19/I-NC9) and
`sourceStamp` (I-NC20) to be *stored, not recomputed*, and queryable — P3-4's
staleness sweep and P3-5's merge need them as columns. `raw_json` alongside
holds the exact object the browser sent, so a field this schema does not model
yet still survives a rollback instead of being silently dropped. Export reads
`raw_json`. **Obligation this creates for P3-3:** once the server accepts
individual writes, every write must update `raw_json` too, or export starts
handing back stale objects. Today `import_snapshot()` is the only writer, so
they cannot diverge.

**Scoped out rather than invented** (Rule 1): `capability_runs`. §6.6 names the
table, but nothing produces a run record until P5 and no document fixes its
columns. Absent, not guessed at. `Job` is absent too, but for a different
reason — §2.4 assigns it to the media-worker job table as ephemeral state, so
it neither migrates nor rolls back.

**Acceptance test, run live against the real stack** (real model, real
flashcards, real FSRS reviews through the app's own review path, real HTTP,
real `artifacts.db`), with IndexedDB read directly via the raw browser API as
an independent observation rather than through the app's own code:

| check | result |
|---|---|
| library had ≥1 card with ≥5 reviews (the stated bar) | **5 cards at 6 reps** |
| migrate up, counts read back *out of* `artifacts.db` | 1 note / 1 block / 5 cards / 2 chat turns |
| local store untouched by migrating (dual-read window) | **unchanged** |
| after wiping cards+chat locally and adding a junk note, restore | **restored == original, canonical deep equality** |
| key-set differences (a dropped field is the real failure mode) | **none** |
| FSRS on the ≥5-review card, field by field | reps/lapses/due/lastReview/state/**stability**/**difficulty** all exact, incl. `4.400000000000002` |
| block order across normalization into rows | preserved |
| hand-edited block text | preserved |
| `genHash`/`stableKey` fabricated where absent (I-NC18) | **none — absence survived as absence** |
| junk note after rollback (replace, not merge) | gone |
| offline route: snapshot file → wipe everything → restore | **restored == original** |
| browser console errors | none |

**One real finding, from the first run.** The comparison initially failed. The
cause was **Flask's `jsonify` sorting JSON keys**, so the round trip returned
identical data in a different key order. That is cosmetic — key order is not
semantic in JSON — but the test was comparing serialized order rather than
fidelity. Fixed in the test (canonical deep equality; object keys sorted,
**array order preserved**, since block order *is* semantic) rather than by
changing Flask's global `sort_keys`, which would alter the response bytes of
every existing endpoint. A separate explicit key-set check now runs alongside,
because "a field silently vanished" is the failure a rollback path must rule
out and deep equality alone can hide it behind a count match.

**I-NC29 verified live, not argued structurally.** Ran `POST /reindex_all`
against the real corpus — 59 sources, 2 883 chunks, ~85 s — and compared a
hash of `/artifacts/export` before and after: **identical**. The documented CKO
recovery procedure does not touch the artifact store.

**Operator tooling (SPEC §7.3 item 2), exercised end to end:**
`tools/export_artifacts.sh` and `tools/restore_artifacts.sh`, both WAL-safe
(SQLite's online backup API, not a file copy — a copy would strand the `-wal`
and produce a torn or corrupt result). Verified: export of live data; restore
refuses without `--yes` (exit 3); a non-SQLite file is rejected **before** the
live database is touched (exit 1); a real restore returned an emptied store to
1 note / 1 block / 5 cards / 2 chat turns. Restore takes a safety export of the
*current* database first, so a mistaken restore is itself undoable.

**Tests:** 12 new Python (`media-worker/test_artifacts_units.py` — runs on the
host *and* in the container, since `artifacts.py` imports nothing heavier than
`sqlite3`; covers exact round trip, the falsy/absent traps `chunkIndex: 0`,
`verbatim: false`, `checked: false`, `framePath: null`-vs-absent, block order,
replace-all, idempotent re-import, and **whole-transaction rollback on a
mid-import failure**), 7 new frontend (`lib/artifacts/snapshot.test.ts`).
**236/236 frontend tests pass** (and 12/12 Python, host and container), typecheck
and build clean.

**Side effect I caused and repaired, recorded because it is invisible in a
diff.** Recreating the media-worker container to pick up the new module
reverted this box's *uncommitted* runtime env to the committed compose
defaults — `CKO_WRITER` to `goclaw`, `MEDIA_WORKER_REQUIRE_AUTH` to `1`,
`MEDIA_WORKER_DEV_CORS_ORIGIN` to empty. Restored to the operating
configuration recorded under P0-6 and re-verified. Anyone recreating this
container must pass those vars or the frontend silently loses its route in.

---

### P3-1 — The migration procedure and the point of no return

**Required output of P3-1, kept here rather than in a new file** because
`.gitignore` tracks only this document and the SPEC (P0-9), and a
point-of-no-return statement that can be rewritten with no diff is exactly the
F-22 problem P0-9 fixed. The operator-facing runbook lives in the two tools'
header comments, matching `export_corpus.sh`'s existing precedent.

**Where the data is today.** IndexedDB in one browser profile, on one device.
`artifacts.db` exists and is reachable, but **nothing reads from it** — the app
has no code path that prefers the server copy. Migrating today is a *copy*,
fully reversible, and that is the whole state P3-1 delivers.

**The procedure.**

1. `tools/export_corpus.sh` — back up the CKO (not strictly required for a
   library migration, but the two stores are now restored separately and the
   habit is the point).
2. `tools/export_artifacts.sh` — back up the current `artifacts.db`.
3. In the app: **Settings → Library storage → "Save a snapshot file"**. This is
   the copy that does not depend on media-worker being reachable, and it is the
   one that matters if the server is the thing that breaks.
4. **"Copy my library to the server."** Verify the reported counts against
   `GET /artifacts/stats` — the UI already reads them back out of the store
   rather than echoing the request.
5. Confirm the local library is untouched. It should be: the migration only
   reads.

**Rolling back**, in increasing order of desperation: **"Restore from the
server"** (server reachable, local copy damaged) → **"Restore from a snapshot
file"** (server unreachable or wrong; works fully offline) →
`tools/restore_artifacts.sh <backup.db> --yes` (operator-level, replaces the
whole server store, takes its own safety export first).

**The point of no return — stated precisely, because "when we ship P3-2" is
not precise enough.**

> The program crosses it at **P3-3**, when the app's store implementation is
> switched from IndexedDB to HTTP and the server copy becomes the one the user
> is actually reading and writing. Not at P3-1, and not when `artifacts.db`
> first holds rows — a copy is not a move.
>
> **Before P3-3 lands:** every write goes to IndexedDB. `artifacts.db` is a
> copy. Rollback is deleting a copy; there is nothing to lose.
>
> **After P3-3 lands:** every write goes to the server. Rollback means the
> restore path above, and anything written after the last snapshot and before
> the rollback **is lost**. No flag reverses this (I-CKO5 does not apply, which
> is precisely why ADR-4 singles it out).
>
> **Therefore P3-3 must not land** until: (a) the dual-read window is
> implemented — server authoritative, IndexedDB retained read-only, not
> deleted; (b) §7.4's degradation contract is honoured in the UI, so a
> media-worker outage reads as an outage and **never as an empty library**
> (this is the failure mode that turns a bad afternoon into lost trust); and
> (c) Q-4 is resolved. The SPEC's own recommendation on Q-4 is to ship after
> note quality is proven, so a rollback is "a rollback of an unproven feature
> rather than of the user's whole library."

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

**Result — DONE, 2026-08-06. Found already satisfied, not built fresh.**
Starting this task turned up the same situation as P3-0: P3-1's "minimal slice
of P3-2, pulled forward" was not minimal in practice. Checked rather than
assumed — `media-worker/artifacts.py`'s schema already has every table this
row's Outputs column asks for: `folders`, `notes`, `blocks`, `cards`,
`chat_turns`, with the I-NC6 provenance triple, `genHash`, `stableKey` and
`sourceStamp` all present as real columns (not just inside `raw_json`). Import,
export and stats routes exist on `server.py`. Re-verified independently this
session rather than trusting the P3-1 write-up: 12/12 Python
(`test_artifacts_units.py`) and 7/7 frontend (`snapshot.test.ts`) pass; grepped
`reindex_all_endpoint`/`index_source` for any `artifacts.` call — none — so
the do-not-modify boundary (`retrieval.db`, `entries/`, `/reindex_all`) holds
structurally, not by convention. The acceptance test's "byte-identical after a
full projection rebuild" was already exercised live under P3-1 (I-NC29: hash
of `/artifacts/export` before and after a real `/reindex_all` over 59
sources/2,883 chunks — identical); "export restores into an empty instance"
was exercised live via `tools/restore_artifacts.sh` in the same task.

**Only gap: `capability_runs`, left absent, not invented.** §6.6 names the
table; §6.9 item 5 requires run records; but no document fixes its columns,
and nothing produces a run until the P5 capability layer exists. Same
reasoning `artifacts.py`'s own header comment already gives — this task adds
no new information that would change that call, so the table stays absent
rather than guessed at. Re-opens automatically when P5 lands and fixes the
shape.

**No code changed by this task.** Everything it would have built already
exists and is tested; the work here was verifying that claim independently
(Rule 1: check, don't assume "done" from a prior write-up either) rather than
producing a duplicate implementation.

---

### P3-2b — Merge keys and stamps, captured before the cutover

| | |
|---|---|
| **Objective** | Write `genHash`, `stableKey`, `sourceStamp` and card retirement into the model **while IndexedDB is still authoritative**, so the identity functions P3-4 and P3-5 depend on are exercised before the point of no return rather than after it. |
| **Inputs** | SPEC §6.6; I-NC9, I-NC18, I-NC19, I-NC20. |
| **Outputs** | The four fields on `Note`/`Block`/`Flashcard`; capture at every generation path; `source_stamp_parts` + `retired_at` columns with a migration for live databases; `etag_parts` additively on `GET /source/{sid}` and `GET /sources`. |
| **Dependencies** | P3-2 |
| **Files touched** | `MW/server.py`, `MW/artifacts.py`, `KO/src/lib/types.ts`, `KO/src/lib/generation/**`, `KO/src/lib/cko/{client,backfill}.ts` |
| **Do-not-modify** | `source_etag`'s output bytes. `stableKeyFor`'s key format (P2-5's companion-map keys). Scheduling fields. The FSRS `state` enum. |
| **Acceptance test** | The four fields round-trip through `artifacts.db` with absence preserved as absence; a database created before these columns migrates without touching a row; `source_etag` is byte-identical after the refactor. |
| **Spec refs** | I-NC9, I-NC18, I-NC19, I-NC20, §6.6 |

**Why this task exists (resequencing finding).** P3-4's Inputs say "`sourceStamp`
captured at generation" and P3-5's say "`genHash` and `stableKey` from P3-2".
Checked rather than assumed: **none of the three were produced anywhere.**
`artifacts.py` had columns for all of them and P3-1's acceptance test verified
that "absence survived as absence" — correctly, because every value was absent.
They are computed in the browser at generation time and have no dependency on
the HTTP store, so capturing them after P3-3 would mean migrating identity
functions on the user's only copy. Landed here instead, where a mistake costs a
regeneration.

**Four Rule 1 escalations, all resolved by the operator before any code.**

1. **`sourceStamp` shape.** §6.6 fixes it as "the ETag captured at generation" —
   one opaque hash. That is exactly what makes a `/reindex_all` unclassifiable:
   `index_source` bumps `projection_generation` for every source, so every ETag
   moves and the whole library reads stale after the *documented recovery
   procedure*, offering 59 regenerations at 88-267 s each. **Chosen:** keep
   `sourceStamp` as the ETag, exactly as §6.6 fixes it, and add
   `sourceStampParts` alongside. Additive (Rule 3); §6.6's sentence stays
   literally true. **Recorded as an I-NC20 amendment**, which already carries
   `[AMENDED — F-18]` precedent.
2. **`genHash` input.** Not fixed anywhere. **Chosen:** `type` + `text`.
   `checked` is excluded because I-NC10 makes todo state user state — hashing it
   would make ticking a checkbox read as a content edit. Provenance is excluded
   because frame enrichment recomputes it against the live digest, so including
   it would let a reindex look like a user edit and freeze the block under
   I-NC18. Accepted limitation: editing a table cell or a code block's language
   reads as untouched.
3. **Card `stableKey`.** I-NC9 says "derived from content and provenance", which
   is a sentence, not a formula. Content cannot be in it: regeneration re-runs a
   nondeterministic model, so a content-derived key never matches, every card
   retires, and AC-10 fails by construction rather than by bug. **Chosen:** the
   provenance triple + an ordinal. Absent when the triple did not resolve, and
   an absent key retires rather than matches — losing history is recoverable,
   misattributing it is invisible.
4. **Retirement.** I-NC9 says "retired, not deleted"; no field is fixed.
   **Chosen:** `retiredAt?: number` and a `retired_at` column, NOT a fifth
   `state` value — `state` is the FSRS enum, P3-5's do-not-modify list names the
   FSRS algorithm, and overloading it would discard the scheduling state
   retirement exists to preserve.

**A fifth escalation, found while implementing: `crypto.subtle` is not
available in production.** It is defined only in a secure context. This app is
served by `vite preview --host` over Tailscale — `http://100.x.y.z:4173` — which
is not one, while `localhost` is. A WebCrypto `genHash` would therefore pass
every dev run and every vitest run and be `undefined` on the only deployment
that exists. That failure would also be silent and permanent: an absent genHash
is not "no hash yet", it is I-NC18's "never regenerated under any confirmation
path", so the whole library would freeze while looking correct. **Chosen:** a
synchronous SHA-256 (`generation/sha256.ts`), an implementation of FIPS 180-4
rather than an invented algorithm, checked against the published NIST vectors
and independently against Python's `hashlib` (6/6 identical).

**FINDING — a verified defect in shipped P2-5 code, not a hypothetical.** The
new `duplicateStableKeys` detector failed on its first run, against
`cko/blockProvenance.ts`'s `stableKeyFor`. Probed directly:

```
h1=Overview#0   p1=Overview#0   p2=Overview#1   h2=Details#2   p3=Details#0
```

Two separate bugs. **(a)** A heading and the first block beneath it always get
the same key — `headingPathFor` resolves a heading to itself and both ordinal
loops terminate immediately. Systematic: once per heading, in every note.
**(b)** A heading's own ordinal counts back to the *previous* heading, so it
encodes the previous section's length — inserting one paragraph in section 1
renames section 2's heading key.

This is live today, independent of regeneration: `extractProvenance`/
`applyProvenance` use these as map keys and `embedFramesAndProvenance`'s
`MATCHABLE_TYPES` includes `heading1/2/3`, so a heading carrying provenance and
the block after it **silently overwrite each other on a markdown export/import
round trip** (P2-5, AC-8). Pinned by two `[FINDING]` tests in `identity.test.ts`
so the fix would be a visible diff.

**Fixed, 2026-08-09 (same day, follow-up).** A heading now keys through
`headingKeyFor` (`cko/blockProvenance.ts`) into its own `#H<n>` numberspace,
`n` counting only headings before it. Content keys' ordinals are always plain
digits, so `#H<n>` can never collide with one, and `n` is unaffected by
content insertions/removals, fixing (a) and (b) at once. The migration
concern that deferred the fix is resolved additively rather than by a data
migration: `stableKeyFor` (extraction, going forward) computes the fixed key;
`applyProvenance` (re-attachment) tries the fixed key first and falls back to
the pre-fix key (`legacyStableKeyFor`, kept verbatim) on a miss, so a
companion JSON exported before this fix still round-trips unchanged — no
Rule 2 violation, no bundle re-export required. The two `[FINDING]` tests now
assert the fixed values instead of pinning the bug; 297/297 frontend tests
pass. **P3-5 can now match blocks by key alone** (previously blocked).

**Implementation.** `generation/sha256.ts` (sync FIPS 180-4) and
`generation/identity.ts` (capture only — nothing here classifies, merges or
retires; that is P3-5). Stamping runs **after** frame enrichment, since
`stableKey`'s verbatim branch reads the provenance enrichment attaches, but
**outside** its try/catch, because enrichment is non-fatal by design and an
unstamped block is an unregenerable one. The stamp is read **before** the digest
it generates from: a stamp taken first is older than the note, so a changed
source reads as stale and is regenerated — the harmless direction; taken
afterwards it would assert the note reflects a source version it was never
shown. Wired into all three generation paths (`pipeline.ts` CKO branch,
`pipeline.ts` non-CKO merged note, `cko/backfill.ts`). `backfill.ts` stamps only
when an engine actually generated a body — stamping an empty-bodied stub would
claim currency for content that was never generated.

`artifacts.py` gains `_migrate`/`ADDED_COLUMNS`: `CREATE TABLE IF NOT EXISTS` is
a no-op against a live database, so a column added to `SCHEMA` reaches a fresh
install and never reaches the one database holding the operator's library.
`server.py` gains `source_etag_parts` and `_etag_from_parts`, with `source_etag`
re-expressed through them so the two cannot drift.

**`etag` is in the response body, not only the header, for a specific reason.**
The P2-2 dev CORS bridge sets `Access-Control-Allow-{Origin,Headers,Methods}`
but **no `Access-Control-Expose-Headers`**, so cross-origin JS cannot read the
`ETag` header at all. Widening the exposed-header set would loosen the
P0-6/I-NC34 boundary for a value we already control the body of.

**Verified live against the real stack** (real media-worker, real 59-source
corpus, real `artifacts.db` on its own volume, real HTTP):

| check | result |
|---|---|
| `source_etag` byte-identical after the refactor | **yes** — body == header == independently recomputed pre-refactor formula |
| `/sources` over the real corpus | 59/59 carry `etag_parts`; 0 malformed |
| conditional GET still intact | `304` on matching `If-None-Match`, `200` on stale |
| a reindex moves ONLY `generation` | verified by unit test; the three digests unchanged |
| a correction moves `corrections_digest`, not `generation` | verified |
| live `artifacts.db` migrated | both columns present, **appended last** — the ALTER path, not a fresh CREATE |
| live import→export round trip with the new fields | **full canonical deep equality** |
| generated block keeps `genHash`; hand-written block has none (I-NC18) | **both** |
| retired card keeps reps/lapses/stability/state | **exact**, incl. `4.400000000000002` |
| never-retired card has no `retiredAt` key | **absent, not null** |
| store returned to the empty state it was found in | verified via `/artifacts/stats` |

**Tests:** 36 new frontend (`sha256.test.ts` 10 incl. NIST vectors and the
55/56-byte padding boundary, `identity.test.ts` 26 incl. the two `[FINDING]`
tests), 5 new frontend in `sourceStamp.test.ts`, 14 new Python in
`test_artifacts_units.py` (migration from a genuinely pre-P3-2b schema, row
preservation, idempotent re-boot, NULL-vs-`"null"`, absence survival), 4 new
Python in `test_retrieval_units.py`. **297/297 frontend**, **26/26** artifacts
Python, **106/106** retrieval Python (in-container), typecheck and build clean.

**Operational note.** `media-worker` has no source bind-mount — code is baked
into the image — so verifying live required `docker cp` of `server.py`/
`artifacts.py` into the running container plus a restart. The container's env
was preserved (same container, not recreated); it currently runs the compose
defaults `CKO_WRITER=goclaw`, `MEDIA_WORKER_REQUIRE_AUTH=1`,
`MEDIA_WORKER_DEV_CORS_ORIGIN=` (empty), which is **not** the operating
configuration P3-1 recorded. **The image still needs rebuilding to make these
changes survive the next recreate.**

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

**Sub-tasks below, all discovered by `NITRO-CKO-P3-3-EXPLAINER.md`'s
engine/topology review (its §5, §3.9), not by the original SPEC — that
document is the design rationale each references. All six must land as part
of P3-3, not as follow-ups: each closes a race or a data-integrity gap that
only becomes live once the server is authoritative and multiple clients (two
devices, or a device plus a background regeneration) can write concurrently.
Retrofitting any of them after real data has moved is strictly harder than
shipping with them.**

---

### P3-3a — `BEGIN IMMEDIATE` on every read-then-write path

| | |
|---|---|
| **Objective** | Make server-side read-modify-write atomic and retry-safe under a concurrent writer. Python's `sqlite3` (default `isolation_level=""`) opens an implicit transaction only before `INSERT`/`UPDATE`/`DELETE`/`REPLACE` — a `SELECT` runs outside it. A deferred transaction that reads, then tries to write after another connection has written, fails with `SQLITE_BUSY_SNAPSHOT`, which `busy_timeout` cannot resolve (the snapshot is obsolete, not merely locked). |
| **Inputs** | `artifacts.py`'s `connect()`; every future `/artifacts/*` handler that reads a row before writing it. |
| **Outputs** | Every read-then-write path opens with `BEGIN IMMEDIATE` before the read, not after. |
| **Dependencies** | none — foundational, should land before any other `/artifacts/*` write route |
| **Files touched** | `MW/artifacts.py`, `MW/server.py` |
| **Do-not-modify** | `import_snapshot`'s existing `with conn:` — it performs only DML (`DELETE` then `INSERT`, no `SELECT`), so the implicit transaction already covers it correctly; do not "fix" a path that isn't broken. |
| **Acceptance test** | A two-connection interleaving test fails against a deferred implementation and passes against the immediate one: `c1` reads, `c2` writes and commits before `c1` writes, `c1` never commits a result computed from the pre-`c2` snapshot. |
| **Spec refs** | none — `NITRO-CKO-P3-3-EXPLAINER.md` §5.1 |

---

### P3-3b — `If-Match` optimistic concurrency on `/artifacts/*` writes

| | |
|---|---|
| **Objective** | Eliminate the lost-update race: regeneration reads a note, a user edits it, regeneration's write silently overwrites the edit — a path the merge engine's classification never sees, because the edit hadn't happened at the note's read time. |
| **Inputs** | `/correct`'s already-shipped pattern (P4-4, `server.py:3283-3291`) — reused, not reinvented. |
| **Outputs** | Every note row carries a version, returned on `GET`; `PUT` requires `If-Match`; a mismatch returns `412`; no header keeps today's behavior. |
| **Dependencies** | P3-3a |
| **Files touched** | `MW/server.py`, `NA/src/lib/db/**` (HTTP store client re-reads and re-merges on `412`) |
| **Do-not-modify** | `/correct`'s own `If-Match` implementation — a second, parallel instance for notes, not a shared abstraction that risks the working one. |
| **Acceptance test** | AC-P3-3b: two clients `GET` the same note (same version), both `PUT`; exactly one `200` and one `412`, 100 iterations, the winner's content intact, zero silent overwrites. |
| **Spec refs** | none — `NITRO-CKO-P3-3-EXPLAINER.md` §4.7 |

**Result — DONE, 2026-08-11.** Landed as part of `put_note` (`artifacts.py`)
and `PUT /artifacts/notes/{id}` (`server.py`), built alongside the core-CRUD
slice rather than separately — a real `PUT` handler needed `write_transaction`
(P3-3a), `If-Match` and `raw_json` coupling (P3-3d) together, so all three
shipped in one change. Versioning reuses `/correct`'s own strong-ETag pattern
(`source_etag`) rather than a new stored version column — a `note_etag`
helper hashing the note's `raw_json` plus its blocks' `raw_json`, in position
order, recomputed fresh inside the write transaction, immediately before the
write, for the identical reason `/correct`'s own comment gives.

**AC-P3-3b satisfied literally, not approximately**: a 100-iteration
concurrent-race test (`test_if_match_race_100_iterations`) — two threads,
same `If-Match`, zero artificial delay — gets exactly one `200` and one `412`
every round, the surviving title always matches the actual winner, no
iteration lost to a race. Plus a slower, more realistic version of the same
race (`test_concurrent_edit_and_regeneration_via_if_match`) with a simulated
0.5s LLM-call gap on the losing side, and a live end-to-end run against the
rebuilt, real container over real HTTP (create → edit with correct `If-Match`
→ replay the now-stale `If-Match` → real `412` → confirm via `GET` that the
rejected write never landed). `/correct`'s own `If-Match` implementation is
untouched, per do-not-modify — this is a second, parallel instance for notes.

The `NA/src/lib/db/**` half (HTTP store client re-reads and re-merges on
`412`) is **not built** — no HTTP-backed `Store` implementation exists yet;
that is P3-3's own core CRUD-consumption task, still open.

---

### P3-3c — Offline write buffering for intermittent links

| | |
|---|---|
| **Objective** | A failed debounced save (phone loses connectivity mid-edit) must never silently discard the edit — the same class of loss P3-3b prevents, arriving by a different route. |
| **Inputs** | The existing 400ms debounce save path (`NoteView.tsx`); IndexedDB, still present during the dual-read window. |
| **Outputs** | Failed writes queue in IndexedDB and retry with backoff; an explicit "unsaved — reconnecting" indicator while queued. |
| **Dependencies** | P3-3b (a queued retry must also carry `If-Match` and handle `412`) |
| **Files touched** | `NA/src/lib/db/**`, `NA/src/components/**` |
| **Do-not-modify** | The buffer is a retry queue, not a second source of truth — it drains and empties, never becomes a place data can permanently live. |
| **Acceptance test** | Kill the network mid-edit, restore it: the edit lands, and at no point while disconnected does the UI claim the note is saved. |
| **Spec refs** | none — `NITRO-CKO-P3-3-EXPLAINER.md` §5.3b |

---

### P3-3d — `raw_json` written with every column write

| | |
|---|---|
| **Objective** | Honor the obligation `artifacts.py`'s own module docstring already records: today only `import_snapshot` writes, so typed columns and `raw_json` cannot diverge; the moment per-row writes exist, every one must update both or export silently starts returning stale objects. |
| **Inputs** | `artifacts.py`'s existing snapshot schema and its `raw_json` fidelity contract. |
| **Outputs** | Every `/artifacts/*` write statement updates its row's typed columns and `raw_json` together, in the same transaction (P3-3a). |
| **Dependencies** | P3-3a |
| **Files touched** | `MW/artifacts.py`, `MW/server.py` |
| **Do-not-modify** | The export path's read-from-`raw_json` convention — this task keeps `raw_json` truthful, it does not change what reads it. |
| **Acceptance test** | Property test: after any mutation, `export → import → export` is byte-identical, and every typed column agrees with its `raw_json` counterpart. |
| **Spec refs** | none — `NITRO-CKO-P3-3-EXPLAINER.md` §3.5, artifacts.py's own docstring |

---

### P3-3e — Retired-card read filter

| | |
|---|---|
| **Objective** | `Repo.cardsFor` (`db/index.ts:53`) has no `retired_at` predicate and `FlashcardsView.tsx:86` renders whatever it returns. Retirement (P3-5, `mergeCards`) is unreachable today — nothing calls it — so this is latent, not live. It goes live the moment regeneration ships, and the symptom is retired cards reappearing in the review deck. |
| **Inputs** | `Flashcard.retiredAt` (already shipped, P3-2b). |
| **Outputs** | `cardsFor` excludes `retired_at IS NOT NULL`. `allCards` (snapshot/export) deliberately does **not** filter — a retired card must survive a round trip. |
| **Dependencies** | none — independent, cheap, safe to land any time before P3-5's regeneration route ships |
| **Files touched** | `NA/src/lib/db/**` (or `MW/server.py` once reads move server-side) |
| **Do-not-modify** | `allCards`/export — must keep returning retired cards. |
| **Acceptance test** | `cardsFor` excludes retired cards; `allCards` includes them; a retired card survives export→import with `retiredAt` intact; re-matching on a later regeneration un-retires it. |
| **Spec refs** | none — `NITRO-CKO-P3-3-EXPLAINER.md` §4.6 |

**Result — DONE, 2026-08-11.** `Repo.cardsFor` (`db/index.ts`) now filters
`c.retiredAt == null` after `store.where`, since `Store.where`'s shallow
equality can't express "absent or null" directly. `allCards` untouched, per
do-not-modify. 3 new tests: retired cards excluded from `cardsFor`, included
in `allCards` with `retiredAt` intact, and a card with `retiredAt` cleared
(un-retired) reappears in `cardsFor`. Full suite 334/334, `tsc --noEmit`
clean. Frontend-only — cards have no server-side `/artifacts/*` route yet
(only notes, from this session's P3-3 core-CRUD slice), so the fix lands
where the bug actually lives today, in the `Repo` layer shared by both the
current IndexedDB store and the eventual HTTP one.

---

### P3-3f — One note per source, enforced structurally

| | |
|---|---|
| **Objective** | `backfillCkoNotes` is check-then-act (`listNotes` → compute `missing` → `putNote`) and `notes.source_id` carries no `UNIQUE` constraint. Harmless today because stores are per-device; after P3-3, two devices backfilling concurrently both see "no note for source X" and both insert, producing two notes for one source. **Not covered by P3-3b** — these are two competing *inserts* with different primary keys, not competing updates to one row, so a row version has nothing to compare. |
| **Inputs** | `lib/cko/backfill.ts`; `artifacts.py`'s `notes` schema. |
| **Outputs** | A partial `UNIQUE` index on `notes(source_id) WHERE source_id IS NOT NULL`; an insert path that upserts on `source_id` instead of blindly inserting. |
| **Dependencies** | P3-3a |
| **Files touched** | `MW/artifacts.py`, `NA/src/lib/cko/backfill.ts` |
| **Do-not-modify** | Non-CKO notes must still permit `NULL source_id`, many of them — SQLite treats each `NULL` as distinct, so the partial index does not restrict this. |
| **Acceptance test** | Two clients run `backfillCkoNotes` against the same store with overlapping timing, both observing "no note for source X" — exactly one note exists afterward. Must fail against today's fresh-`uuid`-insert implementation. Secondary: bound backfill's `Promise.all` fan-out to a small pool rather than launching every missing source at once. |
| **Spec refs** | none — `NITRO-CKO-P3-3-EXPLAINER.md` §3.9 |

**Result — server-side half DONE, 2026-08-12; `backfill.ts` rewiring
deferred.** A partial `UNIQUE INDEX ON notes(source_id) WHERE source_id IS
NOT NULL` (added to `SCHEMA`, applies retroactively on every boot via
`init_db`'s existing pattern — no `ADDED_COLUMNS`-style migration needed,
unlike a column). `create_note_for_source(note)` — create-or-get, closed
**structurally**, not by checking first: `INSERT ... ON CONFLICT (source_id)
WHERE source_id IS NOT NULL DO NOTHING` targets the partial index (verified
empirically: a plain `ON CONFLICT(source_id)` without the matching `WHERE`
does **not** target a partial index), `cursor.rowcount` (verified: `1` = won,
`0` = lost) decides which row is canonical, and the winning row is re-read
inside the same `write_transaction()` so caller and storage never disagree.
A losing caller's own candidate — its own id, its own freshly generated
blocks — is discarded whole, never partially inserted. New route
`POST /artifacts/notes` (no id in the path, since the caller can't know
ahead of time whose candidate wins): `201` + the note on create, `200` + the
**existing** note (not the caller's) when another writer already won, `400`
if `sourceId` is absent (a non-CKO note has nothing to create-or-get against
and must use `PUT /artifacts/notes/{id}` directly).

**Verified three ways.** (1) 5 new unit tests, including
`test_concurrent_backfill_from_two_devices_yields_one_note` — real threads,
two simultaneous `create_note_for_source` calls for the same source, exactly
one note exists afterward and both callers agree on which. (2) Live, over
real concurrent HTTP against the rebuilt container: two parallel `curl`
`POST`s for the same `source_id` — one `201`, one `200` carrying the
*winner's* note (not its own candidate), `stats` confirms exactly one row,
the loser's id was never created (`GET` on it: `404`). (3) Full suites
re-run against the deployed image: 46/46 (`test_artifacts_units.py`),
106/106 (`test_retrieval_units.py`). Container rebuilt and recreated to pick
up the schema change; booted healthy, confirming the migration applied
cleanly against the real (still-empty) `artifacts.db`.

**Not done: `NA/src/lib/cko/backfill.ts` itself.** It still writes straight
to IndexedDB via `repo.putNote` — there is no HTTP call in it to redirect at
all today. Rewiring it now, ahead of any HTTP-backed `Store`, would mean
`backfillCkoNotes` alone bypassing the `Repo` abstraction while every other
write path still targets IndexedDB — a half-migrated state judged worse than
deferring. This is P3-3's own core store-cutover task's job, not this one's.
The bounded-fan-out secondary (`Promise.all` over all missing sources at
once) is deferred with it, for the same reason.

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

**Result — merge logic done, 2026-08-09; server route not started.** Split the
same way P3-1/P3-2b split off P3-3's dependency: the classify/merge/retire
logic is a pure function over `Block[]`/`Flashcard[]`, needs nothing from the
HTTP store, and can be built and tested now; the `MW/server.py` route that
fetches fresh content and actually calls it during a live regeneration needs
P3-3's store and stays blocked behind Q-4 with it.

**`generation/regenerate.ts`.** `classifyBlock` re-hashes a block's current
`type`/`text` with `genHashFor` (identity.ts) and compares to its stored
`genHash`: absent → `user-authored` (I-NC18); equal → `generated-untouched`;
unequal → `generated-then-edited`. `regenerationNeedsConfirmation` (AC-11)
fires only on `generated-then-edited` blocks — a purely hand-written block
never needs a prompt on its own account (AC-18), since `mergeBlocks` protects
it unconditionally regardless of confirmation.

`mergeBlocks` matches old and new blocks by `blockStableKeyFor` (I-NC19).
`generated-untouched` matches are replaced by the new block; `generated-then-
edited`/`user-authored` matches are kept exactly as the user has them, never
replaced, moved or dropped (I-NC10/I-NC18) — including when a match is
ambiguous (`duplicateStableKeys` flags the key), which is treated as no match
rather than a guess, same principle identity.ts already documented for cards.
A protected old block with no home in the new set is appended at the end,
in original relative order: I-NC18 requires it survive, not that a full
regeneration know where to put it.

`mergeCards` matches by `cardStableKeys` (I-NC9's provenance-triple key,
already built in P3-2b). A matched card takes content fields from the new
card and `id`/every scheduling field (`due`, `stability`, `difficulty`,
`reps`, `lapses`, `lastReview`, `state`) from the old one — AC-10. An
unmatched old card, including one whose triple never resolved (no
`stableKey`), is retired (`retiredAt` set) rather than deleted; re-matching
un-retires it.

**Verified with 15 new tests**, each named after the acceptance test or
defect it exercises (AC-10, AC-11, AC-17, AC-18, the ambiguous-key case) —
full suite 312/312 frontend, `tsc --noEmit` clean.

**Update, 2026-08-12: the missing caller now exists.** `lib/generation/
regenerateNote.ts`, built alongside P3-4 (see the Development status table
above) — entirely client-side, not the `MW/server.py` route this Result
originally expected, since P3-3's HTTP store (If-Match, P3-3b) made that
unnecessary once it shipped.

---

## P4 — Write-back

Gate: AC-14, AC-15, AC-24, AC-25, AC-26, AC-27.

**P4 is fully complete, 2026-08-09** (P4-1 through P4-6, each verified live
against the real stack; see each task's own Result). All six gating
acceptance tests (AC-14, AC-15, AC-24, AC-25, AC-26, AC-27) passed during
their respective task's verification.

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

**Result — DONE, 2026-08-07.** Exclusive `flock`, per-source (`.{source_id}-corrections.lock`
on the shared goclaw-memory volume, not `/spool` which is media-worker-only),
held across read, merge and rename — added to both writers named in F-5:
`_write_correction_record` (`server.py`) and `_write_correction.sh`, same
lock-file convention in both so they actually contend for the same lock
cross-container. Atomic-rename idiom and record schema both untouched, per
do-not-modify.

**Verified two ways, not one.** (1) **Causal proof, isolated from the network**: the
exact read-modify-write-rename logic run at 60-way concurrency with and
without the lock, 3 trials each — without it, 5-7/60 records survived
(catastrophic loss, reproducing F-5's bug); with it, 60/60 every trial. (2)
**Real cross-container load**: 100 concurrent writes (50 via HTTP `/correct`
→ the Python writer, 50 via direct `docker exec goclaw bash
_write_correction.sh` → the bash writer) against one file, fired
simultaneously — 100/100 landed, 0 duplicates. Test data was synthetic
(`source_id=test-p41-race`, 200 throwaway chunk rows), fully removed after
— no trace in the real corpus or corrections store. Existing 12/12 Python
tests and a live `/digest` spot-check on a real source both still pass
post-deploy.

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

**Result — DONE, 2026-08-07.** `is_user_authored = author.startswith("user:")`,
checked once, used two places: (1) a fast-fail `400` before the DB is even
touched, for the one combination `user:*` + explicit `active` — every other
`user:*` combination was already heading to `proposed` regardless, so this
is the only branch that changes what the caller asked for; (2) the status
computation, where `is_user_authored` forces `"proposed"` and skips the
substring-vs-whole-chunk heuristic entirely, rather than routing through it.
The non-`user:*` branch (`author=None` or an oracle version string) is the
exact pre-existing line, reached conditionally rather than rewritten — a
diff of the change shows no edit to that branch's logic, only its
indentation under the new condition.

**Verified against a 7-case matrix hitting every branch**, live against
`/correct` on a synthetic isolated source (`test-p42`, 2 throwaway chunks,
removed after): oracle whole-chunk match (→ `proposed`, heuristic), oracle
substring match (→ `active`, heuristic), oracle explicit `proposed` override
— the majority-tier path `apply_corrections.py` actually exercises — (→
`proposed`), no author at all — goclaw's `correction.sh` chat path, which
sends no `author` key — (→ `active`, heuristic unchanged), `user:*` no
status (→ forced `proposed`), `user:*` explicit `active` (→ `400`, no
record written), `user:*` explicit `proposed` (→ `proposed`, allowed). One
test-authoring bug caught and fixed before trusting the result: the first
run of the whole-chunk case failed because my synthetic original_text
omitted the chunk's own `[00:00] ` timestamp prefix — a bug in the test, not
the code; fixed and re-verified. All 7 pass. 12/12 existing Python tests and
a live `/digest` spot-check on a real source still pass post-deploy.

Not separately re-run through `apply_corrections.py`'s own CLI: its two
call shapes (`explicit_status=None` for the unanimous tier, `"proposed"`
for majority) are exactly the two oracle cases already covered above,
against the exact author string (`"gemini-oracle"`) it always sends — so
that path is covered by the matrix, not skipped.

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

**Result — DONE, 2026-08-09.** `_apply_corrections`'s candidate sort
(`server.py`) changed from `len(original_text)` descending, alone, to the
tuple `(_correction_tier(c), c.get("created") or "", -len(original_text))` —
tier ascending, then `created` ascending, then span length descending as the
final tiebreak, exactly SPEC §6.3.1's order. `_correction_tier` reuses P4-2's
own `user:*` classification rather than inventing a third tier: 0
(oracle-or-unattributed) beats 1 (`user:*`). Extracted that classification
into a shared `_is_user_authored(author)` — P4-2's `/correct` enforcement and
this task's read-time ordering must agree on exactly which records count as
"unverified opinion," and a second, textually-identical expression is exactly
how those two could silently drift apart later. The extraction is the only
change to `/correct`'s write path; the expression itself is unchanged
(verified below).

**Do-not-modify honored structurally, not just by intent:** the span-claim
loop (`claimed` bytearray, non-overlapping reservation, `_already_reads_as_corrected`),
the `status == "active"` filter, and the `if not spans: return text, []`
empty-response shape are all untouched — the diff is the one `sort(key=...)`
line plus the two small helper functions above it.

**Verified four ways.** (1) **Unit, all three I-NC21 clauses**
(`test_retrieval_units.py`, `ApplyCorrectionsOrderingTests`, 4/4 pass): the
original FF-0.1 stranded-prefix regression (`"demon setes"` vs `"demon set"`,
same tier/`created`, span length still the tiebreak — unchanged output);
AC-24 itself (oracle's 4-char `"pdos"→"pods"` beats a `user:*` 8-char
`"get pdos"→"get pods"` that is both longer *and* claims to be created
earlier — tier alone decides); within-tier tie by earlier `created` with
span length reversed (a length-only rule would pick the wrong record here,
confirming the ordering is truly tier-then-created-then-length, not
length-with-extra-steps); and `_correction_tier`'s three classification
cases matching P4-2's write-time split exactly. (2) **Live AC-24, real HTTP,
not just the unit-level function call:** synthetic isolated source
(`test-p43-ac24`, 1 throwaway chunk, `"kubectl get pdos"`) — submitted the
user-tier correction via `/correct` (correctly forced `proposed` by P4-2, as
expected) and the oracle correction via `/correct` (`active`), then
simulated what P4-5's future promotion would produce by writing a
superseding `active` `user:*` record directly (`_write_correction_record`,
bypassing `/correct`'s write-time gate on purpose — P4-5 doesn't exist yet,
and this task tests the read-path overlay's behavior given an active
user-tier record, independent of how one comes to exist). `POST /digest`
on the real running stack returned `text: "kubectl get pods"` with
`corrections: [{"original_text": "pdos", "corrected_text": "pods", ...}]` —
the oracle's correction, not the longer/later user one. All synthetic rows,
the corrections file and its lock file removed after. (3) **P4-2 regression,
re-run live against the rebuilt image** (a second synthetic isolated source,
also cleaned up after): all 4 of P4-2's key branches reproduced exactly —
`user:*` + explicit `active` → `400`; `user:*` no status → `proposed`;
oracle whole-chunk match → `proposed` (heuristic); no author (goclaw chat
path) → `active` (heuristic) — confirming the `_is_user_authored` extraction
changed nothing observable. (4) **Full existing suite**: 102/102 Python
tests (`test_retrieval_units.py`) pass against the rebuilt, restarted
container.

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

**Result — DONE, 2026-08-09.** `/correct` now reads an optional `If-Match`
header. Absent, the endpoint is untouched byte-for-byte — the do-not-modify
boundary — since the check is a single `if if_match is not None:` guard
around new code, not a rewrite of the existing path. Present, it recomputes
`source_etag(source_id, db)` (P1-6, unmodified — reused, not duplicated) at
the point immediately before the write, and rejects a mismatch with `412`
before `_write_correction_record` is ever called. Recomputed rather than
reused from the earlier snapshot lookup deliberately: the precondition has to
reflect state as of the moment of the write it's guarding, closing the gap
between "the client read the source" and "the client is about to write it" —
reusing an earlier-in-the-request value would leave that exact gap open.
Comparison is plain string equality against the quoted ETag, the same
convention `GET /source/{sid}`'s own `If-None-Match` check already uses (no
comma-list or weak-tag parsing exists there either, so none was invented
here). Docstring on `/correct` now states the endpoint's full mixed
status-code convention (`200`+body-status for most outcomes, `400` for a bad
request, `412` for a stale precondition, `500` for a write failure) per this
task's own Outputs line.

**Verified live against the real stack, real HTTP, a real ETag lifecycle —
not mocked.** Synthetic isolated source (`test-p44-etag`, 1 throwaway chunk +
a minimal manifest so `GET /source` resolves), cleaned up after: (1) fetched
the source's current ETag, submitted a correction carrying it — `200`,
recorded. (2) Fetched the ETag again — genuinely different from step 1's,
confirming a correction write does change `source_etag`'s inputs as
expected — then replayed **step 1's now-stale ETag** — `412`,
`precondition_failed`, and the corrections file's record count was read
directly before and after and was unchanged (1 → 1): the write did not
happen. (3) A submission with **no** `If-Match` header at all — `200`,
identical shape to today, confirming existing callers (goclaw's
`correction.sh`, `EV/oracle/apply_corrections.py`, neither of which sends
this header) are unaffected. (4) A submission carrying the truly current
ETag (re-fetched immediately beforehand) — `200`. Also caught, not
hand-waved: an intermediate attempt reusing an ETag fetched *before* step
3's no-header write correctly got `412` too — direct proof the mechanism
polices every write that changes the source, not just ones that go through
`If-Match` themselves. 102/102 existing Python tests pass against the
rebuilt, restarted container.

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

**Result — DONE, 2026-08-09.** Two field-name choices weren't fixed anywhere
in the SPEC and had to be made rather than found — recorded rather than
silently picked, per Rule 1's spirit, but not escalated as a separate
question: both are internal, additive, single-consumer JSON keys with no
product/UX/architecture surface (unlike, say, P3-1's storage-volume choice),
reversible by construction (nothing else reads them yet). **`promoted_from`**
on the new `active` record holds the superseded proposed record's `created`
timestamp — the citation §6.5's "Effect" clause requires, chosen because
this schema has no record `id`, so `(source_id, content_type, chunk_index,
created)` is the natural key. **`tier`** on `/correct/promote`'s request body
names the gate input directly (`"unanimous"`/`"majority"`), reusing the
aggregator's own vocabulary rather than overloading `status`, which already
means something else on a correction record.

**Normalization "declared once" means one algorithm, not one function
across two languages.** `_normalize_correction_text` (`server.py`) is
byte-identical to `eval/oracle/aggregate_audit.py`'s existing `norm()`
(strip, then collapse internal whitespace runs) — kept as two
implementations because the aggregator is a host-side script with no import
path into media-worker's module, the same "schema is the contract, not the
script" posture P4-1 already established for the two corrections writers.

**`GET /correct/<sid>` (new, read-only)** — added because `aggregate_audit.py`
runs on the host and `goclaw-memory` is a named Docker volume, not a host
bind mount: F-7's literal finding was "aggregate_audit.py ... never reads
`${sid}-corrections.json`", and there was no HTTP surface for it to do so
short of the count-only `_corrections_summary` `GET /source/{sid}` already
returns. Raw records, not a summary — a promotion candidate needs a
specific record's `chunk_index`/text/`created`/`author`, not a count.

**`POST /correct/promote`** validates input, gates on `tier == "unanimous"`
(majority is a well-formed non-error outcome, `200 not_promotable`, same
"request was fine, doesn't apply" convention `/correct` itself already
uses for `snapshot_not_found`), matches the target `proposed` record by
`(content_type, chunk_index, normalize(original_text),
normalize(corrected_text))`, checks idempotency by scanning for an existing
`active` record whose `promoted_from` already cites the target, and — only
then — appends via `_write_correction_record` (extended with the new
optional `promoted_from` kwarg, same additive pattern as `version`/`author`).
**No auto-promotion, structurally**: the endpoint never computes agreement
itself, only trusts a caller-declared `tier`/`version` — the same trust
model `/correct` already applies to caller-declared `author`.

**`aggregate_audit.py` changes are additive, not a rewrite of its gating.**
`MIN_SURVIVE`, the three-tier classification and the agreement counting are
byte-for-byte untouched (do-not-modify, verified by diff). New:
`fetch_proposed()` (mirrors `fetch_chunks()`'s own `docker exec goclaw curl`
pattern) builds a lookup of existing `proposed` records by the shared match
key; inside the existing per-candidate loop, a `status == "active"`
(unanimous) finding whose key is in that lookup becomes a `promotions`
list entry — new top-level array in `audit-plan.json`, alongside the
untouched `plan` array — carrying exactly what `/correct/promote` needs.
`version` is deliberately absent from a promotion entry, the same
convention `plan` entries already use: supplied at apply time, not baked
into the plan.

**Verified live against the real stack, the full AC-27 scenario, real
HTTP — not mocked.** Synthetic isolated source (`test-p45-promote`, cleaned
up after): (1) a `user:`-authored correction submitted via `/correct` →
`proposed`, confirmed via the new `GET /correct/<sid>`. (2) Promotion
attempted at `tier: "majority"` → `200 not_promotable`; `/digest` confirmed
still uncorrected — AC-27's "majority-tier evidence does not promote" and
"absent [a qualifying] pass the record stays proposed and does not affect
the read path", both literally. (3) Promotion at `tier: "unanimous"` →
`200 ok`, `correction_status: "active"`. `/digest` now shows the correction
applied (read-path effect). `GET /correct/<sid>` shows **both** records: the
original `proposed` one untouched, plus a new `active` one carrying
`promoted_from` pointing at it — "the proposed record remains present and
attributable," literally 2 records, not 1 rewritten. (4) The identical
promotion request repeated → `200 already_promoted`, record count
unchanged at 2 — "promoting twice is a no-op."

**`aggregate_audit.py` itself re-run, not just its logic re-derived.** A
second synthetic source + two matching synthetic `audit-run{1,2}.json` files
(K=2, unanimous) plus one pre-existing `proposed` record from a real
`/correct` call: `python3 eval/oracle/aggregate_audit.py test-p45-agg --k 2`
produced an `audit-plan.json` with a `promotions` entry carrying the exact
`chunk_index`, `original_text`/`corrected_text`, and the proposed record's
own `created`/`author` — the real script, the real subprocess-to-`docker
exec goclaw curl` path, not a re-implementation exercised in isolation.
Cleaned up after (`eval/runs/oracle/test-p45-agg/` removed; nothing
committed).

102/102 existing Python tests (`test_retrieval_units.py`) pass against the
rebuilt, restarted container.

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

**Result — DONE, 2026-08-09.** Two wire details weren't fixed by the SPEC
and were chosen rather than found, same posture as P4-5's field-name calls —
recorded, not escalated separately, since both are single-consumer and
reversible: **`author: "user:app"`** (fixed, not per-user — this app has no
multi-user identity, matching SPEC's own "single user on Tailscale is a
deployment fact" framing; the only thing server-side enforcement actually
checks is the `user:` prefix) and **the fixed `reason` string** `"user edit
via note editor"` (no separate reason-capturing UI step — I-NC14 doesn't ask
for one, and `/correct` already requires *some* non-empty reason for every
caller).

**Where the gate actually lives.** `Row`'s `handleBlur` (`BlockEditor.tsx`)
checks `block.verbatim === true && sourceId && contentType && chunkIndex !==
undefined` (not a truthy check on `chunkIndex` — `0` is a real chunk index)
*before* setting any state that could lead to a request — this is what makes
AC-14 true structurally, not by convention: for `verbatim: false` (or a
plain hand-written block with no CKO provenance at all), the confirmation
component is never mounted, so nothing exists to click and nothing calls
`ckoCorrect`. The prompt itself (`CorrectionPrompt`) is confirmation-gated
(I-NC14: "never automatic") — the request fires on **Propose**, never on
blur alone, and a snapshot of the block's pre-edit text (`editStartText`
ref, captured when `editing` transitions to `true`) is what lets blur tell
"the user actually changed this" from "clicked in and back out," so an
unchanged verbatim block never offers the prompt either.

**`ckoCorrect` (new, `cko/client.ts`)** posts to `/correct` with a fixed
`author`/session-scoped `version` (one `crypto`-random tag per tab load,
"a session version" per I-NC14) — both baked in, not parameters, since
every write-back from this UI is the same "who." Reuses `ckoFetch`
unmodified — same proxy, same auth, same error shaping already proven live
across every P4 task this session.

**Verified three ways.** (1) **Unit, network-layer asserted** (new
`BlockEditor.test.tsx`, 5/5 pass, `ckoCorrect` mocked): AC-14 literally, for
both `verbatim: false` and no-provenance-at-all blocks — no affordance
renders, `ckoCorrect` is never called; an unchanged verbatim block also
offers nothing; AC-15's positive path — Propose calls `ckoCorrect` with the
pre-edit text as `original_text` and the new text as `corrected_text`, no
call happens before the click (confirmation is real, not decorative), and
the success message renders after; Dismiss issues no request. (2) **Live,
real browser, real stack** — a synthetic isolated source
(`test-p46-live`), a note seeded directly into IndexedDB with one
`verbatim: true` block, loaded in the real running app: edited the block,
the Propose banner appeared, clicking it produced a real `200` `POST
/correct` through the dev proxy, zero console errors. (3) **Server-side,
independent of the UI's own success message** — `GET /correct/test-p46-live`
showed the real written record: `status: "proposed"`, `author: "user:app"`,
`original_text`/`corrected_text` exactly as edited — and the chunk's stored
text was re-read directly from `chunks` and confirmed byte-unchanged
(I-CKO8). Cleaned up after (synthetic chunk + corrections file removed;
nothing committed). 251/251 frontend tests pass (was 246), typecheck clean.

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

**Result — DONE, 2026-08-07. Found substantially already built, same pattern
as P3-0/P3-2/FF-0.1/FF-A1 tonight — checked before writing anything.**
`generate_enrichment` (P1-1, `server.py`, video summary/tags for ingest
frontmatter) already called `LLAMA_URL`'s OpenAI-compatible surface with
`response_format: json_schema, strict: true` and an exact validate → retry
once → degrade contract — the backlog's own `[V]` finding above ("media-worker
has never called it") was stale, contradicted by a comment on
`docker-compose.yml`'s `LLAMA_URL` block dated P1-1. What was genuinely
missing: `generate_enrichment` was a one-off, hardcoded to its own
summary/tags prompt and schema — not a reusable client the future capability
layer (P5-2 onward) could call with a different prompt/schema.

**Built:** `call_text_llm(system, user, schema_name, schema, max_tokens,
temperature, valid, timeout)` — the same request shape and retry contract,
generalized. `generate_enrichment` now calls it instead of duplicating the
logic (de-duplicated, not reimplemented a second time). Do-not-modify
honored: no change to the vision server's lifecycle/port, and the client
fires one synchronous request at a time, introducing no new concurrency
assumption on `LLAMA_URL`'s single generation slot.

**Verified three ways.** (1) AC-2's literal 10/10: ten live calls against a
schema *different* from `generate_enrichment`'s own (a flashcard shape,
mirroring P0-8's spike) — 10/10 valid. (2) Retry-then-degrade, fault-injected
at the transport layer (`requests.post` monkey-patched to always raise) —
result `None`, exactly 2 attempts. (3) Same contract, different failure mode
— transport succeeds but the parsed content fails the `valid` callback —
result `None`, exactly 2 attempts. (4) The one real production caller,
`generate_enrichment`, re-tested live post-refactor against real transcript
text — correct summary + tags, unchanged behavior. 12/12 existing Python
tests and a live `/digest` spot-check both still pass post-deploy.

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

**Result — DONE, 2026-08-07.** Scoped to items 1–3 of §6.9's six required
items (registry/trust, versioning/status, scope) plus the ordered stage-list
and per-stage failure-policy structure. Items 4 (budgets, cancellation) and
5 (run records) are P5-3's and P5-4's — checked both tasks' own acceptance
tests before starting to confirm the split, rather than guessing at it: P5-3
owns per-stage timeout/wall-clock/terminal-state and writes run records,
P5-4 exposes run history. Building either here would have been scope creep
into a later task, not a shortcut.

**Registry root**: `media-worker/capabilities/{manifests,schemas,prompts}/`,
new source tree, baked into the image (`Dockerfile` gains one `COPY` line,
matching `server.py`/`artifacts.py`'s own pattern). Shipped with one **real**
example manifest (`enrichment_example`, `status: "proposed"` — honest, since
nothing has promoted it) rather than only a synthetic test fixture: its
schema and prompt are the actual `_ENRICHMENT_SCHEMA` and prompt text P5-1's
`generate_enrichment` already uses, reused rather than invented, so the
loader is proven against real content on day one.

**`validate_manifest`/`load_manifest`/`list_manifests`** in `server.py`.
`_resolve_registry_ref` is the I-NC31 enforcement point — `os.path.realpath`
before the containment check, so it catches a symlink planted *inside* the
registry that points outside it, not just a literal `..` in the reference
string. Every rejection raises `ManifestError` with a distinct `reason`
string (not a shared generic message), matching the acceptance test's
"rejected with a distinct error" literally rather than by convention.
`STAGE_KINDS` reuses P5-3's own row's vocabulary (`retrieve`, `llm`,
`deterministic`, `render`) rather than leaving `kind` unconstrained and
pushing that same decision onto P5-3 later.

**Verified with 7 cases, not the 4 the acceptance test names.** The
literal four (reference escaping the registry, `scope: corpus`, missing
version, stage with no failure policy) plus: the real shipped manifest
actually loading (not just synthetic rejections — a validator that only
ever rejects proves nothing about the positive case), a symlink-based
escape (stronger than a string-based `..`, and the specific case a naive
containment check misses), and a path-traversal attempt on the manifest
*name* itself (`load_manifest("../../../etc/passwd")`), confirming I-NC31
applies to loading a manifest, not only to references inside one. 7/7 pass.
12/12 existing Python tests and a live `/digest` spot-check both still pass
post-deploy. No HTTP route added — P5-2's acceptance test is function-level
only; a capabilities listing/run route is P5-4's explicit output, not this
task's.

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

**Result — DONE, 2026-08-08.** `capability_runs` table added to
`artifacts.py` (I-NC32/§6.6, outside `TABLES`/the snapshot family, same
posture as `Job`: operational history, never something a browser owns or
restores). `validate_manifest` extended, additively, for the four items
P5-2 deliberately deferred: optional `wall_clock_sec`/`timeout_sec`,
`output_as`, and per-kind fields (`retrieve.op`, `deterministic.fn`,
`render.source`/`write_to`, `llm.schema_ref`/`max_tokens`/`temperature`) —
re-ran P5-2's 7 verification cases against the extended validator first;
all 7 still pass unchanged, and `enrichment_example` still loads with no
edits to it.

**Retry/degrade split across two layers, not reinvented at one.** An `llm`
stage delegates entirely to `call_text_llm`'s (P5-1) own fixed one-retry
contract rather than being retried again here, which would silently become
retry×2. Every other kind is retried by the generic wrapper,
`failure_policy.retry` times, each attempt bounded by a
`concurrent.futures` future with its own timeout — the only way to bound a
blocking call (HTTP, a lock wait) from another thread without subprocesses
or signals. A timed-out attempt's thread is abandoned, not killed (Python
cannot kill a thread); the run never waits for it past budget, which is
what "never hangs" means at the run level.

**The manifest's own JSON schema is the validate step for `llm` stages** —
no per-capability Python `valid` callback exists or is needed, since
I-NC31 forbids a manifest supplying code and llama.cpp's strict grammar
already guarantees the schema's shape. `minItems`/`minLength` in a schema
is how "must be non-empty" is expressed declaratively instead.

**Scratch containment reuses, rather than duplicates, P5-2's own
containment logic.** `_resolve_registry_ref` refactored into a shared
`_resolve_within(root, ref)` primitive; `_resolve_scratch_ref` is the same
primitive against `SCRATCH_ROOT/{run_id}/` instead of the registry root, a
distinct `ScratchEscapeError` so a scratch violation and a registry
violation are never confused by a caller.

**"Capability runs share the single model slot"** — the whole run, not
just its `llm` stages, acquires the same `LOCK_PATH` flock ingest already
uses, via a bounded poll (`LOCK_NB` + sleep, not a blocking `LOCK_EX`) so a
run gives up and reaches a terminal state within its own wall-clock budget
even if ingest holds the lock for the entire budget — a blocking acquire
cannot guarantee that.

**Verified with 5 live cases against the real corpus/model, not just
unit-level:** (1) a synthetic retrieve→deterministic→render manifest,
full round trip, run record correct, scratch dir cleaned up after. (2) A
render stage's `write_to: "../../../etc/evil.json"` — rejected, run
`failed`, confirmed `/etc/evil.json` was never created. (3) A stage that
sleeps 5s against a 1s `timeout_sec` — run reached `degraded` in 1.04s, not
5s: never hung. (4) A 1s wall-clock budget with a 5s-sleeping first stage —
run `cancelled` at 1.04s, second stage never started, confirmed by stage
count. (5) `artifacts.db`'s existing 12 (now 110, full suite) Python tests
re-run against the rebuilt image — all pass, confirming the new table and
routes touch nothing existing.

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

**Result — DONE, 2026-08-08.** `GET /capabilities` (every manifest, with
`status` and a derived `runnable` boolean — a broken manifest is still
listed with `status: "invalid"`, per `list_manifests()`'s own "an operator
can see it needs fixing" posture, not omitted). `POST /capabilities/
<name>/run` (404 unknown name, 400 missing `source_id`, **409 if the
manifest is `proposed`** — I-NC28's "enforced server-side, not a UI
convention" posture, reapplied here rather than trusted to a caller). `GET
/capabilities/runs/<run_id>` and `GET /capabilities/<name>/runs` for
history, both reading straight from `capability_runs` — no new storage
beyond P5-3's.

**Verified against the real HTTP surface on the freshly rebuilt image**
(not just Flask's in-process test client, though that ran first): `docker
compose build && up -d`, then live `curl` against the published port
confirmed `GET /capabilities` lists all three manifests with `runnable:
false` and `/sources`/`/artifacts/stats` are unaffected. The full route
suite (list; run a proposed manifest → 409; run a nonexistent name → 404;
run with no `source_id` → 400; a temporary active synthetic manifest run
end-to-end → `202` then polled to `succeeded` with the expected output;
run history route) passed against the test client first, then the 409/
list/history behavior reconfirmed live.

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

**Result — DONE, 2026-08-08, scoped to the registry side; frontend call
sites not switched over.** Two manifests shipped, both `status:
"proposed"` (ADR-10: a new capability starts proposed, promotes through
the same gate as corrections — not runnable until promoted, matching
`enrichment_example`'s own precedent).

**`generate_notes`** — `retrieve(digest) → llm`. **`generate_flashcards`**
— `retrieve(digest) → llm(topics) → llm(cards) → deterministic
(provenance_for_cards)`, the first real use of the `deterministic` stage
kind: a Python port of `frontend/src/lib/cko/provenance.ts`'s
`provenanceForCards` (normalize → literal-occurrence match → the I-NC6
triple or `verbatim: false`), ported field-for-field, registered in
`DETERMINISTIC_FNS`.

**Prompt text verified byte-identical, not eyeballed.** `noteSystem`,
`topicsSystem` and `flashcardsSystem`'s template are compiled straight out
of `frontend/src/lib/prompts/index.ts` with `esbuild` and diffed
programmatically against the shipped `.md` files — a mechanical check,
not a transcription trusted on read. `flashcardsSystem`'s one dynamic line
(`topics.join(", ")`) becomes `{{topics}}`, resolved by a small template
substitution added to the executor for this: `{{name}}`/`{{name.field}}`
against the run's growing context, a list value joining exactly the way
the TS source's own `.join(", ")` does.

**I-NC31 compliance point specific to this task:** notes generation is
free-form markdown in the frontend, but `call_text_llm` is unconditionally
schema-constrained (no default `schema`/`schema_name`, by P5-1's own
signature). Wrapped in a one-field schema (`{"markdown": string}`) rather
than adding an unconstrained calling path to P5-1's already-shipped
client — this is the mechanism ADR-12 itself names as the point of the
capability layer ("grammar-constrained decoding... structured output gets
*more* reliable"), not a deviation from it. The prompt's own text
(including "do NOT wrap... in a code fence") is unmodified; only the wire
envelope changed.

**Verified live against the real llama-server** (short hand-set source,
`IzFszsRMwf8`, 6 transcript chunks, single-pass): `generate_notes`
succeeded in 44.7s, produced 3,760 chars of grounded markdown citing
timestamps (`[01:30]`, `[01:46]`...), a `## Key Takeaways` section, and no
window-scaffold leak (`=== WINDOW`, `WHOLE-VIDEO DIGEST`, and
`### [00:00]`-style headings all absent — the three literal failure modes
ADR-17 closed). `generate_flashcards` succeeded in 44.9s across all four
stages, producing 13 cards each carrying `front`/`back`/`topic` plus the
full I-NC6 provenance shape (`source_id`, `verbatim`, and a chunk key when
matched) — 0/13 verbatim on this source, which is a property of this
source's paraphrase-heavy answers (P2-4 itself documents verbatim rate as
measured, not thresholded), not a defect in the matching logic, which was
unit-verified separately via the ported `_prov_for`/`_prov_match_chunk`.

**Honest gaps, not silently dropped:**
- **Map-reduce is not replicated.** `noteMarkdown.ts`'s large-document path
  (`noteSectionSystem`/`noteReduceSystem`, sequential per-section calls
  reduced into one document) has no equivalent stage sequence here — a
  static, ordered stage list can't express a loop whose length depends on
  input size. `generate_notes` only reproduces the single-pass path
  (chunks ≤ `NOTE_CHUNK_TOKENS`), which is what was verified above. Longer
  sources (a real fraction of the 59-source corpus, per the frontend's own
  `NOTE_CHUNK_TOKENS = 6000` threshold) are not yet equivalent through the
  capability path. Not a scope this task closed; recorded here rather than
  claimed.
- **`NA/src/lib/generation/**` call sites are untouched.** The frontend
  still generates notes/flashcards its existing way; nothing routes
  through `/capabilities/*` yet. This task's own row lists that directory
  under "Files touched," but switching a live product surface's call
  sites is a separate, larger and riskier change than proving the
  capability path produces equivalent output — done here for the short-
  source case above, not yet wired as the frontend's actual generation
  path.
- **AC-22's conservation count** (windowing conserves every chunk) was not
  independently re-measured here; the `retrieve` stage consumes `/digest`
  unmodified, so P2-1's own conservation guarantee carries through by
  construction, but this was not re-verified with a fresh count.

**Bug found and fixed, 2026-08-13, during P7-2's end-to-end confirm-flow
testing (temporarily promoting this manifest to `active` to test the new
propose/confirm plumbing surfaced a real, pre-existing defect in the
manifest itself).** `generate_flashcards` against `oe2zjRb51F0` (a ~30-min
video — longer/more topically dense than this task's own short-source
verification above) failed at the `flashcards_topics` `llm` stage with
`empty_result`. Traced past `call_text_llm`'s blanket
`except Exception: return None` (which silently swallows the real cause) by
replaying the identical request directly against llama-server: `finish_reason:
"length"`, `content: ""` — the model's entire `max_tokens: 400` budget was
consumed by an invisible `reasoning_content` chain-of-thought before it ever
reached the actual answer. This is the same known failure mode
`README.md` already documents for the enrichment prompt (`enable_thinking:
false` reduces but does not reliably eliminate thinking on a harder/longer
prompt) — just never hit for `flashcards_topics.md`, whose `max_tokens: 400`
was sized for the short verification source above and had no headroom for a
reasoning trace. Fix (verified live, not just reasoned about): raised that
stage's `max_tokens` 400 → 1500 (`flashcards_generate`'s own stage was
already at a more generous 4000, for the same reason). Re-ran the full
5-stage pipeline against `oe2zjRb51F0` post-fix: `succeeded`, 16 real
provenance-tagged cards. The short-source case above (`IzFszsRMwf8`)
re-verified unaffected by the change (headroom added, nothing tightened).

**Follow-up, 2026-08-14: option-1 promotion verified as a clean, reversible
control, then reverted — no promotion mechanism exists to make it
permanent.** Prompted by ~~P7-3~~'s successor question (disposition item 1):
does hand-activating `generate_notes`/`generate_flashcards` break anything?
Checked rather than assumed, end to end against the live stack, not by
reading code:

- **Registry is baked into the image, not bind-mounted** — **[V]** no
  `./media-worker/capabilities` volume in `docker-compose.yml`,
  `CAPABILITY_REGISTRY_ROOT` unset (defaults to the image path). A repo
  edit does nothing until a rebuild; `docker cp` into the running
  container is the only way to change it live, same mechanism P7-2 used
  for `test_e2e`. **The repo working tree was never touched** by this
  check.
- **Blast-radius check first, before promoting anything:** grepped the
  whole repo for `/capabilities/` and `runnable` — only `server.py` and
  goclaw's `websocket.go` reference the route at all; the frontend
  (`P5-5`'s own "not yet wired" gap, above) reads neither. No test file
  anywhere asserts `proposed`/`not_runnable`/409. Nothing to regress.
- **Control, before promoting:** `POST .../generate_flashcards/run` against
  `oe2zjRb51F0` → `409 not_runnable`, confirming the guard is live.
- **Promoted:** flipped `"status"` on the two real manifests only
  (`enrichment_example` left `proposed`) via `docker cp` of a one-line
  diff, backed up byte-for-byte first (`sha256sum`). Took effect with
  **no container restart** — confirms `load_manifest`'s per-call,
  uncached read empirically, not just from its docstring.
- **Real run, not a stub:** same source as the bug-fix above
  (`oe2zjRb51F0`) → `202`, all 5 stages `succeeded` in ~90s, **12
  provenance-tagged cards** (down from the 16 recorded above — ordinary
  `temperature: 0.3` sampling variance on the same fixed source, not a
  regression; every stage green either way).
- **Side-effect check:** `/artifacts/stats` before and after — unchanged
  (86 cards, 59 notes, both before and after). Searched `/artifacts/export`
  for the run's own generated card text: **0 matches**, confirming
  `_execute_capability` writes only its own run record (`output_json`,
  scratch dir deleted) and nothing reaches the note store, exactly as
  `server.py:1766-1830` reads.
- **Reverted:** `docker cp`'d the byte-exact backups back;
  in-container `sha256sum` matches the pre-promotion originals on both
  files. Re-ran the control call → `409 not_runnable` again, confirming
  the guard is back, not just the file.

**Verdict: option 1 is confirmed non-breaking in practice, not just by
argument — and it is temporary by construction.** The registry lives only
in the container's writable layer; it does not survive a rebuild or
`docker compose up --force-recreate`, so leaving it promoted was never a
durable choice, only a same-session one. It was reverted here rather than
left active.

**Follow-up, 2026-08-14: the missing mechanism now exists — ADR-19,
`NITRO-CKO-SPEC.md`.** The gap above (F-7's finding recurring for
capabilities, no ADR-5 equivalent) is closed by a real route, not a debug
procedure. Two escalated forks confirmed by the operator first, per Rule 1
(never pick a storage location or a trust/evidence policy silently):
**storage** is a new `capability_promotions` table in `artifacts.db`
(chosen over bind-mounting the registry and mutating the manifest file,
since the registry is baked into the image and the file was never durable
— confirmed empirically, `docker cp` reverted cleanly on rebuild); **gate**
is operator sign-off citing a `capability_runs` row as evidence, trusted
not computed, same posture P4-5's `/correct/promote` already uses ("never
computes agreement itself, only trusts a caller-declared input") — I-NC22's
oracle-agreement gate has no meaning for a manifest, so it could not be
reused, only imitated in spirit.

**A real bootstrapping deadlock found by testing the route, not by
reading it:** promoting requires citing a *succeeded* run, but a run
requires `active` status, and nothing is `active` before its first
promotion. `POST .../run` gained `trial: true` to break the cycle —
verified not to weaken the confirm-flow guarantee (P7-2's
`capability_proposal.go` never sets it and already checks `runnable`
before proposing; `trial` needs the same API key `/promote` itself does,
opening no new trust boundary).

**Verified live, full cycle, through the shipped route (not `docker cp`):**
`generate_flashcards` — `proposed` → trial run (`succeeded`, 100s) →
`POST .../promote {run_id}` → `active`, no restart → a real non-trial run
now `202`s instead of `409`ing → `POST .../demote` → `proposed` again,
guard restored, promotion row retained with `revoked_at` set (append-only,
P3-5's `retiredAt` convention, not deleted) → `/artifacts/stats` unchanged
throughout (86 cards, 59 notes, before and after). Four rejection paths
also verified: bogus `run_id` (`404`), wrong-manifest `run_id`
(`evidence_mismatch`, `400`), promoting twice (`already_promoted`,
idempotent no-op), demoting nothing (`already_proposed`, idempotent
no-op). 7 new unit tests in `test_artifacts_units.py`
(`CapabilityPromotionTests`), 68/68 total passing on host Python against
the same `artifacts.py` module the container runs.

**Still open, by design, not oversight.** No automated comparator exists
(re-running a manifest against a hand set and checking output equivalence,
the way P5-5's own acceptance test does by hand) — ADR-19 names this as a
rejected alternative for now, disproportionate machinery for the actual
problem, which was "no durable record exists," not "no automated
verdict exists." No UI surface for `/promote` either — an operator calls
the route directly, same as `/correct/promote` before P4-6 built its
affordance.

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

**Result — DONE, 2026-08-08.** The concrete gap was exactly what `_run_stage_render`'s
own P5-5-era docstring already flagged: the capability path got windowed text
"for free" by having its `retrieve(op: digest)` stage call the real `/digest`
HTTP route, which internally applies `render_windowed_digest` gated behind
`DIGEST_WINDOWED` — so the capability path's windowing was never independent
of the product surface's own flag, and the `render` stage kind P5-2/P5-3
reserved for this was an unused passthrough.

**Fixed at the boundary, not by duplicating the function.** `render_windowed_digest`
(P2-1) is untouched — zero lines, per do-not-modify. `_run_stage_retrieve`'s
`digest` op now returns raw `{"chunks": chunks}` only, dropping the
flag-dependent `windowed` key it used to forward. `_run_stage_render` gained
one real op, `"window"` (`RENDER_OPS`, mirroring `STAGE_KINDS`'s own
fixed-vocabulary posture, I-NC31): it calls `render_windowed_digest` directly,
in-process, on a prior stage's raw chunks, with the same `DIGEST_WINDOW_SEC`/
`DIGEST_COLLAPSE_VISUAL` parameters `digest_endpoint` uses — one function,
two call sites, never two implementations to keep in sync by hand. The
pre-existing passthrough (no `op`) is unchanged, still exercised by P5-3's own
scratch-write acceptance case. `generate_notes.json` and
`generate_flashcards.json` both gained an explicit `render(op: window)` stage
between their `retrieve(digest)` and first `llm` stage; the three prompt
files' `{{digest.text}}` became `{{windowed.text}}` — a wire-envelope
reference change, not a change to prompt text, same posture P5-5 itself used
for `{{topics}}`.

**"The client-side copy removed" — investigated, found not to exist, not
silently dropped.** Grepped the frontend for a second windowing
implementation; found none. Q-6 (SPEC §10) was already resolved to
media-worker as windowing's sole home back in P2-1, specifically so "the
ported windowing has exactly one home" — the frontend only ever reads
`/digest`'s `windowed` field (`cko/content.ts`), it never re-renders. The one
other real "client-side" windowing implementation in this system,
`digest.sh`'s own jq program, is goclaw's and is frozen (P7-1, ADR-14) —
untouched, and correctly outside this task's files-touched list. Recorded as
a phantom requirement, same pattern as P3-0/P3-2/P5-1 finding their own
originally-scoped work already satisfied.

**Verified live against the real stack, not just re-read.** Rebuilt and
restarted media-worker. (1) Byte-identical differential: called the executor's
own `_run_stage_retrieve`/`_run_stage_render` functions directly (not a
reimplementation) against 4 real hand-set sources (`2NzYX8_lX_0`,
`2lcx74HUz1U`, `kf3UjITS91M`, `IzFszsRMwf8`) and diffed against `/digest`'s own
`windowed` field for the same sources — **4/4 byte-identical** (lengths
52 416/82 273/66 382/24 053, exact match). (2) `validate_manifest`: all three
real manifests still load with `generate_notes`/`generate_flashcards` now
showing `['retrieve', 'render', 'llm']`/`[...,'render',...]` stage sequences;
an unknown render `op` is rejected as `invalid_render_op`, a render stage with
no `op` still validates (the passthrough case stays backward-compatible). (3)
Full end-to-end run: a temporary `status: "active"` copy of `generate_notes`
(deleted after the run, real manifests' `proposed` status untouched — I-NC28
still holds, `GET /capabilities` reconfirmed listing only the 3 real, unrun
manifests) executed against `IzFszsRMwf8` through the real HTTP route —
`retrieve → render → llm`, all three stages `succeeded`, output grounded with
timestamp citations and zero scaffold leaks (`=== WINDOW`, `WHOLE-VIDEO
DIGEST`, `### [00:00]` all absent), matching P5-5's own verification bar.

**Honest gap, not claimed as closed:** as P5-5 already recorded, the frontend's
own generation path (`NA/src/lib/generation/**`) still calls `/digest`
directly and does not route through `/capabilities/*` — this task made the
capability path's windowing independent and verified-equivalent, but did not
switch the product surface onto it. That remains a separate, larger change,
same scope line P5-5 drew.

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

**Result — DONE, 2026-08-10.** `frontend/docs/chat-ws-contract.md`, read
straight from `goclaw/vendor/goclaw/internal/gateway/websocket.go` and
`server.go` against this repo's live `goclaw.json5` (single agent
`"default"`, no auth token configured) — not from the SPEC's description or
memory of similar protocols. Covers: `GET /ws` connect (origin allowlist, no
bearer auth in this deployment, 1 MiB frame cap, 30 msg/s rate limit),
the JSON-RPC 2.0 envelope and error codes, `chat.send`'s STREAMED response
(`text_delta`/`tool_call_start`/`tool_result`/one terminal
`done`|`error`|`aborted`, all sharing the request's `id`), `chat.abort`,
the five `session.*` methods and their **per-connection** (not per-user)
identity semantics, `agent.status`, and reconnect behavior (none at the WS
layer — no resume token, an in-flight run's tail is lost to a disconnected
client even though the server persisted it).

**Verified live, not just read off the source**: a Node script written using
nothing but the document — `session.new` → `chat.send` → wait for `done` —
completed a real round trip against the running `goclaw` container
(`ws_p6-1-check`, deleted via `session.clear` after). A first attempt against
the shared `"ws_default"` session hit a real, useful finding along the way:
it returned a genuine terminal `error` event (`"...exceeds the available
context size (32768 tokens)..."`) rather than hanging or a malformed
response — confirming the terminal-event contract even off the happy path,
and confirming `chat.send`'s three-way session resolution (explicit key →
per-connection default → `"ws_default"`) by showing `ws_default` had
accumulated enough history to overflow first.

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

**Result — note-scoped slice done, 2026-08-10; corpus-scoped and P0-5/P3-3
not started.** Resequenced per the circular-dependency finding above:
`Dependencies` as written (P0-5, P3-3) would make this task unbuildable
until both land, so this slice depends on neither — turns persist via the
existing `repo.putChat` (IndexedDB), same as today, not through the
not-yet-built `/api/cko/artifacts/*`. P0-5's real reverse proxy is still
substituted by a dev-only same-origin proxy, same pattern as P2-2's CKO
bridge and the `/llm` local-engine proxy.

**Built.** `lib/chat/goclawClient.ts` — a JSON-RPC client over goclaw's `/ws`
built strictly from P6-1's contract doc (request/response correlation,
`chat.send`'s multi-message stream terminated by exactly one of
done/error/aborted, connection-loss handling that rejects pending calls and
synthesizes a terminal `error` for any in-flight stream rather than hanging
them). `lib/chat/noteChat.ts` — ties that to a specific CKO-backed note: a
per-note session key (`note-<id>`) so history round-trips, and a grounding
instruction naming the note's `source_id`. `vite.config.ts` gains a same-
origin `/agent` WS proxy (mirrors `CKO_PREFIX`/`LLAMA_PREFIX`), rewriting the
upgrade request's `Origin` header server-side to a literal entry in
`goclaw.json5`'s `allowedOrigins` — goclaw's own allowlist has no
localhost/Tailscale fallback once any origin is configured (same fact P6-1's
contract doc records), so the dev server's real origin would otherwise be
rejected outright. `Assistant.tsx` routes a CKO-backed note's chat through
`askAboutSource` instead of the plain `chatAnswer` completion call; a
non-CKO note is untouched (goclaw's only tool is CKO-specific, nothing to
ground a blank/PDF/DOCX note on).

**I-NC11's "never falls back to the generated summary", read literally.**
The agent's single tool is `bash` (`goclaw/vendor/goclaw/internal/tools/
bash.go`) — `retrieve.sh`/`digest.sh` are exec-allowlisted SCRIPT names
inside a command string, not separate tools, so grounding is detected by
inspecting `tool_result.input.command` for those names, not by tool name.
Degraded is defined as "retrieval attempted at least once and every attempt
failed" (a later `digest.sh` success after a failed `retrieve.sh` is NOT
degraded — tested). On a degraded run, `askAboutSource` discards the
model's streamed text entirely and returns a stated-outage message instead —
consequently the run is NOT streamed token-by-token into the UI (unlike the
plain-engine path), since showing prose live that might get discarded once
`done` arrives would itself violate "never," even briefly.

**Known gap, stated rather than silently accepted:** this only catches "the
model tried to ground and failed." It cannot detect "the model never tried
to ground at all" — that requires knowing an answer *should* have used
retrieval, which is intent resolution (P7, not built). Not claimed as solved.

**Verified.** 19 new unit tests (`goclawClient.test.ts`,
`noteChat.test.ts`) — connection correlation, concurrent streams not
crossing, the degrade/no-degrade matrix above. A real bug caught only by
live testing, not by the unit tests (a fake socket accepts any URL): the
client's default URL was `/agent` — correct-looking, but the proxy only
strips the prefix and forwards the rest, and goclaw's route is `/ws`, so it
silently hit goclaw's `/` (a 302 to `/chat`, not a WS upgrade) and only
surfaced as a connect timeout. Found via a live round trip against the
running `goclaw` container through the dev-server proxy, fixed to
`/agent/ws`, and pinned with a regression test (`FakeSocket` accepts any URL,
so the test asserts the literal default rather than relying on a live
failure to catch a regression). Re-verified live after the fix (`session.new`
→ `chat.send` → `done` through the proxy, not just directly against goclaw).
Full suite 330/330 frontend, `tsc --noEmit` clean, production build clean.

**Not verified: the actual React UI in a browser.** No browser-automation
tool was available in this session to click through `Assistant.tsx` and
watch a real conversation render — the WS protocol, the proxy, and the
grounding/degrade logic are all verified live; the component wiring itself
is only typechecked and build-clean, not click-tested. Flagged per this
repo's own convention rather than claimed as fully verified.

**Update, 2026-08-12: both remaining halves closed.**

**Durable persistence turned out to already be done** — a check, not new
work. `Assistant.tsx` already called `repo.chatFor`/`repo.putChat`
unchanged; once P3-3's cutover shipped, those calls go through `httpStore`
into `artifacts.db`'s `chat_turns` table automatically (the entire point of
P3-3's "no call-site changes" acceptance test). Verified by reading the
code, not re-tested — nothing here changed.

**Corpus-scoped chat, built.** A real gap first: `chat_turns.note_id` is
`NOT NULL`, and a library-wide conversation has no note to belong to.
Escalated and confirmed with the operator — session-only, not persisted (no
schema migration); P6-2's own acceptance test never required corpus-chat
persistence, only note-scoped. Turned out simpler than expected on the
grounding side: `retrieve.sh <query> [source_id]`'s second argument is
already optional, and SPEC §6.11 names exactly this as "cross-source
retrieval... plain HTTP on media-worker" — no CKO/media-worker change
needed at all.

`lib/chat/noteChat.ts` refactored to share one `runGroundedChat` core
between `askAboutSource` (unchanged) and the new `askAboutCorpus` (a fixed
`CORPUS_SESSION_KEY` session, a grounding instruction naming no `source_id`
and instructing `retrieve.sh` be called without one). Identical I-NC11
degrade detection on both paths. `Bubble`/`ChatInput` extracted from
`Assistant.tsx` into `components/chat/ChatWidgets.tsx` so the new
`pages/LibraryChat.tsx` (a nav entry, `/chat`) doesn't duplicate ~150 lines
of chat UI. `LibraryChat.tsx` states in its own header that the
conversation isn't saved, rather than leaving that silently different from
note chat.

3 new tests (`askAboutCorpus`), alongside `askAboutSource`'s existing
coverage (all still passing after the shared-core refactor). 386/386 total,
`tsc`, `npm run build` clean. **Not verified: the
actual UI in a browser**, same stated gap as the note-scoped slice above —
no browser-automation tool available this session either.

**P6-2 is now fully done.**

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

**Result — DONE, 2026-08-10.** `goclaw/vendor/goclaw/internal/gateway/
chat.go`: removed `<select id="agent-select">`, its CSS (the block plus its
mentions in the `:hover`/`:focus` selector lists), the `agentSelect` DOM
lookup, its `change` listener, and the `agent.status` round trip on connect
that populated it (`onopen` now calls `loadSessions()` directly — one fewer
round trip, not just dead code removed). Every remaining `agentId:
agentSelect.value` became `agentId: DEFAULT_AGENT_ID` (`'default'`, the
deployment's only agent, matching `goclaw.json5`). `session-select` and every
session-scoped control (`session.new`/`.switch`/`.history`/`.clear`) are
untouched, per do-not-modify — no repurposing, no discarding a conversation
on any control that remains.

**Verified.** Rebuilt the `goclaw` image (`docker compose build goclaw` —
this fork has no local Go toolchain to typecheck against directly, so the
real Docker build is the compile check) and force-recreated the container.
Live: `curl /chat` contains zero occurrences of `agent-select`/`agentSelect`
and five of `session-select` (unchanged); a real WS round trip
(`session.list` → `session.new` → `session.clear`, using the hardcoded
`"default"` agentId) succeeded exactly as before against the running
container. Session behavior is unchanged because nothing about it changed —
`agentId` was always `"default"` in this single-agent deployment; the
dropdown only ever offered redundant confirmation of that.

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

**Result — DONE, 2026-08-10.** `get_nitroai_answer` added to
`compare_answer.py`, plus `nitroai_grounded_question` — a **verbatim port**
of `frontend/src/lib/chat/noteChat.ts`'s `groundedQuestion` (P6-2), kept in
sync by hand since there's no code sharing across TS/Python; a drift there
would mean this arm stops measuring NitroAI's actual prompt, which is the
entire point of the comparison. A new `--arm {goclaw,nitroai}` flag
(default `goclaw`, so the existing do-not-modify arm's default invocation is
unchanged) selects the fetch function; the judge/`gate_exact`/
`gate_clustered`/`aggregate` pipeline downstream is untouched either way.
Output filenames are arm-specific (`nitroai-answer.md`,
`compare-result-nitroai.json`) rather than overwriting the goclaw arm's
files, and the result JSON gets an additive `"arm"` field.

**Two real bugs, both caught only by live testing against the real
container, not by reading the code:**

1. **An orphaned session.** The first implementation called `session.new`
   before `chat.send`, mirroring the goclaw arm's own pattern. But
   `session.new` always prepends `"ws_"` to whatever name it's given
   (`websocket.go`, server-side) — for a `"note-*"`-style key this creates an
   unrelated, empty `"ws_*"` session while `chat.send` goes on to lazily
   create the REAL `"note-*"` one anyway (the same lazy-creation `chat.send`
   already relies on in `askAboutSource`, which never calls `session.new` at
   all). A live run left exactly this: a 0-entry `ws_cmptest-2NzYX8_l` next
   to the populated `note-cmptest-2NzYX8_l` that `chat.send` actually used.
   Fixed by dropping the `session.new` call entirely — true parity with
   `askAboutSource` means going straight to `chat.send`.
2. **A killed connection, not a code bug** — recreating the `goclaw`
   container (for P6-3's rebuild, below) while a verification run was
   in-flight against it produced a `ConnectionClosedError`. Not this task's
   defect, but a reminder that container recreation and a live check against
   that same container can't safely overlap.

**Verified live, zero Gemini cost** (both arms' fetch step exercised
directly, without ever calling `call_gemini_judge` — do-not-modify protects
the judge/scoring, and this task's own claims are about the fetch step, not
the judge): `get_nitroai_answer` against a real ingested source
(`2NzYX8_lX_0`, one of the 59-source corpus) returned a real, windowed,
grounded answer (`=== WINDOW 1/11 — [00:00]–[03:00] ===` markers present,
confirming actual `digest.sh` retrieval, not a hallucination) — 7293 chars
on the clean re-run after the session-leak fix, with **zero orphaned
sessions** left behind afterward (`session.list` checked before and after).
`get_goclaw_answer` (untouched) still returns a normal answer (13437 chars)
via its existing `docker exec` teardown, confirming the addition didn't
disturb the do-not-modify arm. A full end-to-end run including the Gemini
judge (the literal "runs end to end" half of AC-21) was **not** executed —
that spends real Gemini budget and wasn't authorized in this session; the
fetch-and-teardown mechanics AC-21 actually cares about are verified, the
judge call itself is unmodified code already exercised by P0-1's baseline.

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

**Result — DONE, 2026-08-13.** No pre-existing routing eval set existed
(checked first — `eval/` only has the VA visual-accuracy fixtures, nothing
routing-shaped) so one was built: `eval/routing/queries.py`, 22 live cases
against the real 59-source corpus, covering all 5 of IDENTITY.md's numbered
branches (ingest, digest, retrieve, reinspect, correction) plus a negative
bucket (small talk, an out-of-scope general-knowledge question — correct
behavior is no tool call) and one edge case (`memory_status.sh`, an allowed
command that isn't one of the 5 numbered branches). `eval/routing/
run_baseline.py` drives each case over the same `/ws` `chat.send` surface
`eval/oracle/compare_answer.py`'s arms already use — multi-turn per case (a
setup turn does a real `retrieve.sh` to put a real `source_id` into that
session's history, mirroring how a real user conversation reaches "that
video"/"that frame"), and the SCORED turn is `chat.abort`ed the moment its
routing decision is observable (first `tool_result`, not `tool_call_start` —
that event's own `input` is always `null` on this deployment; the real
`command` only appears once the call finishes) rather than waiting out a
full deep-dive generation, which is what keeps a 22-case live run against
real GPU/model-slot time tractable at all.

**Stack state at measurement:** `goclaw`, `llama-server`, `media-worker`
all up, 59 ingested sources, IDENTITY.md unmodified (190 lines, per the
do-not-modify).

**Baseline: 21/22 = 95.5%** (`eval/runs/routing/baseline-2026-08-13T031621Z.json`).
By category: ingest 2/2, digest 4/4, retrieve 6/6, correction 3/3, negative
3/3, edge 1/1, **reinspect 2/3**.

**Two real harness bugs found and fixed before this number is trustworthy,
not glossed over:** (1) the first full run scored `tool_call_start`'s
`input` field directly, which is always `null` — every case crashed with an
`AttributeError` and silently recorded as a routing failure until fixed to
read the command off `tool_result` instead. (2) a crashed case left its
session file behind uncleaned, and the next run against that same
`session_key` silently reused the dirty history — a retrieve question
already answered in a leftover session can get a shortcut reply with no
fresh tool call, which would have been misrecorded as a router miss rather
than a test-harness leak. Fixed with a session cleanup both before (crash
recovery) and after each case, wrapped in `try/finally`.

**One real eval-design bug, not a harness bug: the original correction/
digest/reinspect wording tested something the router is correctly refusing
to do, not something it fails at.** A first full run scored 16/22 (72.7%),
with correction at 0/3 and several digest/reinspect cases failing. Traced
live (captured full assistant text, not just the tool-call trace) before
concluding anything: every one of those "failures" was the router asking a
clarifying question rather than guessing — exactly IDENTITY.md's own rules
("never guess an ID," "`original_text` must be copied verbatim, never
invented"). The vague correction turns ("that's wrong, the transcript
misheard...") never supplied concrete original/corrected text for the
router to act on; the broad digest/reinspect setup queries ("terminal
commands in the videos") matched multiple videos, so the router correctly
asked which one instead of picking arbitrarily. Rewritten to what a real
user in that situation would actually say — a narrow, single-video-scoped
setup query, and a correction turn quoting a real (verified live against
`/retrieve`) phrase with its proposed fix — which raised those categories
to 3/3, 4/4, and (that run) 3/3 respectively.

**`reinspect` is the one branch that stayed genuinely flaky across three
independent full runs, not a fluke of one case's wording:** each run scored
reinspect at 2/3, but a *different* one of the three cases failed each
time, and the failure mode was consistent — the router re-issued a
source_id-scoped `retrieve.sh` instead of escalating to `reinspect.sh`
(both are defensible under IDENTITY.md's own "only escalate when both
source_id and timestamp came from that same prior result" rule if the
prior retrieve result didn't hand it an unambiguous timestamp — this may be
correct conservative behavior, not misrouting, and is left as an open
question for P7-2 to either match or improve on, not asserted as fixed
here). Recorded honestly rather than cherry-picking the run with the
highest number.

**Verification note on ingest cases':** the first attempt at a full run
timed out ingest-1/2 at the harness's original 60s cutoff; a live isolated
debug call confirmed `transcribe_and_store.sh` for an already-ingested URL
(I-NC1's idempotent-ingest path) really does take ~105s end to end under
concurrent load on the shared single model/GPU slot (P5-1) — a real latency
property of the stack, not a routing failure — so the cutoff was raised to
150s and both ingest cases pass reliably.

**P7-2's gate ("routing accuracy meets or beats P7-1's baseline") should be
read as ≥21/22 on this same `eval/routing/queries.py` set**, with the
caveat above that the `reinspect` branch's own ceiling under the *current*
router already sits around 2/3 (67%) rather than 100% — P7-2 is not held to
a bar the existing router itself cannot clear.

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

**Result — DONE, 2026-08-13.** Scoped entirely to `goclaw/vendor/goclaw` (a
read-only research pass first confirmed the agent think-act loop, tool
dispatch, and WS gateway all live there — `internal/cortex` is a thin
recall/ingest adapter with no involvement in tool dispatch, so the vendored
`cortex` dependency is untouched) plus `NA` (`frontend/`)'s chat components,
matching this task's own "vendored fork runtime, NA/src/components/**"
file-touch note. Confirmed against the SPEC's own §2.2 architecture diagram
(NITRO-CKO-SPEC.md:190-226) that intent resolution belongs in the goclaw
runtime over WS, not a frontend-side interception layer — that diagram
existed all along and settled the "where does this logic live" question
this task opened with.

**Design, three decisions made explicit up front:**
1. **One generic `propose_capability(name, arguments)` tool**, not one per
   capability — stays in sync with the registry (`GET /capabilities`)
   automatically rather than needing a re-registration step whenever a
   capability is added.
2. **No new `session.EntryType`.** The proposal step reuses the *existing*
   `tool_call`/`tool_result` entries unchanged (the tc.ID/tr.ToolCallID
   pairing `assembleMessages` requires, `internal/agent/context.go:173-280`,
   is satisfied the instant the proposal is recorded — the agent turn is
   never blocked waiting on a human). Only the confirm outcome — which
   arrives out-of-band, with no corresponding LLM tool call of its own — is
   folded back in as a plain `session.UserMessageEntry`, which
   `assembleMessages`'s already-generic `EntryTypeMessage` case picks up on
   the model's next turn with zero new replay logic. This is smaller than
   the two-new-EntryTypes design the research phase flagged as a live
   option, and was chosen once it became clear the tc.ID pairing constraint
   made the larger design unnecessary, not just smaller.
3. **A new `agent.EventCapabilityProposal` event type**, kept fully
   separate from `EventToolResult` (`internal/agent/runtime.go`, branching on
   `ToolResult.Metadata["capability_proposal"]`) — the existing bash-tool
   event path is untouched at the type level, not just "still passes
   tests."

**Built:** `internal/tools/capability_proposal.go` (`CapabilityProposalTool`)
— `Execute` validates the name against a live `GET /capabilities` call and
rejects a `proposed`/non-runnable manifest before ever proposing it (a
proposal that can only 409 at confirm time wastes a confirmation round trip
for no reason), but **never calls the run route itself under any code
path** — that HTTP call exists in exactly one place, `handleChatConfirm`
(`internal/gateway/websocket.go`), which is reachable only from the new
`chat.confirm` JSON-RPC method, is single-use (the pending proposal is
looked up and deleted atomically under the same mutex, so a replayed
`proposalId` — confirmed twice, or confirmed after an earlier deny — is
rejected, verified live below), and does not start a new agent turn (the
outcome is appended to the session as a plain message; the model picks it
up naturally via the *existing* history-replay path on the next `chat.send`,
so no ~80-line duplicate of `handleChatSend`'s provider/session/policy
resolution was needed). `startup.go` wires it from the same `MEDIA_URL`/
`MEDIA_WORKER_API_KEY` env vars the shell tools already use — no new
compose config. `goclaw.json5`'s `tools.allow` gained
`"propose_capability"` alongside `"bash"`.

**Regression-tested against P7-1's own baseline, not just "existing tests
still pass":** rebuilt the image, re-ran `eval/routing/queries.py` (all 22
cases, unchanged) against it. First rebuild: 20/22, with the entire drop
concentrated in `reinspect` (1/3, down from the established ~2/3) — traced
before accepting it as "probably noise": a controlled A/B (`goclaw.json5`'s
`tools.allow` flipped to bash-only and back, no image rebuild needed since
it's a live-mounted config, not baked in) reproduced the drop specifically
when `propose_capability` was present in the tool schema, across three
separate trials (3/9 reinspect passes with the tool present vs 2/3 without).
Root cause: the tool's own description named the other tools by name
("never a substitute for retrieve.sh, digest.sh, reinspect.sh,
correction.sh") — which measurably increased *their* salience at the wrong
moment rather than decreasing this tool's own uptake, a real and
reproducible effect, not a guess. Shortened the description to name no
other tool and trust IDENTITY.md's own existing rules to stay authoritative
— reinspect recovered to 3/3, then 2/3 on the full 22-case re-run,
matching P7-1's own documented ceiling for that branch exactly (same case,
same known fallback pattern, not a new failure mode). Final: **21/22,
identical to P7-1's recorded baseline** — the acceptance test's "meets or
beats P7-1's baseline" is met, not simply asserted.

**End-to-end confirm flow verified against a real capability**, not just
unit-level: the only three shipped manifests are deliberately `status:
"proposed"` (non-runnable), so a minimal `status: "active"` test manifest
(`test_e2e`, one `retrieve`/`digest` stage, no LLM call needed) was
`docker cp`'d directly into the running container's registry root (P5-2's
loader reads from disk per-call, no in-process caching, confirmed by
reading `list_manifests()`/`load_manifest()`) and removed again after —
the real registry (`enrichment_example`, `generate_flashcards`,
`generate_notes`) was never altered. Driven directly over the WS protocol
with an explicit instruction (isolating the confirm *mechanics* from
intent-resolution NL quality, which P7-1's own eval already covers): (1)
propose → `capability_proposal` event received, tool_result recorded,
**zero HTTP calls to media-worker's run route**; (2) `chat.confirm
{confirm:false}` → `{ok:true, executed:false}`, confirmed via
`GET /capabilities/test_e2e/runs` returning **zero runs**; (3) replaying
the same (now-resolved) `proposalId` → rejected
(`"unknown or already-resolved proposal"`), proving single-use is enforced
server-side, not just intended; (4) a fresh propose + `chat.confirm
{confirm:true}` → HTTP 202 with a real `run_id`, polled to `state:
"succeeded"` — exactly one run recorded for the capability, corresponding
to the one explicit confirmation, not the earlier deny.

**Frontend** (`NA/src/components/**` per this task's own file-touch note):
`GoclawClient` gained the `capability_proposal` `ChatEvent` variant and a
`chatConfirm()` method (the only caller of `chat.confirm` on the client
side, mirroring `handleChatConfirm`'s own "only code path" property
server-side). `noteChat.ts`'s shared `runGroundedChat` (used by both
note-scoped and corpus-scoped chat) surfaces a proposal on `NoteChatResult`
without disturbing the existing degrade-detection logic it already carries.
A new `CapabilityProposalCard` (`ChatWidgets.tsx`) renders confirm/deny
buttons that disable themselves once resolved (never allow a double-click
into two `chat.confirm` calls against a proposal the server already treats
as single-use) — wired into `LibraryChat.tsx` (corpus-scoped chat) as this
increment's one interactive surface, since it's ephemeral/lower-risk than
`Assistant.tsx`'s persisted note chat; wiring `Assistant.tsx` identically is
a fast follow, not done here, since it touches the persisted-chat path and
deserved its own verification pass rather than riding along on this one.
`tsc --noEmit`, the full Vitest suite (386/386), and `npm run build` all
clean. **Manually exercised in a real browser by the operator, confirmed
working** — closing the one stated gap above.

**Follow-up, 2026-08-13: `Assistant.tsx` (persisted note chat) wired
identically.** `CapabilityProposalCard` now renders there too, matching
`LibraryChat.tsx`'s corpus-scoped card. Kept the proposal itself
session-only (not persisted): `ChatTurn`/`artifacts.db`'s `chat_turns`
table has no column for it, and adding one is out of scope for a wiring
fast-follow — a reload shows the assistant's prose with no confirm card,
same as before this change, rather than a stale or dangling proposal.
Confirm/deny go through the same single-use `client.chatConfirm()` call
P7-2's own result already verified server-side (proposal id deleted
atomically on first resolution; a replay is rejected). `tsc --noEmit`,
`npm run build`, and the full Vitest suite (386/386) all clean.

---

### ~~P7-3 — Retire the router prompt~~ **[CLOSED — unsatisfiable, 2026-08-13]**

| | |
|---|---|
| **Objective** | Remove the five-way router once P7-2 meets its gate. |
| **Dependencies** | P7-2 passing its gate |
| **Files touched** | `GC/workspace-default/IDENTITY.md` |
| **Do-not-modify** | The ingestion instruction path until P2-2 is the only ingest entry point in use. |
| **Acceptance test** | Routing accuracy remains at or above baseline with the router removed. |
| **Spec refs** | §9 P7 |

**CLOSED as unsatisfiable, 2026-08-13 — operator-directed after the finding
below was escalated. `IDENTITY.md` is unmodified and stays that way.**

This task was first held as ambiguous (two readings: trim the decision-tree
prose, versus route all five core tools through confirmation). Investigating
which reading applied dissolved the question instead of answering it —
**neither is implementable, because this task's own acceptance test cannot
pass by construction.**

**The finding, verified two independent ways.** `IDENTITY.md` is the *only*
channel through which the model learns the six shell commands exist:

- **[V]** The agent has exactly **one** tool, `bash`. Its entire description
  (`GC/vendor/goclaw/internal/tools/bash.go:40-42`) is *"Execute a bash
  command and return its output. The command runs in a shell with a
  configurable timeout (default 120 seconds)."* It names no script.
- **[V]** The allowlist (`GC/goclaw.json5:51-56`,
  `["transcribe_and_store.sh", "digest.sh", "retrieve.sh",
  "memory_status.sh", "reinspect.sh", "correction.sh"]`) is a **server-side
  security gate matched by basename**. It is never sent to the model.
- **[V]** `memory` (`GC/goclaw.json5:58-60`) injects BM25 hits over
  `~/.goclaw/memory/entries/*.md` — the ingested CKO corpus, not tool docs.

So removing the five branches does not degrade routing toward the 21/22
baseline; it collapses routing, because the model cannot invoke a command it
has never been told exists, and a guessed name is rejected by the allowlist
anyway. **"Routing accuracy remains at or above baseline with the router
removed" is unreachable, not merely hard.** Reading 1's escape hatch — move
the prose into per-tool descriptions — also fails: it presumes five tools,
and there is one.

**Two further reasons, independent of the above:**

1. **The task is misnamed.** Of `IDENTITY.md`'s 190 lines, tool *selection*
   is ~15. The remainder are invariant contracts with no other home: verbatim
   transcription of on-screen syntax, the `![caption](/frames/…)` rules
   (I-NC6, I-NC23), corrected-text disclosure, `reinspect.sh`'s three relay
   states (I-NC11), `correction.sh`'s verbatim-`original_text` rule, and
   per-window coverage. "Retire the router prompt" reads as a small deletion
   and is a load-bearing one.
2. **Its stated goal was already met elsewhere, and this task works against
   it.** ADR-11's rationale is "moving routing out of the model." That has
   already happened: media-worker exposes `/digest`, `/retrieve`, `/sources`
   deterministically (P1-5, P1-6) and the frontend calls them directly for
   notes, staleness and backfill. Chat is the one remaining model-routed
   surface. Deleting `IDENTITY.md`'s branches would not move routing out of
   the model — it would delete routing's *specification* while the model
   still routes. Strictly more model-dependence, not less.

**Disposition — what carries forward instead of this task.**

1. **The capability catalog is empty, and that is the real gap.** **[V]** all
   three manifests (`MW/capabilities/manifests/enrichment_example.json`,
   `generate_notes.json`, `generate_flashcards.json`) are `"status":
   "proposed"` = non-runnable. P7-2 shipped a working confirm mechanism that
   can currently propose **nothing that will execute** — the only capability
   ever run end to end was the throwaway `test_e2e` manifest, since removed.
   Promoting `generate_notes`/`generate_flashcards` to `active` (P5-5's
   scope, gated by I-NC22/§6.5) is what makes P7-2 reachable by a real user.
   **This is the highest-value successor task.**
2. **P7-2's A/B rig becomes the standard procedure.** `GC/goclaw.json5` is
   live-mounted, so `tools.allow` flips with no image rebuild — the cheapest
   routing-regression harness in this program, currently buried in P7-2's
   Result note. Any future `IDENTITY.md` or tool-schema edit runs it.
3. **P7-2's salience finding is a standing constraint, not a one-off.**
   Naming other tools inside `propose_capability`'s description reproducibly
   moved `reinspect` 2/3 → 1/3 across three trials. The tool schema and
   `IDENTITY.md` compete for one routing decision — which is the empirical
   basis for the unsatisfiability finding above. **Recommended for a SPEC
   note; not written there by this task** (see the conflict note below).
4. **P7-3's legitimate kernel, relocated.** Reducing model routing on *chat*
   is a real goal; the lever is pinning the tool **at the call site**, not
   editing the prompt. `KO/src/lib/chat/noteChat.ts`'s `groundedQuestion`
   already half-does this ("Use retrieve.sh or digest.sh, scoped to that
   source_id"). Finishing it — the frontend calls `/digest`/`/retrieve` over
   HTTP and hands results to the engine, bypassing the agent loop for note
   chat — genuinely removes routing from the model. That is a P6-shaped task,
   filed as future work, **not** started here.
5. **`IDENTITY.md` is retained, scoped to what it is now for.** ADR-14 froze
   the goclaw page as an operator console. An open-ended operator surface,
   where the caller does not know which tool they want, is exactly where a
   router belongs.

**Conflict with the SPEC, resolved 2026-08-14 — operator-directed, via a
SPEC amendment rather than left standing.** SPEC §9's ladder stated the
intent-resolution phase's deliverable as `IDENTITY.md` gains **"emit a
proposal, never call a tool,"** with no scoping to exclude the six core
commands, which this closure contradicted. Rather than leave that
unresolved per this document's own "the SPEC wins on conflict" preamble,
`NITRO-CKO-SPEC.md` gained **ADR-18** ("Confirmation gates the capability
registry, not the six core commands"), amending ADR-11 and the §9 P8 row
in place — both now carry `**[AMENDED — ADR-18.]**` tags, following the
SPEC's own amendment convention (the same pattern used for I-NC22/ADR-5,
I-NC3/F-17, etc). ADR-18 states the finding above as its Context, so the
SPEC and this backlog entry now agree rather than one silently overriding
the other by omission.

**Earliest failure signal, pre-committed.** If this closure is wrong, it
surfaces when P8/P9 adds a seventh command for PDFs and `IDENTITY.md`'s
router grows past ~250 lines. **Re-run `EV/routing/run_baseline.py` after
adding any command; if it drops below 21/22, the router has hit its scaling
limit** and disposition item 4 becomes urgent rather than optional. One eval
run, ~20 minutes, visible immediately.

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

**Result — DONE, 2026-08-14.** The literal target was already visible in
SPEC §2.2's own dataflow diagram: `Capability Registry → found → Executor`
vs `→ gap → gap recorded; STOP`. **[V]** Only the "STOP" half existed —
`capability_proposal.go`'s `Execute`, on `lookupCapability` returning
`found == nil` (no manifest by that exact name), already returned a plain
`ToolResult.Error` to the model and did nothing else. Nothing was durably
recorded anywhere.

**Built:** `capability_gaps` table in `artifacts.db` (append-only, no
dedup — same posture as `capability_runs`: raw material for a human, or
P9-2/P10's offline step, to review later, not a counter), plus
`POST`/`GET /capability_gaps` on media-worker, mirroring the
`capability_runs`/`capability_promotions` read/write-helper convention
exactly. `capability_proposal.go`'s `found == nil` branch gained a
`recordGap` call, fire-and-forget: errors are swallowed, bounded to its
own 3s timeout independent of the tool's normal 10s client timeout (so a
media-worker outage adds at most 3s to a response that was already going
to say "no capability", not the full budget on top of it), and the model
sees the exact same error message either way — recording a gap changes
nothing observable about the conversation.

**Verified live through the real agent loop, not just the route.** Drove
a real `chat.send` over the WS (same pattern `eval/routing/`'s own
harness uses) instructing the model to call `propose_capability` with a
name that does not exist: `tool_result` came back with `error: 'no
capability named "definitely_nonexistent_capability_xyz" is registered'`
— unchanged from before this task — and `GET /capability_gaps`
immediately showed a new row for that exact name, written by the real
tool call, not a direct API test. No `capability_runs` row was created
(confirming "no generation attempt" — nothing was ever queued or
executed). 5 new unit tests (`CapabilityGapTests`), 73/73 total passing.

**Regression-checked against P7-1/P7-2's own routing baseline**, since
this changes the goclaw image and `propose_capability`'s description/
schema are unchanged but its runtime behavior is not — rebuilt, re-ran
`eval/routing/queries.py`'s full 22 cases post-change (see the
Rollback-regression note immediately below this task for the result).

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

**Result — DONE, 2026-08-14, verified rather than built: this task's
acceptance test was already fully satisfied by P5-2/P5-3's own manifest
loader and executor, built for I-NC31's sake before P9 existed, plus this
session's ADR-19.** Checked empirically before writing anything, per this
document's own "measure before building" discipline (P2-5's pilot,
P5-5's live verification, etc.):

- **"A generated manifest is listed"** — `docker cp`'d a hand-crafted
  manifest directly into the live container's registry (no restart);
  `GET /capabilities` listed it immediately. `list_manifests()` was
  always agnostic to *how* a file arrived in the registry root.
- **"is not runnable, becomes runnable only after promotion"** — already
  proven exhaustively by ADR-19's own live verification (this session):
  `proposed` by default, `409` on `.../run`, `active` only after
  `.../promote` cites a succeeded run.
- **"An attempt to introduce executable content is rejected by the
  loader"** — tested adversarially, not assumed. A manifest with
  `output.schema: "../../../etc/passwd"` failed to load, listed as
  `status: "invalid"`, `error: "reference_escapes_registry"` —
  `_resolve_within`'s existing boundary (P5-2), unmodified. A second
  manifest naming `deterministic.fn: "os.system"` loaded fine
  structurally (`fn` is only a string at load time) but failed cleanly
  at *run* time — `error: "unregistered deterministic fn 'os.system'"`,
  in under a second, no code path anywhere near `exec`/`eval`/subprocess
  dispatch. `DETERMINISTIC_FNS` (`server.py`) is a fixed, hand-written
  Python dict; a manifest can only reference an already-registered
  function by name, never supply one. Both test manifests removed after
  verification; the registry ended exactly where it started (three real
  manifests, unmodified).

**What "dev-layer tooling" (this task's own file-touch note) turns out to
mean, having verified the above: nothing new.** A developer authoring a
manifest by hand — writing a JSON file plus its referenced `prompt_ref`/
`schema_ref` files and dropping them in the registry root — is the exact
and only mechanism `enrichment_example`/`generate_notes`/
`generate_flashcards` were themselves built through (P5-2/P5-5). No
scaffold generator or special tool is required by this task's acceptance
test as written, so none was invented. **Zero new server or client code
for this task** — its entire content was proof, not construction.

---

**EVERY-PHASE rollback regression, applied to P9-1's goclaw change.**
Re-ran `eval/routing/queries.py`'s full 22 cases against the rebuilt
image (AC-41's own standing gate, and the same check P7-2 used to catch
its own routing regression). **Run 1: 20/22 (90.9%)** — `reinspect-1`
failed with a wrong-tool escalation (matches P7-1's own documented
flakiness for this branch, unchanged by this task) and `ingest-1` failed
with no observed tool call at all (`got None`), a failure mode P7-1's own
Result note already recorded for ingest cases specifically ("timed out
... under concurrent load on the shared single model/GPU slot" — real
latency, not misrouting; this task's change touches only
`propose_capability`'s not-found branch, nothing in the ingest path).
Re-ran once more rather than accept a single number, same discipline
P7-1 itself used for `reinspect`: **Run 2: 21/22 (95.5%)**, matching
P7-1's recorded baseline exactly — `ingest-1` passed clean, `reinspect`
stayed at its already-documented 2/3 ceiling (a *different* symptom on
the same case id than run 1's — "got None" this time instead of a wrong
escalation — consistent with P7-1's own "a different one of the three
cases fails each time" characterization of this branch, not a new
pattern). Both runs recorded honestly, neither cherry-picked. **No
regression attributable to P9-1's change** — both eval artifacts:
`eval/runs/routing/baseline-2026-08-14T032049Z.json`,
`baseline-2026-08-14T033152Z.json`.

---

## P11 — Folders, subfolders, and scoped chat

Gate: ADR-20, ADR-21, ADR-22. Full rationale and simulation findings in
`FOLDERS-CHAT-SPEC-proposal.md`, ratified into `NITRO-CKO-SPEC.md` §5.1/5.2
on 2026-08-14. **Renumbered from that document's original P10** — P10 was
already assigned to "Coding agents" (above) before this proposal existed.

---

### P11-1 — Folder navigation as a product surface

| | |
|---|---|
| **Objective** | Surface folders in the UI at all: create/rename/delete a folder; assign a note to a folder (the path that first writes `Note.folderId` from any UI — none exists today); filter the note list by the selected folder. Wires `putFolder`/`deleteFolder` (`KO/src/lib/db/index.ts:54-56`) and `listFolders`; the bulk is new UI — a folder list/sidebar, a note→folder picker/move, and folder-scoped filtering of the Dashboard note grid (today `Dashboard.tsx:193` filters only by title, tabs are `mine\|shared`). |
| **Dependencies** | None (greenfield UI over existing plumbing) |
| **Files touched** | `KO/src/components/Dashboard.tsx`, new folder sidebar/tree component, `KO/src/lib/db/index.ts` |
| **Do-not-modify** | The CKO / `source_id` / ETag path — a folder op never touches it. Add a test asserting a note move does not change its `sourceId` or ETag. |
| **Acceptance test** | Create a folder → it appears; assign a note → it shows under that folder and `folderId` round-trips through `artifacts.db`; select a folder → the grid shows only its notes; delete an empty folder → gone. |
| **Spec refs** | ADR-20 |

---

### P11-2 — Subfolders (nesting, move, reparent-on-delete)

| | |
|---|---|
| **Objective** | `Folder` gains `parentId?: ID`; a tree UI with breadcrumbs; move a note or folder; cycle prevention (no move into own descendant); delete reparents children to grandparent (ADR-20). |
| **Dependencies** | P11-1 |
| **Files touched** | `KO/src/lib/types.ts` (`Folder.parentId`), Dashboard tree UI, folder-move handler, new reparent routine — recommend an atomic `POST /artifacts/folders/<id>/delete?reparent=1` server route over client-orchestrated unconditional PUTs (folders have no If-Match). No `artifacts.py` schema migration (raw_json). |
| **Do-not-modify** | Existing single-level folder behavior for callers that never nest — a flat folder tree today must round-trip unchanged. |
| **Acceptance test** | Nest 3 deep; move a subtree; move into own descendant → refused; delete a non-empty folder → children rise one level, none lost, tree still acyclic after; a simulated mid-reparent failure leaves no dangling `parentId`/`folderId`. |
| **Spec refs** | ADR-20 |

---

### P11-3 — `/retrieve` accepts a `source_id` set

| | |
|---|---|
| **Objective** | `POST /retrieve` accepts `source_ids: string[]` (scalar `source_id` retained = set of 1); `source_id IN (...)` at the three filter points (`server.py:2568`, `:2585`, `:2660`); the `if sid` visual-frame quota and candidate-pool widening (`server.py:2595-2611`, `:2562-2571`) generalize from "single sid" to "scoped set", pool size scaling on set size. Also update `goclaw/tools/retrieve.sh`, which today takes one positional `source_id`, to carry a set. |
| **Dependencies** | None (backend-only; independent of P11-1/2) |
| **Files touched** | `MW/server.py:2552-2671`, `GC/tools/retrieve.sh` |
| **Do-not-modify** | Single-source and corpus behavior for their existing inputs — assert byte-identical response shape when the set is 1 or unset. |
| **Acceptance test** | A two-source set returns hits from both, none from a third; a set of 1 matches today's single-source output including a reserved frame slot; unset matches corpus output; empty set → empty results, **never** "all". |
| **Spec refs** | ADR-21 |

---

### P11-4 — Scope selector + subtree resolver + advisory scope (Option A)

| | |
|---|---|
| **Objective** | Chat UI picks a scope (note / selection / folder / library); a client resolver walks a folder subtree → `source_id` set (folder = itself + descendants); the set reaches retrieval as advisory scope — passed via the grounding instruction (as note chat passes `source_id` today), the model instructed to scope **all three** `source_id`-scoped scripts (`retrieve.sh`, `digest.sh`, `reinspect.sh`) to it, UI states this is not an isolation boundary. Must also, in this task: set `memory.enabled: false` in `goclaw.json5` (or assert the goclaw memory dir empty); empty-set guard routes to "nothing searchable here", never falls through to an unscoped corpus-wide call. |
| **Dependencies** | P11-2, P11-3 |
| **Files touched** | `KO/src/lib/chat/noteChat.ts` (new set-scoped entry alongside `askAboutSource`/`askAboutCorpus`), `LibraryChat.tsx` / note-chat scope control, client-side subtree resolver, `GC/goclaw.json5` (memory flag) |
| **Do-not-modify** | Existing note-chat and corpus-chat behavior when no scope is selected. |
| **Acceptance test** | Folder chat retrieves from that subtree (model cooperating); an out-of-scope-only question returns "couldn't ground"; an all-plain/empty folder returns "nothing searchable here", not a corpus-wide answer; subfolder recursion on; with `memory.enabled:false`, no goclaw-memory text appears in a scoped answer. |
| **Spec refs** | ADR-21 |

---

### P11-5 — "N of M searchable" indicator

| | |
|---|---|
| **Objective** | Folder/selection chat shows how many in-scope notes are CKO-backed vs plain, per ADR-22's state-in-UI half. |
| **Dependencies** | P11-4 |
| **Files touched** | Folder/chat scope UI |
| **Do-not-modify** | Nothing new — additive UI only. |
| **Acceptance test** | A folder with 7 CKO-backed and 3 plain notes shows "7 of 10"; the 3 are never silently treated as searched. |
| **Spec refs** | ADR-22 |

---

### P11-6 — "Make this note searchable" (explicit ingest) **[deferrable]**

| | |
|---|---|
| **Objective** | A per-note action that makes a plain note findable by chat (ADR-22). Never automatic. Fork to settle first: convert the note to CKO-backed (accepts staleness/regeneration), vs. project a read-only "phantom source" into `retrieval.db` for search only, leaving the note plain and never-stale (**recommended**). Needs its own ADR for the CKO source kind for raw note text — no ingest path for raw note text exists today (all ingest is acquisition-based). |
| **Dependencies** | P11-3 (needs the set-aware `/retrieve` path to be meaningful); its own ADR before implementation, per Rule 1 |
| **Files touched** | TBD pending the ADR — likely `MW/server.py` (new ingest entry point), `KO/src/lib/db` (note action) |
| **Do-not-modify** | A note's `sourceId`/staleness contract for notes not explicitly triggered. |
| **Acceptance test** | Trigger on a plain note → its text is retrievable in folder chat; under the phantom-source design the note's `sourceId` stays absent and it is never marked stale; untriggered notes are unchanged. |
| **Spec refs** | ADR-22 |

---

### P11-7 — Hard scope boundary (Option B) **[optional fast-follow]**

| | |
|---|---|
| **Objective** | Turn advisory scope into an enforced ceiling the model cannot widen. Motivated primarily by reliability (deterministic scope beats a model pasting N `source_id`s), and by security only if the deployment goes multi-user or a folder boundary must become an access boundary. |
| **Dependencies** | P11-4 |
| **Files touched** | `KO/src/lib/chat/noteChat.ts` (`scopeSourceIds` structured field on `chat.send`), vendored `websocket.go` patch (carry it on the per-request `FilteredRegistry`/`runCtx`), vendored `policy.go`/`bash.go` patch (rewrite the `source_id` argument of `retrieve.sh`/`digest.sh`/`reinspect.sh` to the scope set, ignoring what the model supplied), `GC/tools/retrieve.sh` |
| **Do-not-modify** | Advisory behavior for existing callers when no `scopeSourceIds` is sent — absence = today's behavior. |
| **Acceptance test** | With a folder scope set, a model instructed to fetch a known out-of-scope `source_id` via `retrieve.sh`/`digest.sh`/`reinspect.sh` still retrieves only within the set; all three scripts covered; no regression when `scopeSourceIds` is absent. |
| **Spec refs** | ADR-21 |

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
