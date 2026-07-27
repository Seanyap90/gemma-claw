# CKO Implementation Review — Staff Engineer Simulation

**Date:** 2026-07-25
**Inputs:** `CKO.md` (design), this session's repository exploration, current repo state
**Method:** mental implementation of Level 0 / Level 1 / corrections from the current
codebase, stopping at every point that required a decision. Claims marked *[verified]*
were checked by executing code or reading the exact line; *[inferred]* were derived but
not executed; *[assumed]* are unverified.

---

## Verdict

**The CKO design is buildable, but three of its foundational premises are wrong about
the existing system, and the ingestion pipeline has one critical live defect that will
silently destroy any deep-dive on a video ≥ 100 minutes — which must be fixed before
the course-recording pipeline (typically long-form) is attempted.**

The single most important finding is not a defect at all: **the CKO already exists.**
It is not `retrieval.db`. Level 0 is not a thing to build — it is a thing to formalize.

---

## 0. The finding that reframes the whole design

`retrieval.db` is a **derived, disposable index**. The durable store is
`entries/${source_id}-${NNN}.md` — markdown with YAML-ish frontmatter — plus
`${source_id}-manifest.json`.

Evidence chain *[verified]*:

- `_write_memory_entries.sh` writes the md files, with frontmatter carrying
  `type, source_type, source_id, video_id, chunk, title, channel, url, upload_date,
  ingested, source, tags, summary`.
- `index_source` (`media-worker/server.py:131`) globs `{ENTRIES}/{sid}-*.md`, parses
  each, and **`DELETE`s then re-`INSERT`s** every SQL row for that `source_id`.
- `/reindex_all` (`server.py:636`) reconstructs the entire database from the md files
  alone, with no other input.

Therefore the md file **is** the Canonical Knowledge Object, and SQL is a projection of
it for retrieval. Three consequences follow immediately, and they drive most of the
findings below:

1. **Level 0 is ~90% built.** The frontmatter is already a canonical, source-tagged,
   provenance-carrying record. The work is generalizing it (locator, source_type), not
   creating it.
2. **Anything durable must live in the md file or a sidecar — never only in SQL.**
   `index_source` destroys and rebuilds SQL rows on every reindex.
3. **`chunks.id` is not a stable identifier.** It is a SQLite `INTEGER PRIMARY KEY`
   (rowid alias) regenerated on every reindex. Nothing may key off it across time.

**Recommendation: update the markdown.** `CKO.md` should state plainly that the md
entry file is the CKO, `retrieval.db` is a rebuildable projection, and Level 0 is a
formalization of an existing format. The current text implies the CKO is greenfield.

---

## 1. Live defects — present in production now, independent of any CKO work

### L1 — Videos ≥ 100 minutes silently produce a completely empty digest **[verified]**

Severity: **critical.** Detection difficulty: **maximal** (no error, no log, plausible
output). Currently live.

The failure chain:

1. `vtt_to_text` (`server.py:177`) converts `HH:MM:SS` to total minutes:
   `01:40:30` → `[100:30]`. *[verified]*
2. `TS_RETRIEVAL_RE = r"\[(\d{1,2}):(\d{2})\]"` (`server.py:52`) caps minutes at **two
   digits**. On `[100:30]` it does not merely mis-parse — it fails to match entirely
   (the leading `\[` anchors it, so no backtracked alternative exists). *[verified by
   execution]*
3. `first_timestamp` (`server.py:112`) therefore returns `None`, so `chunks.timestamp`
   is `NULL` **for every chunk of the video**.
4. `/digest` returns all chunks with `timestamp: null`.
5. `digest.sh`'s jq filters each window by
   `select((.timestamp | secs) as $t | $t != null and $t >= $lo and $t < $hi)` — with
   every timestamp null, **every chunk is excluded from every window**.

Observed output for a 2-hour video would be:

```
=== WHOLE-VIDEO DIGEST — 40 chunks, span [00:00]–[00:00], 1 window(s) of 180s ===
=== WINDOW 1/1 — [00:00]–[03:00] ===
(no indexed content in this window — say so briefly; do not invent content for it)
```

The model is told the video has 40 chunks and simultaneously shown nothing, and is
explicitly instructed not to invent content — so it will correctly report that the
video appears empty. The user sees a confident "no content" answer for a fully and
correctly ingested video.

