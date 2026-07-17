# Visual Intelligence Layer — Phase A–C Implementation Plan, Simulation & Revision

> Working document behind the two deliverables:
> **[spec](visual-intelligence-phase-ABC-spec.md)** (Document 1 — Executable
> Specification) and **[backlog](visual-intelligence-phase-ABC-backlog.md)**
> (Document 2 — Implementation Backlog). Scope: **Phases A, B, C combined**, extending
> the frozen [visual-intelligence-spec.md](visual-intelligence-spec.md). Planning
> exercise — no code. Date: 2026-07-17.

---

## Part 1 — Implementation Plan

### Architectural overview
Three additive layers on the stable stack; no new containers, no new host-exposed
ports, all heavy work in media-worker (I1/I2), all state on `goclaw-memory` (I3):
- **A — Frame persistence:** media-worker persists each *content-bearing* JPEG to the
  volume during the visual pass, threading a relative `frame_path` through the visual
  data contract → chunk frontmatter → `chunks` table → `/retrieve` → `retrieve.sh`.
- **B — Inline display:** goclaw serves the frame subtree read-only at `/frames/…` on
  `:18789`; the agent references frames as same-origin Markdown images. Gated on an
  empirical renderer probe.
- **C — `/reinspect`:** a read-only media-worker endpoint spins SmolVLM2 transiently
  against already-persisted frames to answer a targeted question, sharing SmolVLM2's
  single-port lock with ingest.

A is the hard prerequisite. B and C are independent of each other.

### Implementation strategy (by phase)
- **A** — extend `run_visual_pass` to persist survivors + return structured `frames[]`;
  make visual chunking 1:1 with frames; add the `frame_path` column + migration; project
  it through `/retrieve` and `retrieve.sh`. Inside the `INGEST_VISUAL`-gated path (I5).
- **B** — mandatory renderer spike → goclaw static-route patch `0004` → conditional
  frontend patch `0005` → IDENTITY.md rule.
- **C** — factor a shared SmolVLM2 lifecycle helper + shared lock; add `/reinspect`
  (non-blocking on the lock); add `reinspect.sh` (allowlisted) + escalation rule.

### Interface changes
- `/ingest` response `visual` gains `frames[]` + `frames_persisted`.
- `POST /reinspect {source_id, timestamp, question}` → `{status, frame_path, answer}` (new).
- `/retrieve` result rows gain `frame_path`.
- goclaw gateway gains `GET /frames/<source_id>/<file>.jpg` (new, static, read-only).
- `retrieve.sh` output gains a `frame:` line; `reinspect.sh` is new + allowlisted.
- `_write_memory_entries.sh` arg 6 changes from a visual text blob to visual `frames[]` JSON.

### Data model changes
- `chunks.frame_path TEXT` nullable (relative to memory root; NULL for transcript + legacy).
- Chunk frontmatter (visual only): `frame_path:` line.
- Manifest `visual`: `frames:[{seq,timestamp,frame_path}]` + `frames_persisted`.
- New subtree `MEMORY_ROOT/frames/<source_id>/<source_id>-visual-NNN.jpg`.

### Lifecycle changes
- Frame JPEGs survive the ingest `rmtree` (copied to the volume, dir published by rename).
- SmolVLM2 gains a second entry lifecycle (reinspect) sharing the ingest flock.
- Re-ingest replaces `frames/<source_id>/`.

### Operational considerations
- No compose port/service change; Tailscale binding untouched.
- Reinspect tuning via env (`REINSPECT_WINDOW_SEC`=60, `REINSPECT_MAX_FRAMES`=3) with
  in-code defaults, so compose need not change.
- Bounded frame storage (a few dozen 448×448 q3 JPEGs/video), documented (D10).
- Reinspect-during-ingest is surfaced as "busy," never a silent hang (Challenge 3.3).

### Failure handling
- Every reported `frame_path` exists at report time; a killed ingest leaves at most an
  unreferenced `*.tmp` frame dir and **no manifest** — never a dangling reference (I10/I9).
- Missing frame at display → 404 → broken-image icon; text answer unaffected.
- `/reinspect` no-candidate / models-absent / malformed → defined non-500 responses.

### Migration strategy
- `retrieval.db`: idempotent `ADD COLUMN` at boot; no data move (I3).
- Legacy 13 videos: `frame_path` stays NULL; retrieve/reinspect degrade gracefully;
  re-populating frames is the **Backfill** milestone (out of scope).
