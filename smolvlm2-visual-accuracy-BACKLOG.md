# Document 2 — Backlog: Visual-Intelligence End-Result Accuracy (VA)

> Companion to `smolvlm2-visual-accuracy-SPEC.md`. Task IDs cite spec IDs (VA-D*, VA-I*, VA-AC*,
> and inherited VP-*/D*/I*). **No code in this document** — objectives and criteria only.
>
> **This revision re-levels the work** from "is one frame described correctly?" to "is the
> **assembled answer** (summary / deep dive with frames beside points) good, and where does the
> local pipeline fall short of an oracle?" (SPEC §0, VA-D12). The old SmolVLM2-vs-Qwen bake-off is
> **cancelled** (VA-D1); Claude/Gemini return as **oracles**, not contestants (VA-D13);
> improvement is **in-context ("operator manual"), never fine-tuning** unless the crux earns it
> (VA-D14/VA-D15).
>
> **Ordering is load-bearing.** VA-1…VA-5 are diagnosis — offline, `eval/`-only, zero production
> blast radius, cheap to reverse. **VA-6…VA-9 are the lever tasks and are *conditional*: pull the
> one the VA-5 crux names, not all of them.** VA-10…VA-11 are production + decision. Do not start a
> lever before VA-5 reports (VA-AC6).

---

## Phase 0 — Reproducibility preconditions (no behaviour change)

### VA-1 — Pin the resident SmolVLM2 weights

