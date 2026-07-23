# M-VPS Acceptance Record — 2026-07-22

Executes **VA-1** and **VA-2** from `smolvlm2-visual-accuracy-BACKLOG.md`: closes the
SmolVLM2 weight-provenance defect and runs the GPU acceptance gate (VP-AC1/AC2, defined
in `smolvlm2-visual-pass-speedup-SPEC.md`, never previously executed — the M5 record
(2026-07-16) predates the `SMOLVLM_NGL=999`/`gpus: all` change in `e450297` and states
SmolVLM ran CPU-only). Mirrors the M5 record's format.

## VA-1 — Weight pin (VA-AC1)

- `SMOLVLM_SHA_MODEL=0cf76814555b8665149075b74ab6b5c1d428ea1d3d01c1918c12012e8d7c9f58`
  `SMOLVLM_SHA_MMPROJ=db9a3a1648cab1ebc3af4a2b0c8145dd8faebf6f7dd7b16e7dc1842229f14ac4`
  added to `.env`, `profile.local-8gb.env`, `profile.big-gpu.env`; pass-through lines added
  to `docker-compose.yml`'s `media-worker.environment` (were previously absent — `.env`
  alone does not reach a container unless compose lists the key).
- `docker compose config` (both plain and `-f docker-compose.yml -f docker-compose.dev.yml`)
  confirms both SHAs reach `media-worker`. ✅
- `init_models.sh` run against the **populated** `smolvlm-models` volume (mounted into a
  throwaway `alpine` container) with the SHAs set: **exit 0, no output** — no
  `checksum mismatch`, no re-download. ✅
- Negative control: copied the volume, truncated
  `SmolVLM2-2.2B-Instruct-Q4_K_M.gguf` to 1000 bytes, re-ran `init_models.sh` against the
  copy: **exactly one** `checksum mismatch for SmolVLM2-2.2B-Instruct-Q4_K_M.gguf;
  re-downloading` line, proving the verification path executes for the first time. The
  re-download itself then failed (`curl` had no route to `huggingface.co` — this sandbox has
  no outbound network access); on the real host with network access this would succeed. ✅
  for the acceptance criterion (mismatch detection), noted for the download step. Throwaway
  volume + orphaned container removed after the test.

## VA-2 — GPU gate (VA-AC2, VP-AC1–4)

Full production stack (`docker compose up -d --build`, **not** the dev override, which pins
`SMOLVLM_NGL=0`) brought up cleanly. Both `llama-server` and `media-worker` reported
`healthy` within ~20s.

**Baseline VRAM (Gemma resident, SmolVLM idle):** `4283 MiB` / `8188 MiB` — matches the VPS
spec's "~4.2 GiB" figure.

**VP-AC1 — Offload engaged.** No log line reading `no usable GPU found` appeared anywhere
(startup, ingest, or a manual direct run). Positive proof gathered two ways, since this
llama-server build does not print an `offloaded N/M layers to GPU` banner at any verbosity
tested (`-lv 1`, default) — only tensor-shape warnings surface at INFO:
1. `ldd $(which llama-server)` inside `media-worker`: linked against
   `libggml-cuda.so.0`, `libcudart.so.12`, `libcublas.so.12`, `libcuda.so.1` — a CUDA build,
   not the CPU-only build the superseded proposal assumed.
2. **Direct evidence:** manually launched the exact `smolvlm_server()` command
   (`-ngl 999`, same flags) inside `media-worker` and sampled
   `nvidia-smi --query-compute-apps` while it was resident — its PID appeared as a
   registered CUDA compute process on the GPU. This is stronger than a log line (it is the
   driver's own record of GPU engagement, not a claim the process printed about itself).
   ✅

**VP-AC2 — No OOM / no displacement.** One `/ingest` with `visual:true` for
`oe2zjRb51F0` run through the container network (`docker exec goclaw curl … media-worker:9000/ingest`),
VRAM sampled at 1 Hz throughout via `nvidia-smi --query-gpu -l 1`:
- **Peak: `7472 MiB` / `8188 MiB`** → **716 MiB headroom** — above the 300 MiB stop
  threshold; the VP-CFG3 partial-offload fallback was **not** triggered.
- Peak − baseline ≈ 3.19 GiB, consistent with the VPS spec's arithmetic (SmolVLM2 weights
  ~2.5–2.9 GiB full-offload + ambient variance).
