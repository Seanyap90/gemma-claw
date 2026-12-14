#!/usr/bin/env python3
"""P0 gate of the case file: run parse.facts() over the frozen lab pastes and compare with expected.json.

  python3 eval/case_file/extract.py [--dump] [--out eval/case_file/results.json]

Pass = every expected fact recovered, every merged-state fact holds, and 0 facts attached to the wrong object
(an extracted fact whose line is outside every hand-written line range of its object). A second, informational
pass reads the pastes as the server receives them after the app's paste budget (received/*.txt). Stdlib only."""
import argparse
import hashlib
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
DIAG = os.path.join(REPO, "media-worker", "capabilities", "diagnosis")


def load_parser():
    """parse.py alone: the package __init__ registers Flask routes."""
    spec = importlib.util.spec_from_file_location("case_parse", os.path.join(DIAG, "parse.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["case_parse"] = mod
    spec.loader.exec_module(mod)
    return mod


def pastes(suite):
    """[(turn id, learner message)] in conversation order."""
    if suite == "day26-netpol":
        with open(os.path.join(REPO, "eval/replay/fixtures/day26-netpol.jsonl")) as fh:
            rows = [json.loads(line) for line in fh]
        return [(r["case_id"].split("-")[1], r["question"]) for r in rows]
    with open(os.path.join(REPO, f"eval/replay/sim/{suite}.json")) as fh:
        turns = json.load(fh)["turns"]
    return [(t["id"].split("-")[0], t.get("message") or t.get("text") or t.get("question")) for t in turns]


def norm(v):
    return " ".join(str(v).split())


def tup(f):
    return (f.kind, f.name, f.key, norm(f.value), f.source)


def owned(fact, owners, lines):
    for first, last, kind, name in owners:
        if not first <= fact.line_no <= last or kind != fact.kind:
            continue
        if isinstance(name, dict):                 # a table: the object is this row's name cell
            cells = lines[fact.line_no].split()
            name = cells[name["col"]] if len(cells) > name["col"] else None
            if fact.kind == "container":
                name = fact.name if fact.name in cells else None
        if name == fact.name:
            return True
    return False


def run(parser, expected, received=False, dump=False):
    report = {}
    for suite, spec in expected.items():
        if suite.startswith("_"):
            continue
        merged, rows = {}, {"expected": 0, "recovered": 0, "extracted": 0, "wrong_object": [], "missing": [],
                            "state_expected": 0, "state_missing": []}
        for turn, text in pastes(suite):
            trimmed = False
            path = os.path.join(HERE, "received", f"{suite}.{turn}.txt")
            if received and os.path.exists(path):
                with open(path) as fh:
                    text, trimmed = fh.read(), True
            got = parser.facts(text)
            if dump:
                print(f"== {suite} {turn}: {len(got)}")
                for f in got:
                    print(f"   {f.line_no:>3} {f.kind or '-'}/{f.name[:60]} | {f.key[:50]} = {f.value[:80]!r} [{f.source}]")
            want = spec["turns"].get(turn, {"facts": [], "owners": []})
            have = {tup(f) for f in got}
            rows["extracted"] += len(got)
            rows["expected"] += len(want["facts"])
            for k, n, key, v, s in want["facts"]:
                if (k, n, key, norm(v), s) in have:
                    rows["recovered"] += 1
                else:
                    rows["missing"].append([turn, k, n, key, v])
            lines = text.split("\n")
            for f in got:
                # line ranges are written against the raw paste; a trimmed paste is checked on raw line numbers
                if trimmed:
                    raw = dict(pastes(suite))[turn].split("\n")
                    hits = [i for i, l in enumerate(raw) if l == parser.APP_NOTE_RE.sub("", lines[f.line_no])]
                    ok = any(owned(type(f)(**{**f.__dict__, "line_no": i}), want["owners"], raw) for i in hits)
                else:
                    ok = owned(f, want["owners"], lines)
                if not ok:
                    rows["wrong_object"].append([turn, f.kind, f.name, f.key, f.value[:80], f.line_no])
                merged[(f.kind, f.name, f.key, f.source)] = norm(f.value)
            for k, n, key, v, s in spec["state"].get(turn, []):
                rows["state_expected"] += 1
                if merged.get((k, n, key, s)) != norm(v):
                    rows["state_missing"].append([turn, k, n, key, v, merged.get((k, n, key, s))])
        report[suite] = rows
    return report


def show(title, report):
    print(f"\n{title}")
    print(f"{'suite':<22}{'expected':>9}{'recovered':>10}{'state':>9}{'extracted':>10}{'wrong obj':>10}")
    for suite, r in report.items():
        state = f"{r['state_expected'] - len(r['state_missing'])}/{r['state_expected']}"
        print(f"{suite:<22}{r['expected']:>9}{r['recovered']:>10}{state:>9}{r['extracted']:>10}{len(r['wrong_object']):>10}")
    for suite, r in report.items():
        for kind in ("missing", "state_missing", "wrong_object"):
            for row in r[kind]:
                print(f"  {suite} {kind}: {row}")
    return all(not r["missing"] and not r["wrong_object"] and not r["state_missing"] for r in report.values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump", action="store_true", help="print every extracted fact")
    ap.add_argument("--out", default=os.path.join(HERE, "results.json"))
    args = ap.parse_args()
    with open(os.path.join(HERE, "expected.json"), "rb") as fh:
        raw = fh.read()
    with open(os.path.join(HERE, "expected.lock")) as fh:
        frozen = fh.read().split()[0] == hashlib.sha256(raw).hexdigest()
    expected = json.loads(raw)
    parser = load_parser()
    full = run(parser, expected, dump=args.dump)
    trimmed = run(parser, expected, received=True)
    ok = show("GATE: raw pastes", full)
    show("INFO: as the server receives them (app paste budget applied to Day 37 t01, Day 35 t08)", trimmed)
    with open(args.out, "w") as fh:
        json.dump({"frozen": frozen, "gate_pass": ok and frozen, "raw": full, "received": trimmed}, fh, indent=1)
    print(f"\nexpected.json {'matches' if frozen else 'DOES NOT MATCH'} expected.lock")
    print("GATE", "PASS" if ok and frozen else "FAIL")
    return 0 if ok and frozen else 1


if __name__ == "__main__":
    sys.exit(main())