**Objective.** Convert the unexercised checksum mechanism in `init_models.sh` into a real pin,
using the SHAs of the weights already in the volume (the weights every result to date, including
the spec's §0 evidence, was produced with). Closes the §7 provenance defect; makes VA-D8 true.

**Files.** `.env`, `profile.local-8gb.env`, `profile.big-gpu.env` (same two keys, for parity),
`README.md` (one line under *Configuration*). *(Note: `.env` and the profiles are gitignored — set
the values locally and document them in `README.md` and the acceptance record.)*

**Dependencies.** None. **Do this first** — every later measurement cites it.

**Acceptance.**
- `SMOLVLM_SHA_MODEL=0cf76814555b8665149075b74ab6b5c1d428ea1d3d01c1918c12012e8d7c9f58` and
  `SMOLVLM_SHA_MMPROJ=db9a3a1648cab1ebc3af4a2b0c8145dd8faebf6f7dd7b16e7dc1842229f14ac4` reach the
  container (`docker compose config` shows them on `media-worker`).
- `init_models.sh` against the populated volume completes with **no re-download** and no
  `checksum mismatch`.
- Truncating one GGUF in a throwaway copy of the volume produces exactly one
  `checksum mismatch … re-downloading` line — proving the path executes for the first time.
- A comment records that `BASE` uses `resolve/main` (moving ref), so the checksum is now the only
  version pin.

**Rollback.** Unset the two variables; `fetch()` reverts to its permissive path.

---

### VA-2 — Execute the outstanding GPU acceptance gate

**Objective.** Run VP-AC1/VP-AC2 (defined in `smolvlm2-visual-pass-speedup-SPEC.md`, never
executed). The config they gate (`SMOLVLM_NGL=999`, `gpus: all`, `SMOLVLM_PARALLEL=2`) is already
merged (`e450297`); the newest acceptance record (M5, 2026-07-16) predates it and says SmolVLM ran
CPU-only. Produces the dated record. Satisfies VA-AC2, VA-D11.

**Files.** New: `M-VPS-acceptance-record-<YYYY-MM-DD>.md` (mirrors the M5 format). No source changes.

**Dependencies.** VA-1 (so the record names the weights).

**Acceptance.**
- Full stack up on **production** compose (not the dev override, which pins `SMOLVLM_NGL=0`). One
  ingest with `visual:true`.
- **VP-AC1:** SmolVLM2 `llama-server` log shows CUDA layers offloaded; no `no usable GPU found`.
- **VP-AC2:** `nvidia-smi` ≥1 Hz across the pass — peak total VRAM, Gemma resident figure, post-pass
  return to baseline (VP-I5); Gemma healthcheck green throughout.
- Wall-clock vs the ~5–6 s/frame CPU baseline (VP-AC3); `frames_with_content` == JPEG count, `seq`
  contiguous `1..N` (VP-AC4).
- If peak VRAM leaves <300 MiB headroom, **stop** and apply `SMOLVLM_MMPROJ_CPU=1` (VP-CFG3); record it.

**Rollback.** Env-only: `SMOLVLM_MMPROJ_CPU=1` or `SMOLVLM_NGL=0` (VP-CFG2/CFG3).

---

## Phase 1 — Build the evaluation substrate (offline, `eval/`-only)

### VA-3 — Freeze the frame set and author oracle ground truth

**Objective.** Make the oracle pass reproducible and host-runnable, and author the frozen
per-query ground truth for **summary** and **deep-dive** modes. Frames live only in the
`goclaw-memory` Docker volume (verified) — copy the selected set into the repo so Claude/Gemini can
read it. Satisfies VA-AC3/AC4, VA-D5/D13/D17/D18.

**Files.** New: `eval/groundtruth/frames/{video_id}/*.jpg` (committed), `eval/groundtruth/{video_id}/summary.json`,
`eval/groundtruth/{video_id}/deepdive.json`, `eval/README.md` (freeze procedure, schema,
adjudication rules), `.gitignore` (+`eval/runs/`).

**Dependencies.** None for the freeze; VA-1 to name weights in the record.

**Acceptance.**
- Frames frozen for the chosen videos (start with `oe2zjRb51F0` + at least one other), spanning both
  layout classes: **≥8 `text_dense`**, **≥8 `large_label`**. The `oe2zjRb51F0-visual-004`
  (`kubectl scale`) and `-visual-001` (`Node`/`Pod` diagram) frames are included.
- Copy method recorded in `eval/README.md` — the proven route (smoke test):
  `docker run --rm -v gemma-openclaw_goclaw-memory:/mem:ro -v <dest>:/out alpine cp /mem/frames/… /out/`
  (works with the stack down; no running container required).
- For each mode, `{summary,deepdive}.json` lists `key_points[]`, each with `cited_ts`, expected
  `frame_seq`, `key_facts[]`, `must_not_claim[]` (e.g. `"dependency injection"` for `oe2zjRb51F0`
  @ `[23:10]`), and `expect_no_content` where applicable.
- Ground truth is **oracle-authored (Claude + Gemini, both verified available) and hand-validated**:
  on the ~20-frame hand set the oracle's verdicts match human adjudication within the tolerance stated
  in `eval/README.md` (VA-AC4). Disagreements are hand-adjudicated and dated. The two smoke-test frame
  transcriptions (`eval/smoke/`) are the first two oracle entries and carry forward.
- `eval/runs/` is gitignored; `eval/groundtruth/` is committed **before any candidate run** (VA-I2).

**Rollback.** Delete `eval/groundtruth/`. Nothing depends on it yet.

---

### VA-4 — Harness: drive the three methods + deterministic scorer

**Objective.** Produce the assembled answer for each method over the frozen queries, and score it
on the SPEC §4 axes without touching `retrieval.db` or `memory/` (VA-I1). Reuse production
components so M-local is a valid whole-pipeline measurement (VA-D13, SPEC §3 integration note).

**Files.** New: `eval/run_local.py`, `eval/run_claude.md` (the recorded oracle procedure +
captured outputs), `eval/run_gemini.py` (gated), `eval/score.py`. Modified: `docker-compose.yml`
(mount `./eval:/eval` on `media-worker`/`goclaw` for the in-container arms — **port stays
internal-only**, per SPEC §3).

**Dependencies.** VA-3 (frames + schema). VA-2 recommended (GPU); the crux can run SmolVLM on CPU
(`SMOLVLM_NGL=0`) if the gate failed — slower, equally valid for accuracy.

**Acceptance.**
- **M-local** (`eval/run_local.py`) replays the agent loop: system prompt = candidate `IDENTITY.md`,
  model = the same `llama-server` Gemma provider, tools = the same `/retrieve` (+ `/reinspect`) — for
  a given `(video_id, mode)`. Emits `eval/runs/local/{arm}/{video_id}-{mode}.json`:
  `[{point, cited_ts, frame_seq|null, text}]`. It **imports/reuses** production request shapes so drift
  is impossible where avoidable.
- **M-claude** — this session reads `eval/groundtruth/frames/` + the transcript and emits the same
  shape under `eval/runs/claude/…`; the exact prompt is recorded in `eval/README.md`.
- **M-gemini** — **un-gated: smoke test passed 2026-07-22** (`eval/smoke/gemini-smoke-2026-07-22.md`).
  Uses the pinned `gemini-3.5-flash` (`GEMINI_MODEL`/`GEMINI_API_KEY` from gitignored `.env`), frame
  path for per-frame arms, windowed raw-YouTube `file_uri` for the ceiling arm; usage recorded per run.
- `eval/score.py` emits per-point verdicts: **`hallucinated`** (deterministic — any `must_not_claim`
  term appears), **`frame_mismatch`** (frame beside a point outside `±FRAME_TOL_SEC` of `cited_ts` or
  wrong `frame_seq`), **`covered`/`missed`** (coverage), **`needs_review`** (residue for oracle rubric).
- The deterministic axes (faithfulness, timestamp frame⇄point) are **byte-reproducible** on identical
  inputs; no LLM-judge on their path (VA-I7).
- Writes nothing outside `eval/`.

**Rollback.** Delete `eval/*.py`; revert the one compose mount line.

---

## Phase 2 — CRUX (the gate)

### VA-5 — **CRUX:** three-method comparison + stage attribution

**Objective.** Answer the one question that deletes the others (SPEC §6): **which stage caps the
local end result?** Compare {M-local, M-claude, M-gemini} on the frozen summary + deep-dive queries
and attribute the gap. This gates all of Phase 3 (VA-AC5/AC6). **Zero production blast radius.**

**Files.** New: `eval/scoreboard.md`. Writes only under `eval/`.

**Dependencies.** VA-1, VA-3, VA-4. (VA-2 preferred.)

**Acceptance.**
- All three methods (M-gemini optional) answer the same `(video_id, mode)` queries over **identical
  frozen frames + transcript, identical weights, identical sampling** (VA-I3).
- **M-local reproduces the known failure:** for `oe2zjRb51F0`, the assembled answer surfaces the
  `[23:10]` "dependency injection" confabulation (or cites the wrong frame beside that point). *If it
  does not reproduce, stop* — the baseline is not understood.
- Per-axis scores reported **split by mode** (summary vs deep dive) and by layout class; the aggregate
  alone is not acceptable.
- **`eval/scoreboard.md` names the capping stage** using the SPEC §6 table, with the numbers behind it:
  - M-claude good / M-local bad on same frames ⇒ **synthesis/retrieval** ⇒ lever 4 (+5).
  - M-claude also bad, M-gemini-on-raw-video good ⇒ **extraction/legibility** ⇒ lever 1 (+2).
  - per-frame fine, assembled answer bad ⇒ **synthesis** ⇒ lever 4.
  - ceiling unreachable even at native geometry + best VISUAL_PROMPT ⇒ **per-frame description** ⇒
    lever 2/3, then swap (6), then FT (7, VA-D15).

**Decision gate (VA-AC6).** Record the named stage and the single lever to pull first **before**
touching any production file. Set the "material improvement" threshold for Phase 3 here, in
`eval/README.md`, before looking at Phase 3 results (suggested first cut: ≥50% relative reduction in
`hallucinated` + `frame_mismatch` on the capped mode — justified against the observed spread, not a
derived constant).

**Rollback.** Delete `eval/runs/`, `eval/scoreboard.md`. Nothing in production was touched.

---

## Phase 3 — Pull the lever the crux named *(conditional; do not do all)*

> Each task below is a **rung of the non-FT ladder** (SPEC §7). VA-5 names which to pull first.
> The *expected* winner is VA-9 (agent operator manual) — but it is not assumed; if VA-5 names
> extraction, VA-6/VA-8 come first. Each rung is applied **in isolation** (VA-I3) and re-measured
> against the frozen set before the next.

### VA-6 — Lever 1: parameterise extraction geometry + source cap *(✅ IMPLEMENTED 2026-07-23, inert)*

**Objective.** Make the native-tile geometry reachable from config, inert by default (VA-D3/D4, VA-I4).

**Files.** `media-worker/server.py` (`_extract_frames`, `download_video`, `run_visual_pass`),
`docker-compose.yml`.

**Dependencies.** None blocking — VA-8 (the cheaper lever) was tested and rejected (2026-07-23);
this is the next lever in the ladder regardless of a formal "crux named extraction" verdict, since
prompting alone is proven insufficient for the still-open vision-layer confabulations.

**Status: shipped as an inert, tested mechanism — NOT yet promoted to the active target geometry.**
The parameterisation is live in production `media-worker`; `SMOLVLM_FRAME_WIDTH/_HEIGHT/_PAD` and
`SMOLVLM_SOURCE_MAX_HEIGHT` default to today's values, so no ingest behaviour has changed yet.
Promoting to the 1152×768 target (flipping the compose defaults) is a separate, later decision —
this task only builds and verifies the mechanism.

**Acceptance.**
- [x] `_extract_frames(…, width=448, height=448, pad=True)` and `download_video(…, max_height=480)` —
  defaults **byte-identical** to today; values read from `SMOLVLM_FRAME_WIDTH/_HEIGHT/_PAD` and
  `SMOLVLM_SOURCE_MAX_HEIGHT`.
- [x] No env set ⇒ default params produce 448×448 (verified via `ffprobe` against a synthetic test
  video — no production data touched, avoiding the VA-2 frame-overwrite hazard). Target params
  (1152×768, `pad=False`) produce `1152×648` for a 16:9 test source: aspect-preserving fit within the
  box, **no letterbox** — exact height varies by source aspect, consistent with `pad=False`'s design
  intent and the SPEC §7 tile-count math (`ceil(648/384)=2`, matching the intended 3×2 tile grid).
- [x] The near-EOF `CalledProcessError` skip (M5 fix) is untouched; return contract
  `[(path,'[mm:ss]'),…]` and `run_visual_pass`'s external signature unchanged (VP-IF2).
- [x] A comment in `server.py` records **why** 384-multiples (`clip.vision.image_size=384`,
  `projector_type=idefics3`).
- [ ] Re-measured on the frozen set (`eval/score.py`): `text_dense` `hallucinated`+`frame_mismatch`
  drops by the VA-5 threshold — **not yet run**; requires flipping to the target geometry on a
  controlled arm and re-scoring, which is Phase 4 / VA-9 Part C territory.

**Rollback.** Unset env; defaults restore current behaviour, no rebuild.

---

### VA-7 — Resolution-aware context clamp *(✅ IMPLEMENTED and tested 2026-07-23)*

**Objective.** Replace VP-I6's fixed ≥512 with the computed per-request ceiling (SPEC §7): a hand-estimated
~24-token margin at 1152×768/`parallel=4` was too thin to trust (VA-D9, VA-I5).

**Files.** `media-worker/server.py` (`_safe_parallel()`, `smolvlm_server()`, `run_visual_pass()`).
`docker-compose.yml` (`SMOLVLM_CTX_SIZE`, newly configurable — was hardcoded `4096`, default unchanged).

**Dependencies.** VA-6 (shares the geometry env vars).

**Acceptance.**
- [x] Effective parallelism derived from geometry: `tiles = ceil(w/384)*ceil(h/384)+1`; `img = tiles*81`;
  `ceiling = img + 146 + max_tokens + 150` (150-token safety margin — added after testing showed the
  bare-arithmetic ceiling let 1152×768/`parallel=4` pass by only ~24 tokens, too thin given idefics3's
  separator tokens aren't modeled exactly); `safe = min(requested, ctx_size // ceiling)`.
- [x] **Measured against the running code**, not just estimated: `448×448` stays unclamped at
  `parallel=4` (matches today's behaviour exactly, VA-I4 — corrects nothing here); `1152×768` clamps a
  requested `4` down to **3** (code-verified — the SPEC's original hand-estimate said "2"; the
  measured value is now the SPEC's stated number, corrected in place rather than force-fit); `1536×1152`
  clamps to `2`. An unsatisfiable request **logs a warning** with both numbers and clamps — never
  silently truncates.
- [x] `SMOLVLM_PARALLEL=2` (the shipped default) is safe at every tested geometry regardless of the
  clamp, so this change is inert in production until someone raises the requested parallelism or the
  geometry.

**Rollback.** Revert `_safe_parallel()` to the flat `max(1, min(4, …))` clamp; keep `SMOLVLM_PARALLEL=2`
(safe at every tested geometry either way).

---

### VA-8 — Lever 2: VISUAL_PROMPT operator manual *(TESTED and REJECTED, 2026-07-23)*

**Objective.** Steer SmolVLM2's per-frame behaviour in-context (VA-D10/D14): an OCR-shaped
instruction that exploits its Docmatix training, an **abstention** licence (text present but
illegible → decline, don't narrate), and "never infer a label from surrounding context." Kept
separate from VA-6/VA-9 so its effect is attributable.

**❌ Result: rejected.** Tested directly (not gated on the full scored grid — same
before/after methodology as VA-9 Part A): a candidate prompt with explicit OCR framing,
abstention instructions, and "never infer" was run against the exact production request
shape (`_describe_frame`'s payload, `SMOLVLM_SAMPLING` held constant) on the 4 confirmed-bad
frames, 6 samples total including repeats on the two clearest illegible cases. **It did not
reliably abstain.** Each repeated sample on the same frame produced a *different* specific
wrong claim ("Drupal 8 CMS / Laravel / PHP", "C++ file I/O", generic "Python data
processing", "audio recording") rather than the instructed "text is present but not
legible" response — some samples hedged partially but still led with a confident wrong
claim. **Conclusion: a 2.2B model's self-assessment of "do I know this or am I guessing" is
not reliably steerable by instruction alone** — full writeup and raw samples in the SPEC
(§6, "VA-8 tested and REJECTED"). VA-D10's abstention clause is not abandoned — it may still
help *combined with* legible input — but is not sufficient alone, so **VA-8 does not
graduate to a standalone production change.** VA-6 (lever 1, native-geometry preprocessing)
is now the priority lever for the still-open vision-layer confabulations.

**Files (as tested, not promoted).** Test script + candidate prompt text preserved under
`eval/prompts/` (gitignored, local only) — not applied to `media-worker/server.py`.

**Dependencies.** None — ran directly against the live model, ahead of the formal scored grid,
following the same direct-A/B pattern that resolved the synthesis-layer crux (VA-9 Part A).

**Rollback.** N/A — never promoted to production. `VISUAL_PROMPT` in `server.py` is unchanged.

---

### VA-9 — Lever 4: IDENTITY.md operator manual — summary/deep-dive + frame⇄point *(crux confirmed synthesis; part A shipped)*

**Objective.** The core "operator manual" (VA-D14/D16): teach the agent to assemble a **frame-grounded
summary** (few points) and a **deep dive** (per-section points, escalate to `/reinspect` for detail),
with an explicit **frame⇄point discipline** (attach the frame whose `[mm:ss]` matches the point; never
invent or reuse a wrong frame). Additive — existing single-question behaviour unchanged.

**Files.** `goclaw/workspace-default/IDENTITY.md` (mounted RO, but a live bind mount — host edits apply
without a container restart). Candidate drafted first under `eval/prompts/IDENTITY.candidate-*.md`.

**Dependencies.** VA-5's crux confirmed synthesis directly (2026-07-22, via production A/B, not the
scored grid — see SPEC §6). Part A below is done; Parts B/C remain.

**✅ Part A — caption-grounding fix. SHIPPED 2026-07-22.** Driving the real production agent
(`docker exec goclaw goclaw chat`, fresh session) on a summary query reproduced a universal,
deterministic bug: every inline frame image was captioned **"dependency injection slide"**
verbatim, regardless of video, frame number, or actual (correctly-retrieved) content — root
cause was `IDENTITY.md`'s own few-shot example using that exact phrase as its illustrative
caption (introduced in `e450297`, unrelated to the original §0 incident despite the coincidental
phrase — the screenshot predates the example by 3 days, verified via `git log`). Fixed by
replacing the example's literal caption with an explicit placeholder plus an instruction that the
caption must be written fresh from each result's own text, never copied from the instruction
(`eval/prompts/IDENTITY.candidate-caption-fix.md`, promoted verbatim to
`goclaw/workspace-default/IDENTITY.md`). Re-tested fresh-session, same query: 3/3 previously
mis-captioned frames → 3/3 accurate, content-grounded captions. One regression check (a normal
single-question query) showed no new failure — correct abstention preserved when a chunk wasn't
retrieved. **This is Part A's acceptance, met**: no `frame_mismatch`-by-caption-template on any
tested frame, isolated one-instruction change (VA-I3), reversible (backup at
`eval/prompts` / git history).

**⬜ Part B — summary/deep-dive modes.** Not yet built. Acceptance (unchanged from original scope):
- A new additive section defines two modes: **summary** (≤N points, one frame each, breadth) and **deep
  dive** (sectioned, more `retrieve`/`reinspect`, depth). The existing "answer one question" and ingest
  flows are byte-unchanged.
- The frame⇄point rule is explicit: use only a `frame:`/`[mm:ss]` pair from a real tool result; attach it
  to the point it supports; do not carry a frame to an unrelated point.
- The `maxTurns: 6` budget is respected, or the deep-dive mode's turn budget is raised deliberately and
  recorded (SPEC §12 risk).
- The coarse ingest-time `summary` (Gemma `_model_metadata.sh`) is left intact as a fallback.

**⬜ Part C — formal re-measurement.** Re-measured on the frozen set via `score.py` (not just the direct
A/B): `frame_mismatch` and `missed` drop by the VA-5 threshold, split by mode; no regression on
faithfulness; results written to `eval/scoreboard.md`.

**Rollback.** Revert `IDENTITY.md` to the pre-2026-07-22 version (git history / the backup this session
made). Live bind mount — no container restart needed either way.

> **Optional rungs, only if VA-5/plateau calls for them:** *lever 3* region cropping (split PiP from
> content in `_extract_frames`), *lever 5* retrieval `n`-per-mode tuning in `retrieve.sh`, *lever 6*
> synthesis-model swap via `LLAMA_MODEL` (profile change, no code). Each is inert-by-default and
> reversible; spec them as sub-tasks when reached, not before.

---

## Phase 4 — Productionise + regression

### VA-10 — Production-parity, re-ingest, regression

**Objective.** Promote the winning lever(s) through the **real goclaw / real pipeline** and confirm the
original defect is gone with no regression (VA-AC8). Catches replay-loop drift (SPEC §3/§12).

**Files.** None beyond the promoted lever's file(s). New: dated acceptance record.

**Dependencies.** Whichever of VA-6…VA-9 won its arm.

**Acceptance.**
- The winning `IDENTITY.md` (and any geometry change) is live; the **real goclaw** answers the frozen
  summary + deep-dive queries and its assembled markdown scores within tolerance of `eval/run_local.py`
  (parity — no material replay drift).
- Re-ingest `oe2zjRb51F0`: the `[23:10]` point is consistent with `kubectl scale` docs, carries the
  **correct** frame, and contains **no** "dependency injection".
- Other ingested videos re-ingest with `frames_with_content` within ±20% of prior counts; larger swings
  explained first. `seq` contiguous; `frames[]` non-decreasing by timestamp (VP-I2/VP-AC4).
- `/reinspect` on a `text_dense` frame now returns detail the stored description lacked — Phase C
  delivering its premise (VA-D7).
- If geometry changed: VRAM peak re-checked at the new token count (VP-AC2 re-run); storage growth
  recorded; inline frame display still renders via `GET /frames/*`.

**Rollback.** Env/prompt back to defaults, re-ingest. Frame dirs are replaced by atomic rename (I10), so
a re-ingest fully restores prior state; no partial-state risk.

---

## Phase 5 — Decision record

### VA-11 — Fork record (incl. the earned fine-tuning branch)

**Objective.** Record the resolved question so the next engineer inherits an answer, not a re-derivation.

**Files.** New dated decision record; status header on `vlm-eval-implementation.md` pointing at the
outcome.

**Dependencies.** VA-10, or VA-5's crux verdict if no lever cleared its threshold.

**Acceptance.**
- States the **capping stage**, the lever that won, and the **residual gap to the oracle** on each axis,
  split by mode.
- **Only if VA-5 reached §6's last row** (oracle ceiling unreachable by any non-FT lever): records the
  explicit case for fine-tuning **and** the rejected off-the-shelf swap that VA-D15/VA-I8 require —
  otherwise records plainly that fine-tuning was **not reached** and why (the expected outcome).
- Notes whether a bigger synthesis model (lever 6) is worth trying *now that the capping stage is known*
  — a different, cheaper question than the cancelled Qwen bake-off.

**Rollback.** N/A (documentation).

---

## Dependency graph

```
VA-1 (pin weights) ──┬─► VA-2 (GPU gate) ─┐
                     │                    │
VA-3 (freeze frames  ├─► VA-4 (harness:   ├─► VA-5 (CRUX: 3-method + attribution)
   + oracle GT) ─────┘     3 methods +    │            │
                           scorer)  ──────┘     [VA-AC6 names the capping stage]
                                                        │
        ┌───────────────────────────────────────────────┼───────────────────────────┐
   crux=extraction                          crux=synthesis (expected)         crux=description
        │                                          │                                 │
   VA-6 ─► VA-7                                  VA-9                          VA-8  (→ swap → FT)
   (geometry) (ctx)                        (IDENTITY.md)                    (VISUAL_PROMPT)
        └───────────────────────────┬──────────────┴─────────────────────────────────┘
                                     ▼
                          VA-10 (prod parity + re-ingest) ─► VA-11 (decision record)
```

**Critical path to a defensible answer: VA-1 → VA-3 → VA-4 → VA-5.** All four are offline,
`eval/`-only, depend on nothing outside this repository except the optional Gemini ceiling arm, cost
no API spend on the deterministic axes, and touch no production code.

---

## Changed from the previous revision

| Was | Now | Why |
|---|---|---|
| Unit = one frame's description | Unit = the **assembled answer** (summary/deep dive w/ frames beside points) | It is the product the user grades (VA-D12) |
| Two-model bake-off (SmolVLM2 vs Qwen), deferred to "round two" | **Cancelled** (VA-D1) | Goal is to improve the pipeline we run, not pick a model |
| Gemini/Claude "deferred, not cancelled" | **Re-entered as oracles** (Claude now, Gemini gated) | They define "good"; Claude reading frozen frames is already the §0 method (VA-D13) |
| Preprocessing = the whole hypothesis | Preprocessing = **lever 1** of a non-FT ladder; the crux picks the lever | The end-result gap can cap at extraction, description, retrieval, or synthesis (VA-D2, SPEC §6) |
| Abstention = standalone task VA-8 | Folded into the **VISUAL_PROMPT operator manual** (VA-8/VA-D14) | It is one clause of the in-context steer |
| — | **IDENTITY.md operator manual + summary/deep-dive modes** (VA-9/VA-D16) | The expected winner; the synthesis-stage lever, additive to the agent |
| — | **Frame⇄point correctness** as a scored axis (VA-D17) | The failure the user sees is "wrong picture beside the point" |
| Ground truth = hand set only | Oracle-authored, **hand-validated** (VA-D5); hand set validates the oracle | Need a ceiling ("how lacking") *and* human anchoring |
| — | **Fine-tuning = earned last-resort branch** (VA-D15/VA-I8) | FT touches the least-likely-capping stage and can't recover unsampled pixels |

**Dropped from `vlm-eval-implementation.md`:** the Qwen candidate (cancelled), the 40-video
`generate_ground_truth.py` Gemini pass (replaced by frozen queries over already-ingested videos), the
Gemini hallucination-judge on the critical path (deterministic `must_not_claim` spine instead), the
5-second bucket alignment (single frame set, aligned by `seq`), Claude Video Vision `/watch-video`
(frozen frames on disk make it unnecessary), and the `configs/runs/comparisons/reports` scaffold
(still deferred).

**Preserved:** internal-only-port topology, pinned-manifest discipline (now enforced by VA-1),
append-only/`eval/`-isolated run artifacts, and the principle that the deliverable is a stated verdict
with its numbers.
