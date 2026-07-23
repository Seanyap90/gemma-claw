# Document 2 — Backlog: SmolVLM2 Hallucination-Defense Model Swap (HD)

> Companion to `smolvlm2-hallucination-defense-SPEC.md`. Task IDs cite spec IDs (HD-D*, HD-I*,
> HD-AC*, and inherited VA-*/VP-*). No code in this document.
>
> **Ordering is load-bearing.** HD-1…HD-2 are acquisition + measurement — offline, `eval/`-only
> once artifacts exist, zero production blast radius. **HD-3…HD-5 are gated on HD-2's verdict
> (HD-AC3). Do not integrate a model that has not passed its gate.** HD-6 closes the loop either
> way.

---

## Phase 0 — Acquire, convert, pin

### HD-1 — Convert the defense weights to servable, pinned artifacts *(✅ DONE 2026-07-23)*

**Objective.** Turn the safetensors-only HF repo into GGUF artifacts servable by the existing
`smolvlm_server()` path, with VA-1-grade provenance. Satisfies HD-AC1, HD-D1/D2/D3, HD-I4.

**Files.** New artifacts in the `smolvlm-models` volume (`SmolVLM2-2.2B-HD-Q4_K_M.gguf`,
plus `mmproj-SmolVLM2-2.2B-HD-f16.gguf` only if needed); `.env` (+`SMOLVLM_SHA_MODEL_HD`,
`+SMOLVLM_SHA_MMPROJ_HD` if applicable); conversion notes appended to `eval/README.md`.
No source changes.

**Dependencies.** None. Disk/RAM verified: 69 GB free disk, 9.8 Gi available RAM vs ~6–9 GB
conversion peak (SPEC §4).

**Acceptance.**
- HF download of `NANI-Nithin/SmolVLM-Hallucination-Defense-Merged` completes; base
  `HuggingFaceTB/SmolVLM2-2.2B-Instruct` safetensors also present (needed for the tensor diff).
- **Vision-tower verdict recorded (HD-D3):** hashes of vision-encoder tensors base-vs-defense
  compared; identical ⇒ production mmproj reused (note it); different ⇒ fresh mmproj converted.
- LM converted f16 → **Q4_K_M** using llama.cpp checked out at **`86a9c79`** (the serving
  binary's ref — `llama-server --version` confirms; the Dockerfile's unpinned `--depth 1` clone
  is the reason this must be explicit, HD-D2). Exact mmproj/conversion flags verified against
  that tree's docs at execution time, not from memory.
- Converted LM GGUF size within a few MB of the production LM GGUF (**1,112,602,656 B**);
  large deviation = stop and investigate.
- SHA256 of every new artifact recorded in `.env` **before** any scored run.
- **Smoke call (§3.5):** `llama-server` launched manually with the HD files answers the exact
  production `_describe_frame` payload with a coherent description (no gibberish/template
  breakage), on an off-port (8091-style), stack undisturbed.

**Rollback.** Delete the HD files from the volume; nothing references them yet.

