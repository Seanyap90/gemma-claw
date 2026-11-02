# eval/retrieval — RS-0 retrieval eval

The standing eval for `/retrieve` ranking (RETRIEVAL-SPEC rev. 2 §3, RETRIEVAL-BACKLOG E-1/E-2).
Every DB access is read-only. Nothing here writes chunks, BM25, vectors or any DB.

## Run

```sh
eval/retrieval/run.sh all              # fidelity (gate) -> baseline-check -> eval; stops on failure
eval/retrieval/run.sh fidelity         # GATE: replica `current` == live /retrieve, 40 result lists
eval/retrieval/run.sh baseline-check   # synthetic set vs the stored §3.1 baseline, ±0.01, exit 1 on drift
eval/retrieval/run.sh eval             # (alias: report) every fixture set, one group per (origin, variant, set);
                                       # writes eval/runs/retrieval/eval-<stamp>.json
eval/retrieval/run.sh real-extract     # re-pull real note-chat turns (read-only) to stdout
eval/retrieval/run.sh variants         # regenerate the paraphrase and pasted sets (llama-server, serial)
```

`run.sh` copies the scripts and fixtures into `media-worker` (which has retrieval.db, sqlite_vec, MiniLM,
and `localhost:9000` for live `/retrieve`) under a unique `/tmp/rs0-*` dir and removes it on exit.
`MW_CONTAINER` and `BASELINE` override the defaults.

**Always run `fidelity` before you compare.** If it fails, `variants.py`'s `current` no longer matches
server.py (for example, after a ranking change lands or a flag is turned on). Update the replica first, or the
comparison is meaningless. It picks questions round-robin across origins and sources, so real turns (whose
raw text sometimes parses as FTS5) exercise the BM25 arm as well.

## Files

| File | Role |
|---|---|
| `variants.py` | `/retrieve` replica (`current`) plus one flag per spec change. Subcommands: `fidelity`, `eval`, `baseline-check`, `digest`, `candidates` (labelling aid), `dump` (passages for answer_sim) |
| `run.sh` | Entry point (make-style targets above) |
| `extract_real.py` | Pulls the user turns from `chat_turns` (artifacts DB, `mode=ro`) whose note is bound to a known source |
| `build_fixtures.py` | `normalize` (adds qid/origin/variant to the old sets), `real RAW` (merges the hand labels), `select N` |
| `make_variants.py` | Paraphrase and pasted-output variants of a 20% synthetic slice (every 5th row). Every call sends a system message (RS-14) |
| `gen_questions.py`, `answer_sim.py`, `judge.py`, `run_in_docker.sh` | The original prototype (question generation, and the answer-level replay for E-3) |
| `../runs/retrieval/baseline-20261027.json` | The stored §3.1 table, the fixture digest, and per-source counts (RS-AC2). `eval/runs/` is gitignored |

## Fixture sets (`fixtures/`)

Every row has `qid`, `origin`, `variant`, `source_id`, `question`, and gold. Gold is `chunk_index` +
`content_type`, or a `gold` list in which **any** listed chunk counts as a hit. A null gold is excluded from
recall and MRR, but the row still counts toward the passages-returned stats (how many scoped queries get
fewer than 8 passages, or none: RS-2).

| Set | Rows | origin / variant | Notes |
|---|---|---|---|
| `synthetic_questions.jsonl` | 368 (360 usable) | synthetic / base | **The §3.1 set.** One gold chunk per row, written by E4B |
| `synthetic_paraphrase.jsonl` | 72 | synthetic / paraphrase | Vaguer rewrites of every 5th base row; `parent_qid` links each to its base row |
| `synthetic_pasted.jsonl` | 72 | synthetic / pasted | The same 72 rows plus a model-written pasted block (output, error or config). The block comes after the prose on even rows and before it on odd rows |
| `real_questions.jsonl` | 101 | real / base | Every note-chat user turn on a known source. 57 have a hand-labelled gold. `gold_status` ∈ labelled / not-in-source / unclear / context-dependent / paste-only / no-retrieval-intent; also `has_paste` |
| `real_labels.jsonl` | 101 | (labels) | The hand labels that `build_fixtures.py real` merges, keyed by qid |
| `day13_hand.jsonl` (+`.dump`) | 4 | 2 real, 2 hand | The original `origin` text moves to `origin_note` |
| `sample12.jsonl` (+`.dump`) | 12 | synthetic / base | The cross-source answer sample (§3.4) |

Sets are never pooled. The report has one group per set, plus a `base-slice` group: the parent rows of the
variant sets. Read a variant's drop against that slice, not against the whole 360.

## Reading the numbers

- The §3.1 reproduction is `synthetic/base [synthetic_questions]`. The variant and real sets are separate
  groups and do not change it.
- Real recall uses multi-chunk gold (any hit), so it is more lenient per row than synthetic. The labels were
  chosen from the union of every variant's top-12 plus a grep of the source, so chunks that no variant ranks
  are under-represented. Treat real recall as an upper-leaning estimate.
- Real questions are mostly about one source (note chat), so their library-wide numbers are informational only.
