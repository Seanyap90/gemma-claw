"""Derive a decision policy from a declaration + a labelled set. Generic: no decision, topic or threshold is named here.

  MEDIA_WORKER_API_KEY=... python3 -I eval/decisions/fit_policy.py same_tech [--reuse]

Inputs (both frozen with a .lock):
  media-worker/decisions/<id>.json  question, act_when option, zone actions, costs, act_cap, calibration_max_ece
  sets/<id>.jsonl         rows {id, split: fit|test, gold: option key, state: text}

Method (classical, nothing hand-tuned):
  1. Replay each state through POST /v1/systemone (logprob readout) -> raw probabilities.
  2. Calibrate: temperature fit on the fit split (eval/diagnosis/calibrate.py); ECE by 2-fold CV. Above the declared
     maximum -> not calibrated -> the policy may only add (no act zone, ADR-DD7).
  3. Zones from costs (Bayes / Chow three-zone rule): for calibrated p = P(act_when) pick the cheapest of
        act    : (1-p) * act_wrong
        skip   : p * skip_wrong
        gather : p * gather_when_act_right + (1-p) * gather_when_act_wrong
     The two cut-offs are read off a grid -- they are consequences of the costs, never typed in.
  4. Check the act zone (Neyman-Pearson): wrong-act rate on out-of-sample probabilities (fit rows: the other CV fold's
     temperature; test rows: the fit-split temperature) must have a one-sided Clopper-Pearson upper bound <= act_cap.
     Fails -> act disabled, those turns go to gather (degrade by subtraction).
  5. Write report.md + policy.json (status "proposed") under eval/runs/decisions/<id>/. Importing it is an operator step.
"""
import argparse
import datetime
import hashlib
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "eval/diagnosis"))
sys.path.insert(0, os.path.join(ROOT, "eval/replay"))
import calibrate  # noqa: E402  (temper, fit_T, ece)
import relevance_probe as rp  # noqa: E402  (post: authenticated media-worker call)
sys.path.insert(0, os.path.join(ROOT, "media-worker"))
import decide  # noqa: E402  (stdlib-only: the runtime's own question hash)


def locked(path):
    raw = open(path, "rb").read()
    lock = path.rsplit(".", 1)[0] + ".lock"
    if os.path.exists(lock) and hashlib.sha256(raw).hexdigest() != open(lock).read().strip():
        raise SystemExit(f"{path} changed after it was frozen")
    return raw


def cp_upper(k, n, conf):
    """One-sided Clopper-Pearson upper bound on a binomial rate (bisection on the binomial CDF)."""
    if n == 0:
        return 1.0
    if k >= n:
        return 1.0
    alpha = 1 - conf
    cdf = lambda p: sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k + 1))
    lo, hi = k / n, 1.0
    for _ in range(100):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if cdf(mid) > alpha else (lo, mid)
    return hi


def zone(p, c):
    cost = {"act": (1 - p) * c["act_wrong"], "skip": p * c["skip_wrong"],
            "gather": p * c["gather_when_act_right"] + (1 - p) * c["gather_when_act_wrong"]}
    return min(cost, key=cost.get)