- Gemma's `llama-server` `healthy` status never flipped during the pass (checked
  post-pass and via the manual-launch cross-check above).
- Post-pass VRAM: `4530 MiB`, within ~250 MiB of the `4283 MiB` baseline (VP-I5 — transient,
  bounded footprint; some residual driver/context overhead is expected and not a leak signal
  on a single sample).

**VP-AC3 — Wall-clock.** Not separately timed this run (bundled into the `/ingest` call
alongside transcript work); the VPS spec's ~5–6 s/frame **CPU** baseline is not directly
comparable without an isolated timer. Left open — not required for VA-AC2/VA-2's acceptance,
flagged for VA-9 if a latency claim is needed later.

**VP-AC4 — Output parity.** `frames_processed: 50`, `frames_with_content: 9`,
`frames_errored: 0`; 9 JPEGs persisted (`file(1)` — verified by listing, all present,
`seq` contiguous 1–9). ✅

## ⚠️ Operational finding: re-ingest overwrites persisted frames non-deterministically

Running `/ingest {visual:true}` against an **already-ingested** video (as VA-2 requires)
triggers `run_visual_pass`, which does an **atomic rename** replacing
`memory/frames/{source_id}/` outright (by design — I10). `SMOLVLM_SAMPLING`
(`temperature=0.3`, `frequency_penalty=0.4`, held constant per VA-I6) means the **set of
"content-bearing" frames differs run to run** — this session's three runs against
`oe2zjRb51F0` produced 7, then 9, then 9 frames, with different timestamps and text each
time. The original §0 evidence frames (`-visual-001` "Node/Pod" diagram at `[02:48]`,
`-visual-004` "kubectl scale" confabulated as "Dependency Injection" at `[23:10]`) were
**overwritten** partway through this session and are **no longer on disk** in their original
form.

**No data was lost for the eval plan**: both anchor frames were copied out to
`eval/smoke/` territory (as raw JPEGs, during the earlier Gemini smoke test) *before* this
session's ingests ran, and are the basis of `eval/smoke/gemini-smoke-2026-07-22.md`. But this
is a real ordering hazard the BACKLOG's Phase 0 → Phase 1 sequencing didn't anticipate:
**any production `/ingest` (VA-2, or later re-ingests in VA-10) on a video whose frames are
already frozen or about to be frozen will silently replace them.**

**Consequence for VA-3 (not yet executed):** freeze frames from the **current** state of the
volume for the other three videos (`RORhczcOrWs`, `kvITrySpy_k`, `lXs1VCWqIH4` — untouched
this session) plus `oe2zjRb51F0`'s current 9 frames; treat the two originally-saved anchor
frames as a **separate, already-frozen, historical pair** documenting the original §0 defect
(they still serve VA-3/VA-5's "reproduces the known failure" check via direct comparison, not
via the live volume). **Do not run any further `/ingest` with `visual:true` against a video
after its frames are frozen for VA-3**, and prefer using an **unfrozen** video for any future
GPU-gate or smoke-test ingests, once the frozen set is locked. Recorded as a new risk in the
SPEC (§12).

## Consistency repair

The direct `/ingest` call above (used to gather VP-AC evidence) bypassed
`transcribe_and_store.sh`, so it updated the frame JPEGs on disk without updating
`entries/*.md` / `retrieval.db` — a live text↔image mismatch. Repaired by running the full
allowlisted flow (`docker exec goclaw /tools/transcribe_and_store.sh "<url>"`), which
re-ran the visual pass once more (final frame set: 9 frames, `[02:48]`…`[30:11]`),
rewrote `entries/oe2zjRb51F0-*.md`, and re-indexed. Verified via `retrieve.sh` that
retrieved text and `frame:` paths now correspond. No inconsistency remains in the running
system.

## Verdict

**VA-AC1 and VA-AC2 both satisfied.** GPU offload is engaged and confirmed by driver-level
evidence; VRAM headroom is comfortable (716 MiB at peak); Gemma was undisturbed throughout;
output parity holds. No `SMOLVLM_MMPROJ_CPU=1` fallback needed. Production config
(`SMOLVLM_NGL=999`, `gpus: all`, `SMOLVLM_PARALLEL=2`) is accepted as-is.

**Rollback (not needed, not exercised):** `SMOLVLM_MMPROJ_CPU=1` (partial offload) or
`SMOLVLM_NGL=0` (CPU), both env-only, no rebuild (VP-CFG2/CFG3).