Measured threshold: **exactly 100 minutes.** `[99:30]` parses; `[100:30]` does not.
*[verified by execution]*

Diagnostic signature: `retrieve.sh` still works fine (BM25/vector paths never touch
`timestamp`), while `digest.sh` returns empty windows. **Pinpoint questions work, deep
dives are empty** — that exact asymmetry means this bug.

`parse_ts_seconds` (`server.py:746`, `REQ_TS_RE = r"^\[?(\d{1,2}):(\d{2})\]?$"`) has the
same two-digit cap, so `reinspect.sh` also fails on these videos. *[verified by reading]*

Note `_ts_seconds` (`server.py:706`) already uses the correct unbounded `r"\[(\d+):(\d+)\]"`
and its docstring explicitly flags the discrepancy with `TS_RETRIEVAL_RE` — the
inconsistency was noticed once and fixed in only one of the three places.

**Recommendation: change the implementation, immediately, before any CKO work.** Widen
`TS_RETRIEVAL_RE` and `REQ_TS_RE` to `\d+` minutes. Then re-index affected sources
(`/reindex_all`) — the md files hold the correct `[100:30]` text, so no re-ingestion is
required; this is fully recoverable from the durable store. This is direct evidence for
finding 0: because the CKO is the md file, a parser bug is repairable without re-fetching
anything.

**Directly relevant to the roadmap:** the course-recording pipeline in `CKO.md` targets
Udemy/LinkedIn lectures, and a concatenated course recording is very likely to exceed
100 minutes. Building that pipeline before fixing this guarantees the new source type
appears broken on arrival.

### L2 — Concurrent indexing silently loses a video, while reporting success **[inferred]**

`index_endpoint` (`server.py:626`) does not take the ingest lock, and Flask runs with
`threaded=True` (`server.py:858`) *[verified]*. `index_source` performs its `DELETE` +
`INSERT` loop inside a single implicit transaction committed only at the end
(`server.py:632-633`), so a `/reindex_all` over a large corpus holds a write transaction
for its entire duration.

SQLite WAL permits one writer. A concurrent `/index` blocks for `busy_timeout=5000`
(`server.py:78`) and then raises `database is locked`, which `index_endpoint` does not
catch → HTTP 500. `_index_chunks.sh` is invoked as
`... || echo "WARN: retrieval index update failed"` (`transcribe_and_store.sh:74-75`),
and `curl` without `--fail` **exits 0 on an HTTP 500** — so the warning never even fires.

Net effect: the video's md files are written correctly, the user is told
*"Ingested … — wrote N memory chunk(s). You can now ask questions about it,"* and the
video is absent from retrieval until someone runs `/reindex_all`.

The realistic trigger is `/reindex_all` (long-running) overlapping an ingest, not two
ingests racing — `/ingest`'s `flock` naturally staggers those. *[inferred]*

**Recommendation: change the implementation.** Add `--fail-with-body` to
`_index_chunks.sh` (the same idiom `_acquire_and_meta.sh:13` already uses), catch
`sqlite3.OperationalError` in `index_endpoint` and return a non-200, and surface the
warning to the user rather than only to stderr. An ingest that is unqueryable should not
report success.

### L3 — Ingest is destructive-first and not atomic **[verified]**

`_write_memory_entries.sh:27` runs `find "$MEM_DIR" -maxdepth 1 -name "${VID}-*.md" -delete`
**before** writing any replacement chunk. A crash, OOM, or container restart between the
delete and the final `write_chunk` leaves the video partially or entirely gone, with no
transaction and no backup.

The codebase already knows the correct idiom and applies it one layer up: the manifest is
written `.tmp` then `mv -f` for an atomic rename (`transcribe_and_store.sh:71-72`). The
entries themselves — the actual durable store — do not get that protection.

Compounding: there is **no export, snapshot, or backup** of the `goclaw-memory` volume.
The corpus wipe performed earlier in this session was a raw `rm -rf` in a throwaway
container. If Level 1 work corrupts frontmatter across the corpus, recovery means
re-ingesting every video from YouTube — which is not reproducible, since Whisper output
is not guaranteed identical across runs and source videos can be removed.

**Recommendation: change the implementation** (write to `${VID}.new/`, then swap) **and
document** the absence of backup. At minimum, add a corpus export before beginning Level
1 work — that is the rollback plan for the entire CKO program, and it does not currently
exist.

---

