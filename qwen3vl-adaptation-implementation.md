# Implementation Document: SmolVLM2 → Qwen3-VL-2B Adaptation (QV)

> **Status:** Ready to implement. Every architecture claim below is verified against the
> repository's actual serving stack — llama.cpp @ `86a9c79f866799eb0e7e89c03578ccfbcc5d808e`,
> the exact commit the production `llama-server` binary was built from (checkout + conversion
> venv already on disk from HD-1) — not from model cards or memory.
>
> **Verdict this document implements:** the single-frame swap is **config-level work plus four
> recomputed constants**, gate-able with the existing HD-2 harness. It is *not* a pipeline
> reconstruction. Reconstruction is only required for native-video mode, which our serving
> stack cannot fully deliver today anyway (§5) — that is deliberately out of scope here.
>
> **Candidate:** `Qwen/Qwen3-VL-2B-Instruct` (official Qwen release, GGUF published by the
> vendor — none of the HD candidate's provenance concerns apply). Governance: this is the VA
> ladder's off-the-shelf-swap rung re-entered with a *credible* candidate after
> `HD-decision-record-2026-07-23.md` rejected the previous one; the same gate discipline
> applies (nothing ships without passing our frozen eval).

---

## 1. Architecture breakdown — what actually differs

### 1.1 The vision stack (where every real difference lives)

| Property | SmolVLM2-2.2B (current) | Qwen3-VL-2B | Verified how |
|---|---|---|---|
| Vision encoder | SigLIP-family ViT, **fixed 384×384 tiles** | Native-dynamic-resolution ViT — arbitrary W×H, no tiling | GGUF metadata (`clip.vision.image_size=384`) vs `clip.cpp` qwen3vl path |
| Image → tokens | Split into `ceil(w/384)×ceil(h/384)` tiles + 1 global view; 729 patches/tile, pixel-shuffle ÷9 ⇒ **81 tokens/tile** | Patchify at 16px, **2×2 merge** ⇒ `(w/32)×(h/32)` tokens, continuous in resolution | `clip_n_output_tokens_x/y`: `(nx/patch_size)/2 × (ny/patch_size)/2` |
| 448×448 frame cost | 5 tiles ⇒ ~405 tokens | 14×14 = **196 tokens** (~2× cheaper) | formula above |
| 1152×768 frame cost | 7 tiles ⇒ ~567 tokens | 36×24 = **864 tokens** (~1.5× costlier) | formula above |
| Geometry alignment | dimensions must be **384-multiples** to avoid waste (VA-D3's whole rationale) | any 32-multiple is clean; no letterbox penalty concept | no tile grid to align to |
| Position encoding | standard RoPE, image as flat token block | **M-RoPE** (2D/temporal rotary positions) — implemented in our llama-server for qwen-vl family | mtmd/llama.cpp qwen2vl+ support |
| Projector features | idefics3 pixel-shuffle | **DeepStack** — multi-level ViT features injected into the LM (embedding dim × `(1+n_deepstack_layers)`) | `clip.cpp:4578` |
| Training emphasis | Docmatix (document OCR), image-first | OCR + video corpus with **text–timestamp alignment** | Qwen3-VL tech report |
| LM | SmolLM2-1.7B-class, ctx 8K (served at 4096) | Qwen3-class 2B, **native 256K ctx** (we'd still serve 4096) | model cards |

### 1.2 What is *identical* (why this is a swap, not a rebuild)

Both models are served by the **same binary, same command shape, same HTTP contract**:
`llama-server -m <lm.gguf> --mmproj <mmproj.gguf> …` → OpenAI-compatible
`/v1/chat/completions` with base64 `image_url` + text. All architecture differences above are
handled *inside* llama.cpp's mtmd layer. Our pipeline (`_extract_frames` → JPEG →
`_describe_frame` HTTP call → text → chunks → retrieval.db) never sees any of it. The
`NO_CONTENT` protocol, frame persistence, indexing, retrieval, and the goclaw/Gemma synthesis
layer are untouched.

---

## 2. The four constants to recompute (the actual work)

### 2.1 `_safe_parallel()` token formula (VA-7) — **the silent-corruption risk**

Current code is idefics3-only: `tiles = ceil(w/384)*ceil(h/384)+1; img = tiles*81`.
For Qwen3-VL this **understates** large-frame cost (1152×768: computes ~567, actual 864) —
exactly the class of copied-constant error that truncates silently. Make the formula
per-architecture:

```
SMOLVLM_VISION_ARCH=idefics3   # default, inert
  idefics3: tokens = (ceil(w/384)*ceil(h/384)+1) * 81
  qwen3vl:  tokens = ceil(w/32) * ceil(h/32)
ceiling = tokens + 146 + max_tokens + 150   (margin logic unchanged)
```

Derived clamps at ctx 4096 (second-route check: 448×448 qwen = 196+146+256+150 = 748 ⇒ 5 slots,
clamps to requested; 1152×768 qwen = 864+552 = 1416 ⇒ 2 slots):

| Geometry | SmolVLM2 safe parallel (req=4) | Qwen3-VL safe parallel (req=4) |
|---|---|---|
| 448×448 | 4 | 4 |
| 1152×768 | 3 | **2** |

### 2.2 Extraction geometry (VA-6)

The 384-multiple rationale is void for Qwen. Keep the *mechanism* (already env-parameterised),
change only the guidance: any 32-multiple, aspect-preserving, `pad=0` (padding is pure waste
for a dynamic-resolution encoder — it tokenizes the black bars). Sensible arms: keep 448×448
for the controlled A/B (one variable at a time, VA-I3), then a 1024×576 or 1152×768 arm as the
geometry lever — now ~2× cheaper per pixel than SmolVLM2 made it.

### 2.3 Model file selection

`smolvlm_server()` / `smolvlm_gguf_present()` hardcode SmolVLM2 filenames. Add
`SMOLVLM_MODEL_FILE` / `SMOLVLM_MMPROJ_FILE` env (inert defaults = current names) — this is
HD-3's design, never built because HD-2 rejected; build it now, it's needed regardless of
which model wins any future gate.

### 2.4 Prompt + sampling re-validation (measured, not assumed)

- `VISUAL_PROMPT` / `NO_CONTENT` protocol: keep verbatim for the A/B (comparability), but the
  gate must verify Qwen actually emits parseable `NO_CONTENT` (its instruction-following
  differs; if it wraps or rephrases, `NO_CONTENT_RE` already tolerates decoration — verify,
  don't trust).
- `SMOLVLM_SAMPLING` (temp 0.3 / freq-penalty 0.4) was tuned for **SmolVLM2's** degenerate
  repetition (`8fc46e9`). Run the gate with it held constant (comparability), plus one
  qwen-recommended arm (temp 0.7 / top-p 0.8 per model card) to check we're not handicapping
  the candidate with another model's tuning.

---

## 3. Implementation sequence

Reuses HD infrastructure wholesale — toolchain, harness, scorer, thresholds, decision pattern.

| # | Task | Reuses | Acceptance |
|---|---|---|---|
| **QV-1** | Fetch `Qwen/Qwen3-VL-2B-Instruct-GGUF` (official Q4_K_M ≈ 1.11 GB + mmproj) into the `smolvlm-models` volume; SHA-pin in `.env` (`SMOLVLM_SHA_MODEL_QV`, `SMOLVLM_SHA_MMPROJ_QV`). **No conversion needed** — vendor ships GGUF; if its GGUF version mismatches our server (§6 risk), fall back to converting from safetensors with the HD-1 venv (already set up, `Qwen3VLForConditionalGeneration` confirmed in `--print-supported-models`). | HD-1 toolchain | Off-port smoke call with the exact production payload returns a coherent description; a `NO_CONTENT`-eligible frame returns matchable output |
| **QV-2** | **GATE** — extend `eval/run_hd_ab.py`'s `MODELS` dict with `qwen3vl` (per-model mmproj already supported); arms: {base, qwen3vl} × {prod prompt, qwen-sampling variant}; same 14 frozen frames × 3 samples; score with the **broadened** scorer (`rescore_hd2.py` logic — the narrow phrase-matcher is disqualified per `HD-decision-record-2026-07-23.md`). | HD-2 harness + HD-D7 thresholds | ≥50% broad-confab reduction vs `base/prod_prompt`'s measured 16.7%, yield ≥ ½ of base's, coverage drop ≤20% — **or reject** |
| **QV-3** | *(gated on QV-2 adopt)* `server.py`: `SMOLVLM_MODEL_FILE`/`SMOLVLM_MMPROJ_FILE`, `SMOLVLM_VISION_ARCH` branch in `_safe_parallel` (§2.1), compose pass-throughs. All defaults inert (VA-I4): merge changes nothing until env flips. | HD-3 design | No env ⇒ byte-identical behaviour; env ⇒ Qwen served through ingest **and** `/reinspect` |
| **QV-4** | *(gated)* VRAM gate: one `visual:true` ingest under Qwen, `nvidia-smi` ≥1 Hz. Expected: LM 1.11 GB + mmproj (~0.5–0.8 GB) + KV + CUDA ctx ⇒ **at or below** SmolVLM2's measured 3.19 GiB delta; stop <300 MiB headroom (VP-CFG3 fallback unchanged). | VP-AC2 pattern | Peak recorded; Gemma healthcheck green; return to ~4.2 GiB baseline |
| **QV-5** | *(gated)* Production parity: re-ingest `oe2zjRb51F0` (frames already frozen in `eval/` — overwrite hazard accepted deliberately); oracle-check the three known-bad frame classes; `frames_with_content` ≥ ½ of SmolVLM2's run; one goclaw answer renders a correctly-captioned frame. | HD-5 design | All checks pass or env-revert (rollback is one variable) |
| **QV-6** | Decision record + cross-links (VA SPEC ladder note, this doc's status header). | HD-6 pattern | Adopt/reject with numbers; reversibility = unset env |

**Critical path: QV-1 → QV-2 (an afternoon, zero production changes).** QV-3…QV-5 only exist
if the gate passes — the HD investigation's core lesson, kept.

---

## 4. Rollback

Every step is env-gated: `SMOLVLM_MODEL_FILE` unset ⇒ SmolVLM2 exactly as today, no rebuild,
no re-download (both model pairs resident in the volume, same pattern as the retained HD
artifact). The `_safe_parallel` arch branch defaults to `idefics3`.

---

## 5. Explicitly out of scope: native-video mode

Qwen3-VL's benchmark-defining capability — timestamp-interleaved frame sequences under
temporal M-RoPE — is **not** deliverable through our serving stack today. Verified in our
tree: mtmd's qwen-video handling is a legacy "fuse 2 adjacent frames" path
(`clip_model_n_temporal_merge`), whose own comment reads *"this is no longer correct with
mtmd_batch API … should be refactored in near future."* Multi-image-per-message works, but
that is not the video mode the benchmarks measure. Unlocking it would require both a
llama.cpp upgrade (breaking the `86a9c79` pin — a deliberate, separate decision) and a
`run_visual_pass` redesign (frame *sequences* with timestamps instead of independent calls).
If QV-2 shows Qwen winning even in single-frame mode, that becomes the motivation to spec
that second phase; if it doesn't, we saved the reconstruction.

---

## 6. Risks

| Risk | Earliest signal · response |
|---|---|
| Vendor GGUF written by a newer gguf-py than `86a9c79` reads | QV-1 smoke call fails to load / gibberish · convert locally from safetensors with the HD-1 venv (supported-arch confirmed) |
| Qwen ignores the `NO_CONTENT` convention | QV-2 shows yield ≈100% with zero `no_content` outcomes · add output-mapping (its refusal phrasing → NO_CONTENT semantics) before judging accuracy, not after |
| Same failure mode as HD (more fluent ≠ more grounded) | QV-2 broad-confab ≥ base's 16.7% · reject; VA-6 geometry promotion remains the fallback, unchanged |
| SmolVLM2-tuned sampling handicaps Qwen | divergence between the two sampling arms in QV-2 · judge Qwen on its better arm; note both |
| `chat_template` mishandling by our server version | malformed responses on multi-turn `/reinspect` payloads · pin template explicitly at conversion (HD-1 §3.5 pattern) |

---

## 7. Why this candidate, in one paragraph (explainability)

Qwen3-VL-2B is the only candidate that is simultaneously: officially maintained (vendor GGUF,
not a 3-download fine-tune), *smaller at Q4 than what we run* (1.11 GB vs 1.06 GB — VRAM-safe
beside Gemma by construction), natively OCR/video-trained (attacks the actual defect class:
dense screencast text), and fully supported by the exact llama.cpp commit already in
production (verified in `clip.cpp`, not assumed). The alternatives each fail one of those:
Qwen3-VL-4B is VRAM-tight, InternVL3/Ovis2 aren't in our build's architecture list at all,
Gemma-3n's llama.cpp inference is text-only, MiniCPM-V-4.6 (0.8B) is the cheap second
experiment if Qwen underwhelms.
