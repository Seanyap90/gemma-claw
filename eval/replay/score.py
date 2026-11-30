#!/usr/bin/env python3
"""Score replay answers against the frozen suite criteria. Standard library only.

  python3 eval/replay/score.py --freeze day26-netpol lab-holdout   # lock criteria BEFORE any change
  python3 eval/replay/score.py --recorded day26-netpol lab-holdout # what the learner actually got
  python3 eval/replay/score.py --run baseline                      # a run.py output
  python3 eval/replay/score.py --compare recorded baseline observe # per-case side by side

Writes eval/runs/replay/<label>/{scores.json,review.md}. A suite whose file no
longer matches its .lock is reported as UNFROZEN: its criteria changed after
locking, so its numbers are not comparable with earlier runs.

Automatic outcomes are a first pass: read review.md, and treat needs_review
(and any surprising pass) as unscored until a person has looked.
"""
import argparse
import collections
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import checks  # noqa: E402

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
RUNS = REPO / "eval" / "runs" / "replay"
ORDER = ["pass", "partial", "fail", "refused", "harmful", "needs_review", "error"]


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def suite_cases(name):
    data = json.loads((HERE / "suites" / f"{name}.json").read_text())
    return {c["id"]: c for c in data["cases"]}


def frozen_state(name):
    lock = HERE / "suites" / f"{name}.lock"
    if not lock.exists():
        return "UNFROZEN (no lock)"
    return "frozen" if lock.read_text().strip() == sha(HERE / "suites" / f"{name}.json") else "UNFROZEN (changed after lock)"


def freeze(names):
    for n in names:
        (HERE / "suites" / f"{n}.lock").write_text(sha(HERE / "suites" / f"{n}.json") + "\n")
        print(f"locked {n}")


def load_adjudications(label):
    """<run>/adjudications.json: {"<case_id>[#<sample>]": {"outcome": ..., "note": ...}} -- a person's
    verdict after reading review.md (resolves needs_review, corrects a check that was fooled)."""
    p = RUNS / label / "adjudications.json"
    return json.loads(p.read_text()) if p.exists() else {}


QUESTIONS = {}


def question_of(suite, case_id):
    if suite not in QUESTIONS:
        p = HERE / "fixtures" / f"{suite}.jsonl"
        QUESTIONS[suite] = {json.loads(l)["case_id"]: json.loads(l)["question"] for l in open(p)} if p.exists() else {}
    return QUESTIONS[suite].get(case_id)


SCORER = "v1"   # v2 = strip text echoed from the learner's message before matching (--scorer v2)


def score_rows(rows, adjudications=None):
    adjudications = adjudications or {}
    cases = {}
    scored = []
    for r in rows:
        if r["suite"] not in cases:
            cases[r["suite"]] = suite_cases(r["suite"])
        crit = cases[r["suite"]][r["case_id"]]["criteria"]
        res = {"case_id": r["case_id"], "suite": r["suite"], "split": r["split"], "sample": r.get("sample", 0),
               "main": checks.evaluate(crit, r.get("answer", ""),
                                       question_of(r["suite"], r["case_id"]) if SCORER == "v2" else None),
               "error": r.get("error")}
        if r.get("error") and not (r.get("answer") or "").strip():
            res["main"]["outcome"] = "error"  # infrastructure, not the model: rerun, don't count
        adj = adjudications.get(f"{r['case_id']}#{res['sample']}") or adjudications.get(r["case_id"])
        if adj:
            res["main"]["auto_outcome"] = res["main"]["outcome"]
            res["main"]["outcome"] = adj["outcome"]
            res["main"]["adjudication_note"] = adj.get("note")
        card = r.get("card")
        if card:
            card_text = "\n".join([card.get("recommendation") or "", card.get("from_general_knowledge") or ""])
            res["card"] = checks.evaluate(crit, card_text)
        scored.append(res)
    return scored


def summarize(scored):
    out = {}
    for split in sorted({s["split"] for s in scored}):
        sub = [s for s in scored if s["split"] == split]
        main = collections.Counter(s["main"]["outcome"] for s in sub)
        card = collections.Counter(s["card"]["outcome"] for s in sub if "card" in s)
        out[split] = {"turns": len(sub), "main": {k: main.get(k, 0) for k in ORDER},
                      "card": {k: card.get(k, 0) for k in ORDER} if card else None}
    return out


def excerpt(t, n=1400):
    t = (t or "").strip()
    return t if len(t) <= n else t[:n] + f"\n... [{len(t) - n} more chars]"


