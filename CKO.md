# Canonical Knowledge Object (CKO)

## Internal Intermediate Representation (IR) for the Knowledge OS

**Status:** Phase 1 Draft

---

# Vision

The Knowledge OS should treat every knowledge source as input to a compiler rather than as documents queried directly.

Supported sources include:

- YouTube
- PDFs
- Substack
- Documentation
- GitHub Repositories
- Markdown
- Future structured and unstructured sources

Every source is compiled into a **Canonical Knowledge Object (CKO)** before retrieval or reasoning.

As-built, the pipeline is two separate flows, sharing only the store (CKO-SPEC.md §2.2)
— not one funnel from source to transformation. Conflating them is the root cause of the
diagrams this document used to show; they are corrected here.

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

The CKO is **not a retrieval engine**.

It is the internal representation of knowledge inside the Knowledge OS.

**As-built identity (CKO-SPEC.md §2.1):** concretely, the CKO *is* the entry file
(`entries/${source_id}-${NNN}.md`, plus `${source_id}-visual-${NNN}.md`) together with
its `${source_id}-manifest.json`. `retrieval.db` is a derived projection built from
these files, fully reconstructible via `/reindex_all` — it is never the source of truth.
This makes Level 0 below a **formalization of an existing format**, not a greenfield
build: the entry/manifest shape already exists in the codebase today.

---

# Why an Intermediate Representation (IR)?

Traditional RAG treats documents as the primary representation.

```
Document

↓

Chunk

↓

Retrieve

↓

LLM
```

The Knowledge OS treats documents as **source code**.

```
Document

↓

Compile

↓

Canonical Knowledge Object

↓

Retrieve

↓

LLM
```

The compiler analogy is:

| Compiler | Knowledge OS |
|-----------|--------------|
| Source Code | Video / PDF / Article |
| Parser | Ingestion Pipeline |
| AST / LLVM IR | Canonical Knowledge Object |
| Runtime | GoClaw |
| Code Generator | Gemma |

The important idea is:

> The Canonical Knowledge Object is the durable, queryable representation.
> Sources are retained, not discarded — retention is what makes the CKO rebuildable.

Everything after ingestion operates against the CKO rather than raw documents. But the
CKO is a **rebuildable derived artifact**, not a replacement that lets sources be
discarded (I-CKO4, correcting an earlier draft of this section): sources and frames are
kept precisely so the CKO can be regenerated with a better extractor. Re-ingestion, not
"sources are temporary," is the primary quality mechanism.

---

# Design Principles

## Canonical

Every supported source compiles into one internal representation.

---

## Progressive

The CKO becomes richer over time.

Avoid designing a large ontology during Phase 1.

---

## Source-aware

Every extracted item remembers where it came from.

Examples:

- Source
- Timestamp
- Frame
- Section
- Paragraph
- URL

The system should always explain **why** something exists and **where** it originated.

---

## Auditable

Every inferred field stores:

- Extraction Method
- Confidence
- Evidence

---

## Extensible

Adding new retrieval systems should not require changing the ingestion pipeline.

---

## Retrieval Agnostic

The CKO should work regardless of retrieval implementation.

Examples:

- media-worker BM25 ⊕ dense (current)
- Elasticsearch
- Knowledge Graph
- Future retrieval systems

---

# Progressive CKO

---

# Level 0 — Canonical Representation

Purpose:

Normalize every source into a common structure.

Mostly deterministic.

Example:

```yaml
id:
title:
source_type:
source_uri:
author:
created_at:
sections:
timestamps:
media:
raw_text:
language:
```

Characteristics

- No reasoning
- No inference
- Nearly lossless

---

# Level 1 — Evidence Extraction

Purpose:

Extract information directly supported by evidence.

Split into two sub-levels by extractor and adoption gate (CKO-SPEC.md §2.2, §7):

## Level 1a — Visual structure (Qwen3-VL, compile-time)

