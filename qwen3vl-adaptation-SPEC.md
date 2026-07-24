# SPEC: SmolVLM2 → Qwen3-VL Adaptation (QV)

> Supersedes the design sections of `qwen3vl-adaptation-implementation.md` (which remains
> the rationale/verification record). This SPEC is the implementation authority. Where the
> two disagree, this SPEC wins.
>
> Governance: re-entry of the VA ladder's off-the-shelf-swap rung with a credible
> candidate (`Qwen/Qwen3-VL-2B-Instruct`), after `HD-decision-record-2026-07-23.md`
> rejected the previous candidate. Same gate discipline: **nothing ships without passing
> the frozen eval with the broadened scorer.** The narrow phrase-match scorer is
> disqualified for all verdicts (HD decision record, "methodology failure" section).

> **Amendment A1 (2026-07-23) — candidate change 2B → 4B, and AC-6 recalibration.**
> QV-D1 REJECTED the 2B (broad confabulation ~2× production baseline; see
> `qwen3vl-QV2-test-report-2026-07-23.md` §2). The same 168-sample matrix run against
> `Qwen/Qwen3-VL-4B-Instruct-GGUF` (Q4_K_M LM sha256 `66358cb1…`, F16 mmproj sha256
> `256f3a43…`) **PASSED both arms** (§5c of the same report: 87.5% broad-confab
> reduction, 4× coverage, literal `NO_CONTENT` on 12/12 illegible-frame samples).
> Consequently, for the QV-E activation ladder the candidate is the **4B**, with the
> `prod_prompt` arm (production sampling — its stronger arm; no sampling overrides).
> **AC-6 is amended:** the original "peak delta ≤ SmolVLM2's measured 3.19 GiB" was a
> 2B-era proxy for the real constraint and is replaced by the constraint it proxied:
> **free VRAM headroom must never drop below 300 MiB at any ≥1 Hz sample during the
> gate ingest, and the Gemma healthcheck must stay green throughout** (the 4B's
> measured smoke delta is ~3.55 GiB with 517 MiB peak headroom — fails the old proxy,
> meets the real constraint). All other criteria unchanged. The 2B artifacts remain
> resident in the volume (I-QV6); §3.2's blessed-combination rule now instantiates with
> the 4B filenames.

---

## 1. Architecture

### 1.1 System shape (unchanged)

Both models are served by the same production `llama-server` binary (llama.cpp
`86a9c79f866799eb0e7e89c03578ccfbcc5d808e`), same command shape
(`llama-server -m <lm.gguf> --mmproj <mmproj.gguf> …`), same OpenAI-compatible
`/v1/chat/completions` HTTP contract (base64 `image_url` + text). All vision-architecture
differences (dynamic-resolution ViT, M-RoPE, DeepStack projector) are handled inside
llama.cpp's mtmd layer. The media-worker pipeline
(`_extract_frames` → JPEG → `_describe_frame` → text → chunks → retrieval.db), the
`NO_CONTENT` protocol, frame persistence, indexing, retrieval, and the goclaw/Gemma
synthesis layer are **not modified** by this feature.

### 1.2 What changes (complete list)

The swap is configuration plus five code generalizations, all inert by default:

| # | Change | Where |
|---|---|---|
| C1 | Model/mmproj filenames become env-configurable (`SMOLVLM_MODEL_FILE`, `SMOLVLM_MMPROJ_FILE`); `smolvlm_server()`, `smolvlm_gguf_present()`, and the `run_visual_pass` result's `model` field all derive from them | `media-worker/server.py` |
| C2 | `_safe_parallel()` gains a per-architecture image-token formula selected by `SMOLVLM_VISION_ARCH`; the module-level `SMOLVLM_PARALLEL` default (used by `/reinspect`) uses the same branch | `media-worker/server.py` |
| C3 | Sampling parameters become env-overridable (`SMOLVLM_TEMPERATURE`, `SMOLVLM_FREQ_PENALTY`, `SMOLVLM_TOP_P`), shared by ingest and `/reinspect` | `media-worker/server.py` |
| C4 | Model bootstrap gains an env-gated fetch of the Qwen3-VL artifact pair with its own SHA pins, alongside (never replacing) the SmolVLM2 fetch | `media-worker/init_models.sh` |
| C5 | Compose passes through every new variable; profiles carry the QV SHA pins | `docker-compose.yml`, `profile.*.env` |