## 2. Design defects in the CKO plan as written

### D1 — The corrections table design proposed earlier in this session is broken **[verified]**

Proposed in-session: `corrections(chunk_id INTEGER REFERENCES chunks(id), ...)`.

This cannot work. `chunks.id` is a rowid alias destroyed and regenerated by every
`index_source` call. After any reindex, every `chunk_id` is stale — and because SQLite
reuses rowids, a correction does not dangle harmlessly; it **silently re-attaches to a
different chunk**. A user's correction to a Kubernetes command could reappear attached to
an unrelated transcript segment, with no error at any layer.

The stable identity is `(source_id, content_type, chunk_index)`, reconstructible from the
md filename, which `index_source` derives deterministically.

Correct design: **corrections live in the md file** (or a sidecar keyed by the stable
triple), and `index_source` projects them into SQL like everything else. Reindex then
carries corrections forward for free, and the audit trail sits in the durable store
rather than the disposable one.

**Recommendation: change the approach.** The mechanism and rationale (overlay not
in-place edit, `proposed`/`applied` status, original text retained) all stand — only the
storage location and key change.

### D2 — "Gemma is query-time only" is wrong; compile-time Gemma already exists **[verified]**

`CKO.md`'s new *Gemma Limitations* section states Gemma is "a query-time router and
synthesizer only," and that Level 1 would be "the first time Gemma writes to the store."
Both are incorrect, and I introduced them earlier in this session.

`_model_metadata.sh` is a **compile-time Gemma call**: invoked from
`transcribe_and_store.sh:50` during ingest, it produces `{summary, tags}` via strict
`json_schema`, and those values are stamped into the frontmatter of **every** md file for
that video (`_write_memory_entries.sh:49-50`). *[verified]*

This materially **lowers** Level 1's risk. The pattern is already proven in-repo:

- strict `response_format: json_schema` against llama-server *(so structured output was
  never an open risk)*
- `chat_template_kwargs: {enable_thinking: false}` to stop reasoning tokens consuming
  `max_tokens`
- an 8000-char input cap
- retry-once-then-fall-back-to-empty, with an explicit **"never blocks ingest"** contract
  (`transcribe_and_store.sh:51-56`)

Level 1 is an *extension of an existing compile-time stage*, not a new architectural role.

**Recommendation: update the markdown.** Correct the Gemma Limitations section, and
restate Level 1 as extending `_model_metadata.sh`'s established pattern — including
inheriting its never-blocks-ingest contract.

### D3 — "Level 1 enrichment" is two separate projects, not one **[inferred]**

`CKO.md` treats Level 1 as a single workstream. Implementation splits it cleanly in two,
with different models, different code locations, and different failure modes:

| | Transcript chunks | Visual chunks |
|---|---|---|
| Extractor | Gemma (llama-server) | Qwen3-VL (`_describe_frame`, `server.py:351`) |
| Code site | goclaw `transcribe_and_store.sh` | media-worker `run_visual_pass` |
| Change | new per-chunk extraction call | change the existing call's output contract |
| Added model calls | +N per video | **0** |
| Risk | Gemma extraction unmeasured | changing a gate-validated prompt |

The visual half must **not** be implemented as Gemma post-processing Qwen's prose — that
stacks a second model's inference on the first's, which is precisely the confabulation
surface the HD/QV program exists to control. Structure must come from Qwen emitting it
directly (`on_screen_text`, `commands`, `entities`, `caption` instead of one prose blob).

Note the visual half is nearly free in compute (same call, different output contract) and
carries the higher value — `on_screen_text` as an exact-match FTS target is what makes
`45 23 * * 6` findable. But it perturbs a prompt whose output was validated by the QV gate,
so it needs a re-run of that gate, not just a smoke test.

**Recommendation: update the markdown** to split Level 1 into 1a (visual, Qwen, cheap,
high value, needs gate re-run) and 1b (transcript, Gemma, N× calls, unmeasured quality).
Sequence 1a first.

### D4 — Granularity mismatch: existing enrichment is whole-video, Level 1 is per-chunk **[verified]**

`_model_metadata.sh` runs **once per video** on the whole transcript and its single result
is copied identically into every chunk. Level 1 needs per-chunk facts, and chunking happens
*inside* `_write_memory_entries.sh`'s `chunk_stream` (`CHUNK_WORDS=200`), **after**
`_model_metadata.sh` has already run.