Structured fields emitted **directly by Qwen3-VL** during the visual pass — never
post-processed out of Gemma's prose caption (I-CKO6). Stacking a second model's
inference on the first's would reopen the confabulation surface the HD/QV evaluation
program closed.

```yaml
caption:
on_screen_text:
commands:
entities:
```

## Level 1b — Transcript extraction (Gemma, compile-time, gated)

Per-chunk structured facts extracted from transcript text by Gemma, reusing the existing
whole-source enrichment pattern (`_model_metadata.sh`). **Gated, not assumed**: adopted
only if measurement shows a capability the existing BM25/dense index does not already
provide. The decisive test is enumeration ("every definition in this source"), not
ranking (CKO-SPEC.md AC-7) — this phase is explicitly permitted to terminate in
rejection and code removal.

Every extracted item records:

```yaml
value:
source:
evidence:
extraction_method:
```

`confidence` is intentionally **not** a field above: it is deferred pending a
calibration procedure (CKO-SPEC.md §6.3), since an uncalibrated number would be
actively misleading rather than merely absent.

Example:

```yaml
concept:
  name: kube-scheduler

source:
  type: youtube

locator:
  00:14:22

frame:
  frame182.png

extraction_method:
  gemma-4-e4b-it-Q4_K_M-v1
```

Characteristics

- Mostly grounded
- Evidence-backed
- Level 1a ships inert-by-default (I-CKO5); Level 1b's adoption is a measured decision,
  not an assumption

---

# Storage (As-Built Decision)

Level 1 structured extraction is stored as **one JSON sidecar per source**, adjacent to
the entries, mirroring the existing manifest pattern (CKO-SPEC.md §4.2) — not in
frontmatter, and not in `retrieval.db` alone.

Rejected alternatives (CKO-SPEC.md §8, recorded so they are not silently revisited):

- **Level 1 in SQL only** — destroyed by reindex, and SQLite rowid reuse makes
  mis-attachment silent (I-CKO1, I-CKO2).
- **Level 1 in frontmatter** — the frontmatter parser is line-based, not YAML; upgrading
  it puts the entire existing corpus's parse path at risk to gain a format weaker than
  JSON.
- **Corrections keyed on `chunks.id`** — violates chunk-identity stability (I-CKO2);
  failure mode is silent re-attachment to unrelated content.
- **Gemma structuring Qwen's visual prose** — violates I-CKO6 (visual structure must
  originate in the visual model, never be inferred a second time by Gemma).

---

# Level 2 — Semantic Enrichment

Purpose:

Capture higher-order knowledge.

Example:

```yaml
relationships:
architecture:
prerequisites:
cross_source_links:
related_concepts:
```

Examples:

```
Scheduler

↓

Schedules

↓

Pods
```

```
Kubelet

↓

Communicates With

↓

API Server
```

Characteristics

- Inferential
- Requires benchmarking
- Added progressively
- Candidate for future Knowledge Graph integration

---

# GoClaw

## Knowledge Runtime — Execution and Safety (As-Built)