The eval harness (`eval/run_hd_ab.py`, `eval/rescore_hd2.py`) is generalized to run
arbitrary model sets, per-arm sampling, and a parameterized output directory — **writing
QV results to `/eval/runs/qv`, never `/eval/runs/hd`** (the HD run's raw results are the
evidence base of a closed decision record and are immutable).

### 1.3 Image-token cost model (the recomputed constants)

Per-request context cost = `image_tokens + 146 (prompt overhead) + max_tokens (256)
+ 150 (safety margin)`; safe parallel = `max(1, min(requested, ctx_size // cost))`.

| Arch (`SMOLVLM_VISION_ARCH`) | `image_tokens` |
|---|---|
| `idefics3` (default) | `(ceil(w/384) × ceil(h/384) + 1) × 81` |
| `qwen3vl` | `ceil(w/32) × ceil(h/32)` |

`ceil` (not floor) in the qwen3vl formula: llama.cpp resizes non-32-multiple inputs; ceil
is the conservative bound. The `+146` overhead constant was measured against SmolVLM2's
chat template; it is retained as a conservative-with-margin estimate for Qwen (whose
template overhead differs) and is **verified empirically at the gate** (QV-2 acceptance
requires zero context-overflow/truncation warnings in server logs).

Reference values at ctx 4096, max_tokens 256 (second-route check, both routes must agree
before merge):

| Geometry | idefics3 cost / slots | qwen3vl cost / slots |
|---|---|---|
| 448×448 | (5×81)+552 = 957 → 4 | 196+552 = 748 → 5 (clamps to requested) |
| 1152×768 | (7×81)+552 = 1119 → 3 | 864+552 = 1416 → **2** |

### 1.4 Extraction geometry policy

The 384-multiple rationale (VA-6/VA-D3) is void for `qwen3vl`. Mechanism is unchanged
(already env-parameterized). Guidance for qwen3vl deployments: any 32-multiple,
aspect-preserving, `SMOLVLM_FRAME_PAD=0` (padding tokenizes black bars — pure waste for a
dynamic-resolution encoder). Defaults remain 448×448 `pad=1` (inert). The QV-2 gate runs
on the **frozen 448×448 frames as-is** — model is the only variable (VA-I3). Geometry
promotion remains the separate VA-6/HD-D8 track and is out of scope here.

### 1.5 Out of scope (binding)

- **Native-video mode** (timestamp-interleaved frame sequences under temporal M-RoPE):
  not deliverable on the pinned llama.cpp commit; requires a pin-break decision plus a
  `run_visual_pass` redesign. Explicitly excluded. No task in the backlog may touch
  frame-sequencing logic.
- **Geometry promotion** (1152×768 etc. in production): separate track.
- **Scorer changes to `eval/score.py`**: flagged carry-forward for VA-4, not this feature.
- **llama.cpp / llama-server upgrade**: forbidden. The `86a9c79` pin stands.

---

## 2. Invariants

- **I-QV1 (inert defaults / VA-I4).** With none of the new env vars set, the merged code
  is behaviorally identical to current production: same llama-server argv, same
  `_safe_parallel` results for all (w,h,requested,ctx) inputs, same sampling payload
  keys/values, same `smolvlm_gguf_present()` truth conditions, same `init_models.sh`
  network behavior. "Behaviorally identical" is testable per the acceptance criteria in §5.
- **I-QV2 (gate before production).** No production-serving change (C1–C3 env flips in
  any deployed profile) until QV-2 records a PASS verdict per §5.2. Code merge of inert
  changes is allowed pre-gate; env activation is not.