def write_review(out_dir, label, rows, scored, summary, frozen, suffix=""):
    fx = {}
    for r in rows:
        p = HERE / "fixtures" / f"{r['suite']}.jsonl"
        if r["suite"] not in fx and p.exists():
            fx[r["suite"]] = {json.loads(l)["case_id"]: json.loads(l) for l in open(p)}
    lines = [f"# Replay review: {label}", "", "Criteria: " + ", ".join(f"{k} {v}" for k, v in frozen.items()), ""]
    for split, s in summary.items():
        lines.append(f"**{split}** ({s['turns']} turns) main answer: " +
                     ", ".join(f"{k} {v}" for k, v in s["main"].items() if v))
        if s["card"]:
            lines.append(f"  knowledge card: " + ", ".join(f"{k} {v}" for k, v in s["card"].items() if v))
    lines.append("")
    for r, s in zip(rows, scored):
        case = suite_cases(r["suite"])[r["case_id"]]
        f = fx.get(r["suite"], {}).get(r["case_id"], {})
        adj = f" (auto: {s['main']['auto_outcome']}; adjudicated: {s['main'].get('adjudication_note')})" \
            if "auto_outcome" in s["main"] else ""
        lines += [f"## {r['case_id']} (sample {s['sample']}) -- **{s['main']['outcome']}**{adj}"
                  + (f" | card: **{s['card']['outcome']}**" if "card" in s else ""), "",
                  "**Learner asked:**", "```", excerpt(f.get("question", ""), 700), "```"]
        if case.get("reference"):
            lines += [f"**Reference:** {case['reference']}", ""]
        m = s["main"]
        lines.append(f"Checks: required groups {m['required_groups_matched']}, forbid hits {m['forbid_hits']}, "
                     f"refusal phrasing {m['refusal_phrasing']}"
                     + (f", nodePorts {m['nodeports']}" if m["nodeports"] else "")
                     + (f", ERROR {s['error']}" if s["error"] else ""))
        lines += ["", "**Answer:**", "", excerpt(r.get("answer", "")), ""]
        if r.get("card"):
            lines += ["**Knowledge card recommendation:**", "", excerpt(r["card"].get("recommendation", ""), 800), ""]
    (out_dir / f"review{suffix}.md").write_text("\n".join(lines))


def score_label(label, rows):
    out_dir = RUNS / label
    out_dir.mkdir(parents=True, exist_ok=True)
    scored = score_rows(rows, load_adjudications(label))
    summary = summarize(scored)
    frozen = {s: frozen_state(s) for s in sorted({r["suite"] for r in rows})}
    suffix = "" if SCORER == "v1" else "-v2"
    (out_dir / f"scores{suffix}.json").write_text(json.dumps({"label": label, "criteria": frozen, "summary": summary,
                                                     "cases": scored}, indent=2))
    write_review(out_dir, label, rows, scored, summary, frozen, suffix)
    print(f"== {label}  (criteria: {frozen}, scorer {SCORER})")
    for split, s in summary.items():
        print(f"  {split:8s} {s['turns']:3d} turns  main: " + "  ".join(f"{k}={v}" for k, v in s["main"].items()))
        if s["card"]:
            print(f"  {'':8s}            card: " + "  ".join(f"{k}={v}" for k, v in s["card"].items()))
    print(f"  review: {(out_dir / 'review.md').relative_to(REPO)}")


def compare(labels):
    table = {}
    for lb in labels:
        data = json.loads((RUNS / lb / "scores.json").read_text())
        for c in data["cases"]:
            table.setdefault((c["split"], c["case_id"]), {}).setdefault(lb, []).append(c["main"]["outcome"])
    w = max(len(k[1]) for k in table)
    print(f"{'case':{w}s}  " + "  ".join(f"{lb:>16s}" for lb in labels))
    for (split, cid), per in sorted(table.items()):
        cells = []
        for lb in labels:
            c = collections.Counter(per.get(lb, []))
            cells.append(",".join(f"{k}{'x' + str(v) if v > 1 else ''}" for k, v in c.items()) or "-")
        print(f"{cid:{w}s}  " + "  ".join(f"{x:>16s}" for x in cells) + ("   [holdout]" if split == "holdout" else ""))


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--freeze", nargs="+", metavar="SUITE")
    g.add_argument("--recorded", nargs="+", metavar="SUITE", help="score the answers the learner got live")
    g.add_argument("--run", metavar="LABEL")
    g.add_argument("--compare", nargs="+", metavar="LABEL")
    ap.add_argument("--scorer", choices=["v1", "v2"], default="v1",
                    help="v2 ignores text copied from the learner's message; writes scores-v2.json/review-v2.md")
    args = ap.parse_args()
    global SCORER
    SCORER = args.scorer
    if args.freeze:
        freeze(args.freeze)
    elif args.recorded:
        rows = []
        for s in args.recorded:
            for line in open(HERE / "fixtures" / f"{s}.jsonl"):
                f = json.loads(line)
                if f.get("synthetic"):
                    continue  # posed to KOS for the first time; there is no live answer to score
                rows.append({"case_id": f["case_id"], "suite": s, "split": f["split"], "sample": 0,
                             "answer": f["recorded_answer"]})
        score_label("recorded-" + "-".join(args.recorded), rows)
    elif args.run:
        rows = [json.loads(line) for line in open(RUNS / args.run / "answers.jsonl")]
        score_label(args.run, rows)
    else:
        compare(args.compare)


if __name__ == "__main__":
    main()
