# HD Decision Record — 2026-07-23

Executes HD-6 (`smolvlm2-hallucination-defense-BACKLOG.md`). Closes HD-2's gate with a
**REJECT** verdict, backed by two independent lines of evidence, and records the
methodology failure that nearly produced a false accept.

## Verdict: REJECT the model swap. No production change.

`NANI-Nithin/SmolVLM-Hallucination-Defense-Merged` does **not** transfer to our domain.
Neither does prompting, on either checkpoint. **Current production (base model, unmodified
`VISUAL_PROMPT`) outperforms every tested alternative** — it is not merely acceptable, it is
the best-scoring configuration in the entire matrix.

| Cell | Yield | Broad confab rate (n=42) | Broad confab rate (bad4, n=12) |
|---|---|---|---|
| **base / production prompt (current prod)** | 26% | **16.7%** | 0% |
| defense / production prompt | 88% | 45.2% (2.7×) | 50% |
| base / user-role abstention (VA-8's rejected prompt) | 100% | 50.0% (3.0×) | 75% |
| base / system-role abstention | 100% | 50.0% (3.0×) | 75% |
| defense / user-role abstention | 100% | 50.0% (3.0×) | 75% |
| defense / system-role abstention | 100% | 52.4% (3.1×) | 75% |

Full data: `eval/runs/hd/raw_results.json` (252 samples, 2 models × 3 prompt arms × 14
frames × 3 samples), `eval/runs/hd/hd2_summary_v2_broad.json` (scored summary + verdict).

## The mechanism, measured

Every intervention tested — the defense fine-tune, user-role abstention, system-role
abstention — raises **yield** (how often the model answers instead of saying
`NO_CONTENT`) toward 100%. None of them raise **accuracy**. The model's own baseline
tendency to abstain on hard frames (`NO_CONTENT` 74% of the time under the plain
production prompt, unprompted) is doing real protective work; every tested lever
destroys that margin and fills it with a fresh invented claim each time. This
independently reconfirms VA-8's original rejection (SPEC
`smolvlm2-visual-accuracy-SPEC.md` §6/§7) — now on **two separate model checkpoints**,
not one — and extends it: **the fine-tune has the identical failure mode as prompting.**
Neither raises the model's ability to tell "I can read this" from "I'm guessing"; both
just make it more willing to guess out loud.

## The methodology failure this record exists to name

The first-pass scorer (`must_not_claim` phrase-matching, `eval/run_hd_ab.py`'s original
scoring) returned `base/prod_prompt: 0% confabulation` and, via a division-by-zero guard,
every candidate showing `passes_HD_D7: false` with a **null** reduction — a result that
*looked* like a clean, boring "nothing changed" outcome. It was not. Reading the raw
generated text directly (`eval/runs/hd/raw_results.json`) showed the defense model
inventing a **different, elaborate, specific wrong claim on nearly every sample** —
fabricated data structures ("hashmap, linkedlist, queue, stack") over a `kubectl scale`
terminal, a fabricated JavaScript/REST API scenario and separately a fabricated Python
project over the same illegible IDE frame, a fabricated "Basics of Web Development" slide
over a DaemonSet YAML — **none of which matched the one specific phrase each frame had
historically produced**, so the phrase-matcher scored all of it clean.

**The fix (`eval/rescore_hd2.py`, applied post-hoc to the same saved text, no new model
calls needed):** two additional deterministic signals — `over_generated` (substantive
output on a frame hand-adjudicated illegible; correct behavior there is abstention, so any
confident content is presumptively fabricated) and `zero_coverage_confab` (substantive
output on a legible frame that matches **none** of its recorded real facts — confident
talk with zero grounding). Both are still fully deterministic and reproducible — no LLM
judge — they just stop assuming a model's *only* failure mode is repeating a
previously-observed lie.

**Consequence for future gates:** any `must_not_claim`-style exact-phrase scorer against a
model that confabulates *differently* each sample will systematically **under-count**
confabulation and bias toward false accepts. `eval/score.py` (the VA harness's general
scorer) has the same structural blind spot and should get the same `over_generated` /
`zero_coverage_confab` treatment before it's trusted for any future model-swap or
prompt-swap gate, not just this one. Flagged for VA-4 as a carry-forward improvement.

## What was NOT wrong

- **HD-1's conversion work stands.** Vision-tower tensor comparison (437/437 identical,
  BF16-rounding only), the GGUF conversion at the exact matching llama.cpp commit
  (`86a9c79f866799eb0e7e89c03578ccfbcc5d808e`), and the resulting artifact (1,112,600,288
  bytes vs production's 1,112,602,656 — a 2,368-byte metadata-only difference) were all
  verified correct. The HD GGUF is retained in the `smolvlm-models` volume
  (`SmolVLM2-2.2B-HD-Q4_K_M.gguf`) as a working, provenance-clean artifact — reusable
  without re-conversion if this question is ever revisited (e.g., against a future
  fine-tune actually trained on our domain).
- **The candidate's own claimed numbers (93.75%→21.88%) were never disputed on their own
  terms** — they're plausible for their actual eval (COCO photos, named-absent-object
  denial). The SPEC flagged this domain-transfer risk explicitly (§0, "why the transfer is
  plausible but unproven") and HD-2 existed precisely to test it rather than trust it. It
  did not survive contact with our domain.

## What happens next (HD-D8 fallback, pre-committed)

**Promote VA-6 (geometry).** It is the one lever never yet tested end-to-end against
production traffic — it addresses the *information* deficit (illegible glyphs) rather
than the *behavioral* deficit (willingness to guess) that both the model swap and every
prompt variant failed to fix. VA-6/VA-7 are already implemented and inert in production
(`media-worker/server.py`, `docker-compose.yml`); promoting means flipping
`SMOLVLM_FRAME_WIDTH=1152 SMOLVLM_FRAME_HEIGHT=768 SMOLVLM_FRAME_PAD=0
SMOLVLM_SOURCE_MAX_HEIGHT=1080` and re-running this same HD-2 matrix (with the corrected
broad scorer from the start) against the new geometry as the next gate.

**Reproduce-the-recipe fine-tune (VA-D15/VA-I8's last-resort branch) is not entered.**
Nothing in this record earns it — a domain-mismatched community fine-tune failing is not
evidence that a domain-matched fine-tune would fail, but VA-6 is untested and far cheaper,
and the ladder's ordering (cheap-and-untested before expensive-and-unproven) still holds.

## Reversibility

Nothing in production changed. `server.py` still hardcodes the base model filenames — no
`SMOLVLM_MODEL_FILE` env-selection was ever built (HD-3, gated on an adopt verdict that
never came). The HD GGUF sits inert in the volume, referenced by nothing. This record
**is** the rollback: there is nothing to roll back.
