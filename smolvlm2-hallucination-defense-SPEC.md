# Document 1 — Executable Specification: SmolVLM2 Hallucination-Defense Model Swap (HD)

> **Extends** `smolvlm2-visual-accuracy-SPEC.md` (VA). This spec operationalises the VA
> ladder's **lever 6 (off-the-shelf model swap)** for the *vision* stage, which the VA crux
> legitimately opened: lever 2 (prompting) was tested and **rejected twice** — user-role
> abstention prompts (2026-07-23, 6 samples, fabrications persisted) and system-role prompts
> (same day, 4 samples, fabrications got *more* elaborate). The candidate is
> **`NANI-Nithin/SmolVLM-Hallucination-Defense-Merged`** — a QLoRA anti-sycophancy fine-tune
> of **our exact production base** (`HuggingFaceTB/SmolVLM2-2.2B-Instruct`), weights merged,
> Apache-2.0.
>
> **Governance note (VA-D15/VA-I8).** Those invariants gate *us training* a model; adopting a
> pre-trained third-party artifact is the **swap rung**, not the fine-tune rung. The same
> evidence bar still applies: this spec adopts **nothing without passing our own frozen eval**.
>
> **Companion backlog:** `smolvlm2-hallucination-defense-BACKLOG.md`.

---

## 0. The candidate, verified — and why it is a hypothesis, not a fix

**Verified from the HF repo + API (2026-07-23):**

| Fact | Value | Consequence |
|---|---|---|
| Base model | `HuggingFaceTB/SmolVLM2-2.2B-Instruct` — **identical to production** | Architecturally drop-in: same tensor shapes, same param count (~2.25B; BF16 4.5 GB ⇒ 2 B/param ✓) |
| Architecture | `SmolVLMForConditionalGeneration` | Same llama.cpp serving path once converted |
| Method | QLoRA r=32/α=64, ~100 examples (50% real / 50% "phantom-object" traps), 10 epochs, RTX 4060; **weights merged** (no adapter at runtime) | No inference-time complexity added |
| Format | **safetensors BF16 only (~4.5 GB). No GGUF, no mmproj.** | **Conversion is mandatory** (§3) — our pipeline serves GGUF Q4_K_M + mmproj via llama.cpp |
| Claimed result | hallucination 93.75% → **21.88%**, "vision utility" 96.88% retained | Large claimed effect — but see the credibility row |
| Eval basis | **32 images / 64 probes, COCO Val 2017** ("describe the toaster" when absent) | n is tiny and the domain is wrong (photos + leading questions, not screencasts + open description). Wilson 95% CIs: 21.88% ≈ **[9%, 39%]**; 93.75% ≈ **[80%, 98%]** |
| Provenance | Created 2026-02-05, **3 downloads/month, 1 like**, unknown author | Community one-off; nobody has run this at any scale |
| Extra file | `chat_template.jinja` in repo | Template drift vs base is possible — conversion must verify (§3) |

**Why the transfer is plausible but unproven.** The author's key finding matches ours
independently: the failure is **sycophancy from instruction-tuning, not vision failure**
(their probe: 96.88% vision retained; our probe: Gemini reads the same 448px pixels
SmolVLM2 confabulates on). And their negative result matches ours: *"prompting alone
achieved only ~50% error reduction"* — we measured prompting reliability at effectively
zero on our frames. But their training distribution is **denying a named absent object in
a photo**; our defect is **unprompted elaborate confabulation over illegible screencast
text**. Related mechanism, different distribution, plus a Q4_K_M quantization step
(typical 3–5% OCR-task cost) their numbers never saw. **Whether the defense survives (a)
domain shift and (b) quantization is exactly what the HD-2 gate measures — on our frozen
eval, which already exists** (`eval/groundtruth/`, `hand_set.json`, `score.py`, the 4
confirmed confabulation frames).

---

## 1. Objective

Adopt the hallucination-defense weights as the visual-pass model **iff** they materially cut
confabulation on our frozen screencast eval without collapsing description richness or frame
yield — with the swap **inert-by-default, env-switchable, and rollback-in-seconds** (both
model pairs resident in the volume). Simultaneously answer, empirically: **does a
system/abstention prompt work *better* on the defense model than it did on base?** (The FT
plausibly *creates* the abstention affordance a prompt can invoke — base had none, which is
why VA-8 failed. Prior: modest gain possible; measured, not assumed.)

