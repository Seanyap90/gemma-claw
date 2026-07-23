# VLM Comparative Eval — Implementation Plan

> **⚠️ SUPERSEDED (2026-07-22) by `smolvlm2-visual-accuracy-SPEC.md`.** This document
> is retained for history only. The evaluation was re-levelled from *per-frame
> description accuracy* to *end-result accuracy* (the assembled **summary / deep-dive
> answer with frames beside points**). Consequences for this plan:
> - **Cancelled:** the SmolVLM2-vs-Qwen3-VL-4B bake-off (VA-D1) — the goal is to
>   improve the pipeline we already run, not pick a different model.
> - **Re-roled:** Gemini and Claude return as **ground-truth oracles**, not
>   contestants (VA-D13). Claude reads the frozen persisted frames directly; the
>   `/watch-video` plugin and the 40-video `generate_ground_truth.py` Gemini pass are
>   dropped.
> - **Absorbed:** the per-frame concern survives as a *diagnostic sub-layer* and as
>   "lever 1/2" of a non-fine-tuning improvement ladder (SPEC §6/§7).
> Do not implement the plan below as written; read the SPEC/BACKLOG.

**Status (historical):** Ready to implement. Two discovery steps (§4) must run before the main
pipeline is trusted; everything else below is a fixed decision, not a placeholder.

**Scope:** trimmed harness — four scripts, no `configs/runs/comparisons/reports`
scaffold. That heavier structure (from the Data-Centric Multimodal LLMOps doc) is
deliberately deferred until this harness is re-run often enough to need it.

---

## 1. Objective

Decide **SmolVLM2-2.2B-Instruct vs Qwen3-VL-4B-Instruct** for GoClaw's M3 visual
pass, using Gemini-authored ground truth and a frame-level scoring harness.
Claude Opus (via Claude Video Vision) runs as a third informant answering a
different question: is any observed gap a **model-capability** gap (Opus does
much better) or a **frame-sampling-architecture** gap (Opus struggles too,
despite being the strongest available model) — because those two findings imply
different fixes (swap models vs. fix preprocessing).

Success condition: a scoreboard + a stated verdict (§8) with the numbers that
produced it, reproducible from a pinned model/prompt/config manifest.

---

## 2. Fixed decisions

Do not re-litigate these without a spec change — they're the product of the
preceding design discussion, not defaults waiting to be picked.

