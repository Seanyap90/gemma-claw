"""DD-0-2 core: run one decision question over labelled items with BOTH
backends -- production-shaped generation and readout in both option orders --
and write one row per (item, question). Shared by interpret.py and
sufficiency.py."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402


def run_question(items, qspec, state_fn, out_path, gen_samples=1):
    qtype, question, options = qspec
    rows = []
    with open(out_path, "a", encoding="utf-8") as fh:
        for it in items:
            gold = it.get(qtype)
            if gold is None:
                continue
            state = state_fn(it)
            ro = common.readout_both_orders(state, question, options)
            gens = [common.generate_choice(state, question, options) for _ in range(gen_samples)]
            row = {
                "id": it["id"], "topic": it["topic"], "source": it["source"],
                "synthetic": it["synthetic"], "qtype": qtype, "gold": gold,
                "gen_keys": [g["key"] for g in gens],
                "gen_latency_s": [g["latency_s"] for g in gens],
                "gen_tokens": [g["completion_tokens"] for g in gens],
                "ro_probs": ro["probs"], "ro_fwd": ro["fwd"], "ro_rev": ro["rev"],
                "ro_flip": ro["flip"], "ro_mass": ro["mass"], "ro_latency_s": ro["latency_s"],
                "prompt_chars": len(state),
            }
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            fh.flush()
            rows.append(row)
            ro_arg = max(ro["probs"], key=ro["probs"].get)
            print(f"  {qtype:15s} {it['id']:14s} gold={gold:9s} gen={gens[0]['key']!s:9s} "
                  f"ro={ro_arg:9s} p={ro['probs'][ro_arg]:.2f} flip={int(ro['flip'])}", flush=True)
    return rows
