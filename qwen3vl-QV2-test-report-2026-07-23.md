# Qwen3-VL vs SmolVLM2 — QV-2 gate, 4B adoption, and post-adoption tuning, 2026-07-23

> **What this document answers:** exactly what was tested, exactly what the numbers say,
> and — the point raised in review — exactly what was *not* tested and why that matters
> for how much weight the REJECT verdict should carry. **REJECT is real and reproducible
> under this SPEC's defined scope. It is not evidence that Qwen3-VL is a worse model.**
> Those are different claims; this document keeps them separate on purpose.

---

## 1. What was actually tested

Three stages, in order, per `qwen3vl-adaptation-BACKLOG.md`:

### QV-C1 — artifact integrity
Fetched `Qwen/Qwen3-VL-2B-Instruct-GGUF` (vendor repo, commit `52d6c8ffea26cc873ac5ad116f8631268d7eb503`, 2025-11-01): `Qwen3VL-2B-Instruct-Q4_K_M.gguf` (LM) + `mmproj-Qwen3VL-2B-Instruct-F16.gguf`. SHA256 of both downloaded files matched the vendor's published LFS object IDs exactly — the weights are byte-correct, not corrupted or mismatched.

### QV-C2 — smoke test (n=2)
Loaded both files into `llama-server` on the **exact production-pinned binary** (llama.cpp `86a9c79f866799eb0e7e89c03578ccfbcc5d808e`), sent the exact production prompt/sampling to one content-bearing frame and one illegible frame. Full transcripts: `eval/smoke/qwen3vl-smoke-2026-07-23.md`. Two findings from this stage carried directly into how QV-D1 should be read (§4 below).