| Decision | Value |
|---|---|
| Ground truth model | `gemini-3.5-flash`, pinned exact string (not `gemini-3-flash` or an alias) |
| Ground truth input | Direct YouTube URL via `file_data`/`file_uri` — no download/upload step |
| Ground truth schema | JSON array of `{timestamp: "MM:SS", on_screen_text_verbatim, description, content_type, dominant_layout}` — see §4d for the added `dominant_layout` field |
| Corpus | k8s CKA playlist, 40+ videos, 10–25 min each. Other playlists deferred — this batch is intentionally hard-case-dense (webcam PiP + terminal + browser docs), not representative of general video content |
| Candidate A | SmolVLM2-2.2B-Instruct (current production GGUF + mmproj, already pinned in `init_models.sh`) |
| Candidate B | Qwen3-VL-4B-Instruct GGUF + mmproj — **pin the specific release/commit and checksum it**, same pattern as your existing `SMOLVLM_SHA_MODEL`/`SMOLVLM_SHA_MMPROJ` convention |
| Third informant | Claude Video Vision plugin inside Claude Code, pinned to `--model claude-opus-4-8` (never the floating `opus` alias — it resolves to whatever's newest and would silently drift between eval reruns) |
| Scoring axes | Hallucination rate, NO_CONTENT precision/recall, latency/frame. **OCR-recall dropped as a scored axis** — the verbatim-text field stays in the ground-truth schema only to give the hallucination judge something concrete to check against |
| Judge | Gemini only. It authors ground truth and refs hallucination calls; it never grades its own output because it is never itself a candidate |
| Frame parity | SmolVLM2 and Qwen3-VL-4B both consume the **identical** extracted-frame set — one `_extract_frames` call feeds both `_describe_frame` calls, not two independent extractions |
| Alignment | 5-second timestamp buckets, reconciling three differing sampling schedules (Gemini 1 FPS, Video Vision adaptive-fps, your uniform-N) |
| Seed data | Append-only JSONL, one row per scored `(video_id, timestamp, model)` triple |
| GPU/CPU | Partial GPU layer offload for **both** SmolVLM2 and Qwen3-VL-4B (hybrid single-process, not pure CPU) — exact `-ngl` values are a discovery step, not a guess (§4a) |

---

## 3. Runtime topology

Two execution contexts, handed off via files, not a shared process or network call:

- **Host side**: Claude Code session running the `claude-video-vision` plugin +
  direct Gemini API calls. Neither of these needs your Docker network at all.
- **Container side**: `media-worker`'s SmolVLM2/Qwen3-VL-4B `llama-server`
  processes, reached via `docker compose exec` (or run inside the dev-override
  network) — **never** by adding a host port to media-worker. Per your own
  spec §4.3, that port stays internal-only; this eval doesn't get an exception.

Hand-off format: JSON/JSONL files written to a shared directory, read by whichever
side needs them next. No component in this harness calls another component's API
across the host/container boundary directly.

---

## 4. Discovery steps — run these before trusting the main pipeline

### 4a. GPU layer offload (`-ngl`) for SmolVLM2 and Qwen3-VL-4B

Confirmed: partial GPU offload for both, not pure CPU. The exact `-ngl` value is
architecture-specific (different layer counts/sizes between a 2.2B and a 4B
model) — hardcoding a number here would be a guess dressed up as a decision.

```bash
# Per model, starting from your existing CPU-only baseline (-ngl 0):
for NGL in 0 8 16 24 32; do
  llama-server -m <model.gguf> --mmproj <mmproj.gguf> -ngl $NGL --port 8081 &
  sleep 5   # wait for health check, per existing run_visual_pass pattern
  # run _describe_frame against a fixed 10-frame sample, record latency
  # watch: nvidia-smi --query-gpu=memory.used --format=csv -l 1
  kill %1; wait
done
```

Stop increasing `-ngl` once either VRAM usage approaches the card's ceiling, or
latency gains plateau. **During this eval, Gemma's `llama-server` is not
running** — nothing in this harness touches Gemma, so the full 8GB is available
and there's no contention to budget around yet. Record the chosen `-ngl` per
model in the run manifest (§7) alongside every other pinned value.

**Production-scope gate — explicit, not silent.** Whether this partial-GPU
config is later adopted into the *shipped* M3 pipeline is an open question,
deliberately left for a later decision. If that adoption happens:

> **Do not merge partial-GPU config into `docker-compose.dev.yml`'s
> media-worker service or `run_visual_pass`'s production defaults without
> re-running the M5 acceptance record's VRAM-spike check with Gemma's
> `llama-server` actually live.** Gemma + KV-cache already holds ~4.1–4.2GB on
> this 8GB card (per the 2026-07-16 M5 record). The eval's GPU headroom
> (Gemma idle) and production's GPU headroom (Gemma resident) are different
> budgets — passing in eval does not imply passing in production. This is a
> named checkpoint for whoever makes that call, not a footnote.

### 4b. Claude Video Vision frame density + custom-prompt support

Not yet verified. Run once, on one 15-minute video from the corpus, before
finalizing the 6–8 video subset:

```
/watch-video <one_test_video.mp4> "Describe what is visible on screen at each
distinct moment. Quote any on-screen text exactly as it appears. If a moment
shows only a talking head with no informative visual content, say NO_CONTENT
for that moment."
```

Check via `/cost` in the same session: actual frame count and token usage —
this resolves the ~20x uncertainty range from the earlier budget estimate
(sparse ~50 frames/video vs. dense ~1 FPS/video) before you commit subset size
or trust its latency numbers against SmolVLM2/Qwen3-VL-4B. Also confirms
whether it honors the custom prompt or imposes its own framing — if the
output doesn't follow the quote-exact/NO_CONTENT instruction, the response
needs a parsing/adaptation layer before it's comparable to the other two
candidates' outputs.

### 4c. Hard-video selection for the Opus subset

Don't hand-pick by eyeballing thumbnails. Add one field to the ground-truth
schema (`dominant_layout`, already included in §2's schema) — have Gemini tag
each video's dominant visual layout (e.g., `talking_head_only`,
`terminal_and_pip`, `slides`, `mixed`) as part of the ground-truth pass you're
already running across the full corpus. Derive the 6–8 video subset
programmatically from whichever tag correlates with your original bug
(`terminal_and_pip`, most likely) — this reuses a pass you're already paying
for instead of adding a separate manual review step.

---

## 5. Script interfaces

```
eval/
  generate_ground_truth.py   # Gemini pass over full corpus -> gt/{video_id}.json
  run_candidate.py            # SmolVLM2 | Qwen3-VL-4B | Video Vision -> candidates/{model}/{video_id}.json
  score.py                    # align + score -> results.jsonl (seed data, §2)
  report.py                   # results.jsonl -> scoreboard.md
```

### `generate_ground_truth.py`

```python
def generate_ground_truth(youtube_url: str, video_id: str) -> dict:
    """
    One Gemini call per video. Model: gemini-3.5-flash (pinned).
    Input: file_data/file_uri pointing directly at youtube_url — no download.
    Output schema (response_schema-constrained, not free text):
      {"video_id": str, "entries": [
          {"timestamp": "MM:SS", "on_screen_text_verbatim": str,
           "description": str, "content_type": str, "dominant_layout": str}
      ]}
    Writes gt/{video_id}.json. Idempotent — re-running overwrites, doesn't append.
    """
```

### `run_candidate.py`

```python
def run_candidate(model: str, video_id: str, frames: list[tuple[str, str]]) -> dict:
    """
    model in {"smolvlm2", "qwen3vl4b", "opus_video_vision"}.
    For smolvlm2/qwen3vl4b: frames is the SAME extracted-frame list for both
    (Fixed decision, §2 "Frame parity") — call the shared _extract_frames
    output once per video_id, pass to both candidate runs.
    For opus_video_vision: bypasses frame list, calls /watch-video directly
    with the pinned custom prompt (§4b) via a Claude Code session pinned to
    --model claude-opus-4-8.
    Output: candidates/{model}/{video_id}.json
      {"video_id": str, "model": str, "ngl": int|null, "entries": [
          {"timestamp": "MM:SS", "text": str|None,  # None == model said NO_CONTENT
           "latency_ms": float}
      ]}
    """
```

### `score.py`

```python
def score(video_id: str) -> list[dict]:
    """
    Loads gt/{video_id}.json and every candidates/*/{video_id}.json.
    Aligns on 5-second buckets (Fixed decision, §2).
    For each (bucket, model) pair:
      - hallucination check: one Gemini call — "does this candidate description
        assert anything not present in the ground-truth entry for this bucket?"
        (verdict: grounded | hallucinated | partial)
      - NO_CONTENT confusion: candidate said NO_CONTENT vs. ground truth's
        dominant_layout == "talking_head_only" -> TP/FP/TN/FN
      - latency_ms passed through from the candidate file
    Appends one row per (video_id, timestamp_bucket, model) to results.jsonl
    (Fixed decision, §2 seed-data schema) — never overwrites prior runs,
    always appends, so this file accumulates across every future re-run.
    """
```

### `report.py`

```python
def report(results_path: str = "results.jsonl") -> str:
    """
    Reads the full JSONL, groups by model, computes:
      - hallucination rate (% of scored buckets marked hallucinated)
      - NO_CONTENT precision/recall
      - mean/p95 latency_ms
    Applies the decision rule (§8) and states the verdict explicitly —
    this function's output IS the deliverable, not just a table.
    Writes scoreboard.md.
    """
```

---

## 6. Reproducibility / versioning

Pin, in a single run manifest written alongside `results.jsonl`:

- `gemini-3.5-flash` (exact string)
- `claude-opus-4-8` (exact string, never the `opus` alias)
- Qwen3-VL-4B-Instruct GGUF release/commit + mmproj + checksums
- SmolVLM2 GGUF version (already pinned in production `init_models.sh`)
- The `-ngl` value chosen per model (§4a)
- `VISUAL_PROMPT` version/hash

This is the same discipline as your own `LLAMA_CPP_REF` pinning in the M1
backlog (T-M1-1) — the failure mode is identical (silent model drift between
eval reruns invalidates cross-run comparison), so it gets the same fix.

---

## 7. Decision rule

Not a placeholder — this is what turns the scoreboard into an actual pick:

1. **Primary axis: hallucination rate**, measured across the full 40-video
   corpus (not just the Opus subset). This is the axis that ties directly to
   the original concern — a hallucinated `content_type: visual` chunk landing
   in `retrieval.db` and getting cited as fact.
2. If the gap between SmolVLM2 and Qwen3-VL-4B is **≥5 percentage points**
   (a starting threshold — revisit once real numbers exist; this is a
   reasonable first cut, not a derived constant), pick the lower-hallucination
   model outright.
3. If within that margin (effectively tied), **break the tie on latency/frame**
   — both models are CPU/GPU-bound per-ingest costs under your architecture
   (D9's "discrete ingest pre-step" framing), and speed compounds as your
   corpus grows across future playlists.
4. **NO_CONTENT precision/recall is a sanity gate, not a primary axis.** A
   model that wins on hallucination rate but has a markedly worse NO_CONTENT
   F1 (silently dropping real content, or over-firing on empty frames) should
   trigger a manual review before the pick is finalized, not an automatic
   override.
5. The Opus/Video-Vision subset result answers a **different** question
   (capability vs. architecture gap, §1) and doesn't feed into steps 2–4 —
   it informs whether the *next* optimization lever is "try a bigger VLM" or
   "fix frame extraction/preprocessing," independent of which of SmolVLM2/
   Qwen3-VL-4B wins this round.

---

## 8. Acceptance criteria

- [ ] Ground truth generated for all 40 corpus videos, schema-valid, including
      `dominant_layout` tagging; largest video (~450K input tokens at 25 min)
      confirmed within `gemini-3.5-flash`'s 1M context window
- [ ] `-ngl` discovery (§4a) complete for both candidates, recorded in the
      run manifest
- [ ] SmolVLM2 and Qwen3-VL-4B candidate runs complete against the full
      corpus, using the identical extracted-frame set per video
- [ ] Video Vision smoke test (§4b) complete — frame count, cost, and
      custom-prompt behavior confirmed before the subset run
- [ ] Video Vision subset run complete on the `dominant_layout`-derived 6–8
      video selection
- [ ] `results.jsonl` populated, one row per scored `(video, timestamp, model)`
      triple, append-only
- [ ] `scoreboard.md` produced with the decision rule applied and the verdict
      stated alongside the numbers that produced it
- [ ] If partial-GPU config is proposed for production: M5's VRAM-spike
      criterion re-run with Gemma's `llama-server` live — not inherited from
      this eval's Gemma-idle run

---

## 9. Handoff note

The production-scope question in §4a ("does this GPU config also change M3")
is deliberately left open, per an explicit choice to decide it later once this
plan exists. Whoever picks it up next should treat §4a's production-scope gate
as the actual decision point — not re-derive it from scratch, and not assume
the eval passing implies production is safe. Everything else in this document
is a closed decision, not a discussion prompt.