#!/usr/bin/env python3
"""P2 offline gate: run the relation engine on the merged facts after every paste turn.

Day 37: compared with p2_expected.json (frozen; sha in p2_expected.lock) -- each expected meaning present exactly in
its turn range, nothing else emitted. Other suites: every meaning printed for adjudication by reading the facts.
No live service is touched.   python3 eval/case_file/p2_meanings.py [--all]"""
import glob, hashlib, importlib.util, json, os, sys, types

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
DIAG = os.path.join(REPO, "media-worker/capabilities/diagnosis")
sys.path.insert(0, HERE)
import extract  # noqa: E402


def diagnosis():
    pkg = types.ModuleType("diag"); pkg.__path__ = [DIAG]; sys.modules["diag"] = pkg
    for n in ("parse", "flags", "episodes", "relations"):
        spec = importlib.util.spec_from_file_location("diag." + n, f"{DIAG}/{n}.py")
        mod = importlib.util.module_from_spec(spec); sys.modules["diag." + n] = mod
        spec.loader.exec_module(mod); setattr(pkg, n, mod)
    return sys.modules["diag.parse"], sys.modules["diag.episodes"], sys.modules["diag.relations"]


parse, episodes, relations = diagnosis()


def per_turn(texts):
    case, out = {}, []
    for n, text in enumerate(texts, 1):
        case = episodes.merge_case(case, parse.facts(text), n)
        out.append(relations.evaluate(case["facts"]))
    return out


def day37():
    exp_path = os.path.join(HERE, "p2_expected.json")
    lock = open(os.path.join(HERE, "p2_expected.lock")).read().strip()
    assert hashlib.sha256(open(exp_path, "rb").read()).hexdigest() == lock, "p2_expected.json changed since frozen"
    expected = json.load(open(exp_path))["day37-voting"]
    turns = extract.pastes("day37-voting")
    found = per_turn([t for _, t in turns])
    ok, rows = True, []
    for n, meanings in enumerate(found, 1):
        got = {(m["rule"], m["subject"], m["value"]) for m in meanings}
        want = {(e["rule"], e["subject"], e["value"]) for e in expected if e["from"] <= n <= e["to"]}
        missing, extra = want - got, got - want
        near_ok = all(m.get("near") == e.get("near") for m in meanings for e in expected
                      if (m["rule"], m["subject"], m["value"]) == (e["rule"], e["subject"], e["value"]) and "near" in e)
        other_ok = all(m.get("other") == e.get("other") for m in meanings for e in expected
                       if (m["rule"], m["subject"], m["value"]) == (e["rule"], e["subject"], e["value"]) and "other" in e)
        good = not missing and not extra and near_ok and other_ok
        ok &= good
        rows.append((n, turns[n - 1][0], len(want), len(got & want), sorted(missing), sorted(extra), near_ok and other_ok))
        print(f"paste {n:>2} {turns[n-1][0]}: expected {len(want)} found {len(got & want)}"
              f"{'' if good else '  <-- FAIL'}{'  missing ' + str(sorted(missing)) if missing else ''}"
              f"{'  EXTRA ' + str(sorted(extra)) if extra else ''}{'' if near_ok and other_ok else '  wrong near/other'}")
        for m in meanings:
            print(f"      - {m['text']}")
    print("\nDay 37 gate:", "PASS" if ok else "FAIL")
    return ok


def others():
    print("\n===== other suites: every meaning, for adjudication =====")
    total = 0
    for case_id, text in extract.pastes("day26-netpol"):
        for m in per_turn([text])[0]:
            total += 1
            print(f"day26 {case_id}: {m['text']}")
    for path in sorted(glob.glob(os.path.join(REPO, "eval/replay/sim/*.json"))):
        suite = os.path.basename(path)[:-5]
        if suite in ("day37-voting", "sources-notes"):
            continue
        try:
            turns = extract.pastes(suite)
        except (KeyError, TypeError, ValueError):
            continue
        seen = set()
        for n, meanings in enumerate(per_turn([t or "" for _, t in turns]), 1):
            for m in meanings:
                k = (m["rule"], m["subject"], m["value"])
                if k not in seen:
                    seen.add(k); total += 1
                    print(f"{suite} from paste {n}: {m['text']}")
    print(f"\nmeanings outside Day 37: {total}")


def day37_holds():
    """The 'holds' lines (flag part holds) against p2h_expected.json; the failing meanings are checked by day37()."""
    exp_path = os.path.join(HERE, "p2h_expected.json")
    lock = open(os.path.join(HERE, "p2h_expected.lock")).read().strip()
    assert hashlib.sha256(open(exp_path, "rb").read()).hexdigest() == lock, "p2h_expected.json changed since frozen"
    expected = json.load(open(exp_path))["day37-voting"]
    turns = extract.pastes("day37-voting")
    case, ok = {}, True
    print("\n===== holds lines (DIAGNOSIS_CASE_FILE=facts+rules+holds) =====")
    for n, (tid, text) in enumerate(turns, 1):
        case = episodes.merge_case(case, parse.facts(text), n)
        got = {(m["rule"], m["subject"], m["value"]) for m in relations.evaluate(case["facts"], holds=True) if m.get("holds")}
        want = {(e["rule"], e["subject"], e["value"]) for e in expected if e["from"] <= n <= e["to"]}
        good = got == want
        ok &= good
        print(f"paste {n:>2} {tid}: expected {len(want)} found {len(got & want)}{'' if good else '  <-- FAIL missing ' + str(sorted(want - got)) + ' extra ' + str(sorted(got - want))}")
    print("Day 37 holds gate:", "PASS" if ok else "FAIL")
    return ok


if __name__ == "__main__":
    passed = day37() and day37_holds()
    if "--all" in sys.argv:
        others()
    sys.exit(0 if passed else 1)