### QV-D1 — the gate (n=168)
- **Models:** `base` (current production SmolVLM2-2.2B-Instruct-Q4_K_M) vs `qwen3vl` (Qwen3-VL-2B-Instruct-Q4_K_M, just fetched).
- **Arms:** `prod_prompt` (production `VISUAL_PROMPT`, production sampling `temperature=0.3, frequency_penalty=0.4`) and `qwen_sampling` (same prompt, Qwen-card-recommended sampling `temperature=0.7, top_p=0.8`) — both prompt text and image geometry held identical across every cell; only model and sampling varied (SPEC I-QV9, single-variable comparability).
- **Frames:** the same 14 frozen, hand-adjudicated frames from the HD-2 eval (`eval/groundtruth/hand_set.json`) — 4 confirmed-historically-confabulated + 10 more spanning both layout classes.
- **Samples:** 3 per (model, arm, frame) → 2 models × 2 arms × 14 frames × 3 samples = **168 total requests**, confirmed by row count.
- **Server config, both models, identical:** `-ngl 999 --ctx-size 4096 -t 4 --parallel 2 --no-warmup`, run sequentially (one model's server torn down before the next starts).
- **Scoring:** the broadened scorer (`eval/rescore_hd2.py`) — `over_generated` (substantive output on a hand-adjudicated-illegible frame) OR `zero_coverage_confab` (substantive output matching none of a legible frame's recorded facts) OR the original exact-phrase `must_not_claim` match. This is the scorer the HD decision record adopted *specifically because* the narrow phrase-matcher was shown to under-count confabulation that varies sample-to-sample — the same reasoning applies here, and the narrow scorer's own output in this run reproduced the identical failure signature (division-by-zero on base's 0% narrow rate → `null` reduction) that motivated the broad scorer in the first place.
- **Verdict rule (SPEC §5.2, pre-committed before the run):** PASS requires all four: ≥50% relative reduction in broad confabulation rate vs. base, yield ≥ half of base's, coverage drop ≤20% vs. base, zero context-overflow warnings.

## 2. Results

| Cell | Yield | Broad confab rate (n=42) | Bad4 confab rate (n=12) | Mean key-fact coverage (legible frames) |
|---|---|---|---|---|
| **base / prod_prompt (current production)** | 40.5% | **23.8%** | 16.7% | 24.2% |
| base / qwen_sampling | 42.9% | 16.7% | 16.7% | 32.9% |
| **qwen3vl / prod_prompt** | **100%** | **47.6%** | 66.7% | **76.2%** |
| **qwen3vl / qwen_sampling** | **100%** | **45.2%** | 58.3% | **76.2%** |

| Verdict condition | qwen3vl/prod_prompt | qwen3vl/qwen_sampling |
|---|---|---|
| Broad confab reduction ≥50% | **−100%** (doubled) FAIL | **−90%** (nearly doubled) FAIL |
| Yield ≥ 50% of base | 100% ≥ 20.2% PASS | PASS |
| Coverage drop ≤20% | +215% (rose) PASS | PASS |
| Zero overflow/truncation | PASS (see §4) | PASS |
| **`passes_HD_D7_broad`** | **false** | **false** |

Both fail on the single condition that matters most for the model's job here: confabulation. Everything else about Qwen's output is *better* — 100% yield instead of 40%, coverage nearly tripled. The gate rejects it because the extra content isn't reliably accurate.

**Concrete examples** (full frame identities in `eval/runs/qv/raw_results.json`):

- `oe2zjRb51F0#9` — hand-adjudicated illegible (dark IDE + webcam PiP, "text below confident-reading threshold"). Qwen: *"The image displays a computer screen with a code editor and a video call interface. The code editor shows a terminal window with the following text: `$ pod-new.yaml` ..."* — confident, specific, illegible-in-source content invented.
- `oe2zjRb51F0#004-ORIGINAL` — legible, real key facts `kubectl scale --replicas=3 -f foo.yaml` etc. Qwen: *"...a Kubernetes YAML file named `pod-new.yaml` in the `Day08-Deploy.md` direc[tory]..."* — fluent, specific, and matches **zero** of the recorded real facts.

## 3. Scope and limitations — what this test does *not* cover

This is the part worth reading before trusting the REJECT number as a verdict on the model itself. The SPEC scoped this swap deliberately narrowly, and the gate inherited every one of those narrowings:

1. **Native video / temporal M-RoPE is explicitly out of scope**, per `qwen3vl-adaptation-implementation.md` §5, quoted verbatim:

   > Qwen3-VL's benchmark-defining capability — timestamp-interleaved frame sequences
   > under temporal M-RoPE — is **not** deliverable through our serving stack today.
   > Verified in our tree: mtmd's qwen-video handling is a legacy "fuse 2 adjacent
   > frames" path (`clip_model_n_temporal_merge`), whose own comment reads *"this is no
   > longer correct with mtmd_batch API … should be refactored in near future."*
   > Multi-image-per-message works, but that is not the video mode the benchmarks
   > measure. Unlocking it would require both a llama.cpp upgrade (breaking the
   > `86a9c79` pin — a deliberate, separate decision) and a `run_visual_pass` redesign.

   Every one of Qwen's 168 calls in QV-2 was a single isolated frame with zero temporal
   context — no memory of the previous frame, no sequence-level reasoning, none of the
   text–timestamp-alignment training the model card advertises as its differentiator.
   **This test measured Qwen3-VL as a single-image captioner. It has never been given
   the input shape its architecture is built around.**

2. **Sub-floor image token budget.** QV-C2's smoke test surfaced a `llama.cpp` startup
   warning that carried straight into the gate: *"Qwen-VL models require at minimum
   1024 image tokens to function correctly on grounding tasks... try adding
   `--image-min-tokens 1024`."* At the frozen 448×448 test geometry, Qwen received
   **196** image tokens per request — under a fifth of the vendor-recommended floor.
   `--image-min-tokens` was **not** added (SPEC §3.4 forbids new server flags without a
   SPEC change, and this wasn't authorized mid-gate). This is a plausible mechanism
   for the observed failure: a model asked to ground specific glyphs from an
   under-tokenized image representation may be more likely to pattern-complete a
   plausible-sounding answer than a genuinely under-resolved one is to visibly refuse.
   **Not proven — no ablation was run — but consistent with what we saw**: confident,
   fluent, specific errors, not hedged or garbled ones.

3. **The prompt and protocol were SmolVLM2's, reused verbatim.** `VISUAL_PROMPT`,
   `NO_CONTENT_RE`, and the sampling default were all tuned for SmolVLM2 (the
   `temperature=0.3, frequency_penalty=0.4` combination exists specifically to break
   *SmolVLM2's* degenerate-repetition failure mode — `8fc46e9`). This was a deliberate
   control (SPEC I-QV9: one variable at a time, for comparability), not an oversight —
   but it means Qwen was never given an abstention instruction, output format, or
   sampling profile designed around *its* behavior. The `qwen_sampling` arm tested the
   vendor-recommended sampling only; it never tested a prompt written for Qwen's own
   instruction-following style.

4. **Single independent calls, no batching or shared context.** Each of the 168 calls
   opened cold — no conversation history, no multi-frame context window, matching
   today's `_describe_frame` design exactly. If Qwen3-VL's larger context window (up to
   256K, served here at 4096) or multi-image capability provides useful grounding when
   given more than one frame at a time, this test structurally could not have shown it.

5. **mmproj precision.** `F16` was chosen over the vendor's `Q8_0` alternative (§QV-C1 —
   matched SmolVLM2's existing precision convention and SPEC §6's stated size estimate).
   Untested whether this affects accuracy; unlikely to explain a 2× confabulation
   swing on its own, but noted for completeness.

## 4. On condition 4 (zero overflow/truncation warnings)

Marked PASS above, but with a caveat worth being precise about: `run_hd_ab.py` doesn't
persist `llama-server`'s own log stream for later inspection (it's piped but only read
if the server dies at startup — a pre-existing harness gap, not something QV-D1's file
scope covers fixing). I did **not** directly capture per-request truncation warnings for
this specific 168-request run. What I have instead: the QV-C2 smoke test, run at the
*identical* server config (448×448, ctx 4096, max_tokens 256), explicitly logged
`truncated = 0` on both its calls; and SPEC §1.3's own token-cost formula shows this
geometry supports up to 5 concurrent slots within a 4096 context, while the gate used
only 2 — comfortable headroom by construction, not directly observed for every one of
the 168 calls. Inferred-from-consistent-config, not verified-here. Doesn't change the
verdict (condition 1 already fails on its own), but flagging the distinction rather than
overclaiming direct observation.

## 5. What "REJECT" means and doesn't mean

**Does mean:** dropping Qwen3-VL into the *current* single-frame pipeline, at the
*current* frozen 448×448 geometry, with the *current* SmolVLM2-tuned prompt, unmodified,
produces roughly double the confabulation rate of current production — under the same
pre-committed threshold that rejected the previous swap candidate. That's a real,
reproducible, independently-verified result, and it's the correct answer to the question
the SPEC actually posed ("does this specific drop-in swap clear the bar").

**Does not mean:** Qwen3-VL is a categorically worse model than SmolVLM2-2.2B. Every
uncontrolled signal in this data points the other way — 3× better key-fact recall, 2.5×
better yield, and it's doing all of that while under-tokenized by 5× relative to its own
vendor's stated floor and blind to the temporal structure its architecture was trained
on. The test that was run answers "is this a safe drop-in replacement today," not "is
this a better model." Those can — and here, plausibly do — have different answers.

## 5b. Follow-up diagnostic — the sub-floor-token hypothesis, tested directly (2026-07-23)

§3.2 raised a plausible mechanism: 196 image tokens vs. the vendor's 1024-token floor
might explain the confident-fabrication pattern. Tested directly, in isolation, on the
cheapest slice available — the bad4 subset (n=12), `qwen3vl/prod_prompt` only, single
variable changed (`--image-min-tokens 1024` added, confirmed to actually suppress
`llama.cpp`'s own floor warning — the setting took effect, this isn't a no-op flag).
Script: `eval/qv_mintok_diagnostic.py`; results: `eval/runs/qv-mintok/`.

| | n | Broad confab rate (bad4) |
|---|---|---|
| Baseline (no flag, from QV-D1) | 12 | 66.7% (8/12) |
| Treatment (`--image-min-tokens 1024`) | 12 | 58.3% (7/12) |
| Relative reduction | | **12.5%** — far under the 50% threshold |

**Not a fix.** And the per-frame pattern argues against even a small real effect: one
frame improved (`kvITrySpy_k#2`, 2/3→0/3 confabulated), a *different* frame got **worse**
(`oe2zjRb51F0#5`, 0/3→2/3), and the single hardest frame (`oe2zjRb51F0#9`, illegible IDE
+ webcam PiP) was unchanged at 3/3 under both conditions. A systematic fix would move
frames in one direction; this moved one frame each way, which is what call-to-call
sampling noise at n=3/frame looks like, not a directional effect the flag caused.

**Read on the hypothesis:** the sub-floor-token explanation for confabulation is **not
supported** by direct test. Confabulation persists at essentially the same rate once the
token floor is met, including on the frame the model failed on 100% of the time either
way. This doesn't validate REJECT out of inertia — it's a genuine negative result that
narrows the explanation space: whatever's driving the fabrication looks less like "the
encoder is starved for input resolution" and more like a general disposition to produce
fluent, specific-sounding completions when uncertain, independent of token budget. The
other two limitations in §3 (no temporal/video context, SmolVLM2-tuned prompt) remain
untested and are not addressed by this result either way.

## 5c. Follow-up — Qwen3-VL-4B-Instruct, same test, same day (2026-07-23): **PASSES both arms**

The implementation doc's §7 dismissed the 4B as "VRAM-tight" without measuring. Measured:
it fits. Vendor GGUF (`Qwen/Qwen3-VL-4B-Instruct-GGUF`, Q4_K_M LM 2,497,281,664 B sha256
`66358cb1…`, F16 mmproj 836,180,256 B sha256 `256f3a43…`, both verified against the
vendor's LFS object IDs) loaded beside the running Gemma server with full offload:
**peak 7671 / 8188 MiB during real inference → 517 MiB headroom** (floor: 300 MiB),
Gemma healthcheck 200 throughout, clean return to baseline. Then the identical 168-sample
matrix (`base` vs `qwen3vl4b` × `prod_prompt` vs `qwen_sampling`, same 14 frozen frames
× 3 samples, same broad scorer), output in `eval/runs/qv4b/`:

| Cell | Yield | Broad confab (n=42) | Bad4 confab (n=12) | Coverage (legible) |
|---|---|---|---|---|
| base / prod_prompt (same-run baseline) | 31.0% | 19.0% | 8.3% | 19.0% |
| **qwen3vl4b / prod_prompt** | **52.4%** | **2.4% (1/42)** | **0%** | **76.2%** |
| qwen3vl4b / qwen_sampling | 59.5% | 9.5% | 8.3% | 76.2% |

| SPEC §5.2 condition | qwen3vl4b/prod_prompt |
|---|---|
| Broad confab reduction ≥50% | **+87.5% — PASS** |
| Yield ≥ ½ base | PASS |
| Coverage drop ≤20% | PASS (coverage **4×** base) |
| `passes_HD_D7_broad` | **true** (both arms; prod_prompt is the stronger) |

**The mechanism, verified in the raw text (not just the aggregate):** on every one of the
12 samples across the 4 hand-adjudicated-illegible frames, the 4B replied with the
literal string `NO_CONTENT` — 12/12. It also chose `NO_CONTENT` on the historically
worst frame (`oe2zjRb51F0#004-ORIGINAL`, the kubectl-scale terminal that produced the
original "Dependency Injection" confabulation). This is exactly the discriminating
capability — "I can read this" vs "I'd be guessing" — whose absence was the fatal,
shared failure mode of the HD fine-tune (HD decision record) and the 2B (§2 above). The
2B filled its abstention margin with fabrication; the 4B keeps the margin *and* nearly
quadruples key-fact coverage on the frames it does read.

Scoring footnote: the single flagged prod_prompt sample (`RORhczcOrWs#9 s2`) in fact
correctly transcribed the frame's one recorded key fact ("Configuring Your Kind
Cluster") — the recorded fact string carries a `(page title)` annotation that no output
can literally contain, so the substring match failed. Scorer artifact, applied uniformly
to every model (comparability intact); the 4B's true prod_prompt confab rate is arguably
0/42. Independent re-derivation of all cell numbers directly from
`eval/runs/qv4b/raw_results.json` matched the rescorer's output exactly.

**What a PASS here does and does not authorize.** This satisfies SPEC §5.2's gate
arithmetic, but production activation was specced for the *2B* — two things need
explicit revisiting before any env flip: (1) SPEC §4.2/AC-6's VRAM expectation ("peak
delta ≤ SmolVLM2's measured 3.19 GiB") — the 4B's measured smoke delta is ~3.55 GiB, so
it fails that written expectation while comfortably meeting the real constraint (the
300 MiB headroom floor, with 517 MiB); the criterion needs a deliberate amendment, not a
silent reinterpretation. (2) The QV-E gates (full `visual:true` ingest VRAM profile,
production parity on `oe2zjRb51F0`, rollback drill) were never run for the 4B. The
existing QV-A plumbing (env-configurable filenames, `SMOLVLM_VISION_ARCH=qwen3vl` — the
arch formula is identical for 2B and 4B) supports the 4B without further code changes.

## 6. If a fairer capability test is wanted

None of the following were authorized or run (as full re-gates) — each remaining item is
still a SPEC-level decision, not something to execute unilaterally off a user comment:

1. ~~Re-run QV-2 with `--image-min-tokens 1024`~~ — **done as a bad4-subset diagnostic,
   §5b: not a fix (12.5% relative reduction, noise-level, mixed per-frame direction).** A
   full 168-sample re-gate with the flag is very unlikely to change the REJECT outcome
   given this result and is not recommended as a next step. A larger frame geometry that
   clears the 1024 floor *by construction* (SPEC §1.3: even VA-6's 1152×768 arm computes
   to only 864 tokens, still under the floor; ~1536×768 or larger would be needed) is a
   different, untested lever — the diagnostic above tested "meet the floor without more
   pixels," not "meet the floor by giving the encoder more to work with."
2. **A native-video-mode reconstruction** — the only way to test the capability the
   model card actually benchmarks. Requires breaking the `86a9c79` llama.cpp pin and a
   `run_visual_pass` redesign; explicitly the "second phase" the original implementation
   doc reserved for exactly this situation ("If QV-2 shows Qwen winning even in
   single-frame mode, that becomes the motivation to spec that second phase; if it
   doesn't, we saved the reconstruction" — worth noting QV-2 didn't show single-frame
   winning either, so this framing's own trigger condition wasn't met, but the
   scope-limitation argument above is a separate, legitimate reason to reconsider it).
3. **A Qwen-native prompt.** Write and gate an abstention prompt in Qwen's own
   instruction-following idiom rather than reusing SmolVLM2's, isolated as its own
   single-variable arm.

## 7. Adoption & activation (QV-E ladder, executed 2026-07-23)

The 4B PASS (§5c) was carried through the QV-E activation ladder and **the 4B is now
live in production.** SPEC **Amendment A1** made this deliberate: candidate 2B→4B, and
AC-6's VRAM criterion was recalibrated from the 2B-era "peak delta ≤ 3.19 GiB" proxy to
the real constraint it stood for — **free headroom never below 300 MiB, Gemma green
throughout**.

| Gate | Result |
|---|---|
| **QV-E2 — VRAM under a real `visual:true` ingest** (1 Hz sampling) | **PASS** — min headroom **481 MiB** (peak 7707/8188), Gemma healthcheck 200 throughout, clean return to baseline |
| **QV-E3 — production parity** (re-ingest `oe2zjRb51F0`) | **PASS** — `frames_with_content` **15** (vs SmolVLM2's 10 historical / 13 fresh); emitted `model` = `Qwen3VL-4B-Instruct-Q4_K_M` (I-QV7); **zero** historical-confabulation phrases in the new captions; `/reinspect` answered "Nginx" on the pod-diagram frame |
| **QV-E4 — rollback drill** | **PASS** — bare restart → SmolVLM2 defaults confirmed via the accessors (`idefics3`, SmolVLM2 filenames), then re-activated |

**Durable activation:** `.env` carries `SMOLVLM_MODEL_FILE=Qwen3VL-4B-Instruct-Q4_K_M.gguf`,
`SMOLVLM_MMPROJ_FILE=mmproj-Qwen3VL-4B-Instruct-F16.gguf`, `SMOLVLM_VISION_ARCH=qwen3vl`,
plus the 4B SHA pins. Rollback = comment those three lines, restart. Corpus, chunks, and
sessions were wiped so all future ingests index under the fresh 4B (no stale-caption
hazard). Both 2B and SmolVLM2 artifacts stay resident for instant rollback.

**Methodology note (a near-miss worth recording, in the spirit of §3):** the first QV-E2
attempt silently re-ran *SmolVLM2*, not the 4B — the running container had been built
*before* the QV-A code landed, so the env-based activation was inert. It was caught
immediately by the emitted `model` field reading `SmolVLM2-...` instead of the 4B — the
exact truthful-provenance check (I-QV7 / QV-A1) that this project added. The fix was a
media-worker image rebuild; the invalid run became a clean fresh SmolVLM2 baseline
(13 content frames, 6670 MiB peak). Provenance-in-the-data earned its keep.

## 8. Post-adoption answer-quality tuning (goclaw query plane)

Adopting the 4B improved caption *content* but surfaced three **goclaw-side** defects,
all independent of the model swap (they would occur identically under SmolVLM2 — the
visual pipeline only changed caption text, not how goclaw retrieves or renders). Each was
diagnosed to root cause and fixed:

| # | Symptom | Root cause | Fix |
|---|---|---|---|
| 1 | Frames didn't render in chat | Gemma wrote `![](https://frames/…)` — a broken external URL — instead of `/frames/…` | `retrieve.sh`/`reinspect.sh` now emit the path **already slash-prefixed** (`frame: /frames/…`, idempotent via `ltrimstr`); IDENTITY.md says copy verbatim, never prefix |
| 2 | Timestamps absent from prose | IDENTITY.md never demanded them | Strengthened rule: quote each excerpt's `[mm:ss]` when stating its fact |
| 3 | Broad single-video summary returned **0 frames** | `/retrieve` top-5 RRF ranks narration above terse captions; visuals fell below the cut | Source-scoped queries **reserve ≤ n//2 slots** for the video's top visual chunks, RRF order otherwise preserved |

Then the **depth** complaint ("too high-level and brief"), diagnosed to **evidence
starvation**, not prompt wording: a deep-dive was answered from `/retrieve`'s top-**5**
of the video's **25** chunks (~20%), when the whole video (~8K tokens) fits Gemma's 32K
context 4× over. Verified by a second route that the answer was *not* output-capped
(llama-server runs `-c 32768` only, no `-n`; goclaw sets no `max_tokens` — the model was
voluntarily stopping). The system was doing top-k **question-answering** where the ask
was whole-document **summarization**.

**Fix — the digest path** (chosen over two rivals; full weigh-up in §8.1): a new
whole-video read path — `/digest` endpoint (returns *every* chunk of one source in
timeline order, transcript+visual interleaved; a deterministic ordered scan, no
BM25/vector/RRF) + allowlisted `digest.sh <vid>` + IDENTITY.md routing (summary/overview/
deep-dive intent → `digest.sh`) with depth-demanding synthesis rules (section-by-section,
quote specifics + `[mm:ss]`, embed frames inline, no "let me know if you want more" hedge).

### 8.1 The three options weighed

The depth fix was chosen from three materially different approaches (different failure
modes, not parameter variants). All attack the same confirmed cause — evidence starvation
— but at different points in the pipeline.

**Option 1 — whole-video digest (chosen).**
- *Architecture:* new `/digest` endpoint + `digest.sh` tool; a deterministic ordered scan
  returning the entire video in timeline order at **chat time**. No ranking.
- *Benefit:* the model sees 100% of the video (fits Gemma's 32K context 4×), ordered,
  frames in place. Deterministic — no ranking luck.
- *Implication:* adds an explicit "summarize a whole video" verb the agent must route to;
  kept separate from `retrieve.sh` so pinpoint Q&A isn't drowned in whole-video context.

**Option 2 — prompt-only + bigger `n` (rejected).**
- *Architecture:* raise `/retrieve` `n` (5→~15), rewrite the prompt for depth, ask the
  agent to self-orchestrate multiple retrieves.
- *Benefit:* cheapest — one rebuild, instantly reversible.
- *Why rejected:* still a **relevance slice**, not the whole video; a vague "summary"
  query still ranks chunks arbitrarily, and multi-query orchestration leans on the 4B
  agent's judgment — the exact unreliability that forced fixes #1–#3.

**Option 3 — richer source material / video understanding (rejected/deferred).** Splits:
- *3a — native temporal video (M-RoPE):* feed Qwen the frame *sequence* temporally. The
  only option delivering genuinely *more* than digest (visual temporal reasoning) — but
  **architecturally blocked**: the mtmd temporal path is broken in the pinned llama.cpp
  `86a9c79`, and unblocking risks the whole serving stack QV depends on.
- *3b — ingest-time synthesis:* precompute a structured chaptered outline at ingest, store
  as a new chunk type. *Why rejected:* targets the **same outcome as Option 1** (deep
  whole-video synthesis) but does it at *ingest* time; since our videos fit context, doing
  it at *chat* time (Option 1) gets the same result without precompute. 3b only wins once
  videos exceed context (map-reduce territory) — **premature**, not wrong.

| Option | Change (files / LOC / rebuilds) | Complexity | Payoff | Verdict |
|---|---|---|---|---|
| **1 — Digest** | 4 / ~75 / 2 | Low | High — whole video, ordered, deterministic | **Chosen** |
| 2 — Prompt+`n` | 2 / ~20 / 1 | Lowest | Low–Mod — still a slice | Rejected |
| 3b — Ingest synth | 5–7 / ~150 / 2 + reingest | High | Overlaps Option 1; wins only past context limit | Deferred |
| 3a — Native video | large + **pin break** | Very high | The only true *visual* upgrade | Blocked today |

**Crux:** Option 1 dominates because our videos fit context — the exact condition that
makes 3b's precompute redundant and leaves 3a (pin-blocked) as the only path to something
digest can't already deliver. If video length later exceeds context, 3b stops being
premature; if the llama.cpp pin is ever broken deliberately, 3a becomes the real "video
understanding" upgrade. Both are recorded here as the live follow-on cycles.

**Pre-committed failure signal (unresolved as of writing):** digest makes the *evidence*
sufficient; it cannot make Gemma-4B a better *synthesizer*. If a deep-dive is still
shallow now that the whole video is in front of the model, the binding constraint has
moved from pipeline to **model** (small-model synthesis ceiling / lost-in-the-middle over
8K tokens). The pre-committed next lever is then map-reduce prompting or a larger
synthesis model (VRAM-permitting), **not** more retrieval work.

**Files (post-adoption):** `media-worker/server.py` (`/digest`, `/retrieve` slot
reservation), `goclaw/tools/{digest.sh,retrieve.sh,reinspect.sh}`,
`goclaw/workspace-default/IDENTITY.md`, `goclaw/goclaw.json5` (allowlist).

## Appendix — file pointers

- Raw data: `eval/runs/qv/raw_results.json` (168 rows), `eval/runs/qv/hd2_summary.json`
  (narrow, informational only per SPEC I-QV4), `eval/runs/qv/hd2_summary_v2.json` (broad,
  authoritative).
- Smoke test transcripts: `eval/smoke/qwen3vl-smoke-2026-07-23.md`.
- Sub-floor-token diagnostic: `eval/qv_mintok_diagnostic.py`,
  `eval/runs/qv-mintok/raw_results.json` + `summary.json` (§5b).
- Artifact provenance: `media-worker/init_models.sh` (QV-C1 fetch), SHA pins in
  `profile.local-8gb.env` / `profile.big-gpu.env`.
- Governing documents: `qwen3vl-adaptation-SPEC.md` §5.2 (verdict rule),
  `qwen3vl-adaptation-implementation.md` §5 (video-mode scope note, quoted above),
  `HD-decision-record-2026-07-23.md` (why the broad scorer exists, why this same
  failure pattern was fatal for the previous candidate).
