# Gemini oracle smoke test — 2026-07-22 · PASSED

Executes the SPEC §8 gate for M-gemini. All three checks passed; Gemini is **un-gated**
as the second oracle / ceiling arm.

## 1. Key + model string (live-verified)

- Key: valid; stored as `GEMINI_API_KEY` in `.env` (**gitignored — never commit**).
  Auth via `x-goog-api-key` header (keeps the key out of URLs/logs).
- `ListModels` (56 models returned): **`gemini-3.5-flash` exists** — the string
  `vlm-eval-implementation.md` pinned sight-unseen is real.
  Version: `3.5-flash-05-2026` · input limit 1,048,576 · output 65,536 · thinking-capable.
- **Pinned: `gemini-3.5-flash`** (`GEMINI_MODEL` in `.env`). Newer `gemini-3.6-flash`
  (`3.6-flash-07-2026`, released this month) is available but not pinned — too fresh to
  anchor a reproducibility-sensitive eval; revisit deliberately, not by alias drift.
- Calls made with `thinkingConfig: {thinkingBudget: 0}`, `temperature: 0.2` — accepted.

## 2. Frame (image) path — the first real oracle datapoints

Frames pulled from the `gemma-openclaw_goclaw-memory` volume via throwaway container
(`docker run --rm -v gemma-openclaw_goclaw-memory:/mem:ro alpine …`) — this is the
VA-3 freeze method, now proven. Volume holds frames for exactly the 4 ingested videos
(`RORhczcOrWs`, `kvITrySpy_k`, `lXs1VCWqIH4`, `oe2zjRb51F0`).

**`oe2zjRb51F0-visual-004.jpg`** (the §0 defect frame, 448×448 letterboxed —
SmolVLM2 confabulated "Dependency Injection" here):
- Gemini transcribed the terminal near-verbatim (`kubectl scale --replicas=3 -f foo.yaml`,
  `kubectl scale --current-replicas=2 --replicas=3 deployment/mysql`, `Options:` block),
  the active tabs (`rc.yaml U`, `Day08-RS-Deploy.md U`), the explorer tree
  (`pod-new.yaml`, `day08-task.md`, `Day01-Docker_…`), and the status bar
  (`Ln 18, Col 20`, `YAML`). **Zero confabulation.**
- Usage: 1130 prompt (1089 image + 41 text) + 709 out = **1,839 tokens**.

**`oe2zjRb51F0-visual-001.jpg`** (the §0 known-good diagram frame):
- Correct (`user` → `nginx` in `POD` on `Node`), **and it spontaneously abstained**
  on the browser URL bar and small toolbar text: *"too small and blurry to read
  confidently"* — exactly the abstention behaviour VA-D10 wants from SmolVLM2.
- Usage: 1,546 tokens.

**Claude cross-check (M-claude, same frame):** Claude viewed `-visual-004` directly:
terminal text *marginally* legible (could make out the `kubectl scale --replicas=3`
patterns and `Options:`), sidebar/tab text below confident-reading threshold.

### ⚠️ Finding that revises SPEC §0

The prior claim *"the text is not present in the input; no model can read it"* is
**too strong**. At 448 px the dense text is below a 2.2B VLM's (~12–16 px/char)
threshold, but a frontier encoder — spending 1,089 image tokens on this one frame,
~2.7× SmolVLM2's whole-image budget — recovers nearly all of it. Legibility is
**model-dependent**, not absolute. (Caveat noted: part of the terminal content is
canonical `kubectl --help` text a strong prior could reconstruct — but the
video-specific file names were also read correctly, and independently confirmed by
the raw-video path below at native resolution.)

Consequence for the §6 crux: the first datapoint leans toward *"oracles succeed on
the same frames"* → the capping stage is more likely **per-frame description
(SmolVLM2 at this glyph scale) and/or synthesis**, less likely pure extraction. The
preprocessing lever (VA-6) remains justified as the way to bring glyph scale *into
SmolVLM2's* operating range — not because the pixels are empty.

## 3. Raw-video (YouTube `file_uri`) path — ceiling-arm mechanism

- `file_data.file_uri = https://www.youtube.com/watch?v=oe2zjRb51F0` with
  `video_metadata: {start_offset: "1380s", end_offset: "1410s"}` (30 s around the
  defect timestamp `[23:10]`) — **works**; no download/upload step.
- Output matches the frame-path result (same explorer files, same `kubectl scale`
  help) — the two oracle routes **cross-validate**.
- Usage: 2,767 prompt (2,730 video + 37 text) + 402 out = **3,169 tokens**
  → **~91 video tokens/sec** → a full 25-min video ≈ **137K tokens**, comfortably
  inside the 1M window. Windowed offsets make targeted ceiling checks ~50× cheaper
  than full passes.

## Cost model (measured, standard tier)

| Call shape | Tokens |
|---|---|
| One 448×448 frame + prompt + answer | ~1.5–1.9K |
| 30 s raw-video window | ~3.2K |
| Full 25-min raw video (est. from 91 tok/s) | ~137K + output |

## Security note

The API key was pasted into a chat session. `.env` is gitignored so it cannot leak
via this repo, but the transcript itself has seen it — **rotate the key after the
eval concludes** (or sooner if the session is shared).
