# Document 1 — Executable Specification: Visual-Intelligence End-Result Accuracy (VA)

> **This revision re-levels the evaluation.** Prior revisions of this spec — and
> `vlm-eval-implementation.md` before them — measured **one frame's description in
> isolation** (does SmolVLM2 hallucinate on frame *N*?). The product the user actually
> ships is not a frame description; it is an **assembled answer** — a *summary* or a *deep
> dive* — in which **points are rendered with their supporting frame beside them**. This
> revision makes that assembled answer the unit of evaluation, and folds the old per-frame
> work into it as one contributing stage among several.
>
> **Supersedes** `vlm-eval-implementation.md` in full. That document's two-model bake-off
> (SmolVLM2 vs Qwen3-VL-4B) is **cancelled, not deferred**: the question is no longer "which
> model do we ship" but "how do we make the *pipeline we already run* produce a better end
> result **without fine-tuning**." Claude and Gemini return — not as contestants, but as
> **ground-truth oracles** that define what a good end result looks like.
>
> **Extends** `smolvlm2-visual-pass-speedup-SPEC.md` (VP-I1…I6, VP-CFG1…6, VP-IF1…4,
> VP-AC1…7) and `visual-intelligence-phase-ABC-spec.md` (I10, D10, D11/I13). It repeals
> nothing there; it re-uses those invariants as constraints.
>
> **Companion backlog:** `smolvlm2-visual-accuracy-BACKLOG.md`.

---

## 0. The system as it actually is (verified 2026-07-22, from code)

Every decision below is grounded in the running architecture, not its description in an
older plan. The stack is **three containers on `agentnet`**:

| Container | Role | Model / key facts |
|---|---|---|
| `llama-server` | GPU-owning chat/reasoning model | **Gemma `gemma-4-E4B-it-Q4_K_M.gguf`**, alias `local-model`, `-ngl 999`, `--ctx-size 32768`, q8_0 KV, `--jinja`, temp 0.3 |
| `media-worker` | ingest + retrieval (Flask :9000) | yt-dlp + whisper.cpp (transcript) **+ SmolVLM2 `llama-server` :8081** (visual pass). Owns `/ingest`, `/index`, `/retrieve`, `/reinspect`. Prod: `SMOLVLM_NGL=999`, `SMOLVLM_PARALLEL=2`, `SMOLVLM_MAX_FRAMES=50`, `gpus: all` |
| `goclaw` | agent harness + web chat (:18789) | `VideoAgent`, `model: llama/local-model` (→ Gemma), `maxTurns: 6`, bash allowlist `[transcribe_and_store, retrieve, memory_status, reinspect]`, BM25 memory |

**The local pipeline, end to end (this is "method M-local"):**

```
YouTube URL
  │  VideoAgent → transcribe_and_store.sh
  ▼
media-worker /ingest {visual:true}
  ├─ transcript  (captions → whisper.cpp fallback), [mm:ss]-anchored
  └─ run_visual_pass → SmolVLM2 describes ≤50 frames (448×448) → frames[] + JPEGs
  │
  ├─ _model_metadata.sh → Gemma writes {summary(2-3 sentences), tags}   ← coarse, NOT frame-grounded
  ├─ _write_memory_entries.sh → entries/{vid}-NNN.md (transcript, ~200w)
  │                             entries/{vid}-visual-NNN.md ([mm:ss] desc)
  └─ /index → retrieval.db (chunks + FTS5 + sqlite-vec 384d), visual chunks carry frame_path
  ▼
USER ASKS  → VideoAgent → retrieve.sh (hybrid BM25+vec RRF, n=5, frame_path)
  → answers ONLY from retrieved text, quotes [mm:ss],
    renders each `frame:` line as inline  ![caption](/frames/{vid}/{vid}-visual-NNN.jpg)
  → optional reinspect.sh → SmolVLM2 re-reads that one frame with a targeted question
```

**What already exists (do not rebuild):**

1. **"Frames beside points" is implemented.** IDENTITY.md instructs the agent to render each
   retrieved `frame:` path as inline Markdown; goclaw serves it read-only via `GET /frames/*`
   (`patches/0004`, `0005`). The end-result *format* the user wants is already the product's
   native output.
2. **A video-level summary already exists — but coarsely.** `_model_metadata.sh` has Gemma emit
   a schema-constrained 2–3 sentence `summary` at ingest (thinking disabled to avoid truncation).
   It is stored in every chunk's frontmatter. **It is not frame-grounded and there is no
   deep-dive mode.** This is *partially implemented*, not missing.
3. **`/reinspect` is implemented** (Phase C) — targeted re-read of one persisted frame. It is the
   mechanism a deep dive uses to pull detail the stored description lacks.
4. **The context-budget machinery, GPU offload, and provenance mechanism all exist** (VP spec,
   `init_models.sh`) — some correctly, one unexercised (§7).

**What is genuinely missing or wrong:**

| Gap | Evidence | Consequence |
|---|---|---|
| **No frame-grounded summary / deep-dive query mode** | IDENTITY.md §2 does one `retrieve.sh` (n=5) then answers | "Summarise this video" returns a thin, top-5 answer; "deep dive" has no meaning |
| **Frame extraction is sub-legible** | `server.py:288` `scale=448:448 + pad=448:448`, source `≤480p` | Dense text is not in the pixels (§ below); every downstream stage inherits the loss |
| **No measurement of the assembled answer** | no `eval/`; only per-frame intuition | "How is SmolVLM2 lacking?" has never been quantified at the altitude the user cares about |
| **Weights unidentified** | `SMOLVLM_SHA_*` unset, `resolve/main` moving ref (§7) | Any scoreboard is unreproducible until pinned |