def cutoffs(c):
    grid = [i / 10000 for i in range(10001)]
    z = [zone(p, c) for p in grid]
    act = [p for p, zz in zip(grid, z) if zz == "act"]
    skip = [p for p, zz in zip(grid, z) if zz == "skip"]
    return {"act_at_or_above": min(act) if act else None, "skip_at_or_below": max(skip) if skip else None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("decision")
    ap.add_argument("--reuse", action="store_true", help="reuse readouts.jsonl from the last run (no replay)")
    a = ap.parse_args()
    decl_path = os.path.join(ROOT, "media-worker", "decisions", a.decision + ".json")
    set_path = os.path.join(HERE, "sets", a.decision + ".jsonl")
    decl_raw, set_raw = locked(decl_path), locked(set_path)
    decl = json.loads(decl_raw)
    rows = [json.loads(l) for l in set_raw.decode().splitlines() if l.strip()]
    out = os.path.join(ROOT, "eval/runs/decisions", a.decision)
    os.makedirs(out, exist_ok=True)
    pos = decl["act_when"]
    keys = [o["key"] for o in decl["question"]["options"]]

    # 1. replay
    cache = os.path.join(out, "readouts.jsonl")
    if a.reuse and os.path.exists(cache):
        got = {r["id"]: r for r in map(json.loads, open(cache))}
        for r in rows:
            r.update({k: got[r["id"]][k] for k in ("ro_probs", "model_id", "abstained")})
    else:
        with open(cache, "w") as f:
            for r in rows:
                resp = rp.post("/v1/systemone", {"state": r["state"], "questions": [decl["question"]],
                                                 "caller": f"fit-policy-{a.decision}"})
                d = resp["decisions"][0]
                if d.get("calibrated"):
                    raise SystemExit("the endpoint already applies a calibration for this id; fit on raw readouts only")
                r.update(ro_probs=d.get("probabilities"), model_id=resp.get("model_id"), abstained=d.get("abstained"))
                f.write(json.dumps({k: r[k] for k in ("id", "ro_probs", "model_id", "abstained")}) + "\n")
    usable = [r for r in rows if r["ro_probs"] and not r["abstained"] and set(r["ro_probs"]) == set(keys)]
    dropped = len(rows) - len(usable)
    fit = [r for r in usable if r["split"] == "fit"]
    test = [r for r in usable if r["split"] == "test"]

    # 2. calibrate
    T = calibrate.fit_T(fit)
    fa, fb = fit[0::2], fit[1::2]
    ta, tb = calibrate.fit_T(fa), calibrate.fit_T(fb)
    ece_cv = (calibrate.ece(fb, ta) * len(fb) + calibrate.ece(fa, tb) * len(fa)) / len(fit)
    calibrated = ece_cv <= decl["calibration_max_ece"]
    for r in fa:
        r["p_oos"] = calibrate.temper(r["ro_probs"], tb)[pos]
    for r in fb:
        r["p_oos"] = calibrate.temper(r["ro_probs"], ta)[pos]
    for r in test:
        r["p_oos"] = calibrate.temper(r["ro_probs"], T)[pos]

    # 3. zones from costs
    c = decl["costs"]
    cut = cutoffs(c)
    for r in fit + test:
        r["zone"] = zone(r["p_oos"], c)

    # 4. act-zone check
    neg = [r for r in fit + test if r["gold"] != pos]
    k = sum(r["zone"] == "act" for r in neg)
    bound = cp_upper(k, len(neg), decl["act_cap"]["confidence"])
    act_ok = calibrated and bound <= decl["act_cap"]["max_wrong_rate"]
    zero_err_bound = cp_upper(0, len(neg), decl["act_cap"]["confidence"])
    need_n = next(n for n in range(1, 100000) if cp_upper(0, n, decl["act_cap"]["confidence"]) <= decl["act_cap"]["max_wrong_rate"])

    def table(rs):
        t = {}
        for r in rs:
            t.setdefault(r["zone"], {}).setdefault(r["gold"], 0)
            t[r["zone"]][r["gold"]] += 1
        return t

    policy = {
        "question_type": decl["question"]["id"], "backend": "logprob_readout",
        "model_id": usable[0]["model_id"] if usable else None,
        "question_hash": decide.inputs_hash("", decide.question_from_dict(decl["question"]))[1],
        "temperature": T, "ece_cv": round(ece_cv, 4), "calibrated": calibrated,
        "act_when": pos, "cutoffs_on_p_act_when": cut, "act_enabled": act_ok,
        "act_wrong": {"k": k, "n": len(neg), "upper_bound": round(bound, 4), **decl["act_cap"]},
        "n_fit": len(fit), "n_test": len(test), "dropped_abstained": dropped,
        "declaration_sha256": hashlib.sha256(decl_raw).hexdigest(),
        "set_sha256": hashlib.sha256(set_raw).hexdigest(),
        "fitted_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "status": "proposed",
    }
    json.dump(policy, open(os.path.join(out, "policy.json"), "w"), indent=1)
    mid = sorted((r for r in fit + test if r["zone"] == "gather"), key=lambda r: r["p_oos"])
    lines = [
        f"# Policy fit: `{a.decision}` ({policy['fitted_at']})", "",
        f"- Model `{policy['model_id']}`, logprob readout. Rows: fit {len(fit)}, test {len(test)}, abstained/dropped {dropped}.",
        f"- **Calibration:** temperature {T}, ECE (2-fold CV) {ece_cv:.3f} vs max {decl['calibration_max_ece']} -> "
        f"{'calibrated' if calibrated else 'NOT calibrated (add-only)'}.",
        f"- **Zones from the declared costs** {json.dumps(c)}, on calibrated P({pos}): act at or above "
        f"{cut['act_at_or_above']}, skip at or below {cut['skip_at_or_below']}, gather in between.",
        f"- **Act-zone check:** {k} wrong acts of {len(neg)} gold-`{[x for x in keys if x != pos][0]}` rows; one-sided "
        f"{int(decl['act_cap']['confidence'] * 100)}% upper bound {bound:.3f} vs cap {decl['act_cap']['max_wrong_rate']} -> "
        f"**act {'ENABLED' if act_ok else 'DISABLED (those turns gather instead)'}**.",
        f"- With zero errors, {len(neg)} rows can support at best {zero_err_bound:.3f}; the cap needs at least {need_n} clean rows.",
        "", "## Zone x gold (out-of-sample probabilities)", "",
        f"- fit:  `{json.dumps(table(fit))}`", f"- test: `{json.dumps(table(test))}`",
        "", "## Rows in the gather zone (what the warning would fire on)", "",
    ] + [f"- {r['id']} ({r['split']}, gold {r['gold']}) P({pos})={r['p_oos']:.3f}" for r in mid]
    open(os.path.join(out, "report.md"), "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