So Level 1 cannot reuse the existing call site. It must run per chunk, after chunking,
implying ~25 Gemma calls for a 24-minute video instead of 1. On a single llama-server slot
with no `--parallel` flag *[verified: no `--parallel`/`-np` in `docker-compose.yml`]*, these
serialize, and each one is an independent failure opportunity.

This also interacts with the *Gemma Limitations* point about lost-in-the-middle: per-chunk
extraction is actually the **right** shape for that constraint (each call sees ~200 words),
so the granularity mismatch is a cost, not a correctness problem.

**Recommendation: document.** Note the ~N× call amplification, the serialization on one
slot, and that per-chunk granularity requires a new call site downstream of `chunk_stream`.

### D5 — Where Level 1 data lives: three rivals, one survivor **[inferred]**

**R1 — md frontmatter.** Wins if frontmatter can carry structured data. Dies on
`parse_md` (`server.py:97`), which is **not a YAML parser**: it is a line loop doing
`k, _, val = line.partition(":")` with no support for nesting, lists, or multi-line values.
`tags: ["a","b"]` is currently stored and retrieved as an *unparsed string*. PyYAML 6.0.3
*is* available in the container *[verified]*, so swapping in `yaml.safe_load` is possible —
but that changes the parse path for **every existing entry in the corpus**, and existing
frontmatter is written by shell `printf`/`jq` with no guarantee of YAML validity for
adversarial titles. Blast radius is the whole store.

**R2 — JSON sidecar per source** (`${sid}-level1.json`, mirroring the existing
`${sid}-manifest.json`). Wins: the precedent already exists and works; real JSON parsing
instead of the toy frontmatter parser; the atomic `.tmp` + `mv -f` idiom is already proven
on exactly this file shape; **zero blast radius** on existing entries.

**R3 — SQL only.** Disqualified by finding 0 — destroyed on reindex, and mis-keyed
by rowid reuse (see D1).

**Winner: R2.** R1 loses because upgrading `parse_md` puts the entire existing corpus's
parse path at risk to gain a format that is still weaker than JSON. R3 loses because it
does not survive `/reindex_all`.

**Recommendation: update the markdown** with R2 as the decided storage location, and
record R1/R3's losing reasons so the decision is not silently revisited.

### D6 — A third `content_type` has non-local effects **[verified]**

The cheapest way to make Level 1 facts searchable is inserting them as additional `chunks`
rows with `content_type='fact'` — no schema migration, and the existing FTS triggers
(`server.py:63-68`) pick them up automatically. But two call sites assume exactly two
content types:

- **`/digest` (`server.py:727-729`) has no `content_type` filter** — it selects *every*
  row for the source, so fact rows would be injected into the timeline the deep-dive
  synthesizes from, duplicating content the model already has.
- **`/retrieve`'s visual slot reservation (`server.py:692`)** partitions on
  `r["frame_path"]` being truthy. Fact rows have none, so they compete for the
  non-visual slots and can silently displace transcript chunks from the top-n.

**Recommendation: change the approach.** Either add explicit `content_type` filtering at
both sites as part of Level 1, or store facts outside `chunks` and join at query time.
Decide before writing the first fact row — retrofitting after the corpus is populated
means a full reindex.

---

## 3. Lower-severity and latent

- **999-chunk filename ceiling.** `SRC_RE` (`server.py:53`) requires exactly `\d{3}`, and
  `_write_memory_entries.sh` formats with `%03d`. At chunk 1000 the filename becomes
  `${VID}-1000.md`, which `source_id_of` returns `None` for *[verified by execution]*.
  Impact is limited — `index_source`'s glob still matches the file, and sources are
  discovered from their sub-1000 chunks — so this is a **latent inconsistency, not a live
  break**. It becomes relevant with PDF/book ingestion (a 500-page book at 200 words/chunk
  ≈ 1250 chunks). *Recommendation: document now, fix when the second source type lands.*
- **`source_type` silently defaults.** `index_source:156` uses
  `fm.get("source_type", "youtube_video")`. For a second pipeline, any entry missing the
  field is silently mislabeled as YouTube. *Recommendation: change to explicit/required
  once a second source_type exists.*