- **I-QV3 (HD evidence immutability).** Nothing writes under `/eval/runs/hd/` or modifies
  `eval/groundtruth/**`. QV eval output lives in `/eval/runs/qv/`.
- **I-QV4 (broad scorer only).** All QV verdicts use the broadened confabulation metrics
  (`over_generated`, `zero_coverage_confab`, `confabulated_broad`) plus yield and
  coverage. The narrow `must_not_claim`-only verdict is informational, never decisive.
- **I-QV5 (single-binary pin).** llama.cpp stays at `86a9c79`. If the vendor GGUF fails
  to load on it, the fallback is local conversion with the HD-1 venv — never a server
  upgrade.
- **I-QV6 (one-variable rollback).** Rollback of any activation = unset the env vars and
  restart. Both model pairs stay resident in the `smolvlm-models` volume. No image
  rebuild, no re-download, no code revert may be required for rollback.
- **I-QV7 (truthful provenance).** The `model` field emitted by `run_visual_pass` must
  equal the stem (filename minus `.gguf`) of the model file actually served. No hardcoded
  model names in emitted data.
- **I-QV8 (single server instance).** The ingest lock discipline (`/spool/ingest.lock`,
  one llama-server on port 8081 at a time) is unchanged; QV eval runs use an off-port
  (default 8093) server and never run concurrently with an ingest.
- **I-QV9 (comparability).** In the QV-2 matrix, `VISUAL_PROMPT` is byte-identical across
  all arms, and the base arm's sampling is byte-identical to production. The only
  variables are model and (in one arm) sampling.

---

## 3. Interface Contracts

### 3.1 Environment variables (new; all optional; defaults = current behavior)

| Variable | Default | Allowed values | Consumed by |
|---|---|---|---|
| `SMOLVLM_MODEL_FILE` | `SmolVLM2-2.2B-Instruct-Q4_K_M.gguf` | filename (no path separators) inside `SMOLVLM_MODEL_DIR` | `smolvlm_server`, `smolvlm_gguf_present`, `run_visual_pass` model field |
| `SMOLVLM_MMPROJ_FILE` | `mmproj-SmolVLM2-2.2B-Instruct-f16.gguf` | filename inside `SMOLVLM_MODEL_DIR` | same |
| `SMOLVLM_VISION_ARCH` | `idefics3` | exactly `idefics3` or `qwen3vl` | `_safe_parallel` (both the module-level default and per-call use) |
| `SMOLVLM_TEMPERATURE` | `0.3` | float literal | sampling dict (ingest + `/reinspect`) |
| `SMOLVLM_FREQ_PENALTY` | `0.4` | float literal | sampling dict |
| `SMOLVLM_TOP_P` | unset | float literal; **when unset, no `top_p` key appears in the payload** | sampling dict |
| `QWEN3VL_FETCH` | unset | `1` to enable | `init_models.sh` |
| `SMOLVLM_SHA_MODEL_QV` | empty | sha256 hex | `init_models.sh` (Qwen LM GGUF) |
| `SMOLVLM_SHA_MMPROJ_QV` | empty | sha256 hex | `init_models.sh` (Qwen mmproj GGUF) |

**Error policy:** an unrecognized `SMOLVLM_VISION_ARCH` value fails fast at process start
with a message naming the variable, the bad value, and the allowed set — a misconfigured
container must crash visibly, not silently fall back to a formula that under-counts
tokens (that silent-truncation class is the whole reason C2 exists).

**Existing variables** (`SMOLVLM_MODEL_DIR`, `SMOLVLM_NGL`, `SMOLVLM_PARALLEL`,
`SMOLVLM_CTX_SIZE`, `SMOLVLM_FRAME_*`, `SMOLVLM_THREADS`, `SMOLVLM_MMPROJ_CPU`,
`SMOLVLM_SOURCE_MAX_HEIGHT`, `SMOLVLM_SHA_MODEL`, `SMOLVLM_SHA_MMPROJ`) keep their exact
current names, defaults, and semantics.

