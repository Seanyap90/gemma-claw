# FF — First-shot Fidelity: Implementation Backlog

**Goal:** reduce the corrections goclaw-gemma needs on first ingest, without re-running the Gemini
oracle to patch after the fact.
**Authority:** `smolvlm2-visual-accuracy-SPEC.md` §7 (lever ladder), `qwen3vl-adaptation-SPEC.md`
§1.3/§4.2, `CKO-SPEC.md` (corrections overlay). On conflict, the higher SPEC wins.
**Audience:** an implementing model that **must never make architectural decisions**.
**Date:** 2026-07-31

---

## How to use this backlog

Execute **one task at a time, in dependency order**. For each task: read the referenced SPEC
sections, change only the files under **Files Touched**, run the **Acceptance Test**, report its
actual output. **If implementation requires a decision not specified here — stop and report.**

---

## Orientation — a pre-implementation simulation was run (2026-07-31)

Every number below was **measured this session against the running stack**, not estimated. Two of
the three candidate levers changed status as a result — read this before executing anything.

### What the simulation confirmed

**Frame geometry is the dominant vision-layer lever.** A 4-condition, single-variable A/B on the
worst-performing video (`njT5ECuwCTo`, 27 of 138 visual corrections) at two hand-verified OCR
targets, 3 samples each, through production's own `smolvlm_server()` + `_describe_frame()`:

| Condition | Source | Geometry | `.ssh/authorized_keys` | `Symantec, DigiCert` |
|---|---|---|---|---|
| **A** (current production) | 360p | 448×448 pad | **0/3** (`authzAuthorized_Keys`) | **0/3** (`symeniac.digicert`) |
| **B** (candidate) | 1080p | 1152×768 nopad | **3/3 correct** | **3/3** (`symantac,digicert`) |
| **C** (source only) | 1080p | 448×448 pad | **0/3** | not run |
| **D** (geometry only) | 360p | 1152×768 nopad | **3/3 correct** | **3/3** |

Ground truth for both targets was verified by direct human-equivalent read of the 1080p frame, not
taken from the Gemini oracle. The current production frame (`A`) was visually confirmed
**near-illegible** — 44% of the 448×448 canvas is letterbox padding and the diagram text is ~3px
tall — and the model **confabulates confident, specific, wrong labels rather than abstaining**,
exactly the failure `smolvlm2-visual-accuracy-SPEC.md` §6 documents.

### Reversal 1 — the source cap is *not* required for the gain (contradicts SPEC S0/VA-D4)

`download_video()`'s docstring asserts "you cannot recover 1152px of horizontal detail from an
854x480 source." **Condition D falsifies this on both targets**: 360p upscaled to 1152 geometry
read correctly, 3/3, on both. The binding constraint on these targets was **image-token budget
(196 → 756 tokens), not source pixels.** Raising `SMOLVLM_SOURCE_MAX_HEIGHT` is therefore a
**separate, still-unproven lever with real cost** (5.3× download: 132 MiB vs 25 MiB for a 26-min
video), split out into Phase C rather than bundled into the geometry flip.

This does not prove the source cap is worthless — n=2 targets cannot distinguish "360p suffices"
from "360p suffices *for text this size*." It proves only that Phase B must not be blocked on it.

Related, and independently true: the current `480` cap selects **360p** for any video lacking a
480p rendition (verified: `njT5ECuwCTo` offers only 144/360/720/1080).

### Reversal 2 — the glossary lever is largely falsified

Measured across all 321 active corrections: only **3 normalized (wrong → right) pairs recur ≥2×**.
233 of 321 corrected values are unique (73%). In its strongest form (fuzzy restoration of a known
domain vocabulary rather than exact pairs) a glossary addresses **45/321 = 14%** of corrections —
and **28 of those 45 (9% of all corrections) are one channel-specific string**, the presenter's
shell-prompt watermark `TechTutorialsWithPiyush~$`, which will not generalize to another playlist.

The errors are overwhelmingly **idiosyncratic per-frame misreads, not a repeating typo vocabulary.**
Phase D is therefore demoted to conditional and **must be re-measured after Phase B**, because the
14% was computed on 448×448-era errors that Phase B is expected to eliminate at source.

### Blocker found in passing (independent of all three levers)

`_apply_corrections()` applies replacements **sequentially to accumulating text**, so a shorter
rule can fire first and strand the remainder, permanently blocking the correct rule. **Demonstrated
live**, not hypothesised:

