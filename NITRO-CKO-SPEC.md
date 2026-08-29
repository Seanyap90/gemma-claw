# KnowledgeOS (NITRO-CKO) — Specification

**Status:** Authority document for the KnowledgeOS program. **v3.0.**
**Date:** 2026-08-03
**Supersedes:** v2.0 (2026-08-02); v1.0 preserved at
`NITRO-CKO-SPEC-v1-superseded.md`. Absorbs `NITRO-CKO-IMPLEMENTATION-PLAN.md`
and the KNOWLEDGE-OS material — one authority document.
**Subordinate to:** `CKO-SPEC.md`, **except** where ADR-1 amends it explicitly
and where ADR-8 (reversed in v3.0) unblocks its Phase F.
**Implementation tasks:** `NITRO-CKO-BACKLOG.md`. **Contains no code.**

Every claim is tagged **[V]** verified against the running system (v3.0
measurements taken 2026-08-03), **[P]** projected/unconfirmed, or **[D]** a
decision taken here.

**Naming.** The product is **KnowledgeOS**; `NitroAI` names the pre-transfer
frontend. Where this document says NitroAI it means the historical artifact.
See ADR-15 for what the rename does and does not touch.

---

## 0.0 What changed in v3.0, and why

v2.0 assumed a generation stack that was never measured. It was measured, and
the measurements moved four decisions. Seven further defects were found in the
frontend's token handling and prompt library, of which four are present-tense
bugs rather than future risks.

**Measured, 2026-08-03, on the live stack (RTX 4060 Laptop, 8,188 MiB):**

| Quantity | Value |
|---|---|
| Resident model | `gemma-4-E4B-it-Q4_K_M`, 4,353 MiB, `n_ctx` 32,768, 4 slots, `kv_unified` |
| Free VRAM | 3,605 MiB — what Qwen3-VL-4B and whisper load into during ingest |
| Prefill / decode | 1,588 tok/s / **29.4 tok/s** |
| `response_format: json_schema` | **Honoured, strict, `truncated=0`** — resolves ADR-7's P0 spike |
| Corpus | 59 sources, 2,908 chunks; largest digest **27,125 tokens** |
| Chars per token, CKO text | **2.63–3.14** (not 4) |
| Note generation | 88 s / 2,374 tok (frontend prompt) vs **267 s / 7,463 tok** (goclaw prompt) |
| `chunks_vec` | **2,908 / 2,908 rows** — dense retrieval is live |

### 0.0.1 New defects

| # | Defect | Evidence | Closed by |
|---|---|---|---|
| F-34 | **`STUDY_TOKENS = 8000` head-truncates every real video.** `capTokens` keeps the head and discards the tail — 35% of a median source, **55% of the largest**. Hits flashcards, quiz, chat and podcast. Silent. | **[V]** `generation/index.ts:35,42`, `chunk.ts:12-15` | I-NC35, AC-29 |
| F-35 | **Every token budget is 27–52% under-counted.** `estimateTokens` is `chars/4`; CKO text measures 2.63–3.14 because `[mm:ss]` markers tokenize densely (703 per median source). Every threshold fires late. Two unit tests encode the wrong ratio as truth. | **[V]** `chunk.ts:6-8`, `chunk.test.ts:6,11` | I-NC35, AC-30 |
| F-36 | **The note reduce step is skipped on most real videos.** REDUCE runs only if combined ≤6,000 est. tokens; a 33-min source yields 3 chunks × ≤4,000 = up to 12,000. `noteSectionSystem` suppresses overview and conclusion "added once at the end" — an end that never comes. Output: concatenated sections, no overview, no Key Takeaways, duplicated headings. | **[V]** `noteMarkdown.ts:36,55-70` | AC-31 |
| F-37 | **Neither note prompt satisfies the contract.** Frontend: 0/11 windows, **0 timestamps from 703 available**, 0 tables despite asking. goclaw: 11/11 windows, 108 timestamps, 17/21 frames — but headings are `### [00:00]–[03:00]`, a window-header string, violating AC-6. | **[V]** measured head-to-head | ADR-16, AC-6 (failure case named) |
| F-38 | **Generation is a 2–4 minute operation and the job model does not cover it.** ADR-2 scoped jobs to ingest. Flashcards are two sequential round trips; notes map sequentially with no local reason to serialise. | **[V]** measured | ADR-2 (amended), AC-32 |
| F-39 | **`content_type` is filename-derived, binary, and defaults.** `return "visual" if "-visual-" in basename else "transcript"`. A PDF entry carrying `source_type: pdf` still indexes as `transcript`. No crash, no error. | **[V]** `server.py:120-121`, called once at `:280` | I-NC37, AC-33 |
| F-40 | **`source_id` has no validation anywhere** — `.strip()` only — and `_write_memory_entries.sh:203` globs `${MEM_DIR}/${VID}-*.md` for stale cleanup. A second source type with free-form ids makes prefix collision likely, not theoretical. | **[V]** `server.py:1070,1144,1300` | I-NC39, AC-34 |
| F-41 | **Dense retrieval has no method provenance.** `chunks_vec` is populated 2,908/2,908 by `all-MiniLM-L6-v2`, but no `embedding_method` is recorded — I-CKO7's requirement for facts has no vector equivalent. A model swap yields a silently mixed index with no staleness signal. | **[V]** `server.py:50,295-296` | I-NC40 |
| F-42 | **The rename orphans user data.** `idbStore(name = "nitroai")` names the IndexedDB database; `tauri.conf.json` sets `identifier: com.nitroai.app`, which controls the desktop app-data directory. Renaming either strands existing notes, cards and FSRS history. | **[V]** `db/idb.ts:10`, `src-tauri/tauri.conf.json:5` | ADR-15, I-NC41 |

### 0.0.2 Corrections to v2.0

- **v2.0 implied CKO retrieval was keyword-only.** It is not. `/retrieve` is
  **hybrid**: FTS5/BM25 fused with `vec0` dense KNN by Reciprocal Rank Fusion
  (`rrf_fuse`, k=60), `all-MiniLM-L6-v2`, 384 dims, 2,908/2,908 rows. `/digest`
  deliberately uses none of it — a deterministic ordered scan. The frontend's
  `embed()` is dropped because the CKO **already does this, better-integrated**,
  not because the capability was unwanted.
- **ADR-1's justification changed.** It was "goclaw is going away." goclaw now
  stays (ADR-14), but ADR-1 survives on stronger ground: goclaw exposes **no
  deterministic tool API** — **[V]** `/api`, `/tools`, `/v1/models` all 404;
  only `/health` and the WS — so ingest cannot be driven through it without
  either a tenth patch or handing the frontend the Docker socket.
- **ADR-8 is reversed.** PDFs enter the CKO, unblocking `CKO-SPEC.md` Phase F.

---

## 0. What changed in v2.0, and why

v1.0 plus the implementation plan were simulated end-to-end against the
codebase. Thirty-three defects were found that would have surfaced as rework,
silent data loss, or an unbuildable phase. They are not resolved silently; each
is listed here with the specification change that closes it.

### 0.1 Blocking defects

| # | Defect | Evidence | Closed by |
|---|---|---|---|
| F-1 | **`/ingest` does not write the CKO.** It returns `{metadata, transcript, source, visual}` and writes no entry, manifest, or chunk. The entire write path is ~400 lines of bash in the goclaw container. "Ingest from NitroAI → `/ingest`" produces zero CKO state. | **[V]** `server.py:873-905`; `transcribe_and_store.sh` (116 L), `_write_memory_entries.sh` (228 L), `_model_metadata.sh` (52 L), `_index_chunks.sh` | ADR-1, I-NC24, §6.1, P1 |
| F-2 | **`/ingest` is not idempotent.** No `source_id` lookup, no short-circuit; every call re-runs acquisition, transcription and the 50-frame visual pass. I-NC1/AC-3 are unimplementable against it. | **[V]** `server.py:873` | I-NC1 (restated), §6.1 |
| F-3 | **`/ingest` is synchronous under a global exclusive lock, for up to an hour.** `flock(LOCK_EX)` is held across metadata + whisper + download + visual pass; the only caller uses `--max-time 3600`. `/reinspect` takes the same lock `LOCK_NB` and 503s throughout. NitroAI's multi-file upload implies concurrency the architecture does not have. | **[V]** `server.py:882`, `server.py:1166`, `_acquire_and_meta.sh:13` | ADR-2, I-NC25, §6.2 |
| F-4 | **Neither `/digest` nor `/retrieve` exposes `chunk_index`.** Both deliberately strip it. I-NC6, I-NC19 and I-NC14 all require the stable triple, and no client can obtain it. | **[V]** `server.py:966-972`, `server.py:1082-1103` | I-NC26, §6.3 |
| F-33 | **Phase-1 server-side PDF/DOCX extraction silently triggers CKO Phase F.** v1.0 §4.4 keeps PDF/DOCX on the browser extractor; the plan routes them through `/ingest` in Phase 1 and deletes `lib/ingest`. If they enter the CKO they are the second source type, which I-NC12 and `CKO-SPEC.md` §7 forbid before Phase 8. | v1.0 §4.4 vs plan §2.2 | I-NC12 (restated), ADR-8, §6.1.4 |

### 0.2 High-severity defects

| # | Defect | Evidence | Closed by |
|---|---|---|---|
| F-5 | **Lost-update race on the corrections file.** Two writers read-modify-write `${sid}-corrections.json` with temp+rename. The replace is atomic; the read-modify-write is not. §5.2 describes overnight batch audits and I-NC14 adds an interactive writer, so concurrent writes drop whole unrelated records. I-NC20's ETag guards a logical conflict on one chunk, not this. | **[V]** `server.py:1244-1287`, `_write_correction.sh:44-86` | I-NC27, §6.4 |
| F-6 | **An unqualified user write-back lands as `active`.** `/correct`'s default heuristic returns `proposed` only when `original_text` equals the *whole* chunk; every substring correction defaults to `active` and goes live immediately. Client-side discipline cannot be the enforcement point for I-NC14. | **[V]** `server.py:1365-1366` | I-NC28, §6.4 |
| F-7 | **I-NC22's promotion mechanism does not exist, and is not "no new machinery".** `aggregate_audit.py` builds a fresh plan from K Gemini runs; it never reads `${sid}-corrections.json`, never matches a stored record, never promotes. `/correct` only ever appends — **there is no status-mutation path anywhere in the system.** The oracle's match key is normalized (`re.sub(r"\s+"," ")`); the stored record's is not. | **[V]** `aggregate_audit.py:66-109`, `apply_corrections.py:31-48`, `server.py:1290` | ADR-5, I-NC22 (restated), §6.5 |
| F-8 | **I-NC21's conflict rule is unenforceable by the current overlay.** `_apply_corrections` considers only `status=="active"` and resolves overlap by **longest `original_text` first**, with no author or tier awareness. The moment any user record is promoted, a longer user span beats an oracle span — the exact inversion I-NC21 forbids. | **[V]** `server.py:191-207` | I-NC21 (amended), §6.4 |
| F-9 | **Phase 0 cannot deliver the NitroAI arm of `compare_answer.py`.** The instrument fetches a *chat* answer over `ws://…:18789/ws`; NitroAI has no CKO-grounded answer surface until the chat phase. Phase 0 can record only the goclaw baseline. Two further drifts: `--k` defaults to **2**, not the K=3 the spec and the script's own docstring claim; and `cleanup_session()` shells `docker exec goclaw`, so the new arm needs its own teardown. | **[V]** `compare_answer.py:54,129,270-274,280` | §9 (P0/P6 split), AC-9, AC-21 |
| F-10 | **AC-9 carries a ≥7-day wall-clock floor that the phase ladder ignores.** Three consecutive runs spanning ≥7 days cannot gate a phase in a sequential plan without stalling it. | v1.0 AC-9 | ADR-9, §9 |

### 0.3 Medium-severity defects

| # | Defect | Evidence | Closed by |
|---|---|---|---|
| F-11 | Removing patch `0004` (I-NC23) breaks the frozen goclaw fallback: patch `0005` renders `<img src="/frames/…">` in goclaw's own HTML chat, which is browsed directly on port 18789, not through the proxy. The images 404. | **[V]** `patches/0004`, `patches/0005`, `docker-compose.yml:133-135` | ADR-3, I-NC23 (amended) |
| F-12 | The vendored fork must vendor **two** repos. `goclaw/Dockerfile` clones `sausheong/goclaw@c24c50ba` *and* `sausheong/cortex@f9b57da8` (a `replace` directive in go.mod), over the network at image-build time. | **[V]** `goclaw/Dockerfile:8-15` | §6.8, P0 |
| F-13 | Deleting `lib/engine` deletes the cloud providers (anthropic 220 L, openai 265 L, openrouter 225 L, keys 89 L), which v1.0 §1 declares **out of scope** — meaning untouched, not removed. It also deletes `local.ts`, the adapter AC-2 was written against. | **[V]** measured; v1.0 §1 | ADR-7 |
| F-14 | Server-side artifacts have **no specified store**, and `retrieval.db` is the wrong one: `/reindex_all` rebuilds it from entries, so artifacts placed there are destroyed by the documented recovery procedure. `CKO-SPEC.md` §4.5 also forbids per-user state in the CKO. | **[V]** `server.py:923-929`; `CKO-SPEC.md` §4.5, §5 | ADR-4, I-NC29, §6.6 |
| F-15 | NitroAI is an **Electron/Tauri desktop app** with its own Node server, not a hosted SPA. "Caddy fronts one origin, `/` → static SPA" is a deployment-model change, and `file://`-origin requests break origin allowlists. It is also AGPL-3.0-or-later, whose network-use clause engages when it is served. | **[V]** `package.json` (`main: electron/main.mjs`, `electron-builder`, `src-tauri/`, `server/standalone.mjs`) | ADR-6, §7.1 |
| F-16 | **`digest.sh` windowing silently discards chunks with an unparseable or absent timestamp.** The window filter requires a non-null parsed second value, so such a chunk appears in **no** window. AC-5 can pass while content is lost — the same failure class the windowing was built to prevent. | **[V]** `digest.sh:144`; cf. `server.py:1053-1058` which sorts them last rather than dropping them | I-NC30, AC-22 |
| F-17 | **`visual_status` thresholds are never defined**, and `visual_distinct_count` is emitted only when its jq succeeds and only by the post-VR-C2 writer, so older manifests lack it. AC-4 is not evaluable as written. | **[V]** `transcribe_and_store.sh:70-100`; v1.0 I-NC3 | I-NC3 (amended), §6.7 |
| F-18 | **I-NC20's ETag inputs are too narrow and its dashboard cost is unbounded.** The triple misses sidecar changes, `frame_path` changes from a reindex, and manifest rewrites at an unchanged `ingest_timestamp`; `created` has 1-second resolution. AC-20 over 59 sources means 59 conditional GETs. | **[V]** `server.py:1260`; v1.0 I-NC20/AC-20 | I-NC20 (amended), §6.3.2 |
| F-19 | The **capability manifest is `[P]`** yet load-bearing for three phases. Undefined: where manifests live, schema versioning, executor sandbox, stage timeout/cancellation, partial-failure semantics, run-history storage, and the path-resolution rules for the `prompt`/`schema` refs a *generated* manifest supplies. | plan §2.4 (self-tagged `[P]`) | §6.9, I-NC31, I-NC32 |
| F-20 | The `content_type` enum is hard-coded in **three** places, not one: `/correct`'s validator, `content_type_for()` (filename-based), and `index_source`'s `frame_path` derivation. | **[V]** `server.py:120-121, 282-289, 1321` | §6.10, P8 |
| F-27 | **I-NC11's degradation ladder is invalidated by server-side artifacts.** Once notes, cards and FSRS state live in media-worker, an outage stops reading and reviewing, not just grounding. The spec's stated blast radius is far smaller than the real one. | derived | I-NC33, §7.4 |
| F-31 | **Privilege escalation of the model's reach.** Today the model can invoke six named scripts through a metacharacter-rejecting allowlist in an unprivileged Alpine container. Moving capability execution to media-worker gives model-shaped input a foothold in a **root** process with GPU, `subprocess`, `yt-dlp`, `ffmpeg` and the corpus volume. | **[V]** `goclaw.json5` security block; `media-worker/Dockerfile` runs as root | I-NC31, §7.5 |
| F-32 | **No authentication, authorization, or CSRF boundary is specified anywhere.** Publishing media-worker behind one origin makes `POST /reindex_all`, `POST /correct` and `POST /ingest` reachable by any script in that origin. Today they have no published port at all. | **[V]** `docker-compose.yml:49-122` (no `ports:`) | I-NC34, §7.5 |

### 0.4 Low-severity defects and drift

| # | Defect | Closed by |
|---|---|---|
| F-21 | The n=1 image case is raised but not answered. Concretely: no timestamp → `maxsec=0` → one window → the sole chunk is filtered out by F-16's predicate → a source with content renders as "(no indexed content)". | I-NC30, §6.10, P8 fixture |
| F-22 | All specification documents are **untracked and gitignored** (commit `db31846`), so an authority document can be rewritten with no diff, in a program whose method is citing numbered invariants. Plan §5 decision 6 recommends the reverse; the commit already decided against it. | §7.7 |
| F-23 | Stale-chunk cleanup globs `${VID}-*.md`. Safe for 11-character YouTube ids; unsafe for arbitrary Phase-8 ids where one is a prefix of another. | I-NC24, §6.1.2 |
| F-24 | `/reindex_all` is unlocked and full-corpus; a UI-triggered reindex can interleave DELETE/INSERT with `/index`. | I-NC25, §6.2.3 |
| F-25 | **Phase numbering collides between the two source documents** — "Phase 1" is the quality instrument in one and deterministic notes in the other, with different gate mappings. Any task citing a phase number is ambiguous. | §9 (single ladder) |
| F-26 | AC-2 targets an engine this program deletes; whether the pinned llama.cpp build honours `response_format: json_schema` on its OpenAI surface is unverified. | ADR-7, AC-2 (restated) |
| F-28 | The new `/frames/*` route must reimplement patch `0004`'s traversal guard and extension allowlist; they do not come free from a static-file helper. | §6.3.3 |
| F-29 | `source_id` is derived in two places — a URL regex in `transcribe_and_store.sh` and `meta.video_id` for the frame directory. They coincide today by luck. | I-NC24, §6.1.2 |
| F-30 | With note bodies server-side, full-text search over notes has no implementation on either side. Stated as an explicit non-goal, not left to be discovered. | §1.3 |