- **`model.encode()` under `threaded=True`.** The global `SentenceTransformer`
  (`server.py:50`) is shared across Flask threads with no lock; `/retrieve` can encode a
  query while `/index` encodes chunks. Torch inference is generally thread-safe, but this
  is unguarded and unmeasured. *Recommendation: document; revisit only if contention is
  observed.*
- **`/reindex_all` cost is unbounded.** It re-embeds every chunk of every source
  serially, holding a write transaction throughout. Fine at 4 videos; needs a progress/
  resumability story before it is the standard recovery step for a large corpus — which
  L1's fix makes it. *Recommendation: document.*

---

## 4. Testing gaps

The `eval/` harness (`run_hd_ab.py`, `rescore_hd2.py`, `qv_mintok_diagnostic.py`) covers
**visual model quality only**. There is no test anywhere for the retrieval and chunking
layer, and every defect in §1 and §3 lives in a pure, trivially testable function:

| Function | Untested behavior that broke or could break |
|---|---|
| `first_timestamp` | ≥100 min → `None` (**L1, live**) |
| `parse_ts_seconds` | same cap (**L1**) |
| `source_id_of` / `SRC_RE` | ≥1000 chunks → `None` |
| `parse_md` | non-YAML frontmatter; quoted/colon-bearing values |
| `rrf_fuse` | empty inputs, single-arm inputs, ties |
| `_ts_seconds` | null/unparseable ordering |
| `chunk_stream` | boundary at exactly `CHUNK_WORDS`; empty transcript |

None require containers, models, or fixtures beyond strings. **Recommendation: change the
approach** — add a pure-function unit test file as the first commit of the CKO work, with
L1's ≥100-minute case as its first test. Every finding above becomes a regression test.

There is also no integration test asserting that ingesting a fixture yields an expected
chunk count and a non-empty digest — which is exactly the assertion that would have caught
L1.

---

## 5. Recommended sequence

1. **Fix L1** (timestamp regexes) + `/reindex_all`. Blocks everything; recoverable from
   md files without re-ingestion.
2. **Add the pure-function test file**, L1 case first.
3. **Fix L2** (`--fail-with-body`, catch `OperationalError`, surface the warning) and
   **L3** (atomic entry write) — both cheap, both protect the store the CKO depends on.
4. **Add a corpus export.** This is the rollback plan for the entire CKO program.
5. **Update `CKO.md`** per D1, D2, D3, D5 — the design should be correct before it is
   implemented from.
6. **Level 1a** (Qwen structured visual output) — cheap, high value, re-run the QV gate.
7. **Level 1b** (Gemma per-chunk transcript extraction) — only after 1a's retrieval
   benefit is measured, since 1b is the expensive half with unmeasured quality.

Steps 1–4 are worth doing whether or not the CKO is ever built.

---

## 6. Earliest failure signals

- **L1 fix wrong / incomplete:** ingest a >100-minute video and run `digest.sh`. If the
  header reports N chunks but any window still reads "(no indexed content)", the parse is
  still failing. Visible in one ingest.
- **Level 1a regresses visual quality:** re-run the frozen HD/QV gate on the same fixtures
  after changing `_describe_frame`'s output contract. If broad-scorer confabulation rises
  above the 4B adoption baseline, revert the contract — this is exactly what the gate is
  for, and it is already built.
- **Level 1b not worth its cost:** measured by `/retrieve` results with the fact rows
  indexed vs. not, on the same pinpoint queries. If the top-n is unchanged, Gemma
  extraction is duplicating what BM25 already surfaces from raw text, and 1b should be
  abandoned rather than tuned. This was the pre-committed check from earlier in the
  session; it stands.
- **R2 (sidecar) was the wrong storage choice:** if keeping `${sid}-level1.json` in sync
  with the md files requires more than one write site, or if a reindex is ever observed
  dropping Level 1 data, the sidecar has failed its one job and the data belongs in
  frontmatter after all — accepting R1's blast radius knowingly.

---

## Appendix — corrections to statements made earlier in this session

Recorded so the design record is accurate, since both errors were written into `CKO.md`
or acted on:

1. **"Gemma is query-time only; Level 1 would be the first time Gemma writes to the
   store."** False. `_model_metadata.sh` is a compile-time Gemma call whose output is
   written into every entry's frontmatter. See D2.
2. **The proposed `corrections(chunk_id REFERENCES chunks(id))` schema.** Unsound —
   `chunks.id` is not stable across reindex, and rowid reuse makes the failure silent
   rather than loud. See D1.