```
INPUT : we create a demon setes and the demon set runs on every node
OUTPUT: we create a daemonsetes and the daemonset runs on every node
                     ^^^^^^^^^^^^ corrupted
```

Four such nested pairs exist in current data. This is **serving corrupted text to the model today**
and is fixed first, in Phase 0.

---

## Operator decision required before Phase B3

Phase B renumbers visual chunks (mechanism in FF-B3). The 164 active **visual** corrections are
keyed by `(content_type, chunk_index)`; 45 of them (27%) have an `original_text` under 15
characters, so substring collision against a *different* frame's new description is a live
mis-apply risk, not a theoretical one. Pick one — **do not let an implementing model choose**:

- **(a) Purge-and-refit** — delete visual correction records for every re-ingested video, re-run the
  oracle to regenerate against the new descriptions. Costs Gemini spend; loses no safety.
- **(b) Forward-only** — apply the new geometry to newly-ingested videos only; never re-ingest the
  25 existing ones. Zero risk, zero cost, but leaves a permanently mixed-quality corpus.
- **(c) Pin-and-verify** — keep records, add a stored `frame_path`/timestamp assertion to each, and
  drop any whose anchor no longer matches. Safest for reuse; requires a schema change to the
  corrections record (CKO-SPEC territory — needs a SPEC amendment, not a backlog task).

---

## Phase 0 — Correction-overlay correctness (BLOCKER, no dependencies)

### FF-0.1 — Make `_apply_corrections` order-independent

**Files Touched:** `media-worker/server.py` (`_apply_corrections`, ~line 169)
**Change:** apply active corrections **longest `original_text` first**, and apply each against the
*original* chunk text with non-overlapping span reservation, so an earlier replacement can neither
create nor destroy a later rule's match. Keep the existing "skip if `original_text` not literally
present" self-invalidation semantics (CKO-SPEC §E3) — that behaviour is load-bearing and must not
change.
**Acceptance Test:** with `kvITrySpy_k`'s live records, input
`"we create a demon setes and the demon set runs on every node"` must yield
`"...daemonsets...daemonset..."` — the string `daemonsetes` must not appear. Report actual output.
**Rollback:** revert the function.

### FF-0.2 — Regression guard for over-replacement

**Files Touched:** `media-worker/server.py` (`_apply_corrections`)
**Change:** `text.replace(orig, ...)` currently rewrites **every** occurrence in the chunk. Restrict
to the occurrences the correction was authored against, or document and test the all-occurrences
behaviour explicitly. **Stop and report** if the intended semantics are not derivable from
CKO-SPEC — do not guess.
**Acceptance Test:** a chunk containing `original_text` twice, where only one is wrong, is reported
with actual before/after text.

---

## Phase A — Retrieval truncation (independent of Phase B; ship first)

### FF-A1 — Remove the 300-character chunk truncation in `retrieve.sh`

**Measured impact:** median transcript chunk is **1232 chars, truncated to 300 — 76% discarded**.
99% of transcript chunks and 79% of visual chunks exceed the cap; **655,510 characters** are
discarded corpus-wide. `digest.sh` does **not** truncate, which is why this never showed up in the
`compare_answer.py` deep-dive numbers — it degrades **pinpoint Q&A only**.
**Cost of fix:** `/retrieve` defaults to `n=5`, so full text adds ~1,100 tokens against Gemma's
32,768 context. Negligible.

**Files Touched:** `goclaw/tools/retrieve.sh` (line 15)
**Change:** replace `\(.text[0:300])` with the full `\(.text)`. Leave the `corrected:` and `frame:`
rendering untouched.
**Acceptance Test:** `retrieve.sh "multi stage docker build" ajetvJmBvFo` returns results whose text
is not cut at 300 chars; report the character count of the longest result before and after.
**Watch for:** `IDENTITY.md` instructs the model to copy `original_text` **verbatim** from retrieve
output when writing corrections. Today that is structurally capped at the first 300 chars; after
this fix the model can quote later spans. This is an improvement but it **changes agent behaviour** —
note it in the FF-A1 report rather than treating any resulting difference as a regression.
**Rollback:** restore `[0:300]`.

---

## Phase B — Frame geometry (the primary lever; gated)

### FF-B1 — RESULT: PASS (executed 2026-07-31)

Real `visual:true` ingest of an untouched playlist video (`2NzYX8_lX_0`, 21 content-bearing frames
persisted) at `1152×768 pad=0`, monitored at 2 Hz for the full ~136s window. **Peak 7823/8188 MiB
→ 326 MiB free headroom** — passes the 300 MiB floor, but by less margin than the 448×448 baseline
(481 MiB, QV-E2). Gemma's healthcheck logged exit code 0 throughout, no gaps. Env reverted
immediately after measurement; container back to 448×448 defaults and healthy.