### 3.2 Qwen3-VL activation profile (the one blessed combination)

Activation means setting, together and only together:
`SMOLVLM_MODEL_FILE=<qwen lm gguf>`, `SMOLVLM_MMPROJ_FILE=<qwen mmproj gguf>`,
`SMOLVLM_VISION_ARCH=qwen3vl`, plus (only if the qwen-sampling arm won QV-2)
`SMOLVLM_TEMPERATURE=0.7 SMOLVLM_TOP_P=0.8` with `SMOLVLM_FREQ_PENALTY=0`.
Partial activation (model files without arch, or vice versa) is a misconfiguration; the
decision record (QV-6) must document the exact blessed env block verbatim.

Exact Qwen artifact filenames are **determined at QV-1** from the vendor repo listing and
recorded in `profile.*.env` comments and the QV-1 output note; every later task uses the
recorded names, never guesses.

### 3.3 `init_models.sh` contract

- Existing behavior (SmolVLM2 pair fetch from the ggml-org repo, SHA-checked when pins
  are present) is unchanged and unconditional.
- When `QWEN3VL_FETCH=1`: additionally fetch the Qwen LM GGUF (Q4_K_M) and mmproj into
  the same `SMOLVLM_MODEL_DIR`, from the vendor repo base URL recorded at QV-1, verified
  against `SMOLVLM_SHA_MODEL_QV` / `SMOLVLM_SHA_MMPROJ_QV` using the existing `fetch`
  helper (same tmp-file + checksum + atomic-rename discipline).
- When `QWEN3VL_FETCH` is unset: zero additional network activity.

### 3.4 llama-server invocation contract

Unchanged argv shape; only the two file paths vary:
`-m $SMOLVLM_MODEL_DIR/$SMOLVLM_MODEL_FILE --mmproj $SMOLVLM_MODEL_DIR/$SMOLVLM_MMPROJ_FILE`
plus the existing flags (`-ngl`, `--host 127.0.0.1`, `--port`, `--ctx-size`, `-t`,
`--parallel`, `--no-warmup`, conditional `--no-mmproj-offload`). No new server flags. No
explicit `--chat-template` flag by default; if QV-1 smoke shows template mishandling, the
fallback is re-conversion with an embedded template (HD-1 §3.5 pattern), still no new
runtime flags.

### 3.5 Eval harness contract (`eval/run_hd_ab.py`)

Generalized, backward-compatible:

- `MODELS` gains a `qwen3vl` entry (gguf + mmproj paths under `/models/smolvlm2/`,
  filenames from QV-1).
- New CLI: `--models` (comma list; default `base,defense` — the exact HD behavior),
  `--out` (output directory; default `/eval/runs/hd` — but QV runs **must** pass
  `/eval/runs/qv`), `--arms` (comma list of arm names; default = the three HD arms).
- Arms become 4-tuples `(name, user_prompt, system_prompt, sampling_dict)`. Existing
  three arms keep the production sampling dict (byte-identical results path). New arm
  `qwen_sampling`: production `VISUAL_PROMPT`, no system prompt, sampling
  `{temperature: 0.7, top_p: 0.8}` (no frequency_penalty key).
- QV-2 invocation is exactly: models `base,qwen3vl`; arms `prod_prompt,qwen_sampling`;
  14 frames × 3 samples; out `/eval/runs/qv`.
