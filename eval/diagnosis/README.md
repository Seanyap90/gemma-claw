# `eval/diagnosis/` — DD-0 fixtures (Decide & Diagnose)

Executes `DD-BACKLOG.md` Phase DD-0 for `DD-SPEC.md`. These fixtures run against the
live stack (llama-server :8080, media-worker :9000, goclaw /ws :18789). Run output goes
to `eval/runs/diagnosis/` (gitignored).

| File | Task | What it does |
|---|---|---|
| `common.py` | DD-0-1 | Two backends over **identical option text**: `generate_choice` (the request shape of production `call_text_llm`: thinking off, strict schema, max_tokens 2000) and `readout_choice` / `readout_both_orders` (System One logit readout; state first, pinned slot, cached prefix) |
| `questions.py` | DD-0 | The decision questions as data: `intent`, `has_observation`, `sufficient`. Topic-free wording (I-DD9) |
| `scenarios.py` | DD-0-1 | The 2026-10-12 CKA lab (earlier turns **reconstructed**), the state block, the Day 9 tokens |
| `build_labels.py` → `labels/k8s.jsonl` | DD-0-4 (K8s part) | Real note-chat messages from `chat_turns` + synthetic failure reports + lab turns + off-topic probes. **Labels are `claude-draft` and need the operator's review pass** |
| `interpret.py` | DD-0-2 | intent + has_observation, both backends, both option orders |
| `sufficiency.py` | DD-0-2 | Sufficiency over corpus-wide top-8 passages (long-prompt case) |
| `calibrate.py` | DD-0-5 | AC-DD1 report + temperature fit (2-fold CV ECE) → `calibration.json` |
| `day9_context.py` | DD-0-1 | Deterministic copied-from-example fixture (no model) |
| `lab_replay.py` | DD-0-1 | 3-turn lab replay, `raw` (llama) or `ws` (goclaw, noteChat-style per-turn session keys, never `chat.abort`); keyword grading, answers saved for manual re-grade |
| `run_all.py` | DD-0-1 | Everything into one run dir |
| `run_in_docker.sh` | — | Runs any fixture in a throwaway `python:3.12-slim` on the host network as your user (no host Python deps; `requirements.txt`). Not for `build_labels.py`, which uses `docker exec` |

```bash
python3 eval/diagnosis/build_labels.py          # rebuild labels from artifacts.db
python3 eval/diagnosis/run_all.py --skip-replay # decision fixtures + AC-DD1 table (~30 min)
python3 eval/diagnosis/lab_replay.py --arm raw --n 3
python3 eval/diagnosis/lab_replay.py --arm ws --n 3
# DD-3: the note-chat path with the GENERATED evidence block (needs Flask +
# websockets, so run it in the media-worker image with the repo mounted):
docker run --rm --network host --user $(id -u):$(id -g) -e HOME=/tmp -v $PWD:/repo -w /repo \
  --entrypoint sh gemma-openclaw-media-worker:latest -c "pip install --user -q websockets; \
  PYTHONPATH=/repo/media-worker python3 eval/diagnosis/lab_replay.py --arm ws-r1 --evidence generated --n 3"
eval/diagnosis/run_in_docker.sh lab_replay.py --arm ws --n 3   # same, no host deps
```

**Still blocked:** DD-0-3 (second-topic ingest, operator choice Q-1). Until it lands,
nothing here can pass a topic-agnostic criterion (I-DD9). The K8s numbers are a baseline,
not a gate pass.