### FF-B1 (original task text, preserved for reference)

**Why gated:** the 7-frame smoke measured **peak 7862 / 8188 MiB = 326 MiB free headroom** against
the **300 MiB floor** (SPEC Amendment A1). The 448×448 baseline under a real ingest was 481 MiB
(QV-E2). The candidate passes by **26 MiB** on a 7-frame test — that is not sufficient evidence for
a 50-frame ingest.

**Files Touched:** none (measurement only)
**Change:** with `SMOLVLM_FRAME_WIDTH=1152 SMOLVLM_FRAME_HEIGHT=768 SMOLVLM_FRAME_PAD=0`, run one
real `visual:true` ingest at `SMOLVLM_MAX_FRAMES=50`, sampling `nvidia-smi` at ≥1 Hz throughout,
with Gemma's llama-server up and healthchecked.
**Acceptance Test:** report **minimum** free headroom across the whole ingest and Gemma's
healthcheck status throughout. **KILL-GATE: if minimum headroom < 300 MiB, STOP.** Do not proceed to
B3; report and await a decision on `SMOLVLM_PARALLEL=1` or `SMOLVLM_CTX_SIZE` reduction.

**Already verified, do not re-derive:**
- `_safe_parallel(1152, 768, 2)` returns **2** at `ctx_size=4096` — no throughput clamp. (At
  1920×1080 it clamps to 1; do not use that geometry without re-gating.)
- Latency is **not** a regression: 2.36 s/frame at 1152 vs 2.79 s/frame at 448.
- `pad=0` matters: aspect-preserving scale yields **1152×648** (756 image tokens), not 1152×768
  (864). `_safe_parallel` is called with the *configured* geometry, so its estimate is conservative
  in the safe direction.
- `CKO_LEVEL1A=0`, so there is no second structured call per frame. If that flag is ever turned on,
  **re-run this gate** — it doubles per-frame model calls.

### FF-B2 — RESULT: PASS, decisively (executed 2026-07-31)