---

## 1. Purpose and scope

### 1.1 Purpose

> The CKO becomes the system of record for everything derived from a source.
> The product store becomes a materialized view of the CKO, plus the system of
> record for everything derived from the user.

NitroAI is the product surface. media-worker is the store and the executor.
goclaw is the runtime that decides *when* to call the store. The program
replaces NitroAI's browser-local ingestion and grounding with the CKO, and
re-expresses NitroAI's generators as declarative capabilities.

### 1.2 In scope

Source ownership boundary; ingestion contract, ownership and determinism;
digest→note and facts→card generation contracts; regeneration, staleness and
write-back; retrieval-grounded chat; the capability layer; the second source
type; sequencing against `CKO-SPEC.md` §7.

### 1.3 Out of scope, and explicit non-goals

- **Out of scope:** podcast generation; folders; onboarding; Settings beyond
  worker selection.
- **Deferred:** `repo` sources; knowledge graph; **audio upload** (Open
  Decision 2, decided: *defer*, §5 ADR-8).
- **Explicit non-goals, stated so they are not discovered later (F-30):**
  full-text search across note bodies; multi-user; multi-device sync;
  conflict-free offline editing.

---

## 2. Architecture

### 2.1 Three layers, one origin

| Layer | Component | Owns | Language |
|---|---|---|---|
| **Store + Executor** | media-worker | CKO write, CKO read, retrieval, artifacts, capability execution, frames | Python/Flask **[V]** |
| **Runtime** | goclaw | agent loop, tool orchestration, session history | Go **[V]** |
| **Surface** | NitroAI | dashboard, editor, artifacts, chat view | React 19 + Vite **[V]** |

**[D] One reverse proxy, one origin** (ADR-6):

```
/              → NitroAI (static build)
/api/cko/*     → media-worker:9000
/api/ws        → goclaw:18789/ws
/frames/*      → media-worker            (I-NC23)
/operator/*    → goclaw:18789            (frozen HTML chat, ADR-3)
```

### 2.2 Dataflow

```
┌─ INGESTION — media-worker owns the whole path (ADR-1) ────────────────┐
│  Source (URL)                                                        │
│    → POST /ingest            → 202 {job_id}         (async, ADR-2)   │
│    → acquisition → transcript → visual pass → enrichment             │
│    → CKO write: entries + manifest (+ sidecar)      (I-NC24)         │
│    → projection into retrieval.db                                    │
│  Terminal state observable at GET /jobs/{job_id}                     │
└───────────────────────────┬──────────────────────────────────────────┘
                            │
  User ─────────────────────┼──────────────────┐
       ▼                    │                  ▼
  NitroAI UI                │            Chat view (NitroAI)
  explicit invoke           │            NL phrasing
       │                    │                  ▼
       │                    │          Intent Resolution
       │                    │          (goclaw runtime, WS)
       │                    │          terminates in CONFIRMATION
       └────────────────────┴──────────────────┘
                            ▼
            Capability Registry — declarative manifests,
            versioned, loaded only from the registry root (I-NC31)
                │                          │
         found  ▼                          ▼ gap
     media-worker Executor            gap recorded; STOP
     ordered stage list:              (coding agents are a dev-layer
     ┌────────────────────┐            activity, never in the runtime
     │ retrieve  (CKO)    │            path — ADR-10)
     │ llm       (worker) │
     │ deterministic      │
     └────────────────────┘
        per stage: validate → retry ×1 → degrade  (I-CKO3)
                            ▼
            Renderer (md / json / anki / html)
                            ▼
            Derived Artifact in artifacts.db      (I-NC29)
            + sourceStamp ETag                    (I-NC20)
```

### 2.3 Structural constraints that shaped this

- **[V] goclaw cannot execute Python.** `alpine:3.21`; no `python3`, `node`,
  `ruby`, `perl` — only `bash`, `jq`, `curl`. Exec is allowlisted to six named
  scripts with shell-metacharacter rejection. Capabilities therefore execute in
  media-worker; goclaw *invokes* them.
- **[V] media-worker has never called `llama-server:8080`.** It spawns its own
  vision server on `127.0.0.1:8081`. All text-LLM calls today live in goclaw's
  bash. A Python text-LLM client is new work.
- **[V] goclaw is a fork maintained as nine text patches** against pinned
  `c24c50ba`, plus a second pinned repo (`cortex@f9b57da8`) resolved by a
  `replace` directive, both cloned over the network at image-build time.
- **[V] media-worker publishes no port**, runs **as root**, and holds the GPU
  and the corpus volume.
- **[V] The CKO write path is bash inside goclaw** — the single largest
  correction v2.0 makes to the architecture (F-1, ADR-1).

### 2.4 The authority boundary

Disjoint by purpose. Anything not listed is unowned and must be assigned before
it is built.

| Artifact | System of record | Storage (v2.0) | Derived from | On CKO change |
|---|---|---|---|---|
| transcript / visual chunks | **CKO** | `entries/*.md` | `/ingest` | — |
| `${sid}-manifest.json` | **CKO** | `entries/` | `/ingest` | — |
| `facts_fts` rows | **CKO** | `retrieval.db` (derived) | Level 1a/1b | — |
| corrections overlay | **CKO** | `entries/${sid}-corrections.json` | `/correct` | — |
| frame images | **CKO** | `memory/frames/${sid}/` | visual pass | — |
| `Note.title`, `Note.blocks` | **view** | `artifacts.db` | digest + prompts | mark stale, prompt user |
| `Flashcard` content, `QuizQuestion` | **view** | `artifacts.db` | digest/facts + prompts | mark stale, prompt user |
| `Flashcard` scheduling (FSRS) | **user** | `artifacts.db` | user reviews | **preserved across regeneration** |
| `QuizAttempt`, `ChatTurn` | **user** | `artifacts.db` | user | preserved |
| `Block.checked`, user block edits | **user** | `artifacts.db` | user | **preserved; never clobbered** |
| `Folder`, `Podcast` | **user** | `artifacts.db` | user | untouched by this program |
| `Job` | ephemeral | media-worker job table | pipeline | — |
| capability manifests | **registry** | registry root (read-only to executor) | authored / generated | — |
| capability run records | **ops** | `artifacts.db` | executor | — |

**Justification.** The CKO schema has no column capable of holding user state,
and `CKO-SPEC.md` §1 places per-user review state explicitly out of CKO scope.
The split is where the two schemas already are.

**Kleppmann's recreatability test** (*DDIA*, Part III: *"If you lose derived
data, you can recreate it from the original source."*) applied independently:

| Artifact | Recreatable from the CKO? | Table assigns | Agrees |
|---|---|---|---|
| `Note.blocks` | yes — regenerate from `/digest` | view | ✅ |
| Flashcard/quiz content | yes — regenerate | view | ✅ |
| Flashcard FSRS state | **no** | user | ✅ |
| `QuizAttempt`, `ChatTurn`, `Block.checked` | **no** | user | ✅ |
| capability run records | **no** (a record of a non-reproducible act) | ops | ✅ |

**v2.0 correction (F-14).** v1.0 named IndexedDB as the storage medium for the
view and user columns. That column is now `artifacts.db`, a **separate SQLite
database in media-worker**, never `retrieval.db` and never `entries/`. The
system-of-record assignments are unchanged; only the medium moved. The
consequences of that move — loss of the offline property, a second store for
the 3am operator, and a wider outage blast radius — are specified in ADR-4,
I-NC29, I-NC33 and §7.4 rather than left implicit.

---

## 3. Invariants

Numbered for citation. A change that violates one is rejected regardless of its
benefits. I-NC1–23 retain v1.0's numbering; amendments are marked.

### 3.1 Ingestion and CKO ownership

- **I-NC1 — Ingestion is idempotent on `source_id`.** A request for an
  already-ingested source returns the existing CKO entry and performs **no**
  acquisition, transcription or visual pass. Re-extraction happens only when
  the caller explicitly sets `force: true`, never implicitly. *(Restated: v1.0
  asserted this as existing behavior; it does not exist — F-2.)*
- **I-NC2 — `visual: true` is non-optional.** A frameless ingest is a product
  defect, not a variant. The server defaults `want_visual` to false, so the
  contract is enforced server-side for CKO sources: a CKO ingest without a
  visual pass is rejected, not silently accepted.
- **I-NC3 — Visual completeness is computed from yield, never from the boolean.**
  **[AMENDED — F-17.]** Every source carries
  `visual_status ∈ {complete, partial, absent, unknown}`, derived from the
  manifest's `frames_with_content` and `visual_distinct_count` per the
  thresholds fixed in §6.7. `unknown` is the required value when a manifest
  predates `visual_distinct_count`; it must never be reported as `complete`.
  *Verified:* `Q9fHJLSyd7Q` reports `visual_pass: true` with
  `frames_with_content: 1` and a single caption reading `"Thank You"`, so the
  boolean is affirmatively misleading. Corpus-wide the pass is healthy
  (1400/2950 = 47%; 58 of 59 sources exceed one), so the threshold discriminates
  a real outlier rather than condemning the pipeline.
- **I-NC24 — media-worker owns the CKO write path, and `source_id` has one
  origin.** **[NEW — F-1, F-23, F-29.]** Entry files, manifest and sidecar are
  written by media-worker alone. `source_id` is assigned **by media-worker at
  ingest**, returned in the response, and never derived by any client or by a
  second code path. Source ids match `^[A-Za-z0-9_-]{6,64}$`, and no id may be a
  prefix of another id in the corpus — enforced at assignment, because the
  stale-chunk cleanup globs on the id.
- **I-NC25 — Long-running work is a job, never a synchronous request.**
  **[NEW — F-3, F-24.]** Ingestion, reindexing and capability runs return a job
  handle immediately and report terminal state through a job resource. No
  product request may depend on an HTTP connection outliving a model pass.
  Concurrency is bounded and explicit; a request that cannot be admitted is
  rejected with a documented status, never queued invisibly.

### 3.2 Generation

- **I-NC4 — Timeline windowing is mandatory.** The map step windows the chunk
  stream by timeline and emits one section per window, including explicitly
  empty windows. It must not use blind token splits. *Rationale — measured, not
  preferred:* given a flat ~40-chunk dump the synthesis model covered only the
  video's start and end and silently dropped the entire middle, including the
  hands-on demos and the CronJob syntax block.
- **I-NC5 — Windows are internal.** Window headers are a generation-time
  scaffold and must never appear in a persisted block or in the UI.
- **I-NC30 — Windowing conserves chunks.** **[NEW — F-16, F-21.]** For every
  windowed render, `Σ(chunks placed in windows) + Σ(chunks in the unplaced
  section) == n_chunks`. A chunk whose locator does not parse is rendered in an
  explicit terminal *unplaced* section; it is never dropped. A source with
  content never renders as entirely empty.
- **I-NC6 — Generated artifacts carry provenance.** Every generated card, quiz
  question and **block** records `(source_id, content_type, chunk_index)`,
  `frame_path`, and a **`verbatim: boolean`** stating whether its text occurs
  literally in the source chunk. `verbatim` is load-bearing: it is the sole
  discriminator for whether §4.3 write-back is available. Synthesized prose is
  `verbatim: false` and has no single chunk key.
- **I-NC26 — The stable chunk key is on the wire.** **[NEW — F-4.]** `/digest`
  and `/retrieve` expose `chunk_index` on every chunk and every result. Without
  it I-NC6, I-NC19 and I-NC14 have no client-side input. This is additive; no
  ordering, ranking, slot-reservation or window semantics change.
- **I-NC7 — No cached source text.** A CKO-backed note carries no copy of the
  source. Generation reads the CKO on demand; there is no version stamp on the
  copy and no cache to invalidate.
- **I-NC8 — The silent fallback is removed.** Grounding must never fall back to
  the generated summary. For a CKO-backed artifact, an unavailable source is an
  explicit error.
- **I-NC17 — Fact grounding is gated on the CKO program, not on this one.**
  Fact-grounded cards must not be implemented until `CKO_LEVEL1B=1` is
  authorized by CKO Phase D2's enumeration-test measurement and a backfill has
  populated `facts_fts`. This program does not enable the flag, does not
  override the gate, and does not block on it — cards ship on `/digest`
  grounding either way. **[V]** `facts_fts` = 0 rows today.

### 3.3 Frames

- **I-NC23 — Frames are served by media-worker.** **[AMENDED — F-11.]**
  media-worker owns `frame_path` and is the system of record for frame images,
  so a consumer must not be the delivery path. **Amendment:** goclaw's frames
  route (`patch 0004`) is *retained* until goclaw's HTML chat is retired,
  because `patch 0005` renders those images and the operator fallback is
  browsed on goclaw's own port. Both routes serve the same volume; media-worker's
  is authoritative and is the only one the product surface uses. The goclaw
  route is deleted in the same change that freezes the fallback (P6), not
  before.

### 3.4 Regeneration and staleness

- **I-NC9 — Scheduling survives regeneration.** Cards require a stable identity
  derived from content and provenance. Regeneration merges content fields and
  preserves every scheduling field for matched cards. Unmatched old cards are
  retired, not deleted, until the user confirms.
- **I-NC10 — User edits survive regeneration.** Regeneration never overwrites a
  block the user authored or edited without explicit confirmation. Todo state is
  user state and is never overwritten.
- **I-NC18 — Absence of `genHash` means user-authored.** A block with no
  generation hash was never generated, and is never replaced, moved or deleted
  by regeneration under any confirmation path.
- **I-NC19 — Blocks need a merge key independent of `id`.** The merge key is the
  provenance triple when `verbatim: true`, otherwise heading-path + ordinal.
  Required because block ids are regenerated on every markdown parse.
- **I-NC20 — Staleness detection is an HTTP conditional request.**
  **[AMENDED — F-18.]** `GET /source/{sid}` returns the manifest plus a
  corrections summary and carries a **strong `ETag` computed as a hash over the
  content digests of the manifest, the corrections file and the sidecar**, plus
  the projection generation counter. Clients send `If-None-Match`; `304` means
  clean, `200` means stale. The same ETag provides optimistic concurrency for
  write-back (I-NC21).
  *v1.0's triple `(ingest_timestamp, corrections_count, latest_correction_created)`
  is rejected:* it misses sidecar changes and reindex-driven `frame_path`
  changes, and `created` has one-second resolution. Content digests are total
  and cost three stats.
  **Batch requirement:** a dashboard must resolve staleness for the whole
  library in **one** request (§6.3.2), not one per source.
  *Why conditional requests rather than a change stream* (DDIA Ch. 11): a CDC
  stream is the fully general form and is deliberately not adopted — it is
  asynchronous and inherits every replication-lag problem, which is unwarranted
  for a single-user library of this size. Polled conditional GET is the
  right-sized degradation, recorded so the choice is visible.
- **I-NC13 — Staleness is reviewable in bulk.** Stale artifacts surface as a
  single reviewable queue, never as one modal per affected note.

### 3.5 Write-back and corrections

- **I-NC14 — Write-back is user-initiated, attributed, and proposed.** Any
  correction originating from a note edit is submitted as `proposed`, with a
  `user:` author and a session version. Never `active`, never automatic, never
  batched without confirmation.
- **I-NC28 — Proposed status is enforced server-side.** **[NEW — F-6.]** The
  server forces `status: "proposed"` for any record whose `author` matches
  `user:*`, and rejects an explicit `status: "active"` from such an author with
  `400`. The existing substring-vs-whole-chunk heuristic must not be reachable
  for user-authored records. Client-side discipline is not an enforcement point.
- **I-NC15 — Editing never silently corrupts ground truth.** An edit to
  `verbatim: false` content offers no write-back affordance at all. The user is
  not asked, and nothing is written.
- **I-NC27 — The corrections file has exactly one writer at a time.**
  **[NEW — F-5.]** Every read-modify-write of `${sid}-corrections.json` is
  serialized by an exclusive lock held across the read, the merge and the
  rename, by **every** writer in **every** container. The atomic rename protects
  the file from truncation; it does not protect the file from a lost update.
- **I-NC21 — Competing corrections resolve by author tier, then by recency.**
  **[AMENDED — F-8; SIGNED as a standing default, §10.]**
  1. Write-back submissions carry the `If-Match` ETag from I-NC20. A stale ETag
     is rejected, so a user correction can never blindly clobber an oracle
     correction that landed in between.
  2. On genuine conflict, **the agreement-gated author wins** — an oracle record
     is backed by K-way independent agreement; a user record is one unverified
     opinion. The user's record is retained as `proposed`, never discarded.
  3. **[New clause]** Within a tier, ties resolve by `created` ascending
     (first writer wins), **not** by span length. The rule must be total and
     independent of iteration order.
  4. **[New clause]** Tier is evaluated **in the read-path overlay**, before
     span length. Today the overlay orders candidates by longest
     `original_text` first with no tier awareness, which inverts this rule the
     moment any user record becomes active.
  *Rationale:* DDIA Ch. 5 shows last-write-wins silently drops data whenever two
  writers are concurrent. Ordering is available — every record carries `created`
  and `author` — but ordering alone would let a later, weaker user edit override
  a stronger oracle one. Tiering by evidence strength is the deliberate
  departure from LWW.
- **I-NC22 — The audit is the existing oracle; promotion is an explicit,
  specified operation.** **[AMENDED — F-7.]** A `proposed` record authored by a
  user promotes to `active` when the Gemini oracle independently agrees on a
  subsequent pass, under the same agreement gating the audit aggregator already
  applies (unanimous → active, majority → proposed). **Amendment:** this is
  *not* free. No status-mutation path exists anywhere in the system, and the
  oracle's match key is whitespace-normalized while the stored record's is not.
  Promotion requires the explicit mechanism in §6.5. Absent an oracle pass, a
  `proposed` record remains `proposed` indefinitely — the WAP quarantine branch,
  a correct terminal state, not a backlog to drain.
