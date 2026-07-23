# Qwen3-VL-2B vs SmolVLM2 — QV-2 test methodology and results, 2026-07-23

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

## 6. If a fairer capability test is wanted

None of the following were authorized or run — each is a SPEC-level decision, not
something to execute unilaterally off a user comment:

1. **Re-run QV-2 with `--image-min-tokens 1024`** (or a larger frame geometry that
   clears the floor naturally, e.g. the VA-6 1152×768 arm — which SPEC §1.3 computes at
   864 tokens, still under 1024, so even VA-6's promoted geometry may not clear it;
   1536×768 or similar would be needed). Cheapest, most direct test of the §3.1 hypothesis.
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

## Appendix — file pointers

- Raw data: `eval/runs/qv/raw_results.json` (168 rows), `eval/runs/qv/hd2_summary.json`
  (narrow, informational only per SPEC I-QV4), `eval/runs/qv/hd2_summary_v2.json` (broad,
  authoritative).
- Smoke test transcripts: `eval/smoke/qwen3vl-smoke-2026-07-23.md`.
- Artifact provenance: `media-worker/init_models.sh` (QV-C1 fetch), SHA pins in
  `profile.local-8gb.env` / `profile.big-gpu.env`.
- Governing documents: `qwen3vl-adaptation-SPEC.md` §5.2 (verdict rule),
  `qwen3vl-adaptation-implementation.md` §5 (video-mode scope note, quoted above),
  `HD-decision-record-2026-07-23.md` (why the broad scorer exists, why this same
  failure pattern was fatal for the previous candidate).