GoClaw is **not** responsible for understanding knowledge, and — correcting an earlier
draft of this section — it is **not** responsible for query planning, retrieval
orchestration, or evidence fusion either. Those are deployed inside Gemma (routing
judgment, prompt-based) and media-worker (`/retrieve`'s BM25 ⊕ dense → RRF fusion),
respectively (CKO-SPEC.md §2.3). GoClaw is responsible for:

- Executing the CKO write path at compile time (entries, sidecar, manifest)
- Tool execution and safety: allowlist enforcement, metacharacter rejection, turn limits
- Exposing media-worker's tools (`/digest`, `/retrieve`, `/reinspect`) to Gemma

Conceptually (query time):

```
user query → Gemma (router) → goclaw (exec + safety) → media-worker (retrieval + fusion)
           → Gemma (synthesizer)
```

GoClaw executes and enforces safety. It does not plan queries, fuse evidence, or
generate knowledge. Moving query planning and evidence fusion into GoClaw — the
"knowledge runtime" framing an earlier draft of this document used — is a real future
direction, but it is a separate, explicitly-scoped change, not the deployed system
(CKO-SPEC.md §2.3, §8).

---

# Gemma

## Knowledge Worker

Gemma does **not** own memory.

Gemma does **not** own retrieval.

Gemma enriches the Canonical Knowledge Object.

Responsibilities:

- Concept Extraction
- Entity Extraction
- Definitions
- Summaries
- Flashcards
- Revision Notes
- Quizzes
- Labs
- Architecture Explanations
- Future Coding Assistance

Conceptually

```
Transcript

↓

Concept Extraction

↓

Definitions

↓

Knowledge Enrichment

↓

Knowledge Transformations
```

Future models can replace Gemma without changing the CKO.

---

# Retrieval Strategy

The Knowledge OS separates **representation** from **retrieval**.

---

## Phase 1

### BM25

Responsibilities

- Exact keywords
- Commands
- APIs
- YAML
- Kubernetes objects
- File names
- Technical terminology

Examples

```
kubectl

Deployment

NodeAffinity

DaemonSet
```

Initially:

- media-worker BM25 (exposed to Gemma via GoClaw's `/retrieve` tool)

Future:

- Elasticsearch

No changes to the CKO are required.

---

## Future

### Knowledge Graph

Candidate

- Nemograph

Purpose

Represent relationships between knowledge.

Example

```
Scheduler

↓

Schedules

↓

Pods

↓

Runs On

↓

Nodes
```

Knowledge Graphs become useful for:

- Multi-hop reasoning
- Dependencies
- Architecture traversal
- Cross-document relationships
- Prerequisite chains

The Knowledge Graph complements BM25.

It does not replace BM25.

---

# Vector Retrieval — Deployed, Switchable

Correcting an earlier draft of this section: dense (vector) retrieval **is deployed**,
fused with BM25 via Reciprocal Rank Fusion inside media-worker's `/retrieve`
(CKO-SPEC.md §2.2, §2.3). This is not a future item.

It is retained as a **switchable component** rather than a permanent commitment:

- Technical knowledge contains many exact identifiers, where BM25 alone performs well.
- Knowledge Graphs (future) address relationship traversal that neither BM25 nor dense
  retrieval covers.
- Whether dense retrieval earns its operational cost (embedding maintenance, an
  additional retrieval arm) over BM25 alone is a question for measurement, not
  assumption (CKO-SPEC.md, "Known deferred items": dense retrieval switchability).

Removing dense retrieval as the default is explicitly rejected (CKO-SPEC.md §8) — it is
made switchable instead, so the question is settled by measurement rather than by
assumption. No task in the current backlog authorizes tuning or removing it.

---

# CKO Advantages and Limitations

## Advantages

- Stable architecture
- Source awareness
- Provenance
- Easier debugging
- Retrieval independence
- Model independence
- Easier benchmarking
- Reusable across all knowledge sources

---

## Limitations

- Additional compilation stage
- Extraction quality affects downstream quality
- Semantic enrichment requires validation
- Retrieval is still required

---

# Long-term Architecture

As-built, this is the same compile-time / query-time split shown in Vision above
(CKO-SPEC.md §2.2) — repeated here as the target for Knowledge Transformations rather
than as a third, different diagram:

```
source → acquisition → transcript text
                     → frame extraction → Qwen3-VL → structured visual chunks   [Level 1a]
                     → chunking
                     → Gemma whole-source enrichment (summary, tags)            [exists]
                     → Gemma per-chunk extraction (facts)                       [Level 1b, gated]
                     → CKO write (entries + sidecar + manifest)
                     → projection into retrieval.db
```

```
user query → Gemma (router) → goclaw (exec + safety) → media-worker
                                                        ├─ /digest    whole-source, ordered
                                                        ├─ /retrieve  BM25 ⊕ dense → RRF
                                                        └─ /reinspect live Qwen on one frame
           → Gemma (synthesizer, provenance-preserving)
           → Knowledge Transformations (out of scope for CKO-SPEC.md; consumer contract only)
                • Chat
                • Deep Dive
                • Revision Notes
                • Flashcards
                • Quizzes
                • Labs
                • Architecture Reviews
                • Coding Assistance
```

A future Knowledge Graph, if built, sits inside media-worker's retrieval step alongside
BM25 and dense — it does not require restructuring either flow above, because retrieval
and fusion are already isolated in one layer (CKO-SPEC.md §2.3).

---

# Recommended Roadmap

## Phase 1

- Build Level 0 CKO
- Build Level 1 enrichment
- Improve Gemma extraction quality
- Mature BM25 retrieval
- Benchmark against Gemini ground truth

---

## Phase 2

- Expand Level 1 coverage
- Introduce coding agents for transformation workers
- Extend GoClaw runtime orchestration
- Refine source-aware retrieval

---

## Phase 3

- Build Level 2 semantic enrichment
- Evaluate Knowledge Graph (Nemograph)
- Add relationship traversal
- Introduce larger reasoning models through OpenRouter
- Evaluate MoE-style reasoning workers

---

# Key Architectural Philosophy

The Knowledge OS intentionally separates responsibilities. As-built, authoritative
layer ownership (CKO-SPEC.md §2.3) is:

| Layer | Owner | Responsibility |
|---|---|---|
| Acquisition | media-worker | Source → text + frames |
| Visual extraction | media-worker (Qwen3-VL) | Frames → structured visual chunks |
| CKO write | goclaw `/tools` | Entries, sidecar, manifest |
| Projection | media-worker | Entries → `retrieval.db` |
| Retrieval + fusion | media-worker | BM25, dense, RRF, digest, reinspect |
| Execution + safety | goclaw | Allowlist, metacharacter rejection, turn limits |
| Routing + synthesis | Gemma | Tool choice, answer generation |

This is the corrected replacement for an earlier draft's "GoClaw: Knowledge Runtime &
Retrieval Orchestration" row: routing is prompt-based judgment inside Gemma, and fusion
is inside media-worker's `/retrieve` — not GoClaw. Any future move of routing into
deterministic GoClaw code is a separate, explicitly-scoped change and is not authorized
by CKO-SPEC.md.

This separation allows each layer to evolve independently while maintaining a stable internal architecture.

---

# Gemma Limitations (constrain both Level 1 schema and GoClaw's evolution into a runtime manager)

Gemma-4-E4B-it-Q4_K_M is asked to do more as the system grows: Level 1 expands its compile-time role;
"GoClaw as knowledge runtime manager" implies still more orchestration calls through the same model.
These limits are measured or directly evidenced in this codebase, not assumed, and they bound what both
additions can safely ask of it.

**0. Correction — compile-time Gemma already exists; Level 1 extends it, it does not introduce it.**
An earlier draft of this section claimed Gemma was query-time only and that Level 1 would be the first
time it writes to the store. That is wrong. `_model_metadata.sh` is invoked from
`transcribe_and_store.sh:50` **during ingest**, produces `{summary, tags}` under a strict
`json_schema`, and those values are written into the frontmatter of every md entry for the video
(`_write_memory_entries.sh:49-50`). Gemma therefore has three roles, two of which exist today:
query-time router, query-time synthesizer, and compile-time enricher. Level 1 extends the third.
This lowers Level 1's risk — the pattern is proven in-repo — and Level 1 should inherit its
established contract, especially **"never blocks ingest"** (`transcribe_and_store.sh:51-56`:
retry once, then fall back to empty and store the transcript anyway).

**1. Single serving instance — every Gemma call queues on one GPU slot.**
`docker-compose.yml`'s `llama-server` command has no `--parallel`/`-np` flag, so it runs llama.cpp's
default of one concurrent slot (I-QV8). Chat routing, chat synthesis, and any future compile-time
extraction all serialize through that one slot. A Level 1 extraction pass running during `/ingest` will
block a concurrent chat request for its full duration, and vice versa — this is a scheduling cost, not
a hypothetical. (To verify precisely: query `/slots` if the endpoint is enabled.) Directly implies: the
more of GoClaw's orchestration is real code instead of a Gemma judgment call, the less this queue is
felt — determinism isn't just cleaner, it's the only way to add orchestration steps without multiplying
serialized GPU time.

**2. Lost-in-the-middle on long flat context — already measured, already fixed once.**
Pre-`digest.sh`, Gemma-4B covered only the start and end of a ~40-chunk flat transcript dump and silently
dropped the entire middle (qwen3vl-QV2-test-report §8, the kvITrySpy_k deep-dive) — fixed by forcing
explicit `WINDOW k/N` segments the model must answer one by one. The same failure mode applies to
compile-time extraction: a single call over a whole transcript will likely under-cover the middle the
same way. Level 1 extraction should run windowed (reuse the same chunk/window boundary digest already
uses), not as one call over the full text.

**3. Structured output is already solved — reuse it, don't re-invent it.**
`_model_metadata.sh` already gets strict JSON out of Gemma via
`response_format: {type: "json_schema", json_schema: {strict: true, schema: {...}}}` against llama-server's
OpenAI-compatible endpoint. Level 1's `entities/commands/code_blocks/keywords` schema can use the exact
same mechanism — this was flagged as an open risk before checking; it isn't one.

**4. Hidden thinking-token trap.**
Gemma-4 defaults to a visible thinking channel. Left on, reasoning tokens consume `max_tokens` before the
JSON answer is emitted, truncating the response (`finish=length`) with no usable output —
`_model_metadata.sh` works around this with `chat_template_kwargs: {enable_thinking: false}`. Any new
Gemma call, including Level 1 extraction, must set this explicitly or fail silently in a way that looks
like an empty result, not an error.

**5. Context budget is shared and already treated as non-trivial at compile time.**
Ctx is 32768 total, and `_model_metadata.sh` caps its transcript excerpt to 8000 chars specifically to
"keep the enrichment prompt well inside E4B's context window" — i.e. even today's much smaller
compile-time call doesn't trust the full window. Worth confirming whether that cap is a measured
degradation point or an untested safety margin before Level 1 extraction relies on larger windows (item 2's
per-window chunking should keep each call's input small regardless).

**6. Extraction reliability at Q4_K_M is unmeasured, not assumed-good.**
Everything known about this model's generation quality (the whole hallucination-defense program) was
measured for its *synthesizer* role. Nothing establishes it is an equally reliable *extractor*. This is
the concrete task behind "confidence calibration owner" below — a small eval, not a guess.

---

# Second Ingestion Pipeline — Browser-Recorded Course Video

The current pipeline (`media-worker/server.py`) is built for one shape of source: "give `yt-dlp` a URL."
A browser-automation recording of a paywalled course (Udemy, LinkedIn Learning, etc.) doesn't have a URL
`yt-dlp` can resolve — it's a local screen-recording file the automation already produced. This is not a
parameter variant of the YouTube path; it breaks three separate assumptions baked into `/ingest`
(`server.py:591-614`), so it needs its own acquisition stage while reusing everything downstream of it.

## What stays the same (already source-agnostic, proven by the fact it doesn't touch `url`)

| Stage | Function | Why it's reusable |
|---|---|---|
| Frame extraction | `_extract_frames` (`server.py:284`) | Takes a local video file path — never touches `url` |
| Visual pass | `run_visual_pass` (`server.py:517`) | Takes `(video_path, workdir, source_id)` — source-agnostic already |
| ASR itself | the `whisper.cpp` invocation inside `whisper_transcribe` (`server.py:233`) | Runs on a local `.wav`; agnostic to how that `.wav` was produced |
| Storage schema | `chunks` table, `index_source` (`server.py:131`) | `source_id/chunk_index/timestamp/content_type/text/frame_path` already carries no YouTube-specific shape |
| Retrieval | `chunks_fts`, `chunks_vec`, `rrf_fuse`, `/retrieve`, `/digest`, `/reinspect` | All keyed on `source_id` + `locator`, not on how the source was acquired |
| GoClaw side | `retrieve.sh`, `digest.sh`, `reinspect.sh`, IDENTITY.md rendering rules | All operate on tool output, never construct a YouTube URL themselves |

This list is itself the evidence for the Level 0 design: everything past acquisition was already
source-agnostic without anyone designing it that way on purpose — because chunk identity was already
`(source_id, locator)`, not `(video_id, timestamp)`. The second pipeline is a test of that claim, same as
the PDF case discussed earlier.

## What has to change (three assumptions the YouTube path bakes in that don't hold here)

**1. Acquisition — no URL, a file that already exists.**
`fetch_metadata`, `try_captions`, and `whisper_transcribe` (`server.py:201/218/233`) all call `yt-dlp`
against a `url`. For a recording, there's nothing to fetch — the automation already wrote an mp4/webm to
disk. Needs a new `/ingest` branch (or a second endpoint) that accepts a local file path instead of a
`url`, skips `download_video` entirely (the file is already local), and skips `try_captions` outright —
Udemy/LinkedIn never expose a VTT track through this path, so there's no captions-first branch to try,
only ASR. Audio extraction changes from `yt-dlp -x` to `ffmpeg` on the local file; only the ASR call
itself (whisper.cpp on the resulting `.wav`) is unchanged — `whisper_transcribe` currently fuses "get the
audio" and "run ASR" into one function, and this split needs to become explicit.

**2. Identity — no 11-char video ID.**
`meta.get("video_id")` is the primary key threaded through `run_visual_pass`'s frame paths,
`chunks.source_id`, and `digest.sh`'s routing. A course lecture has no such ID — needs a generated
`source_id` (e.g. a slug from course + lecture name, or a hash), and a second `source_type` value
alongside the hardcoded default `"youtube_video"` at `server.py:157` — e.g. `"course_recording"`. This
also means `content_type_for`/`source_id_of` (`server.py:116-119`) need a second parsing branch.

**3. Metadata has no API to scrape.**
`fetch_metadata(url)` is YouTube-API-backed via `yt-dlp`. There's no equivalent for Udemy/LinkedIn —
course title, lecture name, platform, and instructor have to be supplied by whatever launched the browser
automation as ingest parameters, not discovered.

## Operational, not architectural

- **Audio track is not guaranteed.** If the recorder captures screen-only, there is no ASR path and the
  video becomes visual-only — `content_type='visual'` rows with zero `content_type='transcript'` rows.
  The schema already tolerates this with no code change; it's a requirement on the recording tool
  (capture system audio), not on the pipeline.
- **Platform ToS.** Udemy and LinkedIn Learning are paywalled and contractually restrict automated
  capture. Personal study notes on content you're enrolled in is a different risk profile than
  redistribution, but this is worth being deliberate about, separate from whether it's technically
  buildable.

## Bottom line

Everything past acquisition (frame extraction, visual pass, ASR, storage, retrieval, GoClaw's tools) is
already a shared, source-agnostic pipeline — Level 0 is doing its job there. The second pipeline is
strictly a new **acquisition + identity** stage (local-file audio/video handling, a generated
`source_id`, externally-supplied metadata) feeding into the exact same downstream. Not built yet —
recorded here as the concrete shape it needs to take when it is.