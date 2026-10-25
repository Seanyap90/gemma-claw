#!/usr/bin/env python3
"""DD-0-5 + the AC-DD1 report. Reads a run's decisions.jsonl and prints, per
question type and split (all / real / synthetic):

  generation: accuracy, p50/p95 latency
  readout   : accuracy, flip rate (argmax differs between option orders),
              ECE raw, ECE after temperature fit (2-fold CV -- reported
              ECE is never measured on the fold the temperature was fit on),
              p50/p95 latency (both orders), min option-label mass

and writes calibration.json: {f"{qtype}|logprob_readout|{model_id}":
{temperature, ece_raw, ece_cv, n}} with the temperature fit on ALL rows
(what DD-1-4 would load), alongside the honest CV estimate.

  python3 eval/diagnosis/calibrate.py RUN_DIR
"""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

T_GRID = [0.5 + 0.25 * i for i in range(40)]  # 0.5 .. 10.25


def temper(probs, T):
    logs = {k: math.log(max(p, 1e-9)) / T for k, p in probs.items()}
    m = max(logs.values())
    ex = {k: math.exp(v - m) for k, v in logs.items()}
    z = sum(ex.values())
    return {k: v / z for k, v in ex.items()}


def nll(rows, T):
    return -sum(math.log(max(temper(r["ro_probs"], T)[r["gold"]], 1e-9)) for r in rows) / max(1, len(rows))


def fit_T(rows):
    return min(T_GRID, key=lambda T: nll(rows, T)) if rows else 1.0


def ece(rows, T=1.0, bins=10):
    if not rows:
        return None
    buckets = [[] for _ in range(bins)]
    for r in rows:
        p = temper(r["ro_probs"], T)
        k = max(p, key=p.get)
        conf = p[k]
        buckets[min(bins - 1, int(conf * bins))].append((conf, k == r["gold"]))
    return sum(len(b) / len(rows) * abs(sum(c for c, _ in b) / len(b) - sum(ok for _, ok in b) / len(b))
               for b in buckets if b)


def ece_cv(rows):
    if len(rows) < 4:
        return None
    a, b = rows[0::2], rows[1::2]
    ta, tb = fit_T(a), fit_T(b)
    return (ece(b, ta) * len(b) + ece(a, tb) * len(a)) / len(rows)


def summarize(rows):
    n = len(rows)
    gen_ok = [k == r["gold"] for r in rows for k in r["gen_keys"]]
    gen_lat = [x for r in rows for x in r["gen_latency_s"]]
    ro_ok = [max(r["ro_probs"], key=r["ro_probs"].get) == r["gold"] for r in rows]
    ro_lat = [r["ro_latency_s"] for r in rows]
    fmt = lambda x: None if x is None else round(x, 3)
    return {
        "n": n,
        "gen_acc": fmt(sum(gen_ok) / len(gen_ok)) if gen_ok else None,
        "gen_p50_s": fmt(common.pctl(gen_lat, 50)), "gen_p95_s": fmt(common.pctl(gen_lat, 95)),
        "gen_none_rate": fmt(sum(k is None for r in rows for k in r["gen_keys"]) / len(gen_ok)) if gen_ok else None,
        "gen_tok_p50": common.pctl([t for r in rows for t in r.get("gen_tokens", []) if t is not None], 50),
        "ro_acc": fmt(sum(ro_ok) / n) if n else None,
        "ro_flip_rate": fmt(sum(r["ro_flip"] for r in rows) / n) if n else None,
        "ro_ece_raw": fmt(ece(rows)), "ro_ece_cv": fmt(ece_cv(rows)),
        "ro_p50_s": fmt(common.pctl(ro_lat, 50)), "ro_p95_s": fmt(common.pctl(ro_lat, 95)),
        "ro_min_mass": fmt(min(r["ro_mass"] for r in rows)) if n else None,
    }


def main():
    run_dir = Path(sys.argv[1])
    rows = [r for f in sorted(run_dir.glob("**/decisions.jsonl")) for r in common.load_jsonl(f)]
    meta = {}
    for m in run_dir.glob("**/meta_*.json"):
        meta.update(json.loads(m.read_text()))
    mid = meta.get("model_id") or common.model_id()
    report, calib = {}, {}
    for qtype in sorted({r["qtype"] for r in rows}):
        qr = [r for r in rows if r["qtype"] == qtype]
        report[qtype] = {split: summarize(sub) for split, sub in
                         (("all", qr), ("real", [r for r in qr if not r["synthetic"]]),
                          ("synthetic", [r for r in qr if r["synthetic"]])) if sub}
        calib[f"{qtype}|logprob_readout|{mid}"] = {
            "temperature": fit_T(qr), "ece_raw": report[qtype]["all"]["ro_ece_raw"],
            "ece_cv": report[qtype]["all"]["ro_ece_cv"], "n": len(qr)}
    common.write_json(run_dir / "ac_dd1_report.json", {"model_id": mid, "report": report})
    common.write_json(run_dir / "calibration.json", calib)
    hdr = f"{'question':16s} {'split':9s} {'n':>3s} | {'gen acc':>7s} {'none':>5s} {'tok50':>5s} {'gen p95':>7s} | {'ro acc':>6s} {'flip':>5s} {'ECEraw':>6s} {'ECEcv':>6s} {'ro p95':>6s} {'mass':>5s}"
    print(f"model: {mid}\n{hdr}\n" + "-" * len(hdr))
    for qtype, splits in report.items():
        for split, s in splits.items():
            g = lambda k: "" if s[k] is None else s[k]
            print(f"{qtype:16s} {split:9s} {s['n']:3d} | {g('gen_acc'):>7} {g('gen_none_rate'):>5} {g('gen_tok_p50'):>5} {g('gen_p95_s'):>7} | "
                  f"{g('ro_acc'):>6} {g('ro_flip_rate'):>5} {g('ro_ece_raw'):>6} {g('ro_ece_cv'):>6} "
                  f"{g('ro_p95_s'):>6} {g('ro_min_mass'):>5}")
    print("wrote", run_dir / "ac_dd1_report.json", "and calibration.json")


if __name__ == "__main__":
    main()