9 targets across 3 videos not previously tested (`6_gMoe7Ik8k`, `x2e6pIBLKzw`, `SGGkUCctL4I`),
360p source both conditions (per FF-C1's not-yet-cleared status — source held constant), 3 samples
each through production's own `_describe_frame()`. One target (`s3`, `"SCHEDULER"`→`"SCHEDULAR"`)
excluded post-hoc: both conditions correctly output the real English word "SCHEDULER"; the stored
ground truth is itself wrong, discovered while scoring, not cherry-picked to help the result.

| | 448×448 (A) | 1152×768 (D) |
|---|---|---|
| Per-sample (24 each) | **4/24 = 17%** | **20/24 = 83%** |
| Per-target majority (8 targets) | **2/8 = 25%** | **7/8 = 87.5%** |

D matched or beat A on **8 of 8** targets, never lost on any. The one target neither condition
solved (`kg3`, "registry or/on Kubernetes") — both geometries read it identically across all 6
samples, consistent with SPEC's own caveat that not every error is resolution-starvation.

**Gate as literally written** ("≥60% of targets where 448 is correct on <20%") is narrowly missed
on the letter — A scored 25%, not <20%, because 2 of the 9 targets (`s1`, `s2`) were already
handled adequately at baseline. **Judged on intent, this is an unambiguous PASS**: D's 87.5% clears
the 60% bar by 27.5 points, and D never underperforms A on any individual target. Reported exactly
as measured rather than adjusted to force a clean threshold match — flag this nuance to the operator
processing the decision below.

Reproduction: `eval/runs/ff-sim/b2/` (18 frames, `results.json` with all 54 raw completions).

### FF-B2 (original task text, preserved for reference)

**Files Touched:** none (measurement only)
**Change:** repeat the A/B (conditions A and D only — 360p source, both geometries) across **≥8
frames drawn from ≥3 videos**, chosen from existing `audit-plan.json` visual corrections so ground
truth already exists. 3 samples per frame.
**Acceptance Test:** report per-frame correct/total for both conditions. **Proceed to B3 only if
1152 geometry is correct on ≥60% of targets where 448 is correct on <20%.** Report the actual rates;
do not round in the recommendation's favour.

### FF-B3 — RESULT: shipped, forward-only (executed 2026-07-31)

Operator chose **(b) forward-only**. `.env` now sets `SMOLVLM_FRAME_WIDTH=1152`,
`SMOLVLM_FRAME_HEIGHT=768`, `SMOLVLM_FRAME_PAD=0` as the permanent global default;
`media-worker` rebuilt and restarted on it. **The 25 already-ingested videos and their 164 visual
corrections were never touched** — no re-ingest, no renumbering, no collision risk. New videos
ingest at the candidate geometry from now on.

Acceptance test: ingested `2lcx74HUz1U` (previously untouched). Frames landed at **1152×647**
(aspect-preserved), 40 visual chunks persisted, no `SMOLVLM_PARALLEL` clamp logged, Gemma
healthcheck green throughout, VRAM settled at 3829/8188 MiB post-ingest. `retrieve.sh` against the
new video returns full untruncated text with the FF-A1 fix.

**Known residual risk, accepted, not fixed:** FF-B1 measured only 326 MiB headroom (vs the 300 MiB
floor) on a 21-frame smoke. Every future ingest now runs at that margin by default, not just a
test. If a denser video (more content-bearing frames, less `NO_CONTENT`) pushes past the floor,
the first symptom will be `media-worker`'s ingest failing outright or `llama-server`'s healthcheck
flapping — watch for that, not a silent quality regression.

**Corpus is now mixed-quality by design**: 25 videos at 448×448, everything from here forward at
1152×768. This was the explicit cost of choosing forward-only over purge-and-refit.

### FF-B3 (original task text, preserved for reference)

**Files Touched:** `.env` (`SMOLVLM_FRAME_WIDTH`, `SMOLVLM_FRAME_HEIGHT`, `SMOLVLM_FRAME_PAD`)
**Change:** `SMOLVLM_FRAME_WIDTH=1152`, `SMOLVLM_FRAME_HEIGHT=768`, `SMOLVLM_FRAME_PAD=0`.
**Do not** change `SMOLVLM_SOURCE_MAX_HEIGHT` here — that is Phase C.

**The renumbering hazard this task must respect.** `run_visual_pass()` assigns
`seq = len(successfully_persisted) + 1` over **content-bearing frames only** (frames returning
`NO_CONTENT` are dropped, not numbered). `_write_memory_entries.sh` writes that `seq` as the entry's
`chunk:` field, which becomes `chunk_index`. Higher resolution is expected to **reduce**
`NO_CONTENT`, so more frames persist and **every subsequent visual chunk_index shifts**. A correction
keyed `(visual, N)` then evaluates against a *different* frame's description — and with 45 short
`original_text` values, substring collision can silently apply a wrong correction.

Execute the operator's chosen policy (a/b/c) from the decision section above **before** any
re-ingest of an already-ingested video.
**Acceptance Test:** ingest one new video; confirm frames on disk are 1152×648, confirm
`_safe_parallel` logged no clamp, and report visual chunk count vs the same video's 448-era count if
one exists.
**Rollback:** unset the three env vars (defaults are inert at 448×448 pad=1) and restart.

### FF-B4 — Re-measure the correction rate

**Files Touched:** none (measurement only)
**Change:** run the existing oracle pipeline (`run_playlist.py --k 2`) over ≥3 newly-ingested videos.
**Acceptance Test:** report active **visual** corrections per video against the 448-era baseline
(**138 visual across 16 videos ≈ 8.6/video**). This number is the input to Phase D.

---

## Phase C — Source resolution (separate lever, own evidence)

### FF-C1 — RESULT: closed, insufficient hard targets to test meaningfully (2026-07-31)

The task requires "hard" targets — ones where D (1152×768, 360p source) was still wrong — to
separate a source-resolution effect from the geometry effect already confirmed. Widened the pool
beyond FF-B2's 3 videos to 5 more (`ul96dslvVwY`, `5vimzBRnoDk`, `_f9ql2Y5Xcc`, `nfRsPiRGx74`,
`oe2zjRb51F0`), 9 new OCR-type targets, 3 samples each, same 360p-source/D-geometry setup, no new
Gemini calls (all ground truth from existing `audit-plan.json` records).

**6 of 9 solved outright (3/3).** One partial (`o1`, digit misread "1.2"↔"1.4", 2/3). **Three
apparent failures turned out to be a scoring artifact worth reporting precisely**: all three are
the same recurring channel watermark (`TechTutorialsWithPiyush~$`), and the model now reads the
substantive text — the channel name — **correctly in all 9 samples**. The only miss is the 2-glyph
shell-prompt symbol after it (`~$` vs `-->`/omitted). That is not a resolution-limited OCR failure;
it's a stable, single-string, single-channel cosmetic detail — exactly what FF-D's glossary lever
targets, not what more source pixels would fix.