- The 1:1 chunker change affects only new visual ingests; existing visual `.md` untouched.

### Testing strategy
Per-capability acceptance (spec §A5), the renderer spike as a gate, a mid-ingest kill
test (atomicity), a reinspect-during-ingest busy test, and the bijection test
(`frames_with_content == #visual chunks == #persisted frames`).

### Acceptance criteria (headline)
- Visual ingest persists N JPEGs, N == `frames_with_content` == count of `-visual-*.md`.
- `/retrieve` returns a relative `frame_path` for visual hits, NULL otherwise.
- A retrieved frame loads inline in chat.
- `/reinspect` returns a targeted answer + the frame used, is read-only, reports "busy"
  under contention.

---

## Part 2 — Staff-Engineer Implementation Simulation (Ambiguity Ledger)

Every point where implementation would stop to think; not auto-resolved — each carries a
recommendation. `★` = high impact. Resolutions are promoted into the spec (IDs in the
last column).

| # | Where implementation stops | Why ambiguous / what's wrong | Recommendation | Spec ID |
|---|---|---|---|---|
| A1 | `run_visual_pass(video, workdir)` has no `source_id` | can't name a frame dir | pass `source_id = meta["video_id"]` | T-A-2 |
| A2 | which id keys frames | goclaw canonicalizes VID from URL; media-worker uses yt-dlp `id`; chunk files already use `meta.video_id` | key by `meta.video_id`; record the pre-existing "URL-id == yt-dlp-id" assumption | I12 |
| A3 ★ | "frames 1:1 with visual `.md` chunks" | **false** — `_write_memory_entries.sh` word-chunks visual text; `timestamp` col is only the first `[mm:ss]` | make visual chunks 1:1 with content-bearing frames | **D12/I12** |
| A4 ★ | "one line per frame" | `_describe_frame` text can contain newlines → mis-split | cross the boundary as a structured `frames[]` array; normalize `text` to one line | **D15** |
| A5 | `frame_path` value form | absolute path bakes the mount; B needs a URL | store **relative to memory root** | **D13** |
| A6 ★ | `entries/frames/` vs sibling | `.md` indexer + fsnotify watcher target `entries/`; recursion not verified | put frames in **sibling** `frames/` tree | **D14/I11** |
| A7 | cross-step atomicity | frames written before manifest → orphans/dangling; re-ingest doesn't clean `frames/<id>/` | durable-before-report; dir rename-publication; media-worker owns/clears the dir; documented manual GC | **I10** |
| A8 | new DB column | `CREATE … IF NOT EXISTS` won't add it; multi-worker would race | idempotent `ADD COLUMN` guarded by `PRAGMA`; note single-process (`app.run`) assumption | §A3.3 |
| A9 | `retrieve.sh` frame output | undefined format; relative vs absolute | `frame: <relpath>` only when present; verbatim relative | §A3.5 |
| B10 ★ | does renderer make `![](url)`→`<img>`? | renderer is upstream, **not in this repo** (Challenge 3.2) | gate B on spike T-B-0; spec both branches (RENDERS / ESCAPES) | **D18** |
| B11 ★ | arbitrary `<img src>` from model | SSRF/exfil/tracking | same-origin `/frames/` only; agent emits relative src | **D19/I15** |
| B12 | route root/traversal/ext/auth | unspecified surface | GET-only, rooted, traversal-safe, `.jpg` only, `image/jpeg`, immutable, `:18789`, no extra auth | §A3.6 |
| B13 | exact agent Markdown | non-deterministic; path invention | IDENTITY.md pins `![<caption>](/<frame path>)`; forbids invented paths | T-B-3 |
| B14 | frame missing at display | broken image | 404 → broken-image icon; text answer intact | §A5(B) |
| C15 | `/reinspect` `timestamp` type | `[mm:ss]` vs `mm:ss` vs seconds | accept `[mm:ss]`/`mm:ss`, normalize to seconds; 400 on malformed | §A3.2 |
| C16 | candidate pool + source | content-bearing frames only; timestamps where? | from manifest `visual.frames[]` within ±`REINSPECT_WINDOW_SEC` (60) | **D16** |
| C17 ★ | "best-matching frame" | fuzzy; engineers differ | nearest-first, ≤`REINSPECT_MAX_FRAMES` (3), first answerable (non-empty & not NO_CONTENT), else nearest + sentinel | **D16** |
| C18 | reinspect prompt | raw question under-constrains | fixed template wrapping the question + NO_CONTENT contract | T-C-2 |
| C19 ★ | flock contention (Challenge 3.3) | a "share the flock" reinspect hangs silently for a 10–20 min ingest | `/reinspect` **non-blocking** → `busy`/423; `/ingest` stays blocking; agent relays busy | **D17/I13** |
| C20 | SmolVLM2 lifecycle reuse | duplication drifts | one shared helper; preserve ingest behaviour | T-C-1 |
| C21 | visual off / GGUFs absent | reinspect can't start | defined `503`; defined empty when no candidate | §A3.2 |
| C22 | `reinspect.sh` + exec allowlist | goclaw rejects `$(`/backticks even quoted | mirror `retrieve.sh` (D2); document the pre-existing limit | §A3.5 |
| C23 | source of `source_id`/`timestamp` | invention risk | only from a prior tool result; escalation trigger pinned | T-C-5 |
| C24 | `reinspect.sh` output + busy | undefined | `answer:`/`frame:` lines; busy → relay line + exit 0 | §A3.5 |
| C25 | does `/reinspect` write back? | undefined side effects | strictly read-only | **I14** |
| X26 | observability (§4.4) | frame persist + reinspect could go silent | log counts/candidates/busy; record `frames_persisted` in manifest; never `2>/dev/null` | §A4.5 |
| X27 | compose surface | risk of touching port binding | no new ports/services; env tuning with in-code defaults | §A4.6 |