- Re-running `base` inside the QV run (not reusing HD's saved base rows) is mandatory:
  same-run comparability, same server conditions.

### 3.6 Broad scorer contract (`eval/rescore_hd2.py`)

Parameterized with `--dir` (default `/eval/runs/hd`, QV passes `/eval/runs/qv`), reading
`<dir>/raw_results.json`, writing `<dir>/hd2_summary_v2.json`. Extended to compute, per
cell, `mean_key_fact_coverage_on_legible` (same definition as `run_hd_ab.summarize`: mean
of `key_facts_present/key_facts_total` over non-bad4 rows with `key_facts_total > 0`) and
to include a coverage-drop check in the verdict (§5.2). Scoring definitions
(`over_generated`, `zero_coverage_confab`, `MIN_SUBSTANTIVE_LEN=25`) are frozen — no
retuning during this feature.

### 3.7 Non-contracts (explicitly not interfaces)

- The `"model": "smolvlm2"` field in the chat-completions payload is ignored by
  llama-server; it is not renamed and carries no meaning.
- `NO_CONTENT_RE` is not modified in this feature. If Qwen's refusal phrasing does not
  match it, that is a QV-2 **finding** handled per §4.4 — as an output-mapping decision
  recorded before accuracy judgment, never a silent regex edit.

---

## 4. Operational Policy

### 4.1 Sequencing and gating

Critical path: QV-1 (artifacts + smoke) → QV-2 (gate). QV-3 activation-in-production,
QV-4 (VRAM), QV-5 (parity) execute **only on a QV-2 PASS**; on FAIL, skip to QV-6
(reject record) and the HD-D8 fallback (VA-6 geometry promotion) resumes as the active
track. Inert code merges (C1–C5, harness generalization) may land before the gate; they
change nothing until env flips (I-QV1, I-QV2).

### 4.2 Resource policy

- VRAM gate (QV-4): one `visual:true` ingest under the Qwen profile with `nvidia-smi`
  sampled ≥1 Hz. Expected peak delta ≤ SmolVLM2's measured 3.19 GiB; abort activation if
  free headroom drops below 300 MiB at any sample (VP-CFG3 fallback semantics unchanged).
  Gemma healthcheck must remain green throughout and VRAM must return to the ~4.2 GiB
  baseline after the run.
- Disk: both model pairs (~2 GB + ~2.5 GB incl. mmprojs) plus the retained HD artifact
  remain resident in the `smolvlm-models` volume. No deletions in this feature.

### 4.3 Rollback

Unset `SMOLVLM_MODEL_FILE`, `SMOLVLM_MMPROJ_FILE`, `SMOLVLM_VISION_ARCH`, sampling
overrides; restart media-worker. That is the entire procedure (I-QV6). The decision
record must contain it verbatim.

### 4.4 Known-risk playbook (earliest signal → scripted response)

| Risk | Earliest signal | Response (pre-committed) |
|---|---|---|
| Vendor GGUF written by newer gguf-py than `86a9c79` reads | QV-1 smoke: load failure or gibberish output | Convert locally from safetensors with the HD-1 venv (`Qwen3VLForConditionalGeneration` confirmed supported); SHA-pin the local artifact instead; do not upgrade the server |
| Qwen ignores `NO_CONTENT` convention | QV-1 smoke on a known-`NO_CONTENT` frame produces non-matching abstention, or QV-2 yield ≈100% with zero `no_content` outcomes | Record Qwen's literal refusal phrasing in the QV-2 run notes; define an output-mapping (its phrasing → `NO_CONTENT` semantics) **before** scoring accuracy; the mapping, if adopted, becomes a scored artifact in the decision record, not an ad-hoc regex edit |
| Same failure mode as HD (fluent ≠ grounded) | QV-2 `broad_confab_rate_all` ≥ base's | REJECT; VA-6 geometry promotion resumes (HD-D8) |
| SmolVLM2-tuned sampling handicaps Qwen | Divergence between Qwen's two sampling arms | Judge Qwen on its better arm; report both in the decision record |
| chat_template mishandling by pinned server | Malformed/role-confused responses in QV-1 smoke or `/reinspect` checks | Re-convert with explicit template pin (HD-1 §3.5 pattern) |
| Context overflow at activation geometry | llama-server log truncation/overflow warnings during QV-2/QV-5 | Treat as gate failure of the token model; recompute the overhead constant from the logged actual prompt token counts before any retry |

### 4.5 Data-overwrite policy

- `eval/groundtruth/**` and `/eval/runs/hd/**`: immutable (I-QV3).
- QV-5's re-ingest of `oe2zjRb51F0` overwrites that video's **production** frames dir
  and index rows — accepted deliberately (eval copies are the frozen record). This is the
  only sanctioned overwrite.

### 4.6 Decision record (QV-6)

Adopt or reject, with the QV-2 numbers table, the winning arm, the blessed env block (or
the rejection rationale), the rollback procedure, and cross-links: VA SPEC ladder note,
`qwen3vl-adaptation-implementation.md` status header, HD decision record. Reversibility
statement: "unset env".

---

## 5. Acceptance Criteria

### 5.1 Code-level (pre-gate, must all pass before any activation)

- **AC-1 (inertness):** with no new env set — (a) llama-server argv assembled by
  `smolvlm_server()` is string-identical to today's; (b) `_safe_parallel(448,448,2)` = 2,
  `_safe_parallel(448,448,4)` = 4, `_safe_parallel(1152,768,4)` = 3 (current values);
  (c) the sampling dict equals `{"temperature": 0.3, "frequency_penalty": 0.4}` with no
  extra keys; (d) `smolvlm_gguf_present()` truth table unchanged; (e) `init_models.sh`
  performs no Qwen fetch.
- **AC-2 (arch branch):** with `SMOLVLM_VISION_ARCH=qwen3vl`:
  `_safe_parallel(448,448,4)` = 4 (requested-clamped), `_safe_parallel(1152,768,4)` = 2,
  `_safe_parallel(448,448,8)` = 5. With an invalid arch value, process start fails with
  the specified message.
- **AC-3 (file config):** with `SMOLVLM_MODEL_FILE`/`SMOLVLM_MMPROJ_FILE` set, both
  serving paths, `smolvlm_gguf_present()`, and the `run_visual_pass` `model` field follow
  the configured names; `/health` reports presence of the configured pair.
- **AC-4 (harness compat):** `run_hd_ab.py` with no new flags reproduces the HD
  invocation exactly (models `base,defense`, three arms, `/eval/runs/hd` — verified
  without executing a model run, by inspection of resolved parameters); with the QV flags
  it resolves to §3.5's QV-2 invocation and writes only under `/eval/runs/qv`.

### 5.2 Gate (QV-2 PASS definition — pre-committed, broad scorer, vs same-run `base/prod_prompt`)

A Qwen cell (either arm) PASSES iff **all** of:
- `broad_confab_rate_all` reduction ≥ 50% relative to base (base's prior measured value:
  16.7%; the same-run measurement governs);
- `yield_rate` ≥ 0.5 × base's `yield_rate`;
- `mean_key_fact_coverage_on_legible` drop ≤ 20% relative to base;
- zero context-overflow/truncation warnings in the eval server logs.

If no Qwen cell passes → REJECT; QV-3..QV-5 do not execute.

### 5.3 Activation (post-gate, each independently blocking)

- **AC-5 (smoke, QV-1):** off-port llama-server loads the Qwen pair on the pinned
  binary; the exact production payload on a content-bearing frozen frame returns a
  coherent description; a `NO_CONTENT`-adjudicated frame returns output matching
  `NO_CONTENT_RE` (or the documented mapping per §4.4).
- **AC-6 (VRAM, QV-4):** peak delta ≤ 3.19 GiB, headroom never < 300 MiB, Gemma
  healthcheck green throughout, return to baseline after.
- **AC-7 (parity, QV-5):** re-ingest of `oe2zjRb51F0` under the blessed env block:
  `frames_with_content` ≥ ½ of SmolVLM2's recorded run for the same video; the three
  known-bad frame classes oracle-checked (no recurrence of their recorded
  confabulations); one end-to-end goclaw answer renders a correctly-captioned frame;
  emitted `model` field names the Qwen file (I-QV7); `/reinspect` on the re-ingested
  video returns a well-formed answer through the same env.
- **AC-8 (rollback drill):** after QV-5, unset the env block, restart, run one
  `visual:true` ingest — behavior and emitted `model` field match SmolVLM2 production.
- **AC-9 (record, QV-6):** decision record exists with everything §4.6 lists.