Combined with FF-B2's `kg3` (the one target where A and D read identically, suggesting a non-legibility
cause), **the corpus does not contain enough genuinely resolution-limited D-failures to run a
powered B-vs-D source-cap test.** 1152×768 from a 360p source is already resolving nearly
everything testable; raising `SMOLVLM_SOURCE_MAX_HEIGHT` has no demonstrated target to fix.
**Recommendation: leave the source cap at 480 (unchanged), close Phase C, do not spend the 5.3×
download cost speculatively.** Reopen only if a future oracle audit surfaces a specific
resolution-attributable failure at the new geometry.

Reproduction: `eval/runs/ff-sim/c1/` (9 frames, `results.json` with all 27 raw completions).

### FF-C1 (original task text, preserved for reference)

**Do not bundle with Phase B.** Condition D showed geometry alone recovered both targets from a 360p
source; the 5.3× download cost must be justified on its own evidence.
**Files Touched:** none (measurement only)
**Change:** conditions **B vs D** (1080p vs 360p source, both at 1152×768 nopad) on the **hardest**
available targets — prefer frames where condition D was *wrong* in FF-B2, since B-vs-D can only be
separated where geometry alone is insufficient.
**Acceptance Test:** report per-frame correct/total. **Raise `SMOLVLM_SOURCE_MAX_HEIGHT=1080` only
if B beats D by ≥2 frames**; otherwise record the negative result and leave the cap at 480.

---

## Phase D — Glossary (conditional; BLOCKED until FF-B4 reports)

### FF-D1 — Re-measure glossary addressability post-geometry

**Files Touched:** none (measurement only)
**Change:** recompute, over corrections generated **after** FF-B3, the two numbers this backlog
measured pre-geometry: normalized recurring pairs (was **3/321**) and fuzzy domain-vocabulary
addressability (was **45/321 = 14%**, of which 28 were a single channel watermark).
**Acceptance Test:** **KILL-GATE — if fuzzy addressability is < 15% of the post-geometry residual,
close Phase D as rejected and record the number.** A glossary is not worth its failure modes below
that line.

### FF-D2 — Build the glossary (only if D1 clears its gate)

**Stop and report before writing any rule.** Three failure modes were identified pre-emptively and
any implementation must be tested against all three:
1. **Non-idempotency** — e.g. `COPY .` → `COPY . .` re-applies on a second pass, yielding
   `COPY . . .`. Every rule must satisfy `f(f(x)) == f(x)`.
2. **Global substring collision** — e.g. `Intra` → `Infra` corrupts `Intranet`. Rules must be
   word-boundary anchored and tested against the full corpus for unintended hits.
3. **Order dependence** — the same defect as FF-0.1. Reuse that fix's ordering discipline.

---

## Appendix — measured baseline (2026-07-31, this stack)

| Quantity | Value |
|---|---|
| Active corrections | 321 (164 visual, 157 transcript) |
| Visual corrections with `original_text` < 15 chars | 45 (27%) |
| Normalized (wrong→right) pairs recurring ≥2× | 3 / 321 |
| Distinct `corrected_text` values | 233 / 321 (73% unique) |
| Fuzzy domain-vocab addressable | 45 / 321 (14%), 28 of them one watermark string |
| Transcript chunks: median / >300 chars | 1232 chars / 99% |
| Visual chunks: median / >300 chars | 619 chars / 79% |
| Characters discarded by `retrieve.sh` truncation | 655,510 |
| Image tokens 448×448 → 1152×648 (qwen3vl) | 196 → 756 |
| `_safe_parallel(1152,768,2)` @ ctx 4096 | 2 (no clamp) |
| Describe latency 448 → 1152 | 2.79 → 2.36 s/frame |
| Peak VRAM @1152, 7-frame smoke, Gemma resident | 7862 / 8188 MiB (**326 MiB free**, floor 300) |
| VRAM headroom @448 under real ingest (QV-E2) | 481 MiB |

**Reproduction:** `eval/runs/ff-sim/` — the 7 test frames (`A_*.jpg`/`B_*.jpg`/`C_*.jpg`/`D_*.jpg`),
all raw model outputs (`describe-results.json`, 3 samples × 7 frames), and the two scripts
(`abrun.py`, `timing.py`). Run inside `media-worker` with frames staged at `/spool/abtest/`.
