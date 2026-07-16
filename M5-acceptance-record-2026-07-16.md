# M5 Acceptance Record — 2026-07-16

Run against the dev override stack (`docker-compose.yml` + `docker-compose.dev.yml`),
full 13-video / 270-chunk corpus, per spec §6.

## Bugs found and fixed during this run

1. **`media-worker/Dockerfile`** — `llama-server` was copied without its runtime
   `.so` dependencies (`libllama-server-impl.so`, `libggml*.so`, etc.), which modern
   llama.cpp builds as separate shared libraries. `llama-server --version` failed
   with "cannot open shared object file." Fixed by copying `build/bin/*.so*` to
   `/usr/local/lib/` and running `ldconfig`.
2. **`media-worker/server.py` `_extract_frames`** — a frame extraction near the very
   end of a video (seek position close to duration) can make ffmpeg's mjpeg encoder
   fail to initialize. `check=True` had no error handling, so one bad frame crashed
   the whole `/ingest` call (502) instead of being skipped like `_describe_frame`'s
   per-frame failures. Fixed by catching `CalledProcessError` and skipping that frame.

Both fixes are committed in the working tree; not yet in git history as separate
commits (see conversation for details).

## Schema & manifests
- [x] All chunks (existing + new) have `source_type`/`source_id`. 270/270 legacy
      chunks patched via `backfill.py`; new ingests write it natively.
- [x] Every video ingested after the schema change has a manifest with correct
      `chunks_written` (verified `ajetvJmBvFo`: 18 written = 18 in manifest).
- [x] Every pre-existing video has a backfill-synthesized manifest (13/13,
      `"backfilled": true`, `chunks_written` matches actual `.md` count for all).
- [x] `memory_status.sh` lists all 13 (later 13, same count) videos with correct
      chunk/visual columns, from both the container shell and live agent chat.
- [x] Mid-ingest `kill -9` leaves no `<id>-manifest.json` or `.tmp` — verified live
      against `dQw4w9WgXcQ`; corpus chunks were untouched.

## Context / KV cache (M1)
- [x] `--flash-attn on --cache-type-k q8_0 --cache-type-v q8_0` confirmed applied
      via the running container's launch command. (Note: this llama.cpp build's
      `/props` no longer surfaces `flash_attn`/`cache_type_k`/`cache_type_v` as
      top-level JSON fields — spec's exact assertion is stale for the current
      llama.cpp version; verified via `docker inspect`'s `Cmd` instead.)
- [x] VRAM stayed at ~4.1GB with `-c 32768`, well under the 6GB budget (8GB card).
- [x] Needle-in-haystack PASS at 2K, 14K, and 28K tokens.
- [x] No degenerate looping observed in any of the three responses.

## Hybrid retrieval (M2)
- [x] Literal-keyword query ("multi stage docker build") hits BM25, returns the
      correct video's chunks.
- [x] Conceptual/paraphrased query (the apartment-building analogy phrased as
      "how is a container different from a VM") returns the correct passage via
      the vector path.
- [x] Cross-video query ("kubernetes pods and deployments", no `source_id`) returned
      results spanning 6 distinct videos.
- [x] Empty query returns `{"query":"","results":[]}`, HTTP 200.
- [x] Re-indexing `ajetvJmBvFo` twice in a row: 16 rows both times, no duplication.

## Visual pass (M3)
- [x] `llama-server --version` runs inside media-worker (after the Dockerfile fix).
- [x] Both SmolVLM2 GGUFs present in `smolvlm-models` volume.
- [x] Visual server starts and terminates cleanly per ingest — no leftover process
      bound to `:8081` after either of two live ingests.
- [x] `ajetvJmBvFo` manifest: `visual_pass: true`, `frames_with_content: 4`.
- [x] Visual entries (`ajetvJmBvFo-visual-001.md`, `-002.md`) exist and contain
      on-screen text descriptions.
- [x] Query for visual-only content ("image vulnerabilities and recommendations
      slideshow") returns a `content_type: visual` result as the top hit.
- [x] No VRAM spike on the Gemma GPU process during either visual pass (stayed at
      ~4.1-4.2GB throughout; SmolVLM ran CPU-only as configured).

## Agent wiring (M4)
- [x] Live chat via `goclaw chat default`: agent calls `retrieve.sh` before
      answering video questions (visible tool-call output).
- [x] Answers cite `[mm:ss]` timestamps when the question invites one (e.g. "where
      ... give the timestamp" → cited `[10:00]` correctly); citation is
      question-dependent model behavior, not a wiring defect — the instruction and
      tool call are present in every case.
- [x] Agent declined to answer (rather than guessing) when retrieved passages
      didn't contain the specific fact asked ("what command was shown around 8
      minutes").
- [x] `memory_status.sh` callable from chat, returned a correct, readable summary
      of all 13 videos.

**Result: all boxes checked. Cleared for T-M5-2 cutover**, pending explicit
go-ahead given cutover rebuilds/recreates the production stack.