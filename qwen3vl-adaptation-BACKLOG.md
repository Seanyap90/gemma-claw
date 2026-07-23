# BACKLOG: SmolVLM2 → Qwen3-VL-2B Adaptation (QV)

> Companion to `qwen3vl-adaptation-SPEC.md` (the authority — cite it, don't re-decide).
> Tasks are atomic and deterministic: every architectural decision is already made in the
> SPEC. If a task appears to require a decision the SPEC does not answer, **stop and
> escalate; do not choose.**
>
> Global do-not-modify boundaries (apply to every task, in addition to per-task ones):
> - `eval/groundtruth/**`, `/eval/runs/hd/**` — immutable (SPEC I-QV3)
> - `llama/**`, the llama.cpp pin, llama-server flags other than the two file paths (SPEC I-QV5, §3.4)
> - `VISUAL_PROMPT`, `NO_CONTENT_RE`, `_extract_frames` logic, frame persistence, indexing, retrieval, ingest lock (SPEC §1.1, §3.7)
> - `eval/score.py` (VA-4 carry-forward, out of scope)
> - Scoring definitions in `rescore_hd2.py` (`over_generated`, `zero_coverage_confab`, `MIN_SUBSTANTIVE_LEN`) — frozen (SPEC §3.6)
>
> Execution order: QV-A1 → QV-A2 → QV-A3 → QV-A4 → QV-B1 → QV-B2 → QV-C1 → QV-C2 →
> QV-D1 (**GATE**) → [PASS only: QV-E1 → QV-E2 → QV-E3 → QV-E4] → QV-F1.
> QV-A* (code, inert) and QV-B* (harness) have no ordering constraint between groups and
> may be done in either group order; both must precede QV-C2/QV-D1 as marked.

---

## QV-A1 — Env-configurable model filenames + truthful provenance

- **Objective:** Replace the four hardcoded model/mmproj filename usages with values
  derived from `SMOLVLM_MODEL_FILE` / `SMOLVLM_MMPROJ_FILE` (defaults = current
  filenames), and make `run_visual_pass`'s emitted `model` field the configured model
  filename stem (drop `.gguf`).
- **Inputs:** SPEC §3.1 (names, defaults, "filename only, no path separators"), SPEC
  I-QV1, I-QV7. Current usages: `media-worker/server.py` — `smolvlm_gguf_present()`
  (~line 398), `smolvlm_server()` cmd (~lines 418–419), `run_visual_pass` return
  (~line 535).
- **Outputs:** Two accessor functions (or module constants read once from env) used by
  all three sites; no other call-site changes.
- **Dependencies:** none.
- **Files touched:** `media-worker/server.py` only.
- **Do-not-modify:** llama-server flags other than the `-m`/`--mmproj` values; the
  `"model": "smolvlm2"` payload field in `_describe_frame`/`_ask_frame` (SPEC §3.7);
  everything in the global boundary list.
- **Acceptance test:** With env unset: `smolvlm_server` argv string-identical to before;
  `smolvlm_gguf_present()` checks the same two paths; `run_visual_pass` result has
  `model == "SmolVLM2-2.2B-Instruct-Q4_K_M"`. With
  `SMOLVLM_MODEL_FILE=X.gguf SMOLVLM_MMPROJ_FILE=Y.gguf`: argv contains
  `/models/smolvlm2/X.gguf` and `/models/smolvlm2/Y.gguf`; presence check follows both;
  `model` field is `"X"`. (SPEC AC-1(a,d), AC-3.)
- **Spec refs:** SPEC §1.2 C1, §3.1, §3.4, I-QV1, I-QV7, AC-1, AC-3.

## QV-A2 — Arch-aware `_safe_parallel`

- **Objective:** Add the `SMOLVLM_VISION_ARCH` branch to `_safe_parallel`'s image-token
  computation, applied both per-call and to the module-level `SMOLVLM_PARALLEL` default
  (which `/reinspect` inherits via `smolvlm_server()`); fail fast at process start on an
  unrecognized value.
- **Inputs:** SPEC §1.3 (both formulas, ceil semantics, retained `+146`/`+150`
  constants), §3.1 error policy. Current code: `media-worker/server.py` `_safe_parallel`
  (~lines 356–384) and module-level constant (~line 391).
- **Outputs:** Formula selection inside `_safe_parallel`; a startup validation that
  raises with a message naming the variable, the bad value, and `{idefics3, qwen3vl}`.
  Margin/overhead/clamp/logging logic unchanged.
- **Dependencies:** none.
- **Files touched:** `media-worker/server.py` only.
- **Do-not-modify:** the `SAFETY_MARGIN=150`, `+146`, `max_tokens=256` constants; the
  clamp/warning structure; idefics3 formula results.
- **Acceptance test:** Default env: `_safe_parallel(448,448,2)==2`,
  `(448,448,4)==4`, `(1152,768,4)==3`. With `SMOLVLM_VISION_ARCH=qwen3vl`:
  `(448,448,4)==4`, `(448,448,8)==5`, `(1152,768,4)==2`. With
  `SMOLVLM_VISION_ARCH=bogus`: process start raises the specified error. (SPEC AC-1(b),
  AC-2 — exact expected values there.)
- **Spec refs:** SPEC §1.2 C2, §1.3, §3.1, AC-1, AC-2.

## QV-A3 — Env-overridable sampling

- **Objective:** Build the shared sampling dict from `SMOLVLM_TEMPERATURE` (default 0.3),
  `SMOLVLM_FREQ_PENALTY` (default 0.4), `SMOLVLM_TOP_P` (default unset ⇒ **no `top_p`
  key**), used by both `_describe_frame` and `_ask_frame`.
- **Inputs:** SPEC §3.1. Current constant: `media-worker/server.py` `SMOLVLM_SAMPLING`
  (~line 332), consumed at ~lines 338 and 658.
- **Outputs:** Env-derived dict replacing the literal; both consumers unchanged
  otherwise; the explanatory comment above the constant retained.
- **Dependencies:** none.
- **Files touched:** `media-worker/server.py` only.
- **Do-not-modify:** `max_tokens: 256`; payload message structure; prompts.
- **Acceptance test:** Default env ⇒ dict equals
  `{"temperature": 0.3, "frequency_penalty": 0.4}` exactly (no extra keys). With
  `SMOLVLM_TEMPERATURE=0.7 SMOLVLM_TOP_P=0.8 SMOLVLM_FREQ_PENALTY=0` ⇒
  `{"temperature": 0.7, "frequency_penalty": 0.0, "top_p": 0.8}`. (SPEC AC-1(c).)
- **Spec refs:** SPEC §1.2 C3, §3.1, §3.2, AC-1.

## QV-A4 — Compose + profile plumbing

- **Objective:** Pass through the nine new env vars in `docker-compose.yml`'s
  media-worker service (pattern: `VAR=${VAR:-}` — empty default, matching the existing
  SHA-pin lines); add commented-out QV pin placeholder lines
  (`# SMOLVLM_SHA_MODEL_QV=`, `# SMOLVLM_SHA_MMPROJ_QV=`) to both `profile.*.env` files.
- **Inputs:** SPEC §3.1 (full variable table), existing pass-through style at
  `docker-compose.yml` lines 57–71.
- **Outputs:** Nine pass-through lines; two commented placeholders per profile.
- **Dependencies:** none (merge alongside QV-A1..A3).
- **Files touched:** `docker-compose.yml`, `profile.local-8gb.env`,
  `profile.big-gpu.env`.
- **Do-not-modify:** `docker-compose.dev.yml` (dev profile intentionally minimal); any
  existing env line; any other service.
- **Acceptance test:** `docker compose config` resolves with no new vars set and the
  media-worker environment section is unchanged except for the nine new empty-default
  entries; setting each var in the shell surfaces it in `docker compose config` output.
  (SPEC I-QV1.)
- **Spec refs:** SPEC §1.2 C5, §3.1, AC-1.

## QV-B1 — Gated Qwen fetch in `init_models.sh`

- **Objective:** Add an env-gated (`QWEN3VL_FETCH=1`) fetch of the Qwen LM GGUF +
  mmproj using the existing `fetch` helper, checked against `SMOLVLM_SHA_MODEL_QV` /
  `SMOLVLM_SHA_MMPROJ_QV`, from a second base-URL variable pointing at the vendor repo.
  Filenames and base URL are written as shell variables with placeholder values marked
  `# set by QV-C1`; the SmolVLM2 fetch lines are untouched.
- **Inputs:** SPEC §3.3; existing helper `media-worker/init_models.sh` (lines 6–18).
- **Outputs:** A conditional block after the existing two `fetch` calls; helper extended
  only if needed to accept a per-call base URL (keeping existing call sites identical).
- **Dependencies:** none (placeholders filled by QV-C1).
- **Files touched:** `media-worker/init_models.sh`.
- **Do-not-modify:** the SmolVLM2 `fetch` invocations, `set -euo pipefail`, the
  tmp-file/checksum/atomic-rename discipline.
- **Acceptance test:** `bash -n init_models.sh` passes. Run without `QWEN3VL_FETCH`:
  script behavior byte-equivalent to before (no network calls beyond current ones —
  verifiable by inspection: the new block is behind the gate). With `QWEN3VL_FETCH=1`
  and unreachable/placeholder URL, the script fails loudly (no silent skip). (SPEC
  §3.3, AC-1(e).)
- **Spec refs:** SPEC §1.2 C4, §3.3, I-QV1.

## QV-B2 — Eval harness generalization

- **Objective:** In `eval/run_hd_ab.py`: (1) add `qwen3vl` to `MODELS` with placeholder
  paths marked `# set by QV-C1`; (2) convert `ARMS` entries to 4-tuples ending in a
  sampling dict — the three existing arms get the current `SAMPLING` dict; add arm
  `("qwen_sampling", PRODUCTION_PROMPT, None, {"temperature": 0.7, "top_p": 0.8})`;
  (3) add CLI flags `--models` (default `base,defense`), `--arms` (default the three
  HD arm names), `--out` (default `/eval/runs/hd`); thread them through `main`,
  `run_model`, and `describe`. In `eval/rescore_hd2.py`: add `--dir` (default
  `/eval/runs/hd`) controlling RAW/OUT paths, and add per-cell
  `mean_key_fact_coverage_on_legible` (definition copied from `run_hd_ab.summarize`,
  lines 216/221/227) plus a coverage-drop-≤20%-vs-base condition in the verdict's
  `passes` computation.
- **Inputs:** SPEC §3.5, §3.6, §5.2. Current code as read.
- **Outputs:** Backward-compatible scripts: default invocations resolve to the exact HD
  behavior.
- **Dependencies:** none (placeholders filled by QV-C1).
- **Files touched:** `eval/run_hd_ab.py`, `eval/rescore_hd2.py`.
- **Do-not-modify:** prompt texts; `select_frames`; `score_sample`; `classify_outcome`;
  frozen scoring definitions (global boundary); `start_server` flags; `hand_set.json`.
- **Acceptance test:** (a) `python3 run_hd_ab.py --help` shows the three new flags with
  the specified defaults; (b) a dry inspection (e.g. printing resolved models/arms/out
  for the default invocation) matches the HD run exactly; (c) the QV invocation
  (`--models base,qwen3vl --arms prod_prompt,qwen_sampling --out /eval/runs/qv`)
  resolves per SPEC §3.5 and creates/writes only under `/eval/runs/qv`;
  (d) `rescore_hd2.py --dir /eval/runs/hd` reproduces the existing
  `hd2_summary_v2.json` cell metrics for the saved HD raw results, with the new coverage
  field added and all previously-passing/failing verdicts unchanged in their boolean
  outcomes. (SPEC AC-4.)
- **Spec refs:** SPEC §3.5, §3.6, §5.2, I-QV3, I-QV4, AC-4.

## QV-C1 — Fetch Qwen artifacts, pin SHAs, record filenames

- **Objective:** Determine the exact Q4_K_M LM GGUF and mmproj filenames in
  `Qwen/Qwen3-VL-2B-Instruct-GGUF` (via the HF repo file listing), download both into
  the `smolvlm-models` volume via the QV-B1 path (`QWEN3VL_FETCH=1`), compute sha256 of
  both, then replace every placeholder: base URL + filenames in `init_models.sh`,
  `MODELS["qwen3vl"]` paths in `run_hd_ab.py`, and the SHA pin lines (uncommented, with
  values) in both `profile.*.env`.
- **Inputs:** QV-B1 and QV-B2 placeholders; SPEC §3.2 ("recorded at QV-1, never
  guessed"), §3.3.
- **Outputs:** Both files resident in the volume; all placeholders replaced; a short
  note (filenames, sizes, SHAs, repo revision) appended to this task's entry or the
  eventual decision record draft.
- **Dependencies:** QV-B1, QV-B2. Network + volume access required.
- **Files touched:** `media-worker/init_models.sh`, `eval/run_hd_ab.py`,
  `profile.local-8gb.env`, `profile.big-gpu.env` (placeholder substitution only);
  `smolvlm-models` volume contents (additive only).
- **Do-not-modify:** existing SmolVLM2 files in the volume; the retained HD artifact;
  any logic (this task substitutes recorded strings only).
- **Acceptance test:** Re-running `init_models.sh` with `QWEN3VL_FETCH=1` is a no-op
  (files present, checksums match); with a deliberately wrong pin it re-downloads/fails
  per the existing helper semantics; `sha256sum` of both volume files equals the pinned
  values. (SPEC §3.3.)
- **Spec refs:** SPEC §3.2, §3.3, §4.2 (disk).

## QV-C2 — Off-port smoke test (QV-1 acceptance)

- **Objective:** Start llama-server manually inside media-worker on port 8093 with the
  Qwen pair (`-ngl 999 --ctx-size 4096 --parallel 2`, otherwise production flags per
  SPEC §3.4); send the exact production payload (production `VISUAL_PROMPT`, production
  sampling, `max_tokens 256`) for (a) one content-bearing frozen frame and (b) one
  frame hand-adjudicated `NO_CONTENT`-eligible. Record both raw outputs.
- **Inputs:** QV-C1 artifacts; frozen frames under `eval/groundtruth/frames/`;
  `hand_set.json` to select the two frames (any content-bearing entry with key_facts;
  any entry whose recorded correct behavior is abstention); SPEC §3.4, §4.4, AC-5.
- **Outputs:** A smoke note (frame ids, raw outputs, load log tail) saved under
  `eval/smoke/`. If load fails or output is gibberish → execute SPEC §4.4 row 1
  (local conversion via HD-1 venv) as a follow-on instance of this same task, then
  re-run.
- **Dependencies:** QV-C1.
- **Files touched:** `eval/smoke/` (new note file only). No repo code.
- **Do-not-modify:** production llama-server on port 8081; anything under
  `eval/groundtruth/`; no ingest may run concurrently (SPEC I-QV8).
- **Acceptance test:** SPEC AC-5 verbatim: model loads on the pinned binary; frame (a)
  yields a coherent description; frame (b) yields output matching `NO_CONTENT_RE` — or,
  if not, the literal phrasing is recorded and flagged for the §4.4 output-mapping
  decision **before** QV-D1 runs.
- **Spec refs:** SPEC §3.4, §4.4, AC-5, I-QV5, I-QV8.

## QV-D1 — **GATE**: run the QV-2 matrix and verdict

- **Objective:** Inside media-worker, run
  `run_hd_ab.py --models base,qwen3vl --arms prod_prompt,qwen_sampling --out /eval/runs/qv --samples 3`
  (14 frozen frames selected by the existing `select_frames`), then
  `rescore_hd2.py --dir /eval/runs/qv`. Capture llama-server logs for the
  overflow/truncation check. Apply SPEC §5.2 mechanically.
- **Inputs:** QV-B2 harness, QV-C1 artifacts, QV-C2 smoke pass (incl. any recorded
  output-mapping decision); SPEC §5.2.
- **Outputs:** `/eval/runs/qv/raw_results.json`, `/eval/runs/qv/hd2_summary_v2.json`,
  server-log excerpt, and a one-line PASS/REJECT determination per cell.
- **Dependencies:** QV-B2, QV-C1, QV-C2.
- **Files touched:** `/eval/runs/qv/**` (new) only.
- **Do-not-modify:** `/eval/runs/hd/**` (I-QV3 — verify nothing wrote there);
  `eval/groundtruth/**`; harness code (if the harness errors, fix goes back through
  QV-B2's acceptance, not ad-hoc edits mid-run); thresholds (pre-committed, I-QV4).
- **Acceptance test:** Both output files exist under `/eval/runs/qv/`; `/eval/runs/hd/`
  mtimes unchanged; the verdict JSON contains, for each Qwen cell, the four SPEC §5.2
  conditions each individually reported; a cell PASSES only if all four hold. REJECT is
  a successful completion of this task (the branch just changes: → QV-F1 directly).
- **Spec refs:** SPEC §3.5, §3.6, §5.2, I-QV2, I-QV3, I-QV4, I-QV9, §4.4.

---

*QV-E1..E4 execute only if QV-D1 recorded a PASS for at least one Qwen cell (SPEC §4.1).*

## QV-E1 — Compose the blessed env block

- **Objective:** Write the exact activation env block (SPEC §3.2) into the deployment
  profile(s) chosen from the QV-D1 winning arm: model file, mmproj file,
  `SMOLVLM_VISION_ARCH=qwen3vl`, plus sampling overrides **only if** `qwen_sampling`
  was the winning arm. Do not flip production yet — commit the block commented-out with
  a `# QV activation — enable per QV-E2..E3` marker.
- **Inputs:** QV-D1 verdict (which arm won); SPEC §3.2.
- **Outputs:** Commented activation blocks in `profile.local-8gb.env` and
  `profile.big-gpu.env`.
- **Dependencies:** QV-D1 PASS.
- **Files touched:** `profile.local-8gb.env`, `profile.big-gpu.env`.
- **Do-not-modify:** existing active lines; compose files.
- **Acceptance test:** Block matches SPEC §3.2's blessed-combination rule exactly (all
  three core vars present together; sampling vars present iff qwen_sampling won);
  `docker compose config` unchanged while the block is commented.
- **Spec refs:** SPEC §3.2, I-QV2.

## QV-E2 — VRAM gate (QV-4)

- **Objective:** With the QV-E1 block enabled in the running environment, run one
  `visual:true` ingest of a short video while sampling `nvidia-smi` at ≥1 Hz to a log;
  verify SPEC AC-6's four conditions; then leave env enabled for QV-E3.
- **Inputs:** QV-E1 block; SPEC §4.2, AC-6; VP-CFG3 fallback semantics (unchanged).
- **Outputs:** VRAM timeline log + peak/headroom/baseline numbers recorded for QV-F1.
- **Dependencies:** QV-E1.
- **Files touched:** none in repo (log to scratch; numbers into QV-F1 record).
- **Do-not-modify:** VP-CFG3 fallback code; Gemma service config.
- **Acceptance test:** SPEC AC-6 verbatim (peak delta ≤ 3.19 GiB; headroom never
  < 300 MiB; Gemma healthcheck green throughout; return to ~4.2 GiB baseline). Any
  violation ⇒ disable the env block (rollback, SPEC §4.3) and record a blocking finding.
- **Spec refs:** SPEC §4.2, §4.3, AC-6.

## QV-E3 — Production parity (QV-5)

- **Objective:** Under the enabled block, re-ingest `oe2zjRb51F0` (production frame-dir
  overwrite sanctioned, SPEC §4.5); verify all six AC-7 conditions, including a
  `/reinspect` call and one end-to-end goclaw answer rendering a captioned frame.
- **Inputs:** QV-E2 pass; SmolVLM2's recorded `frames_with_content` for this video (from
  the prior run's ingest record); the three known-bad frame classes and their recorded
  confabulations (`hand_set.json` `must_not_claim` for the oe2zjRb51F0 entries);
  SPEC AC-7.
- **Outputs:** Parity numbers + oracle-check results recorded for QV-F1.
- **Dependencies:** QV-E2.
- **Files touched:** none in repo (production data changes only, per §4.5).
- **Do-not-modify:** `eval/groundtruth/**` (the frozen copies are the point);
  any other video's data.
- **Acceptance test:** SPEC AC-7 verbatim; on any failure, execute rollback (SPEC §4.3)
  and record REJECT-at-parity for QV-F1 — the QV-D1 PASS does not override a parity
  failure.
- **Spec refs:** SPEC §4.5, §4.3, AC-7, I-QV7.

## QV-E4 — Rollback drill

- **Objective:** Disable the QV-E1 block (re-comment), restart media-worker, run one
  `visual:true` ingest; confirm SmolVLM2 behavior and provenance return exactly. Then
  re-enable iff QV-E3 passed and adoption is the QV-F1 outcome.
- **Inputs:** SPEC §4.3, AC-8.
- **Outputs:** Drill result recorded for QV-F1.
- **Dependencies:** QV-E3 (run the drill regardless of its outcome).
- **Files touched:** `profile.*.env` (comment toggling only).
- **Do-not-modify:** everything else.
- **Acceptance test:** SPEC AC-8 verbatim: emitted `model` field is the SmolVLM2 stem;
  no rebuild or re-download occurred (volume untouched, image id unchanged).
- **Spec refs:** SPEC §4.3, I-QV6, AC-8.

## QV-F1 — Decision record + cross-links (QV-6)

- **Objective:** Write `QV-decision-record-<date>.md` per SPEC §4.6: adopt/reject with
  the QV-D1 numbers table (all cells), winning arm, VRAM/parity/drill results (if
  reached), the blessed env block or rejection rationale, rollback procedure verbatim,
  and the §4.4 findings that fired (e.g. output-mapping). Update the status header of
  `qwen3vl-adaptation-implementation.md` and add the ladder cross-link note referenced
  from `smolvlm2-visual-accuracy-SPEC.md`'s ladder section; on REJECT, state that the
  HD-D8 fallback (VA-6 geometry promotion) resumes as the active track.
- **Inputs:** All prior task outputs; `HD-decision-record-2026-07-23.md` as the format
  template.
- **Outputs:** The decision record; two cross-link edits.
- **Dependencies:** QV-D1 (REJECT path) or QV-E4 (PASS path).
- **Files touched:** new `QV-decision-record-<date>.md`;
  `qwen3vl-adaptation-implementation.md` (status header only);
  `smolvlm2-visual-accuracy-SPEC.md` (ladder note only).
- **Do-not-modify:** `HD-decision-record-2026-07-23.md`; any numbers (transcribe, never
  recompute or round differently than the JSON outputs).
- **Acceptance test:** SPEC AC-9: record contains every §4.6 element; every number in it
  is grep-able in `/eval/runs/qv/hd2_summary_v2.json` or the QV-E logs; reversibility
  statement is "unset env".
- **Spec refs:** SPEC §4.6, AC-9.