- **I-CKO8 (inherited) — Corrections are overlays.** A correction never mutates
  extracted content in place.

### 3.6 Chat, artifacts, capabilities, safety

- **I-NC11 — Degrade by subtraction.** Chat grounds on retrieval; if retrieval
  is unavailable it falls back to the whole-source digest; if that is
  unavailable it reports the outage. It never silently grounds on the generated
  summary.
- **I-NC33 — Degradation is stated per surface, not assumed.** **[NEW — F-27.]**
  Because artifacts move server-side, the availability of every product surface
  during a media-worker outage is fixed in §7.4 and is part of the contract. A
  surface not listed there must not be built until it is.
- **I-NC29 — Artifacts live in their own database.** **[NEW — F-14.]**
  `artifacts.db` is separate from `retrieval.db` and from `entries/`, is never
  touched by `/reindex_all`, is never read by any CKO code path, and has its own
  backup and restore procedure. Placing artifacts in `retrieval.db` would make
  the documented recovery procedure destroy user data.
- **I-NC31 — The executor runs data, never code.** **[NEW — F-19, F-31.]** A
  capability is a manifest + prompt + schema + ordered stages, executed by one
  generic executor. The executor never invokes a shell, never writes outside a
  per-run scratch directory, resolves `prompt`/`schema` references **only**
  within the registry root, and rejects any reference that escapes it. No
  capability may cause code to be executed, at any trust level, at any phase.
- **I-NC32 — Every capability run is a recorded, bounded act.** **[NEW — F-19.]**
  Each run has an id, a manifest name and version, per-stage timing and outcome,
  a wall-clock budget, and a terminal state. A stage that exceeds its budget is
  cancelled and the run degrades per I-CKO3, never hangs.
- **I-NC34 — The origin is a trust boundary and must be closed.**
  **[NEW — F-32.]** Publishing media-worker behind a shared origin exposes
  mutating endpoints to anything running in that origin. Before any endpoint is
  exposed, §7.5's authentication, method-scoping and CSRF requirements are in
  place. "Single user on Tailscale" is a deployment fact, not an authorization
  model.
- **I-NC12 — No speculative locator abstraction.** The second source type must
  not be anticipated by introducing a locator type earlier. Correspondingly, no
  v1 upload path may write a non-video source into the CKO (F-33).
- **I-NC16 — The quality gate must measure the new path.** The comparison
  instrument fetches goclaw's answer by design, which makes it the correct
  baseline but not a measurement of NitroAI. A NitroAI arm is required:
  substitute the answer-fetch step; the judge, the K-way anchoring and the
  scoring are reused unchanged. Until that arm exists, the program has no
  instrument.

### 3.1 Invariants added in v3.0

- **I-NC35 — Generation is bounded by a measured budget, and over-budget
  input windows rather than truncates.** **[NEW — F-34, F-35.]** Token counts
  are **measured**, never estimated from character length. The budget bounds
  **input + projected output**, where projected output is a property of the
  prompt in use, not a constant — **[V]** the same source yielded 2,374 and
  7,463 output tokens under two prompts. Input-only checking passes the case
  that overflows: 27,125 + 7,463 = 34,588 against a 32,768 window. When the
  budget is exceeded the renderer windows the input; it never head-truncates,
  because for a recording the tail carries the demonstration and the
  conclusion.
- **I-NC36 — Exactly one resident text model.** **[NEW — F-34.]** While the
  visual pass shares the device, the GPU hosts one resident text model. **[V]**
  8,188 MiB total, 4,353 resident, 3,605 free — which Qwen3-VL-4B and whisper
  occupy during ingest. A second resident text model is forbidden, not
  discouraged. This is arithmetic, not preference.
- **I-NC37 — `content_type` derives from frontmatter, never from filename.**
  **[NEW — F-39.]** The classifier reads the entry's declared type. Unknown
  types fail closed — they are never silently mapped to a default. **[V]** the
  present implementation is a filename substring test with a fallthrough, which
  would index a PDF page as `transcript` without error.
- **I-NC38 — `source_type` is explicit at every layer.** **[NEW — F-39.]**
  Never defaulted at write time, never defaulted at read time. **[V]** today it
  is hardcoded `youtube_video` in the writer and `.get(…, "youtube_video")` in
  the indexer. Harmless with one source type; a wrong answer with two.
- **I-NC39 — `source_id` is charter-governed and collision-free.** **[NEW —
  F-40.]** Every `source_id` matches a declared per-`source_type` pattern,
  validated at the write boundary. No `source_id` may be a prefix of another.
  **[V]** there is no validation today and stale cleanup globs on a prefix.
- **I-NC40 — Every derived index records the method that produced it.**
  **[NEW — F-41.]** Dense vectors carry `embedding_method` (model identity and
  version) exactly as facts carry `extraction_method` under I-CKO7. A row whose
  method does not match the configured embedder is stale and must be
  regenerable without a full reindex.
- **I-NC41 — Storage identifiers are decoupled from the product name.**
  **[NEW — F-42.]** The IndexedDB database name, the desktop application
  identifier, and any on-disk path that locates user data are internal
  identifiers. They do not change when the product is renamed. Renaming is a
  presentation change and must never strand user data.

### 3.2 Invariants from the v3.0 implementation simulation

Seven defects were found by simulating v3.0 against the running system. Two
were blocking. Each closes here.

- **I-NC42 — Serialization parity is specified, not discovered.** **[NEW —
  S1.]** Any reimplementation of a CKO writer must reproduce the incumbent's
  **byte-level** JSON conventions, and those conventions are named in the task,
  never left to the implementer's default. **[V]** Measured: `jq -nc --arg`
  emits raw UTF-8 and compact arrays; Python's `json.dumps` defaults to
  `\uXXXX` escaping and `", "` separators. Corpus impact — **2 908 of 2 908
  entries** carry non-empty `tags`, so the array separator alone diverges on
  **100%** of entries; 74 entries additionally carry non-ASCII in
  `title`/`channel`/`summary`. The required settings are `ensure_ascii=False`
  and `separators=(',', ':')`. **A differential failure is never grounds for
  loosening the differential** — this is the single instrument protecting the
  system of record, and its predicted failure mode is being weakened by someone
  who reads a 100% failure as a broken test.
- **I-NC43 — Entry `type` is a closed mapping, never inferred.** **[NEW —
  S2.]** **[V]** The CKO has no `content_type` field. It has `type`, whose only
  values are `video_transcript` (1 508) and `video_visual` (1 400) — a compound
  whose prefix matches neither `source_type` (`youtube_video`) nor any other
  taxonomy. Content type is resolved through an explicit
  `type → (source_class, content_type)` table with no string splitting:
  **[V]** `youtube_video` and `course_recording` both contain `_`, so splitting
  is ambiguous by construction. Every new source type adds a table row, and an
  unlisted `type` fails closed. **This is a precondition of ADR-16, not part of
  it.**
- **I-NC44 — Ingest acquires no new hard dependency.** **[NEW — S3.]** **[V]**
  `media-worker` declares no `depends_on`, and its one existing call to
  llama-server degrades by design — `_model_metadata.sh:49`,
  `|| { exit 0; }   # network/HTTP failure -> emit nothing` (I-CKO3). Any new
  call made during ingest either degrades the same way or is deferred out of
  the ingest path. A missing `token_count` is computed on demand; it never
  fails an ingest.
- **I-NC45 — Read-path and schema changes are additive.** **[NEW — S4, S7.]**
  **[V]** `digest.sh:34` fetches `/digest` and windows the result **client-side
  in jq** — its own header states it *"only reshapes /digest's rendering."* A
  change to `/digest`'s default response shape therefore breaks goclaw's chat,
  which has no fallback inside its six-script allowlist. New rendering arrives
  as a new parameter or endpoint with the existing response byte-unchanged.
  The same rule governs Phase F: `locator` is an **added** column with
  `timestamp` still populated for `youtube_video`, never a replacement — §4.4's
  wording notwithstanding, a replacement is an unrollbackable migration of the
  only path video reads through.
- **I-NC46 — A baseline is void when its prompt changes.** **[NEW — S5.]**
  AC-35 scores against a goclaw baseline recorded in P0; `IDENTITY.md` is
  goclaw's system prompt and P8 edits it. Either `IDENTITY.md` is frozen from
  the moment the baseline is recorded until AC-35 has been evaluated, or the
  baseline is re-recorded and every evaluation states which recording it used.
  A gate measured against a moved reference is not a gate.
- **I-NC47 — Every v3.0 change is flag-gated to current behavior.** **[NEW —
  S6.]** **[V]** The repository already runs this pattern — `INGEST_VISUAL`,
  `CKO_LEVEL1A`, `CKO_LEVEL1B`, `CKO_CORRECTIONS`, `DIGEST_COLLAPSE_VISUAL`,
  each defaulting to byte-identical prior behavior. v3.0 extends it rather than
  inventing anything; see §5.2. **No v3.0 change may alter any existing
  caller's observed behavior while its flag is off.**
- **I-NC48 — The budget reserve covers template overhead, and chat history is
  bounded.** **[NEW.]** **[V]** `/tokenize` defaults to `add_special: false`
  and so omits BOS; the chat endpoint applies a template on top. Measured by
  second route — `/tokenize` content (15 721) + system (28) = 15 749 against
  the endpoint's billed 15 764 — the overhead is **15 tokens** for a two-message
  request, of which BOS is 1. That is negligible for generation and is covered
  by §4.5's reserve. It is **not** negligible for per-note chat, where the
  overhead grows with turn count and nothing currently bounds history length.
  Chat carries an explicit turn or token bound.

---

## 4. The generation contract

NitroAI's prompt library is authoritative for *how* content is written. The CKO
is authoritative for *what* it is written from.

### 4.1 Note body — from `/digest`

Input is the whole-source digest: every chunk in timeline order, transcript and
visual interleaved, corrections already applied server-side, **with
`chunk_index`** (I-NC26). The renderer windows by timeline (I-NC4, I-NC5),
conserves chunks (I-NC30), and default window width follows the configured
digest window (180 s).

`/digest` returns raw chunks; the window scaffold exists only in the renderer.
Whichever component renders windows is the component AC-6 and AC-22 test.

### 4.2 Flashcards

**[AMENDED v3.0 — ADR-13 removes quiz from scope.]**

**v1 (default): cards ground on the whole-source digest** — the same
input as the note body. Frames attach at *chunk* granularity; **[V]** 1400 of
2908 chunks (48%) carry a `frame_path`.

**v1.5 (conditional): cards and quiz ground on `facts_fts`** — preferred on the
merits, because a fact row carries its own `frame_path` and `evidence`, so a
card can show the exact frame that proves its answer rather than a frame merely
near the passage. Gated by I-NC17; **[V]** `facts_fts` = 0 rows,
`CKO_LEVEL1A=0`, `CKO_LEVEL1B=0`, zero sidecar files across all 59 sources.
Level 1a was adopted by operator override after its technical gate failed;
Level 1b is gated pending a measurement that has not been taken.

### 4.3 Write-back

Default: user edits do not modify the CKO. A note body is a view; editing it
forks the view. This is required, not chosen, by two independent mechanisms:
`CKO-SPEC.md` §4.5 forbids transformations writing to the CKO, and `/correct`
resolves submissions snapshot-first — synthesized prose is by construction not
verbatim chunk text and has no resolvable chunk key.

Where write-back is meaningful it is offered explicitly, and only for
`verbatim: true` artifacts, under I-NC14, I-NC28, I-NC15, I-NC21, I-NC22 and
I-NC27.

### 4.4 Frames and timestamps in output

Notes cite locator anchors from chunk timestamps and embed frame images by
`frame_path`. Requires a frame block type, a frame route (§6.3.3), and markdown
round-trip support that does not lose frames on export.

### 4.5 The generation budget **[NEW v3.0 — I-NC35]**

Every generation request is budgeted before dispatch, against measured counts.

| Term | Source |
|---|---|
| Context | `LLAMA_CTX_SIZE`, **[V]** 32 768 |
| Input | `token_count`, measured at ingest and stored in the manifest |
| Projected output | a declared property of the prompt template, **not a constant** |
| Reserve | a fixed floor for the system prompt and formatting overhead |

`input + projected_output + reserve ≤ context`, or the renderer windows.

Three rules, each closing a measured defect:

1. **Counts are measured, never estimated.** **[V]** `chars/4` under-counts CKO
   text by 27–52%.
2. **The budget is computed at ingest, not per request.** Token count is a
   property of the source. Storing it in the manifest removes a round trip from
   every generation and makes the dashboard's budget view free.
3. **Over-budget input is windowed, never head-truncated.** **[V]** the present
   `capTokens` keeps the head and discards up to 55% of the largest source's
   tail — where, for a recording, the demonstration and the conclusion live.

**Projected output is the term most likely to be got wrong**, because it is the
one that is prompt-dependent and therefore feels constant. **[V]** the same
source produced 2 374 and 7 463 output tokens under two prompts; only the
second overflows, and only when combined with the largest input.

---

## 5. Architecture Decision Records

### ADR-1 — media-worker owns the CKO write path

**Status:** Accepted. **Amends `CKO-SPEC.md` §2.3.**
**Context.** `CKO-SPEC.md` §2.3 assigns "CKO write" to goclaw `/tools` as an
authoritative as-built statement. **[V]** That is accurate: chunking,
frontmatter, staging, atomic placement, stale-chunk cleanup, sidecar assembly,
manifest writing and index triggering are ~400 lines of bash in the goclaw
container. `/ingest` writes nothing.
**Decision.** Move the write path into media-worker. `/ingest` becomes the
complete ingestion transaction: acquire → transcribe → visual pass → enrich →
write entries + manifest (+ sidecar) → project into `retrieval.db` → report.
**Alternatives rejected.**
- *NitroAI calls goclaw's ingest tool.* Makes goclaw permanently required for
  the product's primary action, contradicts the program's direction, and
  preserves the `docker exec` coupling AC-16 exists to remove.
- *Leave the write path in bash, invoked by media-worker.* Keeps the
  cross-container dependency and the shell surface while adding a hop; the
  metacharacter-rejection gate exists precisely because that surface is risky.
**Consequences.** `CKO-SPEC.md` §2.3's layer table is amended: *CKO write —
media-worker*. goclaw's `transcribe_and_store.sh` and its helpers are frozen,
then removed when the fallback is retired. The port is the program's single
largest correctness risk and is governed by AC-23's differential test.
**Cost of reversal:** high after P2. Take the decision now or not at all.

### ADR-2 — Ingestion is asynchronous, with bounded concurrency

**Status:** Accepted.
**Context.** **[V]** `/ingest` holds a process-wide exclusive lock across
whisper and a 50-frame visual pass; the sole caller allows one hour.
`/reinspect` takes the same lock non-blocking and 503s throughout. NitroAI's Job
model and multi-file upload imply parallelism that does not exist.
**Decision.** `POST /ingest` returns `202` with a job id. `GET /jobs/{id}`
reports state. Ingestion remains **serialized to one active job** — the GPU and
the model server are single-slot — but the queue is explicit, visible and
bounded; admission beyond the bound is rejected with a documented status rather
than silently blocking.
**Alternatives rejected.** *Longer HTTP timeouts* — a proxy, a laptop lid and a
page reload all break it, and the client cannot distinguish a slow ingest from a
dead one. *Unbounded worker pool* — the model server has one slot; parallelism
converts into thrash.
**Consequences.** The Job model gains a server-side counterpart. Reinspection
during ingest remains unavailable and must be **stated in the UI**, not
discovered as a 503.

### ADR-3 — The goclaw frames route survives until the fallback is frozen

**Status:** Accepted. **Amends I-NC23.**
**Context.** I-NC23 correctly removes the *product's* dependency on goclaw for
frame delivery. But **[V]** patch `0005` renders frame images inside goclaw's own
HTML chat, which is published on its own port and browsed directly. Deleting
patch `0004` in Phase 0 breaks the operator fallback the plan simultaneously
promises to retain.
**Decision.** Add the media-worker route in P0 and make it the only one the
product uses. Retain patch `0004` until the fallback is frozen; delete both
together.
**Alternatives rejected.** *Route the operator UI through the proxy too* — valid,
and preferable if the operator UI is ever exposed beyond loopback, but it
couples the fallback's availability to the proxy, which is the opposite of what
a fallback is for.

### ADR-4 — Artifacts live in a separate database, and the move is the program's first irreversible step

**Status:** Accepted.
**Context.** Server-side artifacts are required for cross-device access,
server-side regeneration and the staleness queue. But **[V]** `/reindex_all`
rebuilds `retrieval.db` from entries, so artifacts stored there would be
destroyed by the recovery procedure `CKO-SPEC.md` §5 mandates; and
`CKO-SPEC.md` §4.5 forbids per-user state in the CKO or its sidecars.
**Decision.** `artifacts.db`, separate file, separate lifecycle, never touched
by reindex, never read by CKO code, with its own export/restore.
**Consequences — stated because they are easy to miss.**
1. **Loss of the offline property.** NitroAI is a local-first app; FSRS review
   currently works with no server. After this move it does not. §7.4 fixes the
   degradation contract.
2. **A second store for the 3am operator.** `CKO-SPEC.md` §5 promises recovery
   via corpus export + `/reindex_all`. That no longer restores everything.
   §7.3 extends the operator contract.
3. **This is the first step in the program that is not reversible by a flag**
   (I-CKO5). It therefore requires a documented migration with a dual-read
   window and an export path back out, specified in §7.6, before it ships.

### ADR-5 — Promotion is an explicit operation, not a side effect