---

## Part 3 — Revised Plan (resolutions folded in)

The Part 1 plan stands, with every ledger item closed and promoted into the spec so a
smaller model never chooses:

- **Frame↔chunk model (A3/A4):** 1:1 visual-chunk-per-content-frame (**D12/I12**); the
  media-worker→goclaw visual contract is a structured `frames[]` array with single-line
  descriptions (**D15**). `_write_memory_entries.sh` arg 6 becomes visual-frames JSON.
- **Frame storage (A2/A5/A6/A7):** keyed by `meta.video_id`; stored **relative** (**D13**)
  in a **sibling** `frames/` tree (**D14**); durable-before-report + dir-rename
  publication + owned lifecycle (**I10/I11/I12**).
- **Phase B (B10/B11):** T-B-0 empirical gate with two fully-specified branches (**D18**);
  same-origin `/frames/` images only, agent emits relative src (**D19/I15**).
- **Phase C (C17/C19/C25):** deterministic nearest-first/first-answerable selection
  (**D16**); non-blocking reinspect lock with `423 busy` (**D17/I13**); reinspect strictly
  read-only (**I14**).
- **Migration/ops (A8/X26/X27):** idempotent column add; structured logging + manifest
  counts; zero compose port/service change.

New invariants **I10–I15** and ADRs **D10–D19** (D10/D11 inherited from the state doc and
tightened) are formalized in [the spec](visual-intelligence-phase-ABC-spec.md); the
[backlog](visual-intelligence-phase-ABC-backlog.md) decomposes them into `T-A-*`/`T-B-*`/`T-C-*`
tasks that cite only these IDs.

---

## Part 4 — Addendum: merge of an independently-authored Phase-A-only spec/backlog (2026-07-17)

A second pair of documents (`phase-a-frame-persistence-spec.md` /
`phase-a-frame-persistence-backlog.md`) was produced independently, scoped to Phase A
only, with its **own I/D numbering** (its I10–I13, D10/D12–D14 are not the same
invariants as this document's I10–I15/D10–D19 despite overlapping numbers — an ID
collision, not a shared namespace). Content was diffed against the combined A–C docs
above; six items were adopted and folded into this spec/backlog **under the existing
I10–I19/D10–D19 numbering** — no new IDs were created except **I16**.

### Adopted