**Result.** All criteria met. Vision tower: 437/437 tensors identical (max diff 0.0032,
BF16-rounding only) → production mmproj reused, no separate HD mmproj built. LM converted at
llama.cpp `86a9c79f866799eb0e7e89c03578ccfbcc5d808e` (full clone, checked out exact commit —
the Dockerfile's `--depth 1` clone made this explicit-pin step necessary). Converted size
1,112,600,288 B vs production's 1,112,602,656 B — 2,368-byte (metadata-only) difference, far
inside "a few MB". SHA256 `1a87d25d18…ceefca6` recorded in `.env` before HD-2 ran. Smoke test:
coherent `NO_CONTENT` response, no gibberish. Artifact retained in the volume
(`SmolVLM2-2.2B-HD-Q4_K_M.gguf`) as a clean, reusable reference even after HD-2's reject.

---

## Phase 1 — Measure before integrating (the gate)

### HD-2 — **GATE:** base-vs-defense A/B on the frozen eval (+ the system-prompt question) *(✅ EXECUTED 2026-07-23 — REJECT)*

**Objective.** Decide adoption with our own instrument, and answer empirically whether an
abstention/system prompt works *better on the defense model* than it did on base (it created
the affordance prompting lacked — plausible, unproven). Satisfies HD-AC2/AC3, HD-D6/D7, HD-I2/I3.

**Files.** New: `eval/run_hd_ab.py` (drives an off-port llama-server per arm, same request shape
as production); results under `eval/runs/hd/` (gitignored); verdict appended to
`eval/scoreboard.md` (committed).

**Dependencies.** HD-1. Stack may stay up; test server binds an internal off-port only.

**Acceptance.**
- **Matrix:** {base Q4_K_M, defense Q4_K_M} × {production `VISUAL_PROMPT`, abstention
  user-prompt (the rejected VA-8 text, reused verbatim for comparability), abstention
  **system-role** prompt} — 6 arms; each over the **4 confirmed-confabulation frames** +
  **≥10 `hand_set.json` frames** spanning both layout classes; **≥3 samples per frame per arm**
  (`SMOLVLM_SAMPLING` constant).
- Scored deterministically against `hand_set.json` `must_not_claim`/`key_facts` (byte-
  reproducible); plus two aggregate checks per arm: **key-fact coverage on legible frames**
  (richness) and **describable-frame yield** (over-refusal detector, HD-D7).
- **Verdict against the pre-committed thresholds (HD-D7):** ≥50% relative reduction in
  confabulated samples on the bad-4 AND coverage drop ≤20% AND yield ≥½ of base. Recorded in
  `eval/scoreboard.md` with the numbers, dated. Possible outcomes: **adopt (plain)** /
  **adopt-with-prompt** (only a prompt arm passes) / **reject** → HD-D8 fallbacks (promote VA-6
  geometry; optionally re-gate defense × native geometry; reproduce-recipe rival last).
- If the failure pattern suggests quantization loss (BF16-vs-Q4 behaviour divergence on spot
  checks), one **Q8_0** retry arm is permitted before a reject verdict (SPEC §6).

**Rollback.** Delete `eval/runs/hd/`. Nothing in production was touched.

**Result: REJECT, unanimous across all 6 candidate cells.** 252 samples run (2 models × 3
prompt arms × 14 frames [4 confirmed-bad + 10 more, both layout classes] × 3 samples). The
**first-pass scorer nearly produced a false accept** — `must_not_claim` phrase-matching
returned `base/prod_prompt: 0% confabulation` (division-by-zero-guarded to `passes: false`
for every candidate, looking like a boring null result) purely because base mostly said
`NO_CONTENT` (74% of the time on hard frames) rather than because it was accurate, while
manually reading the raw generated text showed **both models inventing a different,
elaborate, wrong claim on nearly every substantive sample** — none matching the one
historically-recorded phrase, so the narrow scorer missed all of it. Fixed with
`eval/rescore_hd2.py` (two new deterministic signals — `over_generated` on frames
hand-adjudicated illegible, `zero_coverage_confab` on legible frames matched to zero real
facts — applied post-hoc to the *same* saved text, no new model calls) and the corrected
picture is unambiguous:

| Cell | Yield | Broad confab (n=42) |
|---|---|---|
| **base/prod_prompt (current production)** | 26% | **16.7%** |
| defense/prod_prompt | 88% | 45.2% (2.7×) |
| base or defense × either abstention prompt (4 cells) | 100% | 50.0–52.4% (3.0–3.1×) |

**Current, unmodified production is the best-performing configuration tested.** Every
intervention raises yield toward 100% without raising accuracy — the model's own baseline
abstention rate was doing real protective work that every tested lever destroyed. This also
independently reconfirms VA-8's prompting rejection on a **second** model checkpoint. Full
writeup: `HD-decision-record-2026-07-23.md`. Data: `eval/runs/hd/raw_results.json`,
`hd2_summary_v2_broad.json`. **`eval/score.py` (the VA harness's general scorer) has the
same phrase-match blind spot and should get the same broadening before being trusted for any
future gate — flagged as VA-4 carry-forward, not yet done.**

---

## Phase 2 — Integrate *(gated on HD-2 = adopt)* — ⛔ NOT ENTERED: HD-2 = reject

**HD-3, HD-4, and HD-5 below were never executed — correctly.** Their shared dependency,
"HD-2 verdict = adopt," did not occur. Left in place unmodified as the ready-to-go plan if a
*future*, domain-matched candidate reopens this question (HD-6, HD-D8) — not as work owed now.

### HD-3 — Env-selectable model + refusal accounting

**Objective.** Make the winning configuration reachable from config, inert by default.
Satisfies HD-D4/D5, HD-I1/I5.

**Files.** `media-worker/server.py` (`SMOLVLM_MODEL_FILE`/`SMOLVLM_MMPROJ_FILE` env with
defaults = current filenames; `smolvlm_gguf_present()` honours them; opt-in
`SMOLVLM_REFUSAL_FILTER` + `frames_abstained` counter and non-indexing of refusal-shaped
output; if HD-2 adopted a prompt arm, the prompt lands here too). `docker-compose.yml`
(pass-throughs, inert defaults).

**Dependencies.** HD-2 verdict = adopt (any variant).

**Acceptance.**
- No env set ⇒ behaviour byte-identical to today (base model, no filter) — HD-I1.
- Env set ⇒ HD files served; `/reinspect` and ingest both honour the selection (both go through
  `smolvlm_server()`); return schema gains `frames_abstained` without renaming existing keys
  (VP-IF2-compatible: additive only).
- Refusal filter (when on): refusal-shaped output is counted, logged, **not** persisted as a
  frame chunk and **not** matched into `frames_no_content`; `NO_CONTENT_RE` untouched.
- Unit-style check: the three-way outcome split (description / NO_CONTENT / refusal) on three
  canned strings.

**Rollback.** Unset env; defaults restore current behaviour, no rebuild.

---

### HD-4 — VRAM gate re-run with the defense model

**Objective.** Confirm the "VRAM-neutral by construction" claim by measurement (SPEC §4),
VP-AC2 style. Satisfies HD-AC4.

**Files.** Dated addendum to `M-VPS-acceptance-record-2026-07-22.md` (or a new dated record).

**Dependencies.** HD-3 (env flip on the production compose).

**Acceptance.**
- One `visual:true` ingest with the HD model selected; `nvidia-smi` sampled ≥1 Hz: peak recorded
  (expected ≈ 7.4–7.5 GiB total), **headroom ≥300 MiB**, Gemma healthcheck green throughout,
  post-pass return to ~4.2 GiB baseline.
- If headroom <300 MiB: stop, apply `SMOLVLM_MMPROJ_CPU=1` (VP-CFG3), record. If a Q8_0 LM was
  adopted, this gate is where its +~1 GiB is verified to fit.

**Rollback.** Env-only (VP-CFG2/CFG3), no rebuild.

---

### HD-5 — Production parity + regression

**Objective.** Prove the adopted configuration on the real pipeline end-to-end. Satisfies HD-AC5.

**Files.** None (operational); results into the HD-4 record.

**Dependencies.** HD-3, HD-4. **Note the frame-overwrite hazard** (VA-2 finding): re-ingest
replaces `memory/frames/{id}/`; ground truth is already frozen in `eval/`, so this is accepted —
but do it deliberately, not casually.

**Acceptance.**
- Re-ingest `oe2zjRb51F0` with the HD model. The three confirmed-bad frame classes
  (`[06:19]` invented "Nginx Web Application Controller", `[11:14]` invented Python slide,
  `[30:11]` invented video-call/Keras scene) produce **no invented projects, languages, or
  interfaces** — oracle-checked (Claude read + Gemini cross-check on any disputed frame).
- `frames_with_content` ≥ ½ of the base-model run for the same video (over-refusal band,
  HD-D7); `seq` contiguous; timestamps non-decreasing (VP-AC4).
- No refusal phrasing appears in any indexed visual chunk (grep), whether via filter or model
  behaviour.
- One goclaw chat answer citing a visual chunk renders a correct frame with a grounded caption
  (the VA-9 Part A fix still intact).

**Rollback.** Env back to base + re-ingest; frame dirs replaced atomically (I10), fully
restoring prior state.

---

## Phase 3 — Close the loop

### HD-6 — Decision record + cross-links *(✅ DONE 2026-07-23)*

**Objective.** Leave the next engineer a resolved question. Satisfies HD-AC3/AC6 closure.

**Files.** Dated decision record; one-line cross-references added to
`smolvlm2-visual-accuracy-SPEC.md` (ladder rung 6 status) and `-BACKLOG.md`; `README.md` one
line if the production default changed.

**Dependencies.** HD-5, or HD-2's reject verdict.

**Acceptance.**
- States adopt/reject, the HD-2 numbers, the system-prompt sub-verdict (better/no-better on the
  FT model), and the VRAM measurement.
- **Reversibility demonstrated** (HD-AC6): env flip back to base + one `/reinspect` succeeds,
  logged in the record.
- If rejected: the HD-D8 fallback actually chosen (VA-6 promotion / defense×geometry re-gate /
  reproduce-recipe justification) is named with its next task.

**Rollback.** N/A (documentation).

**Result.** `HD-decision-record-2026-07-23.md` written: **reject**, full numbers table, the
mechanism (yield↑ without accuracy↑, both for the FT and for prompting on either checkpoint),
and the methodology-failure writeup (the near-false-accept from phrase-match scoring, and the
fix). **VRAM measurement (HD-4) was correctly never run** — nothing was adopted, so there was
no configuration to measure; the record states this rather than fabricating a number.
**Reversibility is trivial, not "demonstrated by flip-back"**: HD-3's env-selection code was
never written (gated on an adopt verdict that never came), so `server.py` never pointed at the
HD file in the first place — there is nothing to revert. The HD-D8 fallback named: **promote
VA-6 (geometry)**, next task, not the reproduce-recipe fine-tune (unearned — a domain-mismatched
fine-tune failing doesn't indict a domain-matched one, but VA-6 is untested and far cheaper, so
the ladder's ordering still sends it first).

---

## Dependency graph

```
HD-1 (convert + pin) ──► HD-2 (GATE: A/B on frozen eval, incl. system-prompt arms)
                              │
              ┌───────────────┴────────────────────────────┐
          adopt (plain or with-prompt)                  reject
              │                                            │
   HD-3 (env integration) ─► HD-4 (VRAM gate)              │
              │                                            │
   HD-5 (prod parity + regression)                         │
              └──────────────────┬─────────────────────────┘
                                 ▼
                     HD-6 (decision record + cross-links)
                     [reject path: VA-6 geometry promotion is the
                      pre-committed next lever (HD-D8)]
```

**Critical path to a defensible verdict: HD-1 → HD-2.** Both offline, no production change, no
spend; roughly an afternoon including conversion.