**Status:** Accepted. **Amends I-NC22.**
**Context.** I-NC22 claimed promotion needs "no new machinery". **[V]** It does:
the audit aggregator never reads stored corrections, `/correct` only appends,
and no status-mutation path exists. The two match keys also differ — the oracle
normalizes whitespace, the store does not.
**Decision.** Keep the *policy* (the oracle is the audit; agreement gating is
reused unchanged) and specify the *mechanism* (§6.5): a promotion endpoint, a
declared match key, and an append-only audit trail in which promotion writes a
new record superseding the old rather than mutating history in place.
**Alternatives rejected.** *Mutate the record's status in place* — cheaper, but
destroys the evidence of what was proposed and when, in the one file whose whole
purpose is attributable evidence (I-CKO8).

### ADR-6 — One origin, and the desktop app is a decision, not a detail

**Status:** Accepted. The escalated item (§10, Q-2) resolved 2026-08-03:
hosted-only — Electron, Tauri, and the Node server all removed (P0.5).
**Context.** **[V]** NitroAI ships as an Electron app (`main:
electron/main.mjs`, electron-builder, a Tauri target, and its own Node server
with a yt-dlp bridge). It is AGPL-3.0-or-later. The plan describes it as a
static SPA behind Caddy.
**Decision.** The reverse proxy and single origin are adopted. **Which
packaging survives is escalated** (§10, Q-2): hosted-only (drop Electron/Tauri
packaging and the Node server) versus desktop-app-against-a-remote-origin
(retain packaging; then `file://` and custom-scheme origins must be handled in
the allowlist, and AC-1 must be evaluated from the packaged app, not a browser
tab).
**Also recorded:** serving an AGPL work over a network engages its source-offer
obligation for the combined work. Flagged, not resolved here.

### ADR-7 — Engine deletion is scoped, not wholesale

**Status:** Accepted.
**Context.** The plan deletes `lib/engine` (1 232 LOC). **[V]** That directory
contains the cloud providers and API-key management, which v1.0 §1 lists as
*out of scope* — meaning untouched, not deleted — plus the local llama-server
adapter AC-2 targets.
**Decision.** Delete the **routing and worker-selection** logic, which the
executor now owns. Retain the local adapter and key storage until the capability
executor demonstrably subsumes them. Cloud-provider removal is a separate,
explicitly-scoped product decision, not a side effect of this program.
**Consequence.** AC-2 is rescoped to media-worker's new Python text-LLM client.
Whether the pinned llama.cpp build honours `response_format: json_schema` on its
OpenAI surface is **[P]** and is a P0 spike, because the whole capability layer's
validation story rests on it.

### ADR-8 — Non-video uploads stay out of the CKO in v1

**Status:** Accepted. **Resolves Open Decision 2 and F-33.**
**Context.** v1.0 §4.4 keeps PDF/DOCX/audio on the browser-extractor path; the
plan routes them through `/ingest` and deletes `lib/ingest`. If they enter the
CKO they *are* the second source type, which I-NC12 and `CKO-SPEC.md` §7 forbid
before the dedicated phase. Open Decision 2 (audio) is decided: **defer**.
**Decision.** In v1, PDF/DOCX uploads produce **non-CKO notes** — plain source
text, no `source_id`, never stale, never regenerated, and the fallback to the
note body is correct for them. Audio upload is not built in v1. Server-side
extraction of these formats is permitted **only** as a convenience that produces
non-CKO notes, and confers no CKO identity. `lib/ingest` is retained until that
server-side path exists, then deleted for the formats it replaces.
**Consequence.** The multipart endpoint loses its Phase-1 justification and moves
to the second-source-type phase, where it belongs.

### ADR-9 — AC-9 gates retirement, not phase progression

**Status:** Accepted.
**Context.** AC-9 requires three consecutive comparison runs spanning ≥7 days.
As a phase-exit gate in a sequential ladder that is a hidden multi-week stall.
**Decision.** AC-9 gates exactly two things: **freezing goclaw's HTML chat** and
**retiring the goclaw binary**. Later phases proceed in parallel with the
parallel-run window. Nothing else may depend on AC-9.
**Rationale.** Parallel-run practice fixes cutover criteria in advance with a
duration, not just a threshold; that is a property of a *cutover*, and only the
cutover should wait on it.

### ADR-10 — Coding agents are a development-layer activity

**Status:** Accepted. **[AMENDED — ADR-19, 2026-08-14: "the same gate as
corrections" named no executable mechanism for a manifest; see ADR-19 for
the actual promotion mechanism.]**
**Decision.** On a capability gap, the runtime records the gap and stops. It
never generates a capability mid-conversation. Generated capabilities land as
`proposed` and promote through the same gate as corrections. Precedent: **[V]**
Level 1a shipped only by operator override after its technical gate failed —
this project already knows gates need humans.
**Constraint.** A generated *schema* cannot validate itself into passing; a
generated *validator* can. This is why I-NC31 admits data and forbids code, at
every trust level.

### ADR-11 — Model-resolved intent always terminates in confirmation

**Status:** Accepted. **[AMENDED — ADR-18, 2026-08-14: scope confirmed as
the P5 capability registry only, not the six core video-agent commands.]**
**Decision.** Natural-language capability invocation resolves to a *proposal*
that the user confirms. It never auto-executes.
**Rationale.** The program's direction is moving routing out of the model.
NL resolution reintroduces it, so it must terminate in a confirmation rather
than an action. Explicit invocation — a button, or a named command — bypasses
resolution entirely and is the deterministic path.

---

## 5.1 Amendments in v3.0

Recorded as supersessions rather than rewrites, so the original reasoning stays
auditable.

- **ADR-1 — justification replaced, decision unchanged.** The original ground
  was "goclaw is going away." ADR-14 keeps goclaw, so that ground is void.
  ADR-1 stands on two new ones: **[V]** goclaw exposes no deterministic tool
  API (`/api`, `/tools`, `/v1/models` all 404; only `/health` and the WS), so
  the frontend cannot drive ingest through it without a tenth patch or the
  Docker socket — and 400 lines of bash in a container with no Python is the
  wrong place to add a second source type. ADR-1 gets *stronger* under ADR-16,
  not weaker.
- **ADR-2 — extended to generation.** Jobs were scoped to ingest. **[V]**
  generation measures 88–267 s and flashcards are two sequential round trips.
  Same contract, same endpoints, no new machinery; generation submits a job.
- **ADR-3 — retention window extended.** Patches 0004/0005 survive while the
  goclaw page is *frozen* rather than deleted (ADR-14). They are its only
  consumers; deleting the page later drops both.
- **ADR-7 — the P0 spike is resolved.** `[P]` → **[V]**. The pinned llama.cpp
  honours `response_format: json_schema` strictly, with `truncated=0`. The
  capability layer's validation story rests on this and it now holds.
- **ADR-8 — reversed.** See ADR-16.
- **ADR-9 — rewritten.** See ADR-14.
- **ADR-11 — scoped, 2026-08-14.** See ADR-18: confirmation gates the P5
  capability registry only; the six core video-agent commands stay direct,
  unmediated `bash` calls.
- **ADR-10 — promotion mechanism specified, 2026-08-14.** See ADR-19: "the
  same gate as corrections" named no executable mechanism for a manifest;
  promotion is operator sign-off over a durable `artifacts.db` record
  instead.

### ADR-12 — One model server, one resident text model

**Status:** Accepted. **Closes F-34's residency half.**
**Context.** **[V]** The frontend's local engine provisions Ollama and pulls
`qwen2.5:3b` + `nomic-embed-text`. The GPU is 8,188 MiB with gemma resident at
4,353 and 3,605 free — space Qwen3-VL-4B and whisper occupy during ingest.
**Decision.** Generation retargets to llama-server's OpenAI surface. `tier:
fast|strong` both resolve to `local-model`. The Ollama provisioner and its
setup UI are deleted.
**Consequence.** Two gains and one loss. Grammar-constrained decoding replaces
the frontend's advisory `format:"json"`, so structured output gets *more*
reliable. `embed()` is dropped because the CKO already does dense retrieval
(2,908/2,908 rows) corpus-wide with provenance. The loss is real and is
recorded in §7.4: an llama-server outage previously left note generation alive
via Ollama, and no longer does.

### ADR-13 — Scope is notes, flashcards, and per-note chat

**Status:** Accepted. **Supersedes the audio/podcast question entirely.**
**Context.** **[V]** `engine.tts()` and `engine.transcribe()` both throw
`model_missing` on the local engine — the two features with no self-hosted
path. `embed()` is called by zero features.
**Decision.** Three surfaces ship: notes, flashcards, per-note chat. Quiz,
podcast, TTS, transcription and embeddings are removed.
**Consequence.** Deletes `QuizView` (382 L), `PodcastPanel` (335 L) and
`LocalSetupModal` (118 L) — 835 of 3,318 LOC before anything is added. **The
async-progress pattern in `LocalSetupModal` must be salvaged before deletion**;
it is the closest existing thing to what ADR-2 requires. Transcription is a
plumbing gap rather than a missing model — whisper already runs in media-worker
— and may return later; TTS is a genuinely absent model and is out of scope.

### ADR-14 — goclaw is retained; only its page is frozen

**Status:** Accepted. **Supersedes ADR-9.**
**Context.** goclaw serves an HTML chat page and a JSON-RPC WebSocket. The
agent loop, the six-script allowlist and `IDENTITY.md` sit behind the **WS**;
the page is one client of it. P6 always routed chat *through* goclaw. What was
slated for retirement was the duplicate page and, later, the binary.
**Decision.** The binary is retained indefinitely — it is the only home for
agentic corpus-wide chat and for NL intent resolution. The HTML page is
**frozen**: not developed, not user-facing, retained as an operator console.
**Consequence.** Three effects. The oracle harness keeps working unchanged,
since it shells into the container — **[V]** `compare_answer.py` already drives
the full agentic loop over the WS with no HTML involvement, and patch 0002
already adds `allowedOrigins` so another origin may connect. Patches 0004/0005
stay while the page does. And **AC-9 loses its teeth** — it gated a retirement
that will not happen — so §8 replaces it with AC-35 rather than leaving the
program with no quality gate.

### ADR-15 — The frontend transfers under a new name, and storage identifiers do not move

**Status:** Accepted.
**Context.** The frontend consolidates into this repository as **KnowledgeOS**.
**[V]** the name is baked into `package.json`, `electron/main.mjs`,
`tauri.conf.json` — and, critically, into `idbStore(name = "nitroai")` and
`identifier: "com.nitroai.app"`, which locate **user data**.
**Decision.** Presentation strings rename. Storage identifiers do not — I-NC41.
The IndexedDB database stays `nitroai`; the Tauri identifier stays
`com.nitroai.app`, or changes only behind an explicit migration that has been
demonstrated to carry notes, cards and FSRS history across.
**Consequence.** Two obligations survive the rename. **[V]** the frontend is
`AGPL-3.0-or-later`; copyright notices must be preserved, and this repository —
which has **no `LICENSE` file at all** — needs one that is compatible.
A Node/Vite toolchain must be stood up here; none exists.

### ADR-16 — PDFs enter the CKO, which unblocks Phase F

**Status:** Accepted. **Reverses ADR-8.**
**Context.** `CKO-SPEC.md` §4.1 already requires `source_type`; §4.4 already
tabulates `pdf` → "page + paragraph reference"; **[V]** the `chunks` table
already carries a `source_type` column. §7 blocks Phase F *"until a second
source type is being implemented"* — PDFs are its trigger, not its violation.
**Decision.** PDFs become CKO sources. Phase F's locator generalization is
implemented against them.
**Consequence, and it is the load-bearing one.** §4.4's mechanism is
**generalization, not isolation**: `locator` *replaces* the video-specific
`timestamp`, with locator-type-aware ordering, for **all** source types. A
distinct PDF format therefore does not shield the video path — Phase F is by
construction a change to code video depends on. Three preconditions bind
before any PDF is written: I-NC37, I-NC38, I-NC39. Two further facts:
**[V]** the frontend's `pdf.ts` is browser-only by construction (pdfjs needs
DOM globals, with an explicit throw under Node) so server-side extraction is
new code; and the CKO has **no file-upload entry point at all** — ingest is
URL-only end to end.

### ADR-17 — The note prompt is merged, and the window scaffold stays in the renderer

**Status:** Accepted. **Closes F-37.**
**Context.** **[V]** Measured head-to-head on one source: the frontend prompt
produced 0/11 window coverage and **0 timestamps from 703 available**; the
goclaw prompt produced 11/11 and 108 timestamps but headed its sections
`### [00:00]–[03:00]` — a window-header string, violating AC-6, and a
transcript walkthrough rather than study notes.
**Decision.** One merged, model-specific template: the frontend's conceptual
heading structure and grounding rules, plus goclaw's per-window coverage
checklist, verbatim-transcription and timestamp rules. The window scaffold
disciplines **what must be covered**; it is never echoed as output structure —
which is what §4.1 already required.
**Consequence.** `PROMPTS_VERSION` → 2, and every artifact records the version
that produced it: these prompts are now model-specific, and without the stamp
you cannot tell which model wrote a given note when quality shifts. Heading
formatting is constrained explicitly — **[V]** gemma injected emoji into every
heading unbidden, and non-verbatim block `stableKey` derives from heading path.

---

### ADR-18 — Confirmation gates the capability registry, not the six core
commands **[NEW v3.0, 2026-08-14 — resolves the P7-3 conflict]**

