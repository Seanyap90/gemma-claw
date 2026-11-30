# Lab-turn replay test

Replays real learner lab turns (frozen from goclaw's stored sessions) through the
harness or any model, then scores the answers against criteria written from the
**correct answer for the learner's situation**. It is a measurement only: nothing
here changes production.

## Files
| Path | What |
|---|---|
| `suites/<suite>.json` | Cases: which stored turn (conversation + question prefix), split (`dev` / `holdout`), criteria, optional reference |
| `suites/<suite>.lock` | sha256 of the suite file at freeze time |
| `fixtures/<suite>.jsonl` | Frozen prompts: the exact text the app sent (history + passages + question), the structured passages, and the answer the learner got live |
| `variants.json` | Prompt variants to measure (`baseline`, `blend`, `observe`, `blend+observe`) |
| `build.py` | Sessions → fixtures |
| `run.py` | Replay (arm `goclaw` = faithful live path; arm `direct` = any OpenAI-compatible model) |
| `score.py` | Freeze, score, review, compare |
| `checks.py` | Check primitives (regex groups, forbids, nodePort range/uniqueness, refusal phrasing) |
| `run_in_docker.sh` | Runs a script in a throwaway Python container (the host has no `websockets`) |

## Suites
- **day26-netpol** (dev, 20 turns): the Day 26 NetworkPolicy lab, note chat and library chat.
- **lab-holdout** (holdout, 7 turns): real lab errors from other lessons. **Score, never tune.**
  Every case is Kubernetes; a second-topic holdout is still missing because the corpus has none.

## Workflow
```sh
# 1. fixtures (re-run only to add cases; fixtures are the frozen inputs)
python3 eval/replay/build.py --suite day26-netpol --from-volume gemma-openclaw_goclaw-sessions
python3 eval/replay/build.py --suite lab-holdout  --from-volume gemma-openclaw_goclaw-sessions

# 2. lock criteria BEFORE measuring any change (done; see the .lock files)
python3 eval/replay/score.py --freeze day26-netpol lab-holdout

# 3. what the learner actually got live
python3 eval/replay/score.py --recorded day26-netpol lab-holdout

# 4. replay (uses the production GPU: run when nobody is chatting)
eval/replay/run_in_docker.sh run.py --suite day26-netpol --suite lab-holdout --arm goclaw --cards --label baseline
eval/replay/run_in_docker.sh run.py --suite day26-netpol --suite lab-holdout --arm goclaw --variant observe --n 3 --label observe-n3
python3 eval/replay/score.py --run baseline
python3 eval/replay/score.py --compare recorded baseline observe-n3

# 5. another model (compare models within the direct arm, incl. the current one)
eval/replay/run_in_docker.sh run.py --suite day26-netpol --suite lab-holdout --arm direct \
    --endpoint http://localhost:8080/v1 --model local-model --label direct-current
eval/replay/run_in_docker.sh run.py --suite day26-netpol --suite lab-holdout --arm direct \
    --endpoint https://<openai-compatible-host>/v1 --model <name> --api-key-env MY_KEY --extra-body '{}' --label direct-<name>
```

## Reading results
Outcomes are ranked worst-first: `needs_review` (contradictory signals; a person decides), `harmful` (misleads:
invalid nodePort, "it is blocked" when it connected, "looks correct" when it is not), `refused`, `fail`, `partial`,
`pass`.

- The scores are an automatic first pass. Read `review.md`, and treat a surprising pass as unscored until checked.
- Checks can be fooled by an answer that just repeats the learner's paste. When you find one, fix the criterion,
  re-freeze, and note in the commit that earlier numbers are not comparable.
- History is replayed as recorded: each turn sees the live earlier answers.
- `--case` runs a turn without its conversation's earlier turns, so the diagnosis episode state is missing.

## Guards
1. Criteria are frozen before any change is measured, and `score.py` prints `UNFROZEN` if a suite changed after
   locking.
2. A change counts only if it improves dev **without losing holdout turns**.
3. Use runs to delete as well as add: switch a layer off (variant or flag), replay, and keep it only if quality
   drops without it.
4. Sampling varies between runs, so use `--n 3` before believing a one-turn difference.

## Side effects
Replay turns go through production services, under keys prefixed `evalreplay-`:
- goclaw session files (goclaw-sessions volume);
- `diagnosis_episodes` rows;
- capability runs (with `--cards`) in artifacts.db.

No `chat.abort` is ever sent.