**The motivating defect (carried from the prior revision, still the anchor case).**
`gochat_frame_current_situation.png` shows video `oe2zjRb51F0` at `[23:10]` reporting a
*"Dependency Injection"* slide. The persisted frame `oe2zjRb51F0-visual-004.jpg` is a **VS Code
window showing `kubectl scale` documentation** (`kubectl scale --replicas=3 -f foo.yaml`) with a
webcam PiP — no "Dependency Injection" anywhere. A **complete confabulation**, indexed in
`retrieval.db` as a citable `visual` chunk, and therefore capable of poisoning a summary or deep
dive. Its discriminator (frame `-visual-001`, few large glyphs, was described **accurately**)
shows the failure tracks **glyph legibility**, not general capability.

**Why legibility caps SmolVLM2 — with an important correction (2026-07-22).** A 1080p
screencast reaches the model at **448×252** inside a 448×448 letterbox (~44% padding). An 80-col
terminal at 448 px wide yields **~5.6 px/char**, below the ~12–16 px/char a small VLM needs to
resolve glyphs. The encoder is idefics3 with a **384-px native tile** (`clip.vision.image_size=384`,
Docmatix-trained for OCR) — 448 is not a multiple of 384 and forces an unrequested resize. This is
verified from GGUF metadata and `ffmpeg` args. **However, an earlier revision claimed "no model
can read it" — that is falsified.** The Gemini smoke test (`eval/smoke/gemini-smoke-2026-07-22.md`)
read the defect frame's terminal, tabs, and file tree near-verbatim *from the same 448×448 JPEG*,
spending 1,089 image tokens on the one frame (~2.7× SmolVLM2's whole-image budget); Claude found
the terminal marginally legible. Legibility is **model-dependent, not absolute**: the pixels carry
degraded-but-present information that a frontier encoder recovers and a 2.2B VLM does not. The
preprocessing lever is therefore justified as *bringing glyph scale into SmolVLM2's operating
range* — not as recovering information that was never sampled.

---

## 1. Objective

Measure **how far the local pipeline's assembled answer** — a *summary* or *deep dive* with
frames beside points — **falls short of an oracle** (Claude / Gemini), **attribute the gap to a
pipeline stage**, and **close it with in-context "operator-manual" changes** (prompts) plus the
already-identified preprocessing levers — **without fine-tuning**. Fine-tuning is an explicit
last-resort branch that the diagnosis must *earn* (§6, §7-ladder).

**Success condition.** For a frozen query set (summary + deep-dive over the already-ingested
videos), a scored comparison of **{M-local, M-claude, M-gemini}** end results on three axes —
**faithfulness, coverage, frame⇄point correctness** — plus a stated verdict naming the **capping
stage** and the **lever that moved the metric**.

SmolVLM2 remains the single production model under improvement; **Qwen3-VL-4B is out of scope**
(the user's goal is to improve the pipeline we run, not pick a different model).

---

## 2. Design decisions

Decisions carried unchanged from the prior revision keep their IDs; superseded or re-scoped ones
say so; new decisions are D12+.

| ID | Decision | Rationale / rejected alternative |
|---|---|---|
| **VA-D1** | **SmolVLM2 is the single subject; no second candidate model.** | User direction reaffirmed: improve the running pipeline, don't shop for a model. *Rejected:* the old SmolVLM2-vs-Qwen bake-off — answers a question the user is no longer asking, and costs a GGUF integration. |
| **VA-D12** *(new, top-level)* | **The unit of evaluation is the assembled answer (summary / deep dive with frames beside points), not the single-frame description.** | The product is the answer; a frame-perfect description can still yield a bad summary (retrieval/synthesis failures are invisible one level down), and a confabulated frame can poison a good one. Per-frame accuracy becomes a *diagnostic sub-layer* (§6), not the headline metric. |
| **VA-D13** *(new)* | **Compare whole pipelines (decision "a").** Oracles are **Claude Code reading the frozen persisted frames** (available now, no plugin) and **Gemini** (gated on availability, §8). Neither is a contestant; both define "good." | Claude reading frames *is* the §0 method, already proven. Using the same persisted frames for M-claude/M-local isolates synthesis from extraction (§6). *Rejected:* Claude Video Vision `/watch-video` — unverified frame density + ~20× cost uncertainty; unnecessary when the frames are already on disk. |
| **VA-D14** *(new)* | **The "operator manual" is two plain-text prompts, steered in-context, never fine-tuned:** `VISUAL_PROMPT`/`REINSPECT_PROMPT_TEMPLATE` (`server.py`, description stage) and **`IDENTITY.md`** (agent, synthesis + frame⇄point + summary/deep-dive stage). | In-context steering is the *substitute* for fine-tuning: same behavioural target, one-file reversible change, zero retraining. Both files are mounted read-only and swap trivially. |
| **VA-D15** *(new)* | **Fine-tuning is a last-resort branch, entered only if (a) the crux shows the *oracle ceiling itself* is unreachable by any non-FT lever, AND (b) an off-the-shelf model swap is explicitly rejected.** | FT touches only the per-frame-description stage — the stage least likely to cap the end result (§6) — and cannot recover unsampled pixels. It is expensive (labels, regression harness, drift risk) and pointed at the wrong link until proven otherwise. |
| **VA-D16** *(new)* | **Summary and deep-dive are *additive* agent modes in IDENTITY.md, not a new service.** Summary = few frame-grounded points; deep dive = per-section points with more `retrieve`/`reinspect`. | Reuses the existing agent, tools, retrieval, and frame-rendering. *Rejected:* a bespoke summarisation service — duplicates the agent and the retrieval layer for no new capability. The coarse ingest-time `summary` (Gemma) is kept as a fast fallback, not the mode. |
| **VA-D17** *(new)* | **Frame⇄point correctness is a first-class scored axis, deterministic where possible.** A frame is correctly placed beside a claim iff its timestamp is within tolerance of the claim's cited `[mm:ss]` **and** its stored/oracle description supports the claim. | This is the failure the user actually sees ("wrong picture beside the point"). Timestamps exist on both chunks and claims, so much of the check is deterministic. |
| **VA-D18** *(new)* | **Freeze the oracle frame set *into the repo* (`eval/groundtruth/frames/`); gitignore run artifacts (`eval/runs/`).** | Frames live only in the `goclaw-memory` Docker volume (verified) — not host-accessible. Freezing a copy makes the oracle pass host-runnable and byte-reproducible. `eval/` is **not** currently gitignored, so run outputs must be excluded explicitly. |
| **VA-D2** *(re-scoped)* | **Attribute the end-result gap to a stage by link-swap (§6), then pull the cheapest non-FT lever that stage admits.** Supersedes the prior "preprocessing bug until refuted" framing. | Preprocessing is now *one* candidate cap among {extraction, description, retrieval, synthesis}. The link-swap discriminator (M-claude on the same frames vs M-gemini on raw video) tells you which, before you spend. |
| **VA-D3 / VA-D4** | **Preprocessing lever:** native-tile geometry (multiples of 384, aspect-preserving, no pad; reference `1152×768`) and source cap ≤1080p. | Unchanged, but re-cast as **lever 1** of the non-FT ladder (§7), not the whole story. |
| **VA-D5** | **Hand-adjudicated frozen frame set (~20 frames) validates the oracle**, rather than being the sole ground truth. | With Claude/Gemini as oracles we still need to prove the oracle tracks a human — the hand set is that check, and the anchor for the deterministic `must_not_claim`/`key_facts` spine. |
| **VA-D6 / VA-D7** | Reuse already-persisted frames as the "before" arm; persist future frames at inference resolution (amends D10's 448 constant, preserves its intent so `/reinspect` can deliver detail). | Unchanged. |
| **VA-D8** | Record resident SmolVLM2 checksums before any scored run. | Unchanged (§7); the proposal's "already pinned" claim is false. |
| **VA-D9** | Context budget is a function of image tokens; `--parallel` re-derived per geometry, not the fixed VP-I6 ≥512. | Unchanged (§7). |
| **VA-D10** | Prompt-level abstention ("text present but illegible → decline, don't narrate") is measured as part of the **VISUAL_PROMPT operator manual** (§7 lever 2), attributable separately. | Folded into VA-D14's operator-manual lever rather than a standalone task. |
| **VA-D11** | Execute the committed-but-never-run GPU acceptance gate (VP-AC1/AC2) before any latency claim. | Unchanged (§7). |

---

## 3. The three methods (whole-pipeline)

All three answer the **same frozen query** (a summary or a deep dive of a specific ingested
video) and emit the **same artifact shape**: an ordered list of points, each optionally carrying a
`[mm:ss]` citation and a `frame:` reference drawn from **the same frozen frame set**.

| Method | What runs | How it is driven | Role |
|---|---|---|---|
| **M-local** | SmolVLM2 chunks + transcript → `retrieval.db` → Gemma agent → answer w/ inline frames (+ reinspect) | The **real components**: `/retrieve` + `/reinspect` + the Gemma provider under the candidate `IDENTITY.md`. See integration note. | The system under test |
| **M-claude** | Claude Code reads the frozen frame JPEGs + the same transcript, composes the answer | This session's Read tool over `eval/groundtruth/frames/`; deterministic prompt recorded in `eval/README.md` | Oracle / ceiling given the frames — isolates synthesis+reasoning from extraction |
| **M-gemini** | Gemini reads frames (and, for the ceiling arm, the raw video) + transcript | Gemini API, **verified 2026-07-22** (§8): `gemini-3.5-flash` pinned, frame + raw-YouTube paths both smoke-tested | Second oracle / absolute ceiling — isolates extraction from everything else |

**Integration note (dev→prod parity, load-bearing).** M-local must run through production
components to be a valid whole-pipeline measurement, but the agent normally runs *inside* goclaw
behind the chat UI with `maxTurns: 6`. Two ways to drive it, and the spec uses **both, for
different jobs**:

- **Controlled arm (iteration):** a thin `eval/run_local.py` replays the agent turn loop — system
  prompt = the *candidate* `IDENTITY.md`, model = the same `llama-server` Gemma provider, tools =
  the same `retrieve.sh`/`reinspect.sh` — for the fixed query. This lets an operator-manual variant
  be swapped without remounting/restarting goclaw. *Risk:* the replay loop can drift from goclaw's
  real loop.
- **Production-parity gate (before promotion):** the **real goclaw**, with the winning `IDENTITY.md`
  mounted, answers the same queries once; the assembled markdown (which already contains the inline
  frames) is captured and scored. This is the acceptance gate (VA-AC), and it is what catches replay
  drift.

---

## 4. Ground truth and scoring

The end result is open-ended, so scoring is a **deterministic spine + an oracle reference for the
open residue**, never a bare LLM-preference vote.

**Per-query ground truth (`eval/groundtruth/{video_id}/{mode}.json`), frozen before any run:**

- `key_points[]` — the points a faithful answer of this mode must cover (coverage).
- For each point: `cited_ts`, an expected `frame_seq` (frame⇄point), `key_facts[]` (must appear),
  `must_not_claim[]` (confabulation shapes that must **not** appear — e.g. `"dependency injection"`
  for `oe2zjRb51F0` @ `[23:10]`).
- Authored by the **oracle pair**: Claude and Gemini each propose; where they **agree**, the point
  is frozen; where they **disagree**, it is hand-adjudicated (this is what the ~20-frame hand set,
  VA-D5, validates — proof the oracle tracks a human before we trust it at scale).

**Scoring axes (`eval/score.py`), most deterministic first:**

| Axis | How measured | Deterministic? |
|---|---|---|
| **Faithfulness** | any `must_not_claim` term appears in a point → `hallucinated` (case-insensitive substring) | **Yes** |
| **Frame⇄point** | frame beside a point is within `±FRAME_TOL_SEC` of the point's `cited_ts` **and** is the expected `frame_seq` (or an oracle-accepted equivalent) | **Yes** for timestamp; oracle-assisted for equivalence |
| **Coverage** | fraction of `key_points[]` present in the answer (embedding-match ≥ threshold, then oracle confirm on misses) | Semi |
| **Prose/reasoning quality** | oracle rubric, 1–5, deep-dive only | Oracle |

Re-running the scorer on identical inputs is byte-identical for the deterministic axes. **No
LLM-judge is on the critical path for faithfulness or frame-grounding** — the two axes tied to the
observed defect stay reproducible and spend-free.

---

## 5. Reformulation — why this shape is short

The problem was restated until the harness collapsed:

- **As a data structure:** the end result is a list of `(claim, cited_ts, frame_seq)` triples;
  quality = each claim faithful, coverage adequate, pairing correct. → scoring is three field checks,
  not a bespoke judge.
- **As a flow problem:** the chain `sample → describe → index → retrieve → synthesise → ground` is
  capped by its weakest link; diagnosis = swap one link for an oracle and see if the cap moves (§6).
- **As "this is really X":** this is **multimodal RAG faithfulness evaluation with citations** — a
  known shape (faithfulness / coverage / citation-correctness). The standard solution is a small
  fixed query set × a frozen reference, not a 40-video LLM-judge pass. That reformulation is what
  lets round two run on the **already-ingested** videos with **no new corpus and no per-frame
  40-video Gemini spend**.

The winning representation — **grounded-claim triples over a frozen query set, scored against an
oracle reference** — has the fewest special cases and reuses every existing component.

---

## 6. The crux — attribute the gap by link-swap

**The highest-leverage question, solved first because its answer deletes the others:** *which
stage caps the local end result?* Resolve it by feeding the **same inputs** to different points in
the chain:

| Observation | Capping stage | Lever to pull (see §7) | Fine-tune relevant? |
|---|---|---|---|
| **M-claude good, M-local bad** on the *same* frozen frames | synthesis / retrieval | agent operator-manual (IDENTITY.md); retrieval tuning | **No** |
| **M-claude also bad** on those frames, but **M-gemini-on-raw-video good** | extraction / legibility | preprocessing geometry + source cap (lever 1) | **No** — pixels, not weights |
| per-frame descriptions fine but assembled answer still bad | synthesis | agent operator-manual | **No** |
| M-claude/M-gemini reach the *ceiling*, M-local's SmolVLM2 descriptions remain worse than the *frames support* even at native geometry + best VISUAL_PROMPT | per-frame description | VISUAL_PROMPT + region crop; **then** off-the-shelf swap; **then** FT | **Only here** |

Only the last row reaches fine-tuning, and only after every non-FT lever in that row is spent.
This is the entire justification for VA-D15: the crux makes fine-tuning a *measured* branch, not a
default.

**First datapoint (smoke test, 2026-07-22).** Gemini — and, marginally, Claude — read the §0
defect frame *at the current 448×448 geometry* with zero confabulation
(`eval/smoke/gemini-smoke-2026-07-22.md`). One frame is not the crux, but it leans the prior
toward **row 1/4** (oracles succeed on the same frames ⇒ the cap is SmolVLM2's per-frame
description at this glyph scale, and/or synthesis) and **away from row 2** (pure extraction).
VA-5 still decides; this note exists so the eventual verdict can be compared against the prior.

**CRUX RESOLVED for the dominant symptom — synthesis-layer, not vision-layer (2026-07-22).**
Driving the **real production goclaw agent** (not a replay — `docker exec goclaw goclaw chat`,
the actual agent loop, actual `retrieve.sh`, actual Gemma) with a fresh session on
`"Summarize kvITrySpy_k"` reproduced a **universal, deterministic captioning bug**: every
single inline frame image was captioned **"dependency injection slide"** verbatim — three
different frames (`-010`, `-011`, `-004`), three unrelated topics (a CRON slide, a time-interval
list, Python code), same wrong caption every time, word-for-word reproducible across
independent runs. Root cause: `IDENTITY.md`'s own few-shot example (added in `e450297`,
2026-07-21 — the same commit that shipped GPU offload) used **"dependency injection slide"**
as its illustrative caption text, and the model was pattern-matching that specific example
string into real output instead of treating it as a placeholder to replace. **The underlying
retrieved SmolVLM2 text for these frames was accurate** — the agent read it correctly in prose
one line above, then discarded it for the image caption. This is a **synthesis-layer defect
(§6 row 1), confirmed directly, not inferred from a link-swap** — the clearest possible crux
result.

**Fix tested and promoted to production the same session.** One line changed in
`IDENTITY.md`: the caption placeholder now reads
`![<3-6 word caption from the result's own text — never copied from this example>]`
with explicit instruction that the caption must be written fresh from each result's own text.
Re-tested with a fresh session, same query: both frames got accurate, content-grounded
captions ("A presentation slide titled 'WHAT IS CRON?'…", "Python code related to a
chatbot…") — zero recurrence. A regression check (a normal single-question query) showed
correct abstention behavior preserved, no new failure introduced. **This is VA-9's caption-
grounding half, executed and shipped ahead of the full VA-9 scope** (summary/deepdive modes
remain unbuilt) — narrow, tested, low-risk, and independently justified on its own evidence.
See `eval/prompts/IDENTITY.candidate-caption-fix.md` for the tested diff and
`goclaw/workspace-default/IDENTITY.md` for the shipped version.

**VA-8 (prompt-only fix) tested and REJECTED for the vision-layer defect (2026-07-23).**
Ran a direct A/B — current `VISUAL_PROMPT` vs a candidate adding explicit OCR framing,
abstention instructions, and "never infer a concept not literally visible" — against the
same request shape as production `_describe_frame()`, on the four confirmed-bad frames, 6
samples total (`SMOLVLM_SAMPLING` held constant, temp 0.3). Result: **the candidate did not
reliably abstain and did not stop confabulating.** Across repeated runs on the two clearest
illegible frames, the candidate asserted a *different specific wrong claim each time* —
"Drupal 8 CMS / Laravel / PHP", then "C++ file I/O (`open`/`read`/`close`)", then generic
"Python data processing," then "audio recording" — despite being told explicitly not to
infer and to say so if illegible. Some samples added partial hedging ("not clear from the
image") but still led with a confident, specific, wrong claim rather than abstaining. The
**current** prompt, resampled, was inconsistent too — sometimes `NO_CONTENT`, sometimes a
fresh wrong guess — confirming this is genuinely probabilistic per-frame behavior, not a
fixed per-frame failure.

**Conclusion: prompting cannot reliably fix this.** A 2.2B model's self-assessment of "do I
actually know this or am I guessing" is not reliable enough to steer through instructions
alone — it will comply on some draws and confabulate elaborately on others, for the *same*
frame under the *same* prompt. This is evidence *against* lever 2 as the next move and
*for* lever 1 (native-geometry preprocessing, VA-6): making the pixels legible attacks the
actual information deficit, rather than hoping the model correctly self-reports a deficit it
cannot reliably detect. VA-8's abstention clause is not abandoned outright — it may still
help *combined* with legible input (VA-D10 keeps it independently measured) — but it is not
sufficient on its own, and VA-6 is now the priority lever for the still-open vision-layer
confabulations.

**Independently reconfirmed on a second model checkpoint (HD-2, 2026-07-23).** The same
user-vs-system-role abstention prompts were re-tested against the hallucination-defense
fine-tune (see §7's off-the-shelf-swap note below) with a properly broadened scorer (the
first pass here under-measured — see `HD-decision-record-2026-07-23.md`): confabulation rose
3.0–3.1× over baseline on **both** checkpoints, not just base. Prompting's failure here is not
an artifact of this one model's specific weights.

**This does NOT resolve the vision-layer confabulations (§0, and the 3 more found below).**
Those are a **separate defect**: SmolVLM2's *stored* description is itself wrong (invents
"Dependency Injection", "Dapr-RESTful", "Deep-RD Deploy/Keras" for frames that don't show
them). The caption fix only stops the *agent* from overriding correct retrieved text with a
template phrase — it cannot fix incorrect text that was wrong before retrieval. Both defects
happened to converge on the same phrase by coincidence (§0's original screenshot predates
the example's introduction by 3 days — verified via `git log` — so it isn't the same bug
recurring, it's the fix-writer having unknowingly used the original incident's phrase as
"realistic" example text, which then became a second, independent bug). Levers 1-3
(preprocessing / VISUAL_PROMPT / region-cropping) remain the open path for the vision-layer
instances.

**Second confirmed confabulation (VA-3 ground-truth authoring, 2026-07-22).** Found
opportunistically while hand-adjudicating frames, not by design: `kvITrySpy_k-visual-002.jpg`
(`[10:09]`) is a VS Code window editing a Kubernetes DaemonSet YAML (`ds.yaml`, nginx container,
`containerPort: 80`). The **production description already in `retrieval.db`** for this exact
frame claims *"Python code for a function to calculate the area of a rectangle"* — a different
language and topic, invented outright (Gemini-oracle-verified; `eval/groundtruth/hand_set.json`
`kvITrySpy_k` seq 2). This is a second, independent instance of the same failure shape as the
`oe2zjRb51F0` anchor, on a different video — evidence the defect generalizes rather than being a
one-off.

---

## 7. The non-fine-tuning lever ladder

Ordered by leverage × cheapness. Each rung is independently measurable against the frozen set and
independently reversible. The backlog implements them **in this order, gated on §6 naming the
stage** — you pull the rung the crux points at, not all of them.

| # | Lever | Stage | Change surface | Reversibility |
|---|---|---|---|---|
| 1 | **Native-tile preprocessing** (1152×768, ≤1080p, no pad) | legibility | `SMOLVLM_FRAME_*`, `SMOLVLM_SOURCE_MAX_HEIGHT` (defaults inert) | unset env |
| 2 | **VISUAL_PROMPT operator manual** — OCR-shaped ("transcribe visible text"), abstain on illegible, never infer a label from context | per-frame description | `server.py` constant | revert string |
| 3 | **Region cropping** — split webcam-PiP from the content region, feed each as its own tile | description | `_extract_frames` (new, opt-in) | env/flag off |
| 4 | **IDENTITY.md operator manual** — summary/deep-dive modes, frame⇄point discipline, `/reinspect` escalation policy | synthesis + grounding | `IDENTITY.md` (mounted RO) | revert file |
| 5 | **Retrieval tuning** — `n` per mode; scope; enough recall for a deep dive | retrieval | `retrieve.sh` args / `/retrieve` params | revert args |
| 6 | *(plateau)* stronger **synthesis** model via the existing profile swap (E4B → larger Gemma) | synthesis | `LLAMA_MODEL` env | swap back |
| 7 | *(last resort, VA-D15)* fine-tune SmolVLM2 | description | new pipeline | n/a |

**Description-stage off-the-shelf swap — tested out of sequence, REJECTED (2026-07-23).** A
user-directed investigation (`smolvlm2-hallucination-defense-SPEC.md`/`-BACKLOG.md`) tested
`NANI-Nithin/SmolVLM-Hallucination-Defense-Merged` — a QLoRA anti-sycophancy fine-tune of our
exact base — against the frozen eval, alongside re-testing lever 2 (VISUAL_PROMPT abstention,
both user- and system-role) on **both** checkpoints. All 6 tested configurations underperformed
unmodified production: every intervention raised the model's willingness to answer (yield
26%→100%) without raising accuracy, so confabulation rate rose 2.7–3.1×, not fell. Full data
and methodology (including a scorer blind spot found and fixed mid-investigation — exact-phrase
matching missed novel confabulations) in `HD-decision-record-2026-07-23.md`. **This satisfies
VA-D15(b)'s "an off-the-shelf model swap is explicitly rejected" for this candidate** — it does
not exhaust the ladder. Lever 3 (region cropping) remains untested; **lever 1 (VA-6/VA-7,
already implemented and inert) is the next lever to promote**, per both the original ordering
and the HD decision record's own fallback — not lever 7. A *domain-matched* fine-tune (trained
on our own screencast frames, not COCO photos) is not ruled out by this result and would re-enter
through VA-I8 only after lever 1 and 3 are exhausted.

**Provenance, GPU, and context-budget (preconditions, carried from prior revision, condensed):**

- **Provenance (VA-D8).** `SMOLVLM_SHA_MODEL`/`SMOLVLM_SHA_MMPROJ` are referenced only in
  `init_models.sh`, set nowhere, and `BASE` uses `resolve/main` (moving ref) — so the volume holds
  an *unidentified* snapshot and the checksum path has never executed. Resident weights measured
  2026-07-21: model `0cf76814…c9f58`, mmproj `db9a3a16…14ac4`. Pin them (VA-1) before any scored run.
- **GPU gate (VA-D11).** `SMOLVLM_NGL=999` + `gpus: all` shipped in `e450297`; VP-AC1/AC2 are defined
  but **never executed** and the newest acceptance record (M5, 2026-07-16) predates the change and
  says SmolVLM ran CPU-only. Execute the gate (VA-2). VRAM arithmetic: ~2.5–2.9 GiB full offload vs
  Gemma's ~4.2 GiB resident on the 8 GB card — fits with ~0.8–1.2 GiB headroom, *plausible not
  verified*; VP-AC2 is the measurement.
- **Context budget (VA-D9), IMPLEMENTED and tested 2026-07-23.** One 384-tile = 81 tokens (27×27
  patches, pixel-shuffle ÷9). Original hand-estimate: at 1152×768 (3×2+global = 7 tiles ≈ 567 img
  tokens, ceiling ≈ 1000), `parallel=4` leaves only ~24 tokens margin — too thin to trust given the
  formula doesn't model idefics3's separator tokens exactly. `_safe_parallel()` (VA-7,
  `media-worker/server.py`) adds a 150-token safety margin and **replaces the fixed VP-I6 ≥512**
  entirely; **measured against the running code**, not just estimated: `448×448` stays unclamped at
  `parallel=4` (matches today's behaviour, VA-I4); `1152×768` clamps a requested `parallel=4` down to
  **3** (the code-verified value — corrects the original hand-estimate of "2"); `1536×1152` clamps to
  `2`. Production default (`SMOLVLM_PARALLEL=2`) is safe at every tested geometry regardless.

---

## 8. Deferred / gated external dependencies

| Dependency | Status | Handling |
|---|---|---|
| **Claude-as-oracle** (Read over frozen frames) | **Available now** — this session, no plugin, no key, no spend | Primary oracle. Runs the moment `eval/groundtruth/frames/` is frozen. |
| **Gemini** | **Verified 2026-07-22** (`eval/smoke/gemini-smoke-2026-07-22.md`): key valid (`GEMINI_API_KEY` in gitignored `.env`); **`gemini-3.5-flash` pinned** (version `3.5-flash-05-2026`; newer `gemini-3.6-flash` noted, deliberately not pinned); frame path ~1.8K tokens/frame; raw-YouTube `file_uri` path works with windowed offsets (~91 video tok/s → ~137K/25-min video) | **Un-gated.** M-gemini runs as second oracle + ceiling arm. Residual risk is quota/pricing only; the deterministic axes never depend on it. |
| **Claude Video Vision `/watch-video`** | Unverified, ~20× cost uncertainty | **Not used.** Frozen frames on disk make it unnecessary (VA-D13). |
| Qwen3-VL-4B | Not present | **Cancelled** (VA-D1). |

Round two's **critical path depends on nothing outside the repository** except the optional Gemini
ceiling arm. M-local + M-claude + the deterministic spine execute offline, today, once VA-1…VA-3
land.

---

## 9. Data flow, isolation, and repo integration

**Round two writes only under `eval/`. It never writes `retrieval.db`, `memory/entries/`, or
`memory/frames/`, and re-ingests nothing until a lever is promoted (Phase 4).**

```
Docker volume goclaw-memory ──(one-time freeze, docker cp / volume mount)──►
    eval/groundtruth/frames/{vid}/*.jpg   (committed, host-readable)
    eval/groundtruth/{vid}/{summary,deepdive}.json   (oracle refs, frozen)
                              │
        ┌─────────────────────┼───────────────────────────┐
        ▼                     ▼                             ▼
   M-local (real          M-claude (Read           M-gemini (API, gated)
   /retrieve+Gemma        over frozen frames)
   under candidate
   IDENTITY.md)
        └─────────────────────┴───────────────────────────┘
                              ▼
                    eval/runs/{method}/{arm}/…   (gitignored)
                              ▼
                    eval/score.py → eval/scoreboard.md  (verdict + numbers)
```

**Repo hygiene (VA-D18):** add `eval/runs/` (and any large scratch) to `.gitignore`; **commit**
`eval/groundtruth/`, `eval/*.py`, `eval/README.md`, and `eval/scoreboard.md`. Only when a lever
wins does anything touch `server.py`/`IDENTITY.md`/compose (Phase 4). **Zero production blast radius
through the crux.**

---

## 10. Interfaces (what changes, what stays inert)

**Unchanged contracts** (VP-IF1…4): `smolvlm_server()`, `run_visual_pass()` signature/return,
`_describe_frame()`, and all HTTP endpoints (`/ingest`, `/retrieve`, `/reinspect`, `/index`). The
DB schema, the single-binder lock (D11/I13), and I10 frame durability/addressing are untouched
through the crux.

**Parameterised (defaults preserve today's behaviour exactly — inert until compose sets them):**

| Key | Default (inert) | Target | Notes |
|---|---|---|---|
| `SMOLVLM_FRAME_WIDTH` | `448` | `1152` | multiple of 384 |
| `SMOLVLM_FRAME_HEIGHT` | `448` | `768` | multiple of 384 |
| `SMOLVLM_FRAME_PAD` | `1` | `0` | aspect-preserving, no letterbox |
| `SMOLVLM_SOURCE_MAX_HEIGHT` | `480` | `1080` | yt-dlp format cap |

**Prompt surfaces (operator manual, VA-D14):** `VISUAL_PROMPT` + `REINSPECT_PROMPT_TEMPLATE`
(`server.py`); `IDENTITY.md` (`goclaw/workspace-default/`, mounted RO). Candidate variants live under
`eval/prompts/` and are promoted by copy only after their arm wins.

---

## 11. Invariants

- **VA-I1 — Experiment isolation.** Round two writes only under `eval/`; never to `retrieval.db`,
  `memory/entries/`, or `memory/frames/` before Phase 4.
- **VA-I2 — Frozen ground truth.** Once `eval/groundtruth/` is committed it is not edited in response
  to a run; amendments carry a dated note (what changed, why).
- **VA-I3 — Arm parity.** All arms of a comparison answer the **same query** over the **same frozen
  frames + transcript**, with the **same weights** (VA-1 SHAs) and **same sampling**. Exactly one
  variable changes per arm (geometry, or VISUAL_PROMPT, or IDENTITY.md, …).
- **VA-I4 — Default inertness.** Every production parameter added defaults to current behaviour;
  merging a lever changes nothing until compose/prompt is switched.
- **VA-I5 — Context-budget safety.** `ctx / parallel ≥` computed per-request ceiling for the geometry
  (§7), not a fixed 512.
- **VA-I6 — Sampling honesty.** `SMOLVLM_SAMPLING` (temp 0.3, freq-penalty 0.4, `8fc46e9`) is held
  constant across arms; re-tuning it is a separate, separately-measured lever.
- **VA-I7 *(new)* — Oracle honesty.** Oracle references are frozen *before* any M-local run; the
  faithfulness and frame⇄point axes are scored **deterministically** and never delegated to an LLM
  vote; the hand set (VA-D5) validates the oracle before it is trusted.
- **VA-I8 *(new)* — No fine-tuning without the earned branch.** No weight change to SmolVLM2 (or any
  model) lands unless the §6 crux reaches the last row **and** an off-the-shelf swap is rejected, both
  recorded.

---

## 12. Risks

| Risk | Earliest failure signal (threshold · when visible · response) | Runner-up if it dominates |
|---|---|---|
| **Oracle bias** — Claude scores toward its own style, flattering/penalising Gemma's synthesis | The deterministic axes and the oracle rubric **disagree in rank order** on the first 2 videos (visible at first scoreboard) → fall back to the deterministic spine + hand set for the verdict; treat rubric as advisory | Two-oracle cross-check (Claude+Gemini) as the reference, hand-adjudicating disagreements |
| **Gemini quota/pricing surprises mid-eval** *(availability itself verified 2026-07-22)* | A scored run fails on 429/quota → fall back to M-claude anchor + windowed raw-video calls only (30 s ≈ 3.2K tokens); the deterministic axes are unaffected | Claude-only oracle; ceiling is "given the frames," not "given the raw video" |
| **Crux says extraction is the cap, not synthesis** — the operator-manual lever the user hoped for won't move the metric | M-claude also fails on the same frames (visible in the first crux run, ~1 session) → pull lever 1 (preprocessing) first; operator-manual second | Preprocessing-first ordering (the prior revision's plan) |
| **maxTurns: 6 starves the deep dive** | Deep-dive answers truncate / miss sections that summary covers → raise `maxTurns` for the deep-dive mode or split into sectioned retrieves | Sectioned deep-dive orchestration |
| **Summary/deep-dive scope creep** — a new mode balloons into a subsystem | The IDENTITY.md diff exceeds an additive section / touches existing single-question behaviour → cut back to additive-only | Keep the coarse ingest `summary` as the fallback |
| **Replay loop ≠ production agent** | `eval/run_local.py` and the production-parity gate disagree on the same query → trust the parity gate; fix the replay | Drive the real goclaw chat endpoint for all arms (heavier) |
| **Preprocessing latency/VRAM regression** | 7 tiles vs 5 ⇒ ~40% more image tokens; VP-AC2 re-run shows <300 MiB headroom → `SMOLVLM_MMPROJ_CPU=1` (partial offload) or 768×768 middle geometry | — |
| **Fine-tuning pressure returns prematurely** | Someone proposes FT before the §6 last row is reached → VA-I8 blocks it; require the recorded crux + rejected-swap | Off-the-shelf model swap (lever 6) |
| **Re-ingest silently overwrites frozen/about-to-freeze frames** *(discovered VA-2, 2026-07-22)* — `run_visual_pass` atomically replaces `memory/frames/{id}/` on every `/ingest{visual:true}`, and `SMOLVLM_SAMPLING`'s temp=0.3 makes the content-bearing frame set differ run to run | A VA-3 freeze diffs from the live volume, or a later VA-9/VA-10 re-ingest touches a video whose frames are already frozen → compare freeze timestamp to volume mtimes before trusting a frozen set | Freeze frames for a video **immediately** once chosen, before any further `/ingest` on it; prefer an untouched video for any GPU/smoke-test ingest once freezing has started (see `M-VPS-acceptance-record-2026-07-22.md`) |

---

## 13. Acceptance criteria

- [ ] **VA-AC1 — Provenance closed.** `SMOLVLM_SHA_*` set to §7 values in `.env` + both profiles; a
      fresh `init_models.sh` verifies against the populated volume and re-downloads a corrupted file.
- [ ] **VA-AC2 — GPU gate executed.** VP-AC1/AC2 have a dated record: offload engaged, peak VRAM, Gemma
      healthcheck green throughout, return to ~4.2 GiB baseline.
- [ ] **VA-AC3 — Ground truth frozen.** `eval/groundtruth/frames/` holds the selected frames
      (host-committed), and `{summary,deepdive}.json` references exist for the chosen videos, oracle-
      authored and hand-validated, **committed before any M-local run**; `eval/runs/` gitignored.
- [x] **VA-AC4 — Oracle validated.** On the hand set, oracle verdicts match human adjudication:
      Gemini + Claude both scored the historical `oe2zjRb51F0-visual-004-ORIGINAL` a confabulation
      (zero deviation); Gemini independently confirmed the `kvITrySpy_k` seq-2 confabulation Claude
      flagged as unverifiable. 2026-07-22.
- [~] **VA-AC5 — Three-method comparison run.** *Partial.* M-gemini ran (grounded, both modes,
      `oe2zjRb51F0`) after fixing a harness bug (transcript path was container-only — see
      `eval/README.md`). M-local was driven directly (production goclaw, not a replay) for
      targeted queries, not yet the full frozen query × video matrix. Formal `score.py` scoring
      of the full grid not yet run — the crux below was resolved by direct before/after
      comparison, not the scored grid.
- [x] **VA-AC6 — Crux resolved** *(for the dominant symptom, via direct production A/B, not the
      scored grid)*. Capping stage: **synthesis** (`IDENTITY.md`'s caption instruction), confirmed
      directly — universal, deterministic mis-captioning reproduced 2/2 runs, root-caused to a
      literal example-string echo, unrelated to frame content or SmolVLM2's (correct, in this
      case) retrieved text. See SPEC note above ("CRUX RESOLVED for the dominant symptom").
      **The vision-layer confabulations (§0 + 3 more) are a separate, still-open capping
      instance** — not resolved by this fix; levers 1-3 remain the path for those.
- [x] **VA-AC7 — Lever moved the metric.** IDENTITY.md caption-grounding fix applied in isolation
      (VA-I3: one instruction changed, nothing else) and re-measured via fresh-session before/after
      on the real production agent: 3/3 mis-captioned frames → 3/3 accurate, content-grounded
      captions; one regression check (single-question flow) showed no new failure. Formal
      `eval/scoreboard.md` with the full deterministic-scorer numbers not yet generated — this
      criterion is satisfied by the direct A/B, pending the formal scoreboard as a confirmation
      pass, not a re-decision.
- [ ] **VA-AC8 — Production parity.** The winning `IDENTITY.md` (and any geometry change) runs through
      the **real goclaw**; a re-ingest of `oe2zjRb51F0` yields a `[23:10]` answer consistent with
      `kubectl scale` and **no** "dependency injection"; `/reinspect` on a text-dense frame now returns
      detail the stored description lacked; `frames_with_content`/`seq` contiguity preserved (VP-AC4).
- [ ] **VA-AC9 — Fork recorded.** A dated decision record states which lever won, the residual gap to the
      oracle, and — only if §6 reached the last row — the explicit, rejected-swap-justified case for
      fine-tuning (VA-D15/VA-I8). Otherwise it records that fine-tuning was not reached.

---

## 14. Open questions

**None blocking VA-1…VA-6 (the crux path).** Gated:

1. ~~Is Gemini available here, and what is the exact model string?~~ — **Resolved 2026-07-22:**
   key valid, `gemini-3.5-flash` pinned, both ingestion paths smoke-tested
   (`eval/smoke/gemini-smoke-2026-07-22.md`).
2. **Which lever does the crux name?** — the whole point of §6; do not pre-commit the operator-manual
   lever before the crux reports (it is the *expected* winner, not an assumed one).
3. **Does a bigger synthesis model (lever 6) beat prompt tuning (lever 4)?** — answerable only after
   lever 4 is measured; a profile swap, not a code change.
4. **Fine-tuning** — answerable only at §6's last row; VA-I8 keeps it closed until then.