| Item | What changed | Where it landed |
|---|---|---|
| **(a) Cross-container frame read access.** media-worker runs root, goclaw runs non-root `goclaw`; Phase B's static route runs *inside* goclaw and must read root-written files. Not previously specified — a real Phase B blocker. | Frame files/dirs are now written `0644`/`0755` unconditionally, and T-B-1's acceptance test is the empirical verification (not a permissions audit). | I10 (amended), new §A4.7, T-A-2, T-B-1 |
| **(b) `frame_path` derived at index time, not carried through frontmatter/manifest.** Adopted with a modification: kept **relative** (not absolute, per the source document) so Phase B still gets a plain URL suffix. `index_source` now derives the path from the chunk filename + a `stat`, and it is the *only* place the column is written. | Removed `frame_path` from chunk frontmatter and from the manifest entirely; removed the now-redundant `frame_path`/`frames_persisted` fields from the `/ingest` transport contract (`frames[]` elements are just `{seq, timestamp, text}`). This is a genuine simplification, not just a relocation — it collapses three potential copies of the same fact to one. | D13 (rewritten), D15 (trimmed), §A3.1, §A3.3, §A3.4, §A3.5; T-A-3, T-A-4, T-A-5, T-A-6 |
| **(c) Frame-copy-failure policy.** Previously unspecified what happens when a JPEG *description* succeeds but the *copy* to the shared volume fails. | Reclassified as an errored frame: no element, no `seq` consumed, counted in `frames_errored`, ingest continues. This is also why `frames_with_content` and "files actually persisted" are now equal by construction, letting `frames_persisted` be dropped entirely. | I10 (amended), T-A-2 |
| **(d) No image embeddings (declared, not just implied).** | New invariant forecloses an "should the JPEG be embedded too?" ambiguity for image-similarity retrieval. | New **I16** |
| **(e) Supersession cross-refs to the frozen backlog's T-M3-7/T-M3-8.** | Both goclaw-tool tasks that this document's Phase A rewrites now cite what they supersede, preserving the grep-by-ID convention the base spec documents establish. | T-A-4, T-A-5, §A3.5 table |
| **(f) `seq`/`NNN` precision.** `NNN` was always meant to be the *content-bearing-frame* index, never the raw uniform-extraction position, and goclaw must use the JSON's `seq` verbatim rather than re-counting — otherwise media-worker's and goclaw's numbering could silently drift. | Made explicit as a normative clause, not just implied by example. | I12 (amended) |

### Explicitly rejected from the source document

- **Absolute `frame_path`** (its §2.1/§2.4 used the full container path
  `/home/goclaw/.goclaw/memory/frames/…`). This combined spec keeps `frame_path`
  **relative to `MEMORY_ROOT`** (D13, unchanged principle) specifically because Phase B
  turns it into a URL by prepending `/` — an absolute container path would need string
  surgery at that boundary. The source document was Phase-A-only and had no Phase B to
  consider.

### Downstream consequence for Phase C

Adopting (b) removes the manifest's per-frame `frames[]` array, which `/reinspect`'s
candidate selection (D16) originally read. D16 and T-C-2 now query candidates directly
from `chunks` (`source_id`, `content_type='visual'`, `frame_path IS NOT NULL`,
`timestamp` within the window) — arguably cleaner, since media-worker already owns that
table and it was always the more current data (manifests are per-ingest snapshots;
`chunks` reflects the current index state).

---

## T-B-0 Acceptance Record (Phase B gate, Spec D18/§A4.3)

**Outcome: OUTCOME-ESCAPES**

**Date:** 2026-07-17

**Method:** Fetched the live-served frontend (`GET /chat` on goclaw, tested via a
loopback port binding added for local verification) and extracted its markdown
renderer (`inlineMd`/`renderMd`, a hand-rolled inline JS function — not a third-party
markdown library). Executed the exact extracted function in Node against the precise
pattern T-B-3 specifies the agent will emit.

**Test input:**
```
![Slide showing architecture diagram](/frames/dQw4w9WgXcQ/dQw4w9WgXcQ-visual-001.jpg)
```

**Observed output (DOM evidence):**
```html
!<a href="/frames/dQw4w9WgXcQ/dQw4w9WgXcQ-visual-001.jpg" target="_blank" rel="noopener">Slide showing architecture diagram</a>
```

**Analysis:** `inlineMd()` implements inline code, `**bold**`, `*italic*`, and
`[text](url)` → `<a>` only. There is no `!\[...\]\(...\)` branch. The link regex
matches `[alt](url)` regardless of a preceding `!`, so the leading `!` passes through
literally and the rest becomes a clickable link — never an `<img>` element. The only
`<img>` construction anywhere in this frontend is an unrelated code path
(`document.createElement('img')` for base64 tool-result screenshots, not markdown
parsing).

**Conclusion:** OUTCOME-ESCAPES. Per D18, Phase B requires: T-B-1 (static route),
**T-B-2 (frontend patch 0005 — required)**, T-B-3 (IDENTITY.md rule), T-B-4 (deploy).