**Status:** Accepted. **Amends ADR-11; amends §9's P8 deliverable line.**
**Context.** P7-2 (`NITRO-CKO-BACKLOG.md`) implemented ADR-11's
propose-then-confirm mechanism (`propose_capability`, `chat.confirm`) scoped
*only* to the P5 capability registry (`enrichment_example`/
`generate_flashcards`/`generate_notes`) — its own do-not-modify boundary
named "the explicit-invocation path, which stays deterministic and
unmediated" for `transcribe_and_store.sh`/`digest.sh`/`retrieve.sh`/
`reinspect.sh`/`correction.sh`/`memory_status.sh`. §9's P8 row states the
deliverable as `IDENTITY.md` gains **"emit a proposal, never call a tool"**
with no such scoping, which a literal reading extends to those six commands
as well. **[V]** P7-3 investigated closing that gap and found it structurally
unsatisfiable: the agent has exactly one tool, `bash`, whose description
names no script (`internal/tools/bash.go:40-42`); the allowlist gating those
six commands is a server-side gate matched by basename, never sent to the
model (`goclaw.json5`'s `security.execApprovals`); and `memory` injects the
ingested CKO corpus, not tool documentation. `IDENTITY.md`'s "How to decide
what to do" section is therefore the *only* channel by which the model
learns these six commands exist at all — removing or re-gating it behind
confirmation does not degrade routing toward P7-1's 21/22 baseline, it
removes the model's only means of discovering the command, collapsing
routing outright.
**Decision.** ADR-11's confirmation requirement is scoped to NL invocation of
P5 capability-registry manifests. The six core video-agent commands remain
direct, unmediated `bash` invocations routed by `IDENTITY.md`, exactly as
today — this is itself ADR-11's own "explicit invocation... is the
deterministic path" clause, since a user's NL request that IDENTITY.md
routes to (say) `retrieve.sh` is functionally the same class of call as a
named command, not a model-resolved *capability* invocation in the P5-2
manifest sense.
**Alternatives rejected.** *Gate all six commands behind confirmation, per a
literal reading of §9's P8 row* — rejected on the finding above: it has no
implementable form under the current single-tool architecture without adding
a second, per-command tool-declaration channel, which is new machinery this
ADR does not authorize. It would also contradict ADR-11's own rationale, and
misidentifies where `IDENTITY.md`'s 190 lines are spent: ~15 are routing,
the remainder are invariant output contracts (I-NC6, I-NC11, I-NC23) with no
other home.
**Consequence.** `NITRO-CKO-BACKLOG.md`'s P7-3 ("Retire the router prompt")
is closed as unsatisfiable rather than deferred; `IDENTITY.md` is retained,
scoped to what ADR-14 already names it for — an operator console. Reducing
model-routing on *chat* remains open work, but the correct lever is pinning
the tool at the call site (the frontend calling `/digest`/`/retrieve`
directly for note-scoped chat, bypassing the agent loop) rather than
`IDENTITY.md` — filed as future work, not scoped or started by this ADR.

---

### ADR-19 — Capability promotion: operator sign-off over a durable
record, not the corrections gate **[NEW v3.0, 2026-08-14]**

**Status:** Accepted. **Amends ADR-10; fills SPEC 6.9 item 2 ("a generated
manifest enters as `proposed` and is not runnable until promoted" —
mechanism unspecified).**
**Context.** ADR-10 says a generated capability "promotes through the same
gate as corrections." **[V]** That gate, `POST /correct/promote` (§6.5,
ADR-5), matches records by `(content_type, chunk_index)` and gates on
Gemini-oracle unanimity — a manifest has neither a chunk_index nor any
content an oracle re-watching a video could judge, so the phrase names no
executable mechanism for capabilities. A second, independent problem:
**[V]** the capability registry root (`media-worker/capabilities/`) is
baked into the image (`COPY capabilities/ /app/capabilities/`,
`Dockerfile`), not a bind mount, and `CAPABILITY_REGISTRY_ROOT` is unset in
`docker-compose.yml` — a manifest's own `status` field edited on disk does
not survive a rebuild, so it cannot be the record of truth for a decision
meant to persist.
**Decision.** Promotion is operator sign-off over a durable record, not an
automated gate. `POST /capabilities/<name>/promote` takes a `run_id`
citing a `capability_runs` row as evidence — required to belong to that
exact `(name, version)` and to have `state: "succeeded"` — and, on that
basis alone, appends a row to a new `capability_promotions` table in
`artifacts.db` (the one volume in this stack built to survive a rebuild,
already home to `capability_runs`). `GET`/`POST .../run` read *effective*
status as the latest un-revoked promotion for that exact `(name, version)`,
falling back to the manifest file's own `status` field only when no
promotion record exists — I-NC28's "ships proposed, never silently active"
default is unchanged. `POST .../demote` sets `revoked_at` on the active
promotion (additive, mirroring the `retiredAt` convention P3-5's cards
already use — the evidence of what was promoted and when survives being
turned off; nothing is deleted).
**A bootstrapping consequence, found by testing the mechanism end to end,
not designed in up front:** citing evidence requires a *succeeded* run, but
`POST .../run` requires `active` status — deadlock for every manifest's
first promotion, since nothing can succeed while `proposed`. `POST
.../run` gained `trial: true`, which bypasses the active-only gate for that
one call. It does not weaken the gate this ADR otherwise relies on: the
confirm flow (`goclaw`'s `capability_proposal.go`) never sets `trial` and
already checks `GET /capabilities`'s `runnable` field before ever proposing
a capability to a user, and calling `.../run` with `trial: true` requires
the same API key that can already call `.../promote` directly — no new
trust boundary is opened, only a way to produce the evidence the gate
itself demands.
**Alternatives rejected.** *Compute an automated gate* (e.g. re-running a
manifest against a fixed hand-set and comparing output equivalence,
mirroring P5-5's own acceptance test) — rejected for now as new machinery
disproportionate to the problem: no such comparator exists, and building
one is a separable task, not a precondition for having a durable, auditable
promotion record at all. *Mutate the registry file in place* (bind-mount
it, edit `status` on disk) — rejected: conflates version-controlled content
(prompts, schemas) with mutable runtime state in one location, and was the
literal mechanism this ADR's Context found non-durable.
**Consequence.** Verified live end to end against the running stack, not
only unit-tested: `generate_flashcards` — proposed → trial run (`succeeded`,
~100s) → promote citing that run → `active`, no container restart → a real
non-trial run now returns `202` instead of `409` → demote → `proposed`
again, guard restored, evidence row retained with `revoked_at` set.
`artifacts.get_active_promotion`/`promote_capability`/`revoke_promotion`
covered by 7 new unit tests (`test_artifacts_units.py`), all passing
alongside the existing 68. **Not yet built:** the automated comparator
named above as a rejected alternative, and any UI surface for `/promote`
— an operator uses the HTTP route directly, same as `/correct/promote`
before P4-6 built a UI affordance for it.

---

### ADR-20 — Folders are organizational metadata; the CKO is folder-agnostic **[NEW, 2026-08-14]**

**Status:** Accepted. Ratifies `FOLDERS-CHAT-SPEC-proposal.md` ADR-20.

**Context.** OS-like folders suggest a filesystem path. But **[V]** the CKO
is the source-of-truth knowledge layer whose manifest digest feeds the note
ETag. Putting folder/path in a CKO artifact would mean every drag-and-drop
reorg rewrites that artifact → bumps `manifestDigest` → changes the source
ETag → marks the note stale → offers regeneration (88–267 s each). The
`sourceStampParts` machinery (`types.ts`) exists precisely to *avoid*
spurious staleness; routing folder moves through it reintroduces exactly what
it was built to prevent. It also conflates the two layers `CKO.md` explicitly
separates ("the CKO is not a retrieval engine").

**Decision.** Folders live only in `artifacts.db`. The `Folder` domain type
gains `parentId?: ID` for nesting; because `folders` stores `raw_json`, this
is a type + UI change with **no schema migration**. `Note.folderId?` already
carries single-parent membership (a note is in exactly one folder, mirroring
an OS). Deleting a folder **reparents** its child notes and subfolders to the
deleted folder's parent (`undefined` = root); nothing inside is deleted.
Cycle prevention: a folder may not be moved into its own descendant.

**[V] Reparent is new behavior, not a config flip (F3).** Today
`delete_folder` (`artifacts.py:880`) is a bare row delete that *orphans* child
notes (dangling `folderId`); this is invisible only because no UI filters by
folder yet. Reparent must be implemented, and folders carry no If-Match: the
client orchestration is several unconditional PUTs with no transaction, so it
MUST re-validate the tree afterward (no cycle, no dangling parent) rather than
assume the writes landed atomically. An atomic server-side `reparent+delete`
route is the more robust alternative and is called out in P11-2.

**Alternatives rejected.** *Path in the CKO manifest* — rejected: couples
reorg to staleness/regeneration, as above. *Denormalize folder membership
into `retrieval.db`* — rejected **for now**, not on principle: it is a
derived-projection concern, rebuildable from the `artifacts.db`
folder→`source_id` map, and it reintroduces a reorg→reindex cost. Deferred
until a background/agent job scoped to a folder with no browser in the loop
is a real need.

**Consequence.** Folder reorganization stays a pure `artifacts.db` operation.
The "New Folder" button and nesting become frontend work over an unchanged
storage contract.

---

### ADR-21 — Chat scope is an advisory `source_id` set, not a hard boundary **[NEW, 2026-08-14]**

**Status:** Accepted. Ratifies `FOLDERS-CHAT-SPEC-proposal.md` ADR-21 (as
revised by that document's own simulation, finding F1).

**Context.** **[V]** Today the model is *told* whether to pass a `source_id`,
and the corpus prompt even invites it to narrow follow-up retrieval to a
`source_id` it picks (`noteChat.ts` `groundedCorpusQuestion`). For a folder
boundary that is a leak risk: the model can retrieve and ground on content
outside the folder unless constrained.

**Decision.** Scope is **advisory, not a hard boundary** in v1 — the same
enforcement note chat already has. The UI resolves the selected scope to a
`source_id` set and hands it to retrieval; the model is instructed to use it
and `/retrieve` filters `source_id IN (...)` on what it receives, but nothing
*prevents* the model from retrieving unscoped, because the `source_id`s
travel through the model-authored `retrieve.sh` command string. This is
stated as a non-guarantee in the UI, not sold as isolation. A true ceiling
(goclaw injecting per-session scope into `cmd.Env`, or a dedicated
scoped-retrieve tool) is deferred to P11-7 — a vendored-fork change, not part
of shipping folders. **Empty-set guard:** an empty resolved set MUST route to
the "nothing searchable here" path and MUST NOT fall through to an unscoped
(corpus-wide) call.

All five requested scopes collapse into one mechanism — **a `source_id` set
applied as a retrieval filter**:

| Scope | Set passed |
|---|---|
| One note | `[source_id]` (set of 1) |
| A few selected notes | arbitrary set |
| A folder / subfolder | the subtree resolved to its `source_id`s |
| Whole library | unset (unchanged corpus behavior) |

`POST /retrieve` accepts `source_ids: string[]` (additive; scalar `source_id`
retained for back-compat, treated as a set of 1). The filter becomes
`source_id IN (...)` at the three existing points (`server.py:2568`,
post-fusion guard `:2585`, facts `:2660`). The visual-frame slot reservation
(`server.py:2595-2611`) and the candidate-pool widening (`LIMIT 200`/`vec_k
200` vs `20`) both currently trigger only for a single `sid`; both must
generalize to "scoped" (set of ≥1) rather than "single sid", with pool size
scaling on set size.

**Two channels any enforcement must also cover, found in simulation:** (1)
goclaw memory injection (`memory.enabled: true`) bypasses `retrieve.sh`
entirely and is un-scoped — must be set `false` (or the memory dir asserted
empty) regardless of scope mechanism; (2) scope applies to **three**
`source_id`-scoped scripts (`retrieve.sh`, `digest.sh`, `reinspect.sh`), not
just `retrieve.sh` — an enforcement or instruction limited to one script
leaves the other two as open holes.

**Ephemerality.** **[V]** `chat_turns.note_id` is NOT NULL and note chat
persists; corpus chat is ephemeral because no note owns it. Folder/multi-note
chat has the same orphan property and is **ephemeral** — no schema change.

**Degrade contract preserved.** I-NC11's "stated outage, never a guessed
summary" holds per scope: a scope whose set retrieves nothing yields the
existing "couldn't ground this" message, not a hallucination.

**Alternatives rejected.** *Let the model infer folder scope from NL* —
rejected: unenforced, leaks across the boundary. *A new folder-aware
retrieval index* — rejected: unnecessary; the client already holds the
folder tree and can resolve the set.

---

### ADR-22 — Plain notes stay plain; searchability is an explicit user action **[NEW, 2026-08-14, deferrable]**

**Status:** Accepted. Ratifies `FOLDERS-CHAT-SPEC-proposal.md` ADR-22. The
state-in-UI half (P11-5) ships with the chat scope work; the ingest half
(P11-6) is separable and may land later.

**Context.** **[V]** Blank/text notes and ADR-8 non-CKO uploads have no
`source_id`, so they are absent from `retrieval.db` and physically
unsearchable by chat. **[V]** `sourceId` presence is a load-bearing
distinction: present = CKO-backed, grounded live, can go stale; absent =
plain, the user's own, never stale. Auto-ingesting on drag-into-a-folder
would erase that distinction for every jotted note.

**Decision.** Folder chat searches only the CKO-backed notes in scope and
**states the count** ("searching N of M — the rest aren't ingested"), reusing
the existing honesty contract rather than hiding the gap. A separate,
explicit, user-triggered **"Make this note searchable"** action ingests one
plain note's text into the CKO as its own source (giving it a `source_id`,
chunks, embeddings, projection). This keeps ingestion a choice, never a side
effect of organizing. Giving a note a `source_id` flips it to *CKO-backed*
per `types.ts`, which is a real behavior change (staleness/regeneration
eligibility); P11-6 must settle, via its own ADR, whether that conversion
happens directly or via a read-only "phantom source" projected into
`retrieval.db` that leaves the note itself plain (recommended).

**Alternatives rejected.** *Auto-ingest on add to a chattable folder* —
rejected: surprising, and drags every note into the staleness/regeneration
machinery. *Ignore silently* — rejected: users see a note they can't get
answers from and have no explanation.

---

### ADR-25 — Playwright is the Layer C harness, and UI test hooks are additive **[NEW, 2026-08-16]**

**Status:** Accepted. Ratifies `DE2E-SPEC.md` §5.6 ADR-25, proposed
2026-08-16 alongside the DE2E characterization program (`DE2E-SPEC.md`,
`DE2E-BACKLOG.md`). Unblocks `DE2E-BACKLOG.md` DE2E-D1/D2.

**Context.** DE2E is observation-only everywhere else (I-DE1: the
implementing agent changes no product behavior). Layer C — browser journeys
for rows 1, 3, 7, 13 and the N-of-M folder-scope indicator — is the one
exception, because Playwright needs stable selectors and today's frontend
components carry none: selecting on rendered copy or DOM structure would
either break on `frontend/STORAGE-IDENTIFIERS.md`-adjacent copy changes or
require characterizing implementation detail the SPEC doesn't otherwise care
about. `DECOUPLING-IMPLEMENTATION.md` §6 and Backlog Rule 1 both require an
ADR before any product-code edit, however small.

**Decision.** Playwright (`KO/playwright.config.ts`, `KO/e2e/**`) is the
Layer C harness. It is authorized to add `data-testid` attributes — and
**only** `data-testid` attributes — to eight named components:
`CreateNoteModal`, `JobProgress`, `NoteView`, `FlashcardsView`,
`LibraryChat` + `ScopePicker`, `StaleQueue`, `Dashboard`, and `ChatWidgets`
(`ChatInput`). These are additive markup only: no rendered string changes,
no component logic changes, no change to any identifier in
`frontend/STORAGE-IDENTIFIERS.md` (I-DE9). Every Playwright selector must
resolve to a `data-testid` or an existing `aria-label` — never body copy —
which is grep-checkable (AC-8 in `DE2E-SPEC.md`). `StaleQueue`'s native
`window.confirm` is handled by the harness, not replaced with a custom
dialog.

**Amendment, 2026-08-16.** `Dashboard.tsx` and `ChatWidgets.tsx` added to
the authorized list after DE2E-D2 groundwork found two of the ADR's own
target journeys unreachable under the original six-file list: row 1's
note-creation flow is driven by `Dashboard.tsx`'s source-picker buttons and
its own `JobOverlay` (a separate component from `JobProgress`, which row 1
never actually renders — `JobProgress` is only used by `FlashcardsView` and
an unrelated setup modal), and the N-of-M scope indicator's journey cannot
send a chat message without `ChatWidgets.tsx`'s `ChatInput`. Same
constraints as the original six apply without exception.

**Alternatives rejected.** *Selecting on rendered text or CSS classes* —
rejected: couples the suite to copy and styling, which are expected to
change independently of behavior, producing false-red failures that erode
trust in the gate. *A separate test-only component tree or `data-*` shim
layer* — rejected: more surface than six additive attributes, and it would
itself need characterizing. *Skip Layer C entirely* — rejected: rows 1, 3, 7,
13 and the N-of-M indicator are the only rows that exercise the actual user
journey end-to-end; A-core/A-model/B stop at the API boundary.

---

### ADR-26 — The read contract gains a `locator`; `md_path` leaves it **[NEW, 2026-08-16]**

**Status:** Accepted. Ratifies `DE2E-SPEC.md` §5.6 ADR-26. Gated on the
condition that document already states — **the DE2E baseline being
green** — which `DE2E-BACKLOG.md` DE2E-D3 now satisfies (commit `532a86f`,
`media-worker/tests_e2e/BASELINE-2026-08-16.md`, both AC-9 results
recorded). Unblocks `DE2E-BACKLOG.md` DE2E-E1; **ratifying this ADR
authorizes that task to start, it does not itself implement anything.**

**Context.** Invariant #2 requires a source-type-neutral way to locate a
citation inside a source; `DE2E-SPEC.md` §2.2 found the read contract has
none. `/retrieve` results carry `timestamp`, `chunk_index`, `frame_path` and
`md_path`, but `locator` — the field ADR-16 already committed to when it
generalized Phase F for a second source type — appears nowhere in the read
seam; its only occurrence in `server.py` is inside `/correct`, as a
video-timestamp disambiguator. Separately, `md_path` leaks a
container-absolute filesystem path
(`/home/goclaw/.goclaw/memory/entries/…`) into a contract capabilities
consume. Both defects share one root cause (§2.2): the read contract was
never updated to match what ADR-16 already decided the write side would
produce. Three `source_type` hardcodes compound this on the write side —
`server.py:463` (the `index_source` default), `:2016` (`_render_entry`
frontmatter) and `:2128` (the manifest) — each silently substituting
`youtube_video` rather than surfacing a missing declaration.

**Decision.** `/retrieve` and `/digest` results gain a `locator` field,
source-type-neutral per ADR-16's generalization, replacing `timestamp` as
the citation anchor for all source types — not just video. This ships behind
the existing `CKO_LOCATOR` flag (§5.2), shipped defaulting to `0` (off,
today's `timestamp`-only behavior unchanged) per the rollback contract's
I-NC47 requirement and Backlog Rule 4 (additive, flagged, one env var to
revert). `md_path` is removed from the read contract under the same flag —
a client that needs the entry file for a reason other than what `locator`
already covers has no sanctioned path today, and none is added here. The
three `source_type` hardcodes are replaced with an explicit rejection: an
entry with no declared `source_type` fails at index time instead of
silently defaulting to `youtube_video`. This is a write-time behavior
change gated the same way (`CKO_LOCATOR`), not a silent default swap.

**Follow-through, 2026-08-17.** `CKO_LOCATOR` defaulted to `1` for the live
dev stack, exactly the deferred step this ADR's own "Alternatives rejected"
anticipated: DE2E-D3's baseline was green, DE2E-E1's suite run confirmed no
existing assertion had to move, and the flip was checked against the real
corpus first (all 2882 live entries already declare `source_type`, so the
index-time fail-closed half introduces no failures). The e2e test stack
(`docker-compose.e2e.yml`) now pins `CKO_LOCATOR=0` explicitly rather than
inheriting `server.py`'s default, so the suite's own characterized baseline
stays exactly what it was tested against regardless of what the live stack
defaults to — same pattern `CKO_WRITER` already uses. Full A-core suite
re-run against that pin: 44/44 unchanged. `test_locator_contract.py`'s
on-path tests re-run against a live `CKO_LOCATOR=1` instance: 3/3 unchanged.

**Alternatives rejected.** *Add `locator` without removing `md_path`* —
rejected: leaves the filesystem-path leak in place for no reason once a
proper anchor exists; `DE2E-SPEC.md` §2.2 treats them as one defect, not two.
*Default `CKO_LOCATOR=1` immediately* — rejected at the time this ADR was
ratified: violates the rollback contract's own default-to-safe rule (§5.2)
and DE2E-D3's baseline was only just established; deferred until DE2E-E1's
suite run confirmed no existing assertion had to move (its own acceptance
test, I-DE2) — see the follow-through above, done 2026-08-17.
*Silently default `source_type` at index time forever* — rejected: this is
exactly F-39, the defect ADR-16's own preconditions (I-NC37/38/39) already
required closing before any second source type was written.

### ADR-27 — Capability authoring is two-track: data manifests are automated, code-bearing capabilities are human-reviewed **[NEW, 2026-08-29]**

**Status:** Accepted. Records a boundary; authorizes no build. Ratifying this
ADR does not implement Track B tooling — see "Decision" for the explicit defer.
Companion plans: `OPERATOR-CHAT-SPEC.md` §5, `FLASHCARDS-BACKEND-SEPARATION.md`.

**Context.** The capability platform's security rests on one invariant
(§ manifest-as-data, verified adversarially under P9-2): a manifest can never
introduce code the executor runs — `prompt_ref`/`schema_ref` are confined to
the registry root, and `deterministic.fn` resolves only against the
hand-written `DETERMINISTIC_FNS` dict (`media-worker/server.py:1916`). The
automated authoring path (gap → `POST /capability_gaps/<id>/author`, ADR-10/
ADR-19) has **no human in the loop by design**, so that sandbox is the *entire*
safety story for it. A live proposal (`OPERATOR-CHAT-SPEC.md`) asked whether
the gap loop could author capabilities that ship new TypeScript — a custom
renderer, a study widget, a new output type. Some specific-use-case
capabilities genuinely need such code, so a flat "no code" both under- and
over-answers: it forbids useful capabilities while leaving unstated *which*
path may write code and when it is reviewed.

**Decision.** Capability authoring is two tracks, distinguished by whether the
capability needs code the executor or bundle does not already contain:

- **Track A — data-manifest capabilities (automated, no human in the loop).**
  gap → draft → author → promote, model/agent-drivable end to end. Composes
  only *existing* primitives (`retrieve`/`render`/`llm`/whitelisted
  `deterministic`) and reuses an *existing* output renderer. `author` still
  lands `proposed`; `promote` to `active` remains the human sign-off ADR-19
  requires. This is the path shipped today and is unchanged by this ADR.
- **Track B — code-bearing capabilities (human-in-the-loop).** When a
  capability needs a new `DETERMINISTIC_FNS` entry, a new stage kind, or a new
  frontend renderer/UX module, the automated path must **not** author it. The
  gap analyzer emits a typed *implementation request*; a coding agent (ADR-10's
  development-layer activity) or an engineer implements it as a normal reviewed
  diff, and only then does a Track-A data manifest compose the new primitive.
  The executor invariant is preserved: it still only ever runs data +
  whitelisted fns; the autonomous loop never ships executable code into the
  running system or the browser bundle.

**Track B tooling is deferred, not authorized here** (Backlog Rule 1). Building
the implementation-request format before a real Track-B case exists would
design a schema against zero examples. The trigger to build it is concrete: the
first capability the automated path cannot express — a new output type with no
renderer, a `deterministic.fn` not in `DETERMINISTIC_FNS`, or a new stage kind.
Until then, that case's clean off-ramp (a "needs an engineer, here is what is
missing" result in place of a raw manifest-validation error) is the only Track-B
work worth doing, and it too waits for the first real occurrence to spec it.

**Alternatives rejected.** *Let the gap loop author code-bearing capabilities* —
rejected: this makes the registry-root + `DETERMINISTIC_FNS` sandbox no longer
the whole safety story, putting a code-generating agent on the path to
production with nobody in the loop; it is the boundary between "capability
platform" and "autonomous code deploy." *Forbid code-bearing capabilities
entirely* — rejected: bespoke-UX capabilities are legitimately useful, and
ADR-10 already sanctions coding agents as a reviewed development-layer activity;
the constraint is *who writes the code and when it is reviewed*, not whether
such capabilities may exist. *Specify the Track-B request format now* —
rejected as premature: deferred to the first real case per Backlog Rule 1.

---

### ADR-28 — Flashcards is a colocated vertical: the `cards` table stays in `artifacts.db`, and the substrate→vertical dependency is one-way and CI-enforced **[NEW, 2026-08-29]**

**Status:** Accepted. Records the boundary; authorizes only the CI guards, the
`src/lib/learning/` frontend seam, and the `media-worker/capabilities/learning/`
Flask module carved from `server.py`/`artifacts.py`. Companion plan:
`FLASHCARDS-BACKEND-SEPARATION.md`.

**Context.** Decoupling invariant #1 (`DECOUPLING-IMPLEMENTATION.md`,
`substrate knows nothing about capabilities`) already holds for the read path:
`index_source`, `/ingest`, `/retrieve`, `/digest`, and the capability executor
contain zero `card`/`flashcard`/`fsrs` references, and
`generate_flashcards.json` rides the same manifest rails as every other
capability. What remains is **physical colocation**: the `cards` table
(`media-worker/artifacts.py`) and its CRUD routes
(`/artifacts/notes/<id>/cards`, `/artifacts/cards/<id>` in
`media-worker/server.py`), the `COLLECTIONS.flashcards` member and card helpers
in the generic Store (`frontend/src/lib/db/index.ts`), the `Flashcard` type and
`"flashcards"` view union in `frontend/src/lib/types.ts`, `mergeCards` inside
the generic regeneration pipeline, the `cards: Flashcard[]` field in the
snapshot shape, and the `FlashcardSetOutput` renderer branch inside the generic
`NoteCapabilities` component all name the vertical from inside modules the
substrate must otherwise not know about.

**Decision.** Colocation is acceptable; hidden logic coupling and unlabelled
built-ins are not. The `cards` table stays in `artifacts.db` and its routes
stay in the same media-worker process — full extraction to a second store or
service is deferred until a second vertical exists (Backlog Rule 1). But the
seam is drawn and machine-enforced now:

- **CI-guarded one-way dependency.** A media-worker grep-test fails the build
  if substrate modules (`locator.py`, retrieval, `/ingest|/retrieve|/digest`,
  the capability executor) contain any `card`/`flashcard`/`fsrs` reference. A
  frontend ESLint boundary rule fails the build if anything outside
  `src/lib/learning/**` imports from it, or if `learning/**` reaches back into
  substrate internals it should not touch.
- **Vertical lives behind a marked boundary.** Frontend: `src/lib/learning/`
  owns `fsrs.ts`, the `Flashcard` type, `FlashcardsView`, the
  `FlashcardSetOutput` renderer, `mergeCards`, and the card helpers. Backend:
  `media-worker/capabilities/learning/` owns the card routes and the `cards`
  schema fragment, imported by the app but never imported *by* substrate code.
- **Extension over enumeration.** Every place the substrate currently *names*
  the vertical becomes a registry the vertical writes into at startup: Store
  collections, output renderers, snapshot contributors, note-view rail. A
  registry with one registrant is only accepted if it is *cheaper at the call
  site* than the branch it replaces; otherwise it is decoration, not
  abstraction, and the hardcoded branch is retained.

**Non-goals.** Not an extraction; not a plugin framework; not a second
deployable; no FSRS behaviour change; no change to the regeneration
do-not-modify rules for card state (`due`/`stability`/`reps`/`lapses`/`state`).

**Alternatives rejected.** *Extract `cards` to its own store now* — rejected as
premature abstraction: an interface validated by exactly one caller is a
guessed contract, and the shared `artifacts.db` is not a contention point.
*Leave colocation implicit and rely on review* — rejected: invariant #1 is
already true for the read path but was drifting on the write path, and review
does not catch the next such drift; the guards make the invariant a build-time
error, not a review comment.

---

### ADR-29 — Operator chat is a distinct goclaw agent with a fenced lifecycle tool profile **[NEW, 2026-08-29]**

**Status:** Accepted. Authorizes the `operator` agent entry in
`goclaw/goclaw.json5` and the thin tool wrappers over the existing
media-worker capability endpoints. Companion plan: `OPERATOR-CHAT-SPEC.md`.

**Context.** Library chat and capability management are different tasks with
different toolsets and different mental models. Library chat is grounded QA
over the corpus (R1: deterministic pre-retrieve → synthesize), and its tool
surface is retrieval. Capability management drives the lifecycle
(gap → draft → author → promote), and its tool surface is the registry, not
retrieval. Mixing both in one agent leaves the library agent one prompt away
from firing lifecycle tools it should never touch (ADR-19), and forces the
learner to see registry affordances irrelevant to their task
(`capabilties-UI-feedback.md`). goclaw already speaks multi-agent by design:
`GoclawClient` addresses sessions by `agentId`
(`frontend/src/lib/chat/goclawClient.ts`), so a second agent is a config +
allow-list entry, not new transport.

**Decision.** A new goclaw agent with `id: "operator"` is added to
`goclaw/goclaw.json5`, with a system prompt scoped to the capability lifecycle
and a tools allow-list containing only the lifecycle surface: `list_gaps`,
`propose_capability` (already exposed), `request_capability` (already exposed),
`draft_capability`, `author_capability`, `list_capabilities`, `list_runs`,
`promote_capability`. Each new tool is a thin wrapper over an existing
media-worker endpoint (`GET /capability_gaps`,
`PATCH /capability_gaps/<id>`, `POST /capability_gaps/<id>/author`,
`GET /capabilities`, `GET /capabilities/<name>/runs`,
`POST /capabilities/<name>/promote`) — no new endpoints are introduced, and the
server-side guardrails they inherit are load-bearing:

- `author_capability` writes files only as `proposed`, validates the manifest,
  is create-only (rejects name/ref collisions), and never executes
  (`media-worker/server.py`).
- `promote_capability` is the *only* path to `active`, requires a succeeded run
  as evidence, is append-only (ADR-19), and in operator chat it stays a
  **human confirm** — the model never fires it autonomously (ADR-11).
- Manifests remain data, never code: `prompt_ref`/`schema_ref` confined to the
  registry root, `deterministic.fn` resolvable only against `DETERMINISTIC_FNS`
  (ADR-27's Track A invariant).

The library agent's allow-list is unchanged, and the operator tools are
unreachable from `agentId: "default"`; the fence is symmetric.

**Alternatives rejected.** *Extend the library agent's allow-list with
lifecycle tools* — rejected: puts the retrieve-and-answer agent one prompt away
from mutating the registry, and dilutes its system prompt against its own
grounding contract. *Build a separate transport for operator actions* —
rejected: `GoclawClient`'s `agentId`-scoped sessions are exactly the multiplex
this needs; a second transport would duplicate session store, streaming, and
the confirmation gate for no gain.

---

### ADR-30 — The operator surface is an IA regrouping, not a role or an auth boundary **[NEW, 2026-08-29]**

**Status:** Accepted. Authorizes the `/operator/` route group and the nav
regrouping that moves the capability registry out of the learner path.
Companion plan: `OPERATOR-CHAT-SPEC.md` §1, §4.

**Context.** The same human operates and learns; there is no second persona,
and the app is single-tenant. The confusion `capabilties-UI-feedback.md`
records is not that the wrong person sees the registry — it is that the
registry, gaps, promotion affordances, and raw JSON sit on the learner's path
(Dashboard / Notes / Flashcards / Chat) while none of them help the learner
learn.

**Decision.** The frontend introduces an operator *section* — a route group
under `/operator/` — that houses the existing `Capabilities.tsx` registry page
and the new operator chat (ADR-29). The learner nav no longer surfaces the
registry directly; a single "Operator" entry (or equivalent) is the sole
learner-visible affordance for reaching the section. This is **information
architecture only**:

- No authentication, no login, no role-gating, no permissions checks. The
  operator section is a URL prefix, not a security boundary.
- Learner-facing capability *invocation* is unchanged — capability outcomes
  still render inline on a note via `NoteCapabilities.tsx`. The registry never
  appears in the learner path.
- Nothing prevents a bookmark or a deep link to an operator route; the section
  is discoverability, not enforcement. If a real second persona ever emerges,
  auth is layered on top without moving code.

**Alternatives rejected.** *Introduce role-based access on the operator
section* — rejected: single-tenant, single-persona; adds an auth surface with
no threat model to answer to, and defers the actual fix (IA) behind a login
flow. *Keep everything in one nav and hide by convention* — rejected: the
feedback note is that the convention is already invisible; the fix is a named
place to put operator concerns, not a subtler hiding of them.

---

## 5.2 Rollback contract **[NEW v3.0 — I-NC47]**

The requirement is that **today's system keeps working while tomorrow's fails.**
Today's system means three things simultaneously: video ingest writes a correct
CKO, goclaw answers chat, and the Gemini oracle harness runs. Each flag below
defaults to the behavior that satisfies all three.

| Flag | Default | Protects | Reverting costs |
|---|---|---|---|
| `CKO_WRITER=goclaw\|media-worker` | `goclaw` | ADR-1. Both writers coexist for the whole differential window; the bash path is not deleted until AC-23 has passed on ≥3 sources | one env var + restart |
| `CKO_TYPE_MAP=legacy\|table` | `legacy` | I-NC43. `legacy` = today's filename inference | one env var + reindex |
| `MW_TOKENIZE_AT_INGEST` | `0` | I-NC44. Off = `token_count` computed on demand | one env var |
| `CKO_LOCATOR` | `1` (flipped 2026-08-17, was `0`) | Phase F. Off = `timestamp` only, exactly as today | one env var; a reindex is not required (`locator` is computed from the already-indexed `timestamp` column at read time, not a stored column) |
| `DIGEST_WINDOWED` | `0` | I-NC45. Off = `/digest` returns raw chunks and `digest.sh` is untouched | one env var |

**Recovery below the flags.** **[V]** `/reindex_all` (`server.py:923`) rebuilds
`retrieval.db` — including `chunks_fts` and `chunks_vec` — from the entries,
which are the system of record. That covers every derived-state error. It does
**not** cover a bad *write*, which is precisely what `CKO_WRITER` exists for:
while it is `goclaw`, no new code can corrupt the corpus.

**Genuine one-way doors, after the above.** Two remain, and both already carry
plans: the `artifacts.db` migration (ADR-4, export path in §7.6) and the
frontend's storage identifiers (pinned by I-NC41, so not a door in practice).
Phase F stops being a door once I-NC45 makes `locator` additive.

**The 3am test.** Every failure in this program is reverted by setting one
environment variable and restarting one container. An operator who understands
none of the above can restore service by setting all five flags to their
defaults.

---

## 6. Interface contracts

Contracts, not implementations. Every route below is under the `/api/cko`
prefix at the shared origin.

### 6.1 Ingestion

#### 6.1.1 `POST /ingest` → `202`

Request: a source URL, an explicit `visual` flag (I-NC2), and an optional
`force` flag (I-NC1). Response: a job id and the resolved `source_id`
(I-NC24), returned **before** any long work begins.

Behavior:
- If the source is already ingested and `force` is absent, the response reports
  the existing `source_id` in a terminal `already_ingested` state, with **no**
  acquisition, transcription or visual pass (I-NC1).
- `visual: false` for a CKO source is rejected (I-NC2).
- The transaction is: acquire → transcript (captions, else ASR) → visual pass →
  bounded enrichment → entries + manifest (+ sidecar) → projection → terminal.
- Enrichment failure degrades to empty and never blocks the write (I-CKO3).
- A **projection failure is a user-visible failure**, not a success with a
  warning: an ingest that is unqueryable must not report success
  (`CKO-SPEC.md` §5, AC-3).

#### 6.1.2 Identity

`source_id` is assigned by media-worker, returned in the ingest response, and
never derived client-side or in a second code path (I-NC24). It matches
`^[A-Za-z0-9_-]{6,64}$`. Assignment rejects an id that is a prefix of, or
prefixed by, an existing id — the entry cleanup globs on it. Chunk-level
identity remains `(source_id, content_type, chunk_index)`; no artifact may key
off `retrieval.db` rowids (I-CKO2).

#### 6.1.3 Job resource

`GET /jobs/{id}` reports: state (`queued|running|succeeded|failed|
already_ingested`), the current stage, per-stage timing, a terminal error when
failed, and the resulting `source_id`. States are terminal-stable: a completed
job's record survives restart. Job records are ephemeral by the ownership table
and may be pruned by age, but not while a client may still be polling.

#### 6.1.4 Non-CKO uploads

PDF/DOCX uploads produce non-CKO notes and confer no CKO identity (ADR-8). They
must not create entry files, a manifest, or `chunks` rows. Audio upload is not
in v1.

### 6.2 Concurrency and admission

1. **One active ingest.** The GPU and the model server are single-slot. A second
   ingest queues; the queue depth is bounded and visible.
2. **Reinspection during ingest is unavailable**, and the UI states so rather
   than surfacing a raw `503` (**[V]** the endpoint takes the ingest lock
   non-blocking).
3. **Indexing is serialized.** `/index` and `/reindex_all` take the same lock
   scope; a concurrent request is rejected with a documented status, not
   interleaved. **[V]** Indexing is unprotected today and `CKO-SPEC.md` §5
   already flags it.
4. **Capability runs are bounded** by count and wall-clock budget (I-NC32), and
   share the model server's single slot with ingest enrichment.

### 6.3 Read path

#### 6.3.1 `POST /digest`, `POST /retrieve`

Unchanged in ordering, ranking, slot reservation and correction-overlay
semantics, with **one additive change**: `chunk_index` is present on every chunk
and every result (I-NC26). The corrections overlay continues to apply only
`active` records, response-only, never mutating stored content.

The overlay gains one behavioral change, from I-NC21: candidate ordering is
**tier first, then `created` ascending, then span length**. **[V]** Today it is
span length only. This is a read-path change to a function whose ordering
semantics were previously fixed by measurement, and it requires its own
regression fixture (AC-24).

#### 6.3.2 Source state — `GET /source/{sid}` and `GET /sources`

`GET /source/{sid}` returns the manifest, a corrections summary, `visual_status`
(§6.7), and a strong `ETag` per I-NC20. `If-None-Match` yields `304`.

`GET /sources` returns one row per source — `source_id`, `etag`,
`visual_status`, chunk counts, ingest timestamp — in a **single** response, so
the dashboard resolves staleness for the whole library in one request (I-NC20,
AC-20). Per-source conditional GET is the drill-down, not the sweep.

#### 6.3.3 `GET /frames/{sid}/{name}`

Read-only frame delivery from media-worker (I-NC23). Requirements, which do not
come free from a static-file helper and are the reason the existing goclaw route
is 34 lines rather than one: reject any path resolving outside the frames root;
serve only `.jpg`/`.jpeg`; `404` for directories and misses; long-lived
immutable caching. Frames are content-addressed by `(source_id, sequence)` and
are replaced wholesale on re-ingest, so cache lifetime must be reasoned about
against re-ingest, not assumed infinite.

### 6.4 Corrections — `POST /correct`

Unchanged: snapshot-first resolution, locator only to disambiguate, the original
never mutated. **Four additions:**

1. **`If-Match` support** (I-NC21). A stale ETag is rejected with `412`. This is
   a new status-code convention for an endpoint that currently returns `200`
   with a status in the body; the mixed convention must be documented rather
   than left for a client to discover.
2. **User-tier enforcement** (I-NC28). `author` matching `user:*` forces
   `proposed`; an explicit `active` from such an author is `400`. The
   substring-vs-whole-chunk heuristic remains for oracle callers, whose
   behavior must not change.
3. **Serialized write** (I-NC27). The lock is held across read, merge and
   rename, by every writer in every container.
4. **`content_type` remains `{transcript, visual}`** until the second-source
   phase (§6.10).

### 6.5 Promotion — `POST /correct/promote`

The mechanism I-NC22's policy requires (ADR-5). Contract:

- **Input:** `source_id`, the target record's identity, and the oracle evidence
  (agreement tier and run version) justifying promotion.
- **Match key:** `(content_type, chunk_index, normalize(original_text),
  normalize(corrected_text))`, where `normalize` collapses whitespace runs and
  trims — **[V]** the aggregator already normalizes this way and the store does
  not, so the normalization must be declared once, here, and used by both sides.
- **Gate:** promotion is accepted only for agreement tiers the audit aggregator
  classifies as unanimous. Majority evidence leaves the record `proposed`.
- **Effect:** appends a new `active` record that supersedes the proposed one and
  cites it, plus the promoting run's version. The proposed record is retained
  (ADR-5, I-CKO8). Promotion never rewrites history.
- **Idempotency:** promoting an already-promoted record is a no-op success.
- **No auto-promotion.** Nothing promotes without an oracle pass having produced
  the evidence.

### 6.6 Artifacts — `/artifacts/*`

Generic CRUD over `artifacts.db` (I-NC29) backing notes, blocks, cards, quiz,
attempts, chat turns, folders and capability run records. Requirements:

- **Provenance is mandatory on generated rows** (I-NC6): the triple, the
  `frame_path`, and `verbatim`.
- **Merge keys are stored, not recomputed**: `genHash` per block (I-NC18) and
  `stableKey` per block/card (I-NC19, I-NC9). A merge key absent from a row is
  the user-authored signal and must be preserved as absent.
- **Scheduling fields are never written by regeneration** (I-NC9).
- **`sourceStamp`** is stored per generated artifact and is the ETag captured at
  generation (I-NC20). **[AMENDED — P3-2b.]** A companion `sourceStampParts`
  is stored alongside it, holding the four inputs the ETag hashes (manifest,
  corrections and sidecar content digests, plus the projection generation
  counter). `sourceStamp` itself is unchanged and is still exactly the ETag.
  *Why:* the hash answers "did anything change" and cannot answer "what
  changed". `/reindex_all` bumps the generation counter for every source, so on
  the ETag alone the documented CKO recovery procedure marks the entire library
  stale and invites a full regeneration — 88-267 s of model time per note — for
  a change that moved no manifest, correction or sidecar byte. With the parts, a
  generation-only delta is identifiable as "frames may have moved" and is
  answered by re-running frame enrichment. Absence of both fields means
  *unknown*, never *stale*.
- Never touched by `/reindex_all`; own export/restore (§7.3).

### 6.7 `visual_status` — fixed thresholds

Derived from the manifest, never from `visual_pass` (I-NC3):

| Condition | `visual_status` |
|---|---|
| `visual_distinct_count` absent from the manifest | `unknown` |
| `frames_with_content == 0` | `absent` |
| `visual_distinct_count <= 1` | `absent` |
| `frames_with_content >= 5` **and** `visual_distinct_count >= 3` | `complete` |
| otherwise | `partial` |

`unknown` must never be reported as `complete` (F-17). The thresholds are
calibrated against the measured corpus: **[V]** 58 of 59 sources exceed one
distinct visual, and the single known degenerate source has
`frames_with_content: 1, visual_distinct_count: 1`. AC-4 tests exactly this
table, and a source that lands `absent` or `unknown` must be surfaced as
degraded rather than silently accepted.

### 6.8 goclaw — vendored fork

The fork vendors **two** repositories (F-12): goclaw at its pinned ref and
cortex at its pinned ref, resolved by a `replace` directive. The build must not
depend on network access to a third-party host at image-build time. The nine
patches become commits on a vendored branch with the upstream ref recorded, so
later work (frames-route removal, WS consumption, router retirement) is ordinary
version control rather than text-patch maintenance.

### 6.9 Capability manifests and the executor

The manifest is **[P]** and is the least-specified artifact in the program
(F-19). It is load-bearing for three phases and for generated capabilities, so
the following is contract, not illustration. A manifest declares: name; integer
version; input type and scope; output type and schema reference; declared worker
context needs; and an **ordered stage list** — a list, not a flat config,
because a capability needing a derived query requires
`llm → retrieve → llm`. Each stage declares its failure policy: validate, retry
at most once, then degrade (I-CKO3).

Required and currently unspecified — none may be left to the implementer:

1. **Registry location and trust.** One registry root. The executor loads
   manifests only from it and resolves `prompt`/`schema` references only within
   it (I-NC31). A reference that escapes the root is rejected, not normalized.
2. **Versioning.** Version is part of a run's identity. A generated manifest
   enters as `proposed` and is not runnable until promoted. **[AMENDED —
   ADR-19:** the promotion mechanism is `POST /capabilities/<name>/promote`,
   evidence-cited operator sign-off recorded in `artifacts.db`, scoped to
   the exact `(name, version)` — not the corrections gate.**]**
3. **Scope.** `scope: source` only, in v1. **`scope: corpus` is prohibited** —
   **[V]** the corpus is 2 908 chunks against a 32 768-token context, so a
   corpus-scoped digest cannot fit and would fail as truncation rather than as
   an error.
4. **Budgets and cancellation** (I-NC32): per-stage timeout, per-run wall clock,
   and a terminal state on exhaustion.
5. **Run records** in `artifacts.db`, because the registry UI shows run history
   and history of a non-reproducible act is not derivable (§2.4).
6. **Determinism claim.** "Deterministic" means **routing and planning only.**
   Worker output is not reproducible at temperature 0.3, and llama.cpp is not
   bit-reproducible even at 0. Any validator built on an output-determinism
   assumption is wrong.

### 6.10 Second source type

Three places hard-code the video assumption, not one (F-20): `/correct`'s
`content_type` validator; the filename-based content-type derivation; and the
frame-path derivation that assumes a visual chunk has a `.jpg`. The locator
generalization is designed against two real source types and not before
(I-NC12; `CKO-SPEC.md` §7).

Pre-registered boundary case (F-21): **n = 1**. A single image is one chunk with
no timeline, so windowing is a no-op, the digest returns one row, and
whole-source synthesis and pinpoint retrieval collapse to the same operation.
**[V]** With the current window predicate that source renders as *entirely
empty*. Every invariant written for multi-chunk sources is checked against n=1
before the phase ships — a policy wrong at n=1 is usually wrong in the interior
too, invisibly.

### 6.11 goclaw runtime contract

goclaw's unique contribution is the decision layer, not the endpoints.
Cross-source retrieval, reinspection and corrections are plain HTTP on
media-worker; what only goclaw has is bounded multi-turn tool orchestration plus
session history.

Use goclaw for open-ended and cross-source questions, frame reinspection,
conversational corrections, multi-hop follow-ups and NL capability invocation.
Not for ingestion, not for note generation, not for any operation where the user
already knows what they want.

**[V] Remove the agent dropdown.** Upstream agents differ by model, workspace,
tools and system prompt, and **each agent owns its session history**; the
deployed config declares exactly one agent, so it is dead UI. Repurposing it as
a worker selector would be wrong — switching worker mid-thread must not discard
the conversation. Worker selection belongs in Settings or in the manifest.

**The WS message contract is [P] and must be captured against the vendored fork
before the chat phase begins.** No task may assume its shape.

---

## 7. Operational policy

### 7.1 Deployment

One reverse proxy, one origin (ADR-6). media-worker gains a route through the
proxy; it does not gain a published host port. The packaging question
(hosted-only versus desktop-against-remote-origin) is escalated in §10 and
**blocks AC-1's evaluation**, because AC-1 means different things in a browser
tab and in a packaged app with a `file://`-class origin.

### 7.2 Concurrency

Per §6.2: one active ingest, serialized indexing, bounded capability runs,
reinspection unavailable during ingest and stated as such.

### 7.3 Recovery, backup, and the 3am operator

`CKO-SPEC.md` §5 promises the on-call operator three things: run the corpus
export; run `/reindex_all` to rebuild all derived state; disable any Level 1
behavior with one environment variable. This program **adds a second store**, so
the contract extends (ADR-4):

1. **Corpus export** covers `entries/` (including manifests, corrections and
   sidecars) and `frames/`. It is the rollback plan for the CKO. Re-ingestion is
   not a rollback plan: ASR output is not reproducible and sources disappear.
2. **`artifacts.db` export/restore is a separate, equally mandatory tool.**
   `/reindex_all` does not restore it and must never touch it.
3. **Parser and projection defects are repaired by fixing the parser and
   re-running the projection** — never by re-ingesting (I-CKO1).
4. Nothing in this program may require understanding extraction internals to
   restore service.

### 7.4 Degradation contract (I-NC33)

Stated per surface, because moving artifacts server-side widens the blast radius
well beyond v1.0's grounding ladder (F-27):

| Surface | media-worker down | llama-server down | goclaw down |
|---|---|---|---|
| Read a note | **unavailable** | available | available |
| Review cards (FSRS) | **unavailable** | available | available |
| Generate / regenerate | unavailable | unavailable | available |
| Ingest | unavailable | degrades: no enrichment (I-CKO3) | available |
| Per-note chat | falls back digest → outage (I-NC11) | unavailable | available |
| Agentic chat | unavailable | unavailable | **unavailable** |
| Frames | **unavailable** | available | available |
| Oracle audit arm | unavailable | available | **available** (AC-16) |

The first column is the honest cost of ADR-4 and must be shown to the user as an
outage, never as an empty library.

### 7.5 Trust boundary (I-NC34, I-NC31)

**[V]** Today media-worker has no published port, and the model's reach is six
allowlisted scripts behind metacharacter rejection in an unprivileged container.
This program exposes media-worker — a **root** process with the GPU, the corpus
volume and `subprocess` — through a shared origin, and later lets it execute
model-authored plans. Before any endpoint is exposed:

1. **Authentication** on the media-worker route. "Single user on Tailscale" is a
   deployment fact, not an authorization model.
2. **CSRF protection** on every mutating method. Once the SPA and the API share
   an origin, `POST /reindex_all`, `POST /ingest` and `POST /correct` are one
   `fetch` away from any script on the page.
3. **Method scoping.** Destructive and expensive operations (`/reindex_all`,
   `force` re-ingest) are separately gated from ordinary reads.
4. **Executor sandbox** (I-NC31): no shell, no writes outside a per-run scratch
   directory, registry-rooted reference resolution, no code execution at any
   trust level.
5. **Model-supplied values are never interpolated into a path, a command or a
   query.** The existing allowlist gate exists because this was already judged a
   real risk once.

### 7.6 Migration and rollback

Every prior program shipped behind a flag defaulting to current behavior, with
one-variable rollback (I-CKO5). Two changes here cannot honour that, and must
carry explicit migration plans instead:

- **Artifacts moving server-side (ADR-4).** Requires a dual-read window (server
  authoritative, local store retained read-only), an export path back out, and a
  documented point of no return. Data has moved; a flag cannot un-move it.
- **The CKO write path moving to media-worker (ADR-1).** Reversible only while
  the goclaw tools remain in the image. They are frozen, not deleted, until the
  differential test (AC-23) has passed on a full re-ingest of the hand set.

Everything else in the program ships behind a flag defaulting to current
behavior.

### 7.7 Document control

**[V]** All specification documents are gitignored and untracked (commit
`db31846`), so an authority document can be silently rewritten with no diff — in
a program whose entire method is citing numbered invariants (F-22). Plan §5
decision 6 recommends the opposite of what the commit did. This spec and its
backlog must be version-controlled, or the invariant numbers they publish cannot
be trusted to mean the same thing twice.

### 7.8 Observability

Neither source document specifies any. Minimum, because three product surfaces
already depend on answering these questions:

1. **"Why is this note stale?"** — the source state that changed, and when.
2. **"What produced this card?"** — the run id, manifest name and version.
3. **"What is ingest doing?"** — current stage and elapsed time, per §6.1.3.

Requires: a request id propagated across the proxy, one structured log line per
ingest stage and per capability run, and the run records of §6.6. No metrics
system is mandated; the three questions are the acceptance bar.

---

## 8. Acceptance criteria

AC-1–20 retain v1.0's numbering. Amendments are marked; AC-21–28 are new.

| # | Criterion |
|---|---|
| AC-1 | The product surface reaches ingest, digest, retrieve and the text-worker endpoint through the shared origin with no CORS error, **evaluated from the packaging chosen in §10 Q-2** — a browser tab is not evidence for a packaged app. **[AMENDED — F-15.]** |
| AC-2 | A structured-output call through media-worker's new Python text-LLM client returns schema-valid JSON on 10/10 attempts. **[AMENDED — F-13, F-26:** rescoped from NitroAI's engine adapter; preceded by a spike confirming the pinned build's JSON-schema support.**]** |
| AC-3 | Ingesting the same URL twice produces one `source_id`, and the second request performs no acquisition, transcription or visual pass — verified by absence of the work, not by response equality. A projection failure produces a user-visible failure, not a success. **[AMENDED — F-2.]** |
| AC-4 | Every CKO source has a `visual_status` computed by §6.7's table, and any source landing `absent` or `unknown` is surfaced as degraded. No silent frameless source. **[AMENDED — F-17.]** |
| AC-5 | For a video ≥ 20 min the generated note contains ≥1 section per timeline window, including empty ones. Verified against the recorded middle-drop case. |
| AC-6 | No window-header string appears in any persisted block or rendered UI. |
| AC-7 | 100% of generated cards carry the provenance triple and a `verbatim` flag. Frame coverage is **measured, not thresholded**, under digest grounding — **[V]** only 1400 of 2908 chunks (48%) carry a `frame_path`, so a fixed target is unmeetable by construction. An ≥80% frame target applies only to fact grounding (I-NC17). |
| AC-8 | Frames survive a markdown round trip. |
| AC-9 | The comparison instrument has a NitroAI arm (I-NC16) and NitroAI matches or beats the goclaw baseline on the hand set across **3 consecutive runs of ≥5 videos each, spanning ≥7 days, with zero regressions**. **[AMENDED — ADR-9:** gates goclaw freeze and retirement **only**; no other phase depends on it.**]** |
| AC-10 | After regeneration, a card reviewed 5× retains its scheduling state. |
| AC-11 | Regenerating a note containing user edits never overwrites the body without confirmation. |
| AC-12 | A non-video source and a video coexist in the CKO with correct per-type locators and correct ordering. |
| AC-13 | A 30-video batch audit produces one reviewable stale queue, not 30 modals. |
| AC-14 | Editing synthesized prose (`verbatim: false`) offers no write-back affordance and issues no correction request. |
| AC-15 | Editing a `verbatim: true` artifact and accepting the prompt produces a `proposed` record with a `user:` author, and the original chunk is unmodified (I-CKO8). |
| AC-16 | The full oracle audit arm completes with the goclaw container stopped. |
| AC-17 | Editing one block in a generated note, then regenerating, preserves that block and replaces the others — verified per block, not per note. |
| AC-18 | A hand-written block added to a generated note survives regeneration with no confirmation prompt (I-NC18). |
| AC-19 | Applying a correction to a generated note moves it to Stale, and regenerating from Stale with no user edits completes without any confirmation prompt. |
| AC-20 | Dashboard staleness for a 59-source library resolves in **one** request, fetching no digest. **[AMENDED — F-18.]** |
| AC-21 | **[NEW — F-9.]** The goclaw baseline is recorded before any NitroAI answer surface exists, using the instrument's documented K. The instrument's `--k` default and its documented K agree — **[V]** they do not today (default 2, documented 3). The NitroAI arm has its own session teardown and does not shell into the goclaw container. |
| AC-22 | **[NEW — F-16, F-21.]** For every windowed render, placed + unplaced chunk counts equal the digest's chunk count. A source whose chunks all lack parseable locators renders every chunk in the unplaced section — never as an empty document. |
| AC-23 | **[NEW — F-1.]** Re-ingesting a known source through the ported media-worker write path produces entry files, manifest and sidecar **byte-identical** to the goclaw path's output, modulo exactly `ingested`, `summary`, `tags` and `ingest_timestamp` (the date-stamped and model-derived fields). Run on ≥3 sources including one with a degenerate visual pass and one exceeding 99 minutes. |
| AC-24 | **[NEW — F-8.]** With one active oracle correction and one active user-tier correction claiming overlapping spans in the same chunk, the oracle's text is the one that appears — including the case where the user's `original_text` is strictly longer. A within-tier tie resolves to the earlier `created`. |
| AC-25 | **[NEW — F-5, F-27.]** Two concurrent correction writers against the same source produce a file containing **both** records. Repeated 100× with no loss. |
| AC-26 | **[NEW — F-6.]** A correction submitted with a `user:` author and no explicit status is stored `proposed`. The same submission with an explicit `active` status is rejected `400`. An oracle-authored submission's behavior is byte-identical to today's. |
| AC-27 | **[NEW — F-7.]** A user `proposed` record, followed by an oracle pass that independently agrees at the unanimous tier, promotes to `active` and takes effect in the read path. The proposed record remains present and attributable. Promoting twice is a no-op. Absent the oracle pass, the record stays `proposed` and does not affect the read path. |
| AC-28 | **[NEW — F-3.]** A 3-file ingest submitted at once returns three job ids immediately, completes all three, and reports per-job terminal state. No request exceeds the proxy's timeout. Reinspection attempted during an ingest returns a stated unavailability, not a raw error. |

### 8.1 Acceptance criteria added in v3.0

| # | Criterion |
|---|---|
| AC-29 | **[NEW — F-34.]** Generation on the corpus's largest source reaches the model with **no content dropped**: the token count submitted equals the digest's measured token count. The head-truncation path is gone — demonstrated by a source whose final chunk contains a distinctive string that must appear in the model's input. **[V]** today 55% of that source is discarded before dispatch. |
| AC-30 | **[NEW — F-35.]** Token counts come from the tokenizer, not from character length. Measured against `/tokenize` on ≥5 sources spanning the size range, the budget's count matches within 1%. The two unit tests encoding `chars/4` are rewritten, not patched — they assert a ratio that is wrong for this corpus. |
| AC-31 | **[NEW — F-36.]** A note generated from a ≥30-minute source has exactly one overview and exactly one `## Key Takeaways`, with no duplicated headings across section seams. Verified on a source large enough to take the map path — **[V]** the current reduce step is skipped at that size. |
| AC-32 | **[NEW — F-38.]** Generation submits a job and returns immediately. Progress is observable, cancellation works, and a terminal state is reported. No generation call blocks a request for its full 88–267 s duration. |
| AC-33 | **[NEW — F-39.]** An entry whose frontmatter declares an unrecognised `content_type` fails indexing loudly. No entry is ever assigned a content type by filename inference. Regression: all 2,908 existing chunks retain their present classification. |
| AC-34 | **[NEW — F-40.]** Ingesting a source whose id is a strict prefix of an existing source's id leaves the existing source's entries intact. Run explicitly against a constructed prefix pair before any second source type exists. |
| AC-35 | **[NEW — replaces AC-9 under ADR-14.]** The quality gate no longer depends on retiring goclaw. **KnowledgeOS's note output is scored by the existing Gemini judge, on the same fixture set, at or above the goclaw baseline recorded in P0** — same instrument, same K, same anchoring, answer-fetch step substituted. A regression below baseline blocks the phase. This is the program's only comparative measure of generated quality; without it, generation ships unmeasured. |
| AC-36 | **[NEW — F-37, ADR-17.]** No window-header string appears in any persisted block or rendered surface. `### [00:00]–[03:00]` is the named failure case. Simultaneously, every timeline window is represented in the note — coverage and cleanliness are tested together, because each prompt measured satisfied exactly one. |
| AC-37 | **[NEW — F-42, I-NC41.]** After the rename, an installation carrying pre-rename notes, flashcards and FSRS review history opens with all of it present. Verified by renaming against a populated store, not an empty one. |

### 8.2 Acceptance criteria from the implementation simulation

| # | Criterion |
|---|---|
| AC-38 | **[NEW — S1, I-NC42.]** Before any porting begins, a serialization-parity harness reproduces the incumbent writer's exact bytes for: a title with non-ASCII, a title with embedded quotes and backslashes, a multi-tag array, an empty tag array, and a summary containing a newline. **This runs as the first task of P1**, and its failure is a specification finding, not a porting defect. |
| AC-39 | **[NEW — S4, I-NC45.]** With `DIGEST_WINDOWED=0`, `/digest`'s response is byte-identical to today's for all 59 sources, and `digest.sh`'s rendered output is byte-identical to its pre-change output. goclaw's deep-dive answer path is exercised end to end, not merely the endpoint. |
| AC-40 | **[NEW — S3, I-NC44.]** Ingest completes successfully with llama-server stopped. `summary` and `tags` are empty (I-CKO3) and `token_count` is absent; the entry, manifest and chunk rows are otherwise correct, and the note budget resolves by computing the count on demand. |
| AC-41 | **[NEW — S6, I-NC47.]** With all five §5.2 flags at their defaults, the full pre-change behavior is reproduced: a video ingests to a correct CKO, goclaw answers a deep-dive, and the oracle harness completes. Run as a regression gate at the end of **every** phase, not once. |
| AC-42 | **[NEW — S2, I-NC43.]** Every `type` value in the corpus resolves through the mapping table to the content type it has today — all 2 908 chunks unchanged. An unlisted `type` fails indexing loudly. No code path splits `type` on a delimiter. |

---

## 9. Sequencing — one phase ladder

**[D]** v1.0 §7 and the implementation plan §4 used two incompatible ladders
with the same numbers (F-25). Both are superseded by this one. Ordering
principle, retained from the plan: **every model-routed feature comes as late as
possible, and the deterministic path lands first.**

| # | Phase | Deliverable | Gate |
|---|---|---|---|
| **P0** | **Foundations** | Reverse proxy + single origin + trust boundary; media-worker reachable; frames route in media-worker; vendored fork (goclaw + cortex); **goclaw baseline recorded**; corpus export verified restorable; **`LICENSE` + Node/Vite toolchain (ADR-15)** | AC-1, AC-16, AC-21; I-NC23, I-NC34 |
| **P0.5** | **Transfer and rename** | Frontend moves in as **KnowledgeOS**; quiz/podcast/TTS/transcribe/embed removed; `LocalSetupModal`'s async pattern salvaged **before** deletion; **storage identifiers pinned (I-NC41)** | AC-37; ADR-13, ADR-15 |
| **P1** | **Ingest ownership** | CKO write path moved to media-worker; async job API; idempotency; **`source_id` charter + validation**; **`content_type` from frontmatter**; **`source_type` explicit**; `visual_status`; `chunk_index` on the wire; `token_count` in the manifest; `GET /source/{sid}` + `GET /sources` | AC-3, AC-4, AC-20, **AC-23**, AC-28, AC-33, AC-34 |
| **P2** | **Generation stack** | Retarget to llama-server; **measured token budget replacing `chars/4`**; over-budget windows instead of truncating; reduce-step fix; merged prompt at `PROMPTS_VERSION` 2 | AC-29, AC-30, AC-31, AC-32, AC-36 |
| **P3** | **Deterministic notes** | Block model gains provenance + `frame` type; note body from the digest with ported windowing; frames and timestamps; markdown round trip. **Matches today's output, grounded on the CKO** | AC-5, AC-6, AC-7, AC-8, AC-22, **AC-35** |
| **P4** | **Server-side artifacts** | `artifacts.db`; store over HTTP; staleness queue; regeneration preserving scheduling and edits; **FSRS migration out of IndexedDB**; **migration + rollback path (§7.6)** | AC-10, AC-11, AC-13, AC-17, AC-18, AC-19 |
| **P5** | **Write-back** | `If-Match`; user-tier enforcement; corrections locking; tiered overlay resolution; promotion endpoint | AC-14, AC-15, AC-24, AC-25, AC-26, AC-27 |
| **P6** | **Capability layer** | Manifest contract, registry, sandboxed executor, Python text-LLM client; **re-express P3's generators as capabilities**. **Does not depend on goclaw.** | AC-2; I-NC31, I-NC32 |
| **P7** | **Chat integration** | Per-note chat grounded on `/digest`; agentic corpus chat as a WS client of goclaw; goclaw HTML page **frozen, not deleted** (ADR-14) | AC-35 sustained across the window |
| **P8** | **Intent resolution** | NL → *proposal* → confirmation, scoped to the P5 capability registry (ADR-11, ADR-18); the six core video-agent commands remain direct `bash` invocations routed by `IDENTITY.md`, unchanged **[AMENDED — ADR-18.]** | routing accuracy ≥ the router's recorded baseline on the eval set |
| **P9** | **Second source type — PDF** | Phase F locator generalization; server-side extraction (new code); file-upload entry point. **Triggers `CKO-SPEC.md` Phase F** | AC-12; n=1 fixture (§6.10) |
| **P10** | **Coding agents** | Capability gap → spec → generated manifest → `proposed` → promotion | ADR-10; I-NC31 |
| **P11** | **Folders, subfolders, scoped chat** | Folder nesting + reparent-on-delete in `artifacts.db` (CKO stays folder-agnostic); `/retrieve` accepts a `source_id` set; advisory folder-scoped chat; "N of M searchable" indicator; explicit note-ingest (deferrable); hard scope boundary (optional fast-follow) | ADR-20, ADR-21, ADR-22 |

**Why P1 precedes deterministic notes.** The plan's deterministic-first ordering
is right and is preserved — P1+P3 together are that block. P1 exists as its own
phase only because **[V]** the write path does not exist where the plan assumed
(F-1); notes cannot be grounded on a CKO that ingestion does not populate.

**Why P2 precedes P3, which is new in v3.0.** The generation stack was assumed
sound and was not. **[V]** Four present-tense defects — head truncation,
mis-estimated budgets, a skipped reduce step, and a prompt that emits zero of
703 available timestamps — mean notes built on the current stack would fail
AC-5, AC-7 and AC-31 for reasons unrelated to the CKO. Fixing generation before
grounding it keeps those two failure classes separable.

**Why PDFs are last, and this is not negotiable.** ADR-1 and Phase F touch the
same ~400 lines. If both land together and AC-23's differential fails, the
failure has two candidate causes and neither can be isolated. **P1 must pass
AC-23 on ≥3 sources before P9 begins.** I-NC37, I-NC38 and I-NC39 are P1
deliverables for the same reason: they are cheap while there is one source type
and load-bearing the moment there are two.

**Why the fork conversion is P0.** Every later phase touches goclaw — frames
route removal, WS consumption, router retirement. Doing those as text patches
against a pinned upstream compounds a problem that is cheap to fix once.

**Highest-risk item, and it is not in the dataflow diagram: the write-path port
and the windowing port.** **[V]** The windowing encodes a *measured* fix — a flat
~40-chunk dump caused the model to cover only a video's start and end and
silently drop the middle, including the hands-on demos. A subtly wrong port
reintroduces that with no error. The write-path port is larger and is the only
writer of the system of record.
*Earliest failure signal:* AC-23's differential test in P1, and AC-22's
conservation count in P2, both of which fail loudly rather than silently. AC-22
is a strictly stronger signal than section-coverage diffing, because it detects
the dropped-chunk class (F-16) that coverage diffing cannot see.

---

## 10. Items requiring sign-off

Everything else in this document is decided. These are not.

| Q | Question | Blocks | Recommendation |
|---|---|---|---|
| **Q-1** | **I-NC21's conflict rule** — agreement tier beats recency. | P4 | **Sign as written.** It is the one invariant derived from principle rather than from this system, which is why it was flagged. v2.0 adds the two clauses that make it *total* (within-tier ties by `created`; tier evaluated before span length in the overlay), which was the real gap — the original rule was underspecified, not wrong. Reversing it changes no other invariant. |
| **Q-2** | ~~NitroAI packaging — hosted-only, or desktop app against a remote origin?~~ **RESOLVED 2026-08-03.** | **P0**, and AC-1's meaning | **Hosted-only.** Operator decision: no desktop app. Per ADR-6's own framing, this drops Electron, Tauri, *and* the Node server (`server/httpServer.mjs`, `standalone.mjs`, `ytdlp.mjs`) together — none of the three are an established gemma-openclaw dependency; all three exist only because P0.5's full transfer copied NitroAI's whole tree in. The Node server's one live function, YouTube-URL ingestion via its own yt-dlp bridge, is redundant with media-worker's own CKO ingest pipeline and was always going to be replaced by it once P2/P3 wires KnowledgeOS's generation to `/digest` — removing it now doesn't erode anything gemma-openclaw depends on today. AC-1 is evaluated from a browser tab from here on. |
| **Q-3** | **Cloud engine providers** — retained, or removed with `lib/engine`? | P6 | **Retain for now** (ADR-7). Removing them is a product decision that should be taken on its own merits, not absorbed into a refactor that happens to touch the directory. |
| **Q-4** | **Does `artifacts.db` ship before or after the parallel-run window?** | P4 | It is the program's first irreversible step (ADR-4). Recommendation: ship it **after** P3 has demonstrated note quality, so a rollback to the local store is still a rollback of an unproven feature rather than of the user's whole library. |

### 10.1 Open in v3.0

| Q | Question | Blocks | Recommendation |
|---|---|---|---|
| **Q-5** | **The markdown provenance carrier** — HTML comments, a fenced sidecar, or a companion JSON? | **P3**, and AC-7/AC-8 | **Decide before any block work begins.** Markdown has no native carrier for `chunkIndex` + `verbatim` + `stableKey` on a block, and **[V]** `Block` today has none of these fields. Every note written before the choice needs migrating after it. Recommendation: a companion JSON keyed by `stableKey`, because it survives a user pasting the markdown elsewhere — which HTML comments do not — and keeps the markdown clean for export. |
| **Q-6** | **Who renders the windows** — media-worker or the frontend? | P3 | §4.1 says only *"whichever component renders windows is the component AC-6 and AC-22 test."* Still undecided, and it determines where two acceptance criteria point. Recommendation: **media-worker**, so the ported windowing has exactly one home and the differential test in AC-23 covers it. |
| **Q-7** | ~~Monorepo or vendored subset?~~ **RESOLVED 2026-08-03.** | **P0.5** | **Full transfer.** NitroAI's checkout becomes historical; this repository is the sole location for all further frontend work. Operator decision, matching the recorded recommendation: ADR-13 already deletes a quarter of NitroAI's LOC, and the remaining UI diverges substantially under P3's block-model work regardless — a thin vendored subset hand-synced against a separate upstream would buy nothing and cost a permanent merge burden. |
| **Q-8** | ~~Which licence does this repository take?~~ **RESOLVED 2026-08-03.** | **P0** | **`AGPL-3.0-or-later`.** **[V]** no `LICENSE` file existed; the frontend is `AGPL-3.0-or-later`, and Q-7's full transfer makes this repository a combined work — AGPL forces the whole, including §13's network clause. Operator decision. |

**Resolved by direction, recorded here:** one merged document (Open Decision 1);
promotion by oracle agreement with no auto-promotion (Open Decision 4 →
I-NC22, §6.5); `CKO_LEVEL1B` is not this program's call and cards ship on
digest grounding either way (Open Decision 5 → I-NC17). **Superseded in v3.0:**
Open Decision 2 (audio) is absorbed by ADR-13's scope cut; ADR-8's deferral of
non-video sources is reversed by ADR-16; ADR-9's retirement gate is replaced by
ADR-14 and AC-35. **Deferred by direction:** replacing `all-MiniLM-L6-v2` is
future work; I-NC40 exists so that the swap is detectable when it comes.

---

## 11. Verified state

**§11 below: 2026-08-02. §11.0: 2026-08-03.** Nothing in the earlier table was
contradicted by the later measurements; §11.0 adds the generation-stack,
retrieval and frontend facts v2.0 never took.

| Fact | Value |
|---|---|
| Sources / chunks | 59 / 2 908 (1 508 transcript, 1 400 visual) |
| Chunks with `frame_path` | 1 400 (48%) |
| `facts_fts` rows | **0** — `CKO_LEVEL1A=0`, `CKO_LEVEL1B=0` |
| `CKO_CORRECTIONS` | **1** on the running stack |
| Sources ground-truthed | 19 of 59 |
| Visual yield, corpus | 1 400 / 2 950 frames = 47%; 58 of 59 sources > 1 |
| Known degenerate source | `Q9fHJLSyd7Q` — `visual_pass: true`, 1 usable frame ("Thank You") |
| `LLAMA_CTX_SIZE` | 32 768 |
| goclaw patches / pinned refs | 9 / goclaw `c24c50ba`, cortex `f9b57da8` |
| Router prompt | 190 lines, 5-way model routing |
| NitroAI UI / lib (tests excluded) | 3 318 / 3 988 LOC |
| media-worker `server.py` | 1 384 lines; runs as root; no published port |
| CKO write path | **~400 lines of bash, in the goclaw container** |
| Comparison instrument `--k` default | **2** (documented as 3) |

### 11.0 Additional verified state, 2026-08-03

| Fact | Value |
|---|---|
| GPU | RTX 4060 Laptop, **8 188 MiB**; 4 353 resident, **3 605 free** |
| Resident text model | `gemma-4-E4B-it-Q4_K_M` (4.98 GB file), `n_ctx` 32 768, 4 slots, `kv_unified` |
| Visual model | Qwen3-VL-4B-Instruct-Q4_K_M + F16 mmproj, loaded **on demand** during ingest |
| Throughput | prefill 1 588 tok/s; **decode 29.4 tok/s** |
| `response_format: json_schema` | **honoured, strict** (resolves ADR-7's spike) |
| Largest source digest | **27 125 tokens** (`WcdMC3Lj4tU`, 66 chunks, transcript+visual) |
| Median source digest | ~12 400 tokens |
| Chars per token, CKO text | **2.63–3.14** — `[mm:ss]` markers tokenize densely |
| Note generation, measured | 88 s / 2 374 tok (frontend prompt) · **267 s / 7 463 tok** (goclaw prompt) |
| Window coverage, measured | frontend **0/11**, 0 timestamps of 703 available · goclaw **11/11**, 108 timestamps, 17/21 frames |
| `chunks_vec` | **2 908 / 2 908** — `vec0(float[384])`, `all-MiniLM-L6-v2`, fused with BM25 by RRF (k=60) |
| `/digest` ranking | **none** — deterministic ordered scan, by design |
| goclaw HTTP surface | `/health` only; `/api`, `/tools`, `/v1/models` all **404** |
| Frontend `embed()` consumers | **0** |
| Frontend licence / this repo's | `AGPL-3.0-or-later` / **none** |
| IndexedDB name / Tauri id | `nitroai` / `com.nitroai.app` — **both locate user data** |
| Frontend test files | 11, of which `chunk.test.ts` asserts the wrong token ratio |

### 11.1 CKO on-disk states

**State 1 — post-ingestion.** Per source: `${sid}-NNN.md` (transcript chunks,
~200 words), `${sid}-visual-NNN.md` (one per frame-with-content),
`${sid}-manifest.json`, and `${sid}-sidecar.json` only when a level flag is on
(**[V]** zero exist). Both `.md` types carry identical 13-key frontmatter,
differing only in `type` and `chunk`. Body is a heading followed by
`[mm:ss] text` lines. The frontmatter parser is **line-based, not YAML** —
values must remain single-line scalars.

**State 2 — after ground-truthing.** Exactly **one** new file:
`${sid}-corrections.json`. Entries, manifest and the chunks table are unmodified
(I-CKO7, I-CKO8) — the overlay is applied at response time and only for `active`
records.

**State 3 — after a note is edited.** **No CKO change.** Only an explicit
user-proposed correction on a `verbatim: true` artifact appends one record to
that same file with `proposed` status and a `user:` author — which, being
non-`active`, does not alter retrieval output.

---

## 12. External references

Cited where an invariant rests on established practice rather than on this
system's own evidence.

| Source | Used for |
|---|---|
| Kleppmann, *Designing Data-Intensive Applications*, Part III & Ch. 5, 11 | §2.4 recreatability test; I-NC20's CDC framing; I-NC21's LWW warning |
| lakeFS / Dremio / Telm.ai — Write-Audit-Publish | §6.5 promotion model (I-NC22, ADR-5) |
| RFC 7232; MDN — Conditional requests | I-NC20 source-state route; I-NC21 optimistic concurrency |
| Strangler Fig / parallel-run practice | AC-9 cutover criteria (ADR-9) |