**Success condition:** a scored before/after on identical frozen frames + a dated
adopt/reject decision; if adopted, production ingest shows confabulation gone on the known-bad
frame classes with `frames_with_content` inside a sane band.

---

## 2. Design decisions

| ID | Decision | Rationale / rejected alternative |
|---|---|---|
| **HD-D1** | **Convert to GGUF Q4_K_M and serve via the existing llama.cpp path.** | VRAM arithmetic (§4): BF16 via transformers needs ≥4.5 GiB weights vs **4,025 MiB free** beside resident Gemma (8,188 − 4,163 measured) — does not fit, and would add a second serving stack. *Rejected:* transformers/torch serving. |
| **HD-D2** | **Convert with the exact llama.cpp tree the serving binary was built from (`86a9c79`).** | The Dockerfile clones llama.cpp `--depth 1` **unpinned** (latent defect, found 2026-07-23 — same class VA-1 fixed for weights). GGUF written by a mismatched tree risks silent format/template skew against the `86a9c79` server. |
| **HD-D3** | **Try to reuse the production mmproj.** QLoRA target modules are typically LM-side; if the vision-tower tensors hash-identical to base, the existing `mmproj-…-f16.gguf` is provably valid. | Halves new-artifact size and removes one conversion risk. Verify by tensor comparison, never assume; if they differ, convert a fresh mmproj. |
| **HD-D4** | **Both model pairs live in the volume under distinct filenames; selection via new env `SMOLVLM_MODEL_FILE`/`SMOLVLM_MMPROJ_FILE` with inert defaults** (current names). | VA-I4 discipline: merge changes nothing until env flips. Rollback = env revert, zero re-download. `init_models.sh` needs **no change** (it only fetches its two hardcoded names; new names don't collide). |
| **HD-D5** | **Refusal text is not citable content.** New opt-in filter (`SMOLVLM_REFUSAL_FILTER=1`, default **off**): output matching a conservative refusal pattern ("I do not see…", "not legible", "cannot read…") is counted as new `frames_abstained` and **not persisted/indexed**. `NO_CONTENT` semantics untouched. | The defense model's trained refusal phrasing does **not** match `NO_CONTENT_RE`, so without this, honest abstentions would be indexed into `retrieval.db` as citable "descriptions" — a new pollution path replacing the old one. High detection-difficulty; designed for up front. |
| **HD-D6** | **Gate on our frozen eval, not the author's.** HD-2 runs {base, defense} × {current prompt, abstention user-prompt, abstention system-prompt} on the 4 confirmed-confabulation frames + ≥10 `hand_set` frames, ≥3 samples/cell, deterministic `must_not_claim`/`key_facts` scoring. | n=32 COCO probes with a [9%,39%] CI on the wrong domain cannot green-light a production model. Our instrument already exists and is byte-reproducible. |
| **HD-D7** | **Adoption threshold set before results:** ≥50% relative reduction in confabulated samples on the bad-4 **and** no >20% drop in key-fact coverage on legible `large_label`/`text_dense` frames **and** over-refusal check (frames yielding a description on ≥1 of 3 samples doesn't fall below half of base's yield). | The known inverse failure of anti-sycophancy tuning is **over-refusal**; for us that silently guts `frames_with_content`. Symmetric gate or the cure is worse than the disease. |
| **HD-D8** | **Fallbacks are pre-committed:** gate fails on transfer → promote **VA-6 geometry** (built, inert) and optionally re-gate defense × native geometry; gate fails only on richness → try defense × abstention-prompt arm; both fail → the **reproduce-the-recipe rival** (QLoRA on ~100 *screencast* examples from our own hand_set/oracle labels — we own the same GPU class the author used) becomes the recorded next candidate, subject to VA-I8. | No dead ends; every exit is a named branch. |

---

## 3. Conversion & integration (implementer parameters)

1. **Acquire:** `huggingface-cli download NANI-Nithin/SmolVLM-Hallucination-Defense-Merged`
   (~4.5 GB → host HF cache; disk has 69 GB free — fine).
2. **Toolchain:** check out llama.cpp at **`86a9c79`** (matches `llama-server --version` in the
   running image), `pip install -r requirements` for `convert_hf_to_gguf.py` (gguf-py). *Exact
   mmproj conversion flag verified at execution against that tree's multimodal docs — flag names
   have churned across llama.cpp versions; do not trust memory.*
3. **Vision-tower check (HD-D3):** compare vision-encoder tensor hashes base-vs-defense from the
   two safetensors. Identical ⇒ reuse production mmproj; else convert fresh mmproj (f16).
4. **Convert LM:** HF → f16 GGUF → `llama-quantize … Q4_K_M`. Expected size ≈ production LM GGUF
   (**1,112,602,656 B**) ± a few MB — a large deviation is itself a failure signal.
5. **Template check:** repo ships `chat_template.jinja`; confirm the converted GGUF's embedded
   template produces sane output for the exact production payload shape (`_describe_frame`'s
   OpenAI-compat request) — one smoke call.
6. **Install:** copy into `smolvlm-models` volume as `SmolVLM2-2.2B-HD-Q4_K_M.gguf`
   (+ `mmproj-…-HD-f16.gguf` if needed); record **SHA256 of our converted artifacts** in `.env`
   (`SMOLVLM_SHA_MODEL_HD`, …) — conversion is not byte-reproducible across toolchains, so the
   pin is on *our* artifact, VA-1 style.
7. **server.py:** `SMOLVLM_MODEL_FILE`/`SMOLVLM_MMPROJ_FILE` env (defaults = current names,
   inert); `SMOLVLM_REFUSAL_FILTER` + `frames_abstained` counter (default off, HD-D5);
   `smolvlm_gguf_present()` honours the configured names.

---

## 4. VRAM / RAM / disk simulation (measured anchors, 2026-07-23)

**Anchors:** GPU 8,188 MiB total; **4,163 MiB used at idle** (Gemma resident) ⇒ ~4,025 MiB free.
Measured visual-pass peak this week (base model, full offload, `parallel=2`): **7,472 MiB**
(Δ ≈ 3.19 GiB). Host RAM 15 Gi (9.8 Gi available). Disk 69 GB free.

| Scenario | VRAM | Verdict |
|---|---|---|
| **Defense as Q4_K_M GGUF (HD-D1)** — same arch, same quant, same ctx 4096, same `-ngl 999` | Weights 1.04 GiB + mmproj 0.81 GiB + KV ~0.3–0.7 GiB + CUDA ctx ~0.3 GiB ⇒ **identical envelope to today**: expected peak ≈ 7.4–7.5 GiB total, ~0.7 GiB headroom | ✅ VRAM-neutral **by construction** (same tensor shapes); HD-4 re-measures rather than assumes (VP-AC2 thresholds: stop <300 MiB headroom → `SMOLVLM_MMPROJ_CPU=1`) |
| BF16 via transformers, GPU | ≥4.5 GiB weights + activations vs 4,025 MiB free | ❌ does not fit beside Gemma; rejected (HD-D1) |
| BF16 via transformers, CPU | 0 VRAM but ~5+ GiB RAM resident and ~10–30× slower/frame | ❌ regresses the entire VPS speedup project |

**System RAM:** conversion transiently loads BF16 (~4.5 GB) + write buffers ⇒ budget **~6–9 GB
peak**; 9.8 Gi available ✅ (use `--use-temp-file` if tight). Runtime RAM unchanged (llama.cpp
mmaps the 1.9 GiB file set).

**Disk:** +4.5 GB HF cache (deletable after conversion) + ~1.1 GB new LM GGUF (+0.87 GB mmproj
only if vision tower differs). Volume grows ~1.9 GiB → ~3.0–3.8 GiB holding **both** pairs for
instant rollback. 69 GB free ✅.

---

## 5. Invariants

- **HD-I1 — Inert default.** Merging HD changes nothing until `SMOLVLM_MODEL_FILE` is flipped.
- **HD-I2 — One variable per arm.** HD-2 varies model *or* prompt *or* geometry, never two
  (inherits VA-I3); sampling constants (`SMOLVLM_SAMPLING`) held fixed.
- **HD-I3 — Frozen instrument.** HD-2 scores against the already-committed `eval/groundtruth/`;
  no ground-truth edits in response to results (VA-I2).
- **HD-I4 — Artifact provenance.** Converted GGUFs are SHA-pinned before any scored run; the
  llama.cpp conversion ref is recorded (`86a9c79`).
- **HD-I5 — Refusal ≠ NO_CONTENT ≠ description.** Three distinct outcomes, three counters
  (`frames_with_content` / `frames_no_content` / `frames_abstained`); no silent merging.

---

## 6. Risks (earliest failure signal · response)

| Risk | Earliest signal · when visible · response |
|---|---|
| **Defense doesn't transfer** to screencast confabulation | HD-2 bad-4 arm shows <50% reduction · first gated run (~1 h) · reject swap, promote VA-6 geometry, record; optionally re-gate defense × native geometry |
| **Over-refusal** guts frame yield | HD-2 yield check: describable-frame yield < ½ of base · same run · reject or ship only with abstention-prompt arm if that arm passes; fallback per HD-D8 |
| **Quantization erases the FT delta** | HD-2 run on the *quantized* artifact is the measurement (never gate on BF16 behaviour) · same run · try Q8_0 LM variant (fits: +~1 GiB still inside envelope — verify in HD-4) before rejecting |
| **Template/format skew** from conversion | Gibberish or degraded output on the §3.5 smoke call · minutes · re-convert with corrected template flags; HD-D2 pin limits the search space |
| **Refusal text pollutes retrieval.db** | Grep of new visual chunks for refusal phrases post-HD-5 · first ingest · enable/extend `SMOLVLM_REFUSAL_FILTER` (HD-D5) |
| **Author's numbers are noise** (n=32, wrong domain) | Not a risk we carry: HD-2 is the evidence; the author's numbers only justified spending the afternoon |
| **Better system prompt still doesn't help** even on FT model | The system-prompt arms of HD-2 underperform plain defense · same run · ship defense with production `VISUAL_PROMPT` unchanged; question closed with data |

---

## 7. Acceptance criteria

- [ ] **HD-AC1 — Artifacts pinned.** Converted GGUF(s) in the volume under HD names; SHA256s in
      `.env`; conversion ref recorded; §3.5 smoke call returns a coherent description.
- [ ] **HD-AC2 — Gate run.** Full HD-2 matrix scored (deterministic axes byte-reproducible);
      per-arm table in `eval/runs/hd/` + summary in `eval/scoreboard.md`.
- [ ] **HD-AC3 — Verdict recorded** against the pre-committed HD-D7 thresholds: adopt / reject /
      adopt-with-prompt, dated, with the numbers.
- [ ] **HD-AC4 — VRAM gate.** If adopted: VP-AC2-style measurement with the defense model —
      peak, headroom ≥300 MiB, Gemma healthcheck green, return to baseline.
- [ ] **HD-AC5 — Production parity.** One re-ingest of `oe2zjRb51F0` (ground truth is frozen;
      overwrite hazard acknowledged): the `[06:19]`/`[11:14]`/`[30:11]` frame classes produce no
      invented projects/languages/interfaces (oracle-checked); `frames_with_content` ≥ half of
      the base-model run; refusal phrases absent from indexed chunks.
- [ ] **HD-AC6 — Reversibility demonstrated.** Env flip back to base + one `/reinspect` call
      works without rebuild or re-download.

---

## 8. Open questions

1. **Does the anti-sycophancy behaviour survive Q4_K_M?** — HD-2/HD-AC2 answers; Q8_0 is the
   documented retry (fits the envelope, verified in HD-4).
2. **Does a system prompt now compound with the FT?** — the user's question; answered as an HD-2
   arm, not by argument.
3. **If the gate fails, is the reproduce-the-recipe rival worth it?** — only then; it re-enters
   through VA-I8 with this spec's HD-2 data as its justification.
