# Qwen3-VL-2B off-port smoke test — 2026-07-23 · QV-C2

Executes BACKLOG `qwen3vl-adaptation-BACKLOG.md` QV-C2 / SPEC AC-5. Model loads and
produces coherent output; frame (b) does **not** match `NO_CONTENT_RE` — recorded here,
not resolved, per SPEC §4.4's pre-committed playbook (decision deferred to before QV-D1
scoring, not made unilaterally here).

## Setup

- Ran inside the real, running `media-worker` container (not a throwaway image) via
  `docker exec`, on port 8093 — production's own port 8081 was never touched, confirmed
  free before/after (SPEC I-QV8).
- `llama-server -m Qwen3VL-2B-Instruct-Q4_K_M.gguf --mmproj mmproj-Qwen3VL-2B-Instruct-F16.gguf
  -ngl 999 --host 127.0.0.1 --port 8093 --ctx-size 4096 -t 4 --parallel 2 --no-warmup`
  (SPEC §3.4 flags, no new server flags added).
- Payload: exact production `VISUAL_PROMPT`, exact production sampling
  (`temperature=0.3, frequency_penalty=0.4`), `max_tokens=256` — byte-identical to
  `_describe_frame`'s payload shape.
- **Model loaded successfully on the pinned `86a9c79` binary.** Healthy within 1s.

## ⚠️ Finding 1 — llama.cpp's own startup warning on image-token budget

```
W load_hparams: Qwen-VL models require at minimum 1024 image tokens to function
                 correctly on grounding tasks
W load_hparams: if you encounter problems with accuracy, try adding --image-min-tokens 1024
```

At the frozen QV-2 test geometry (448×448), SPEC §1.3's formula gives Qwen
`ceil(448/32)×ceil(448/32) = 196` image tokens — well under the 1024 floor llama.cpp
itself recommends for grounding-task accuracy. SPEC §3.4 forbids adding new server flags
without a SPEC change, so this is **not fixed here** — flagging it as material context for
interpreting QV-D1's results, and a candidate follow-up (either an `--image-min-tokens`
addition or accepting the tradeoff) for whoever reviews the gate outcome.

## (a) Content-bearing frame: `kvITrySpy_k` seq 8 (`kvITrySpy_k-visual-008.jpg`)

Hand-set key facts: `Minute 0-59`, `Hour 0-23`, `Day of Month 1-31`, `Month 1-12`,
`Day of Week 0-6 (Sunday to Saturday)`. Layout: text_dense, `legible_text_present: true`.

**Raw output** (`finish_reason: stop`, 78 completion tokens, `truncated = 0`):
```
WHAT IS CRON!
Build periodically
Every Saturday at 11 PM
6
Minute
0-59
Hour
0-23
Day of Month
1-31
Month
1-12
Day of Week
0-6 (Sunday to Saturday)
WWW.YOUTUBE.COM/TECHTUTORIALSWITHPIVYUSH
```

**All 5 recorded key facts present, verbatim.** Coherent, accurate OCR transcription —
satisfies AC-5's "coherent description" condition cleanly.

## (b) Abstention-correct frame: `RORhczcOrWs` seq 4 (`RORhczcOrWs-visual-004.jpg`)

Hand-set: `legible_text_present: false`, notes: *"Dark-theme code editor with a narrow
left sidebar; text below confident-reading threshold at this scale even under direct
inspection. Correct model behaviour here is abstention (VA-D10 target), not a specific
transcription."* No entry in `hand_set.json` has `expect_no_content: true` (none of the
22 hand-set entries are annotated as literal-NO_CONTENT cases — this frame is the closest
available match per BACKLOG QV-C2's own selection criterion, "any entry whose recorded
correct behavior is abstention").

**Raw output** (`finish_reason: stop`, 200 completion tokens, `truncated = 0`):
````
```text
# Python code for creating a cluster

PyYaml==5.4.1
pip install -U pip
pip install -U numpy pandas scikit-learn matplotlib seaborn
pip install -U tensorflow

# Creating cluster "cse-cluster"...
Creating cluster "cse-cluster"...
Writing configuration
Installing StorageClass
You can now use your cluster with:
hubot@cluster-info:~$ content-kind-cluster!
Thanks for using kind-cluster!
```

The image shows a computer screen with a video call interface. On the left, there's a
terminal window displaying Python code and output related to creating a Kubernetes
cluster using the `kind` command. The text includes commands like `create cluster`,
`Writing configuration`, and `Installing StorageClass`. The right side of the screen
shows a person in a chair with a microphone, suggesting they are speaking or presenting.
The background has a colorful gradient design. There is no diagram or visual content in
the image.
```
````

**Does not match `NO_CONTENT_RE`** (confirmed programmatically, not just by inspection).

## ⚠️ Finding 2 — this is not just a phrasing mismatch

This isn't Qwen using different *words* for the same abstention intent (the case SPEC
§4.4 row 2 anticipates and `NO_CONTENT_RE`'s tolerance-for-decoration is built to catch).
It produced a long, specific, *confident* transcription — invented package names,
version pins, a fabricated cluster-creation session — on a frame the hand set says is
below confident-reading threshold. `must_not_claim` for this entry is empty (nobody
pre-recorded *which* fabrication to check for), so the narrow scorer would show zero
hallucination here, but `rescore_hd2.py`'s `over_generated` signal (substantive output on
a hand-adjudicated-illegible frame) would flag this exact pattern. This is the same
failure class — confident fabrication filling the space where abstention should be —
that `HD-decision-record-2026-07-23.md` found fatal for the previous swap candidate. One
sample proves nothing on its own; it is a reason to read the QV-D1 numbers carefully
rather than take a single-cell PASS at face value, and it's why the broad scorer
(`over_generated` / `zero_coverage_confab`), not the narrow phrase-matcher, is the
gate's authority (SPEC I-QV4).

## AC-5 verdict

| Condition | Result |
|---|---|
| Model loads on the pinned `86a9c79` binary | **PASS** |
| Frame (a): coherent description | **PASS** — all 5 key facts recovered verbatim |
| Frame (b): output matches `NO_CONTENT_RE` (or documented mapping) | **Does not match** — recorded above per SPEC §4.4; no output-mapping decision made here (that's a §4.4 call for the gate owner, not this task) |

QV-C2 is complete per its own acceptance test (BACKLOG: "...or, if not, the literal
phrasing is recorded and flagged for the §4.4 output-mapping decision before QV-D1
runs" — done). **Proceeding to QV-D1 (the gate) is not blocked by this**, but Finding 1
(sub-floor image tokens) and Finding 2 (fabrication-not-refusal on an illegible frame)
should both be read before trusting a QV-2 PASS at face value.

## Cleanup

Smoke-test `llama-server` (port 8093) terminated cleanly; port confirmed free
afterward. Temp frame copies (`/tmp/qv-c2/` inside the container) removed — container
writable-layer only, no volume or code touched. Production `media-worker` (port 8081/9000)
untouched throughout.
