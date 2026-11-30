#!/usr/bin/env python3
"""Score interpreter (or coder) outputs directly against interpreter_expected.json, per sample and voted.
  python3 eval/replay/interp_score.py facts/interpreter-v1.raw.json [more.raw.json ...]
"""
import json, re, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from checks import strip_echo  # noqa: E402

EXP = {k: v for k, v in json.loads((HERE / "interpreter_expected.json").read_text()).items() if not k.startswith("_")}
FIX = {}
for p in (HERE / "fixtures").glob("*.jsonl"):
    for line in open(p):
        f = json.loads(line); FIX[f["case_id"]] = f["question"]


def text_of(s):
    parts = [s.get("reasoning", ""), s.get("reason", "")]
    parts += [o.get("meaning", "") for o in s.get("observations", [])]
    parts += [u.get("point", "") + " " + u.get("command_to_check", "") for u in s.get("uncertain", [])]
    return "\n".join(parts)


def judge(cid, verdict, text):
    e = EXP[cid]
    t = strip_echo(text, FIX[cid])
    keys = all(any(re.search(p, t, re.I) for p in g) for g in e["keys"])
    return (verdict in e["verdicts"]), keys


def main():
    for path in sys.argv[1:]:
        raw = json.loads(Path(path).read_text())
        tot = {"samples": 0, "verdict_ok": 0, "both_ok": 0, "voted_verdict_ok": 0, "voted_both_ok": 0, "cases": 0}
        rows = []
        for cid, r in raw.items():
            if cid not in EXP or "samples" not in r:
                continue
            tot["cases"] += 1
            per = [judge(cid, s.get("verdict"), text_of(s)) for s in r["samples"]]
            tot["samples"] += len(per); tot["verdict_ok"] += sum(v for v, _ in per); tot["both_ok"] += sum(v and k for v, k in per)
            vv, vk = judge(cid, r["vote"]["verdict"], text_of(next((s for s in r["samples"] if s["verdict"] == r["vote"]["verdict"]), r["samples"][0])))
            tot["voted_verdict_ok"] += vv; tot["voted_both_ok"] += vv and vk
            rows.append(f"  {cid:40s} voted={r['vote']['verdict']:8s} {'OK ' if vv and vk else ('v  ' if vv else '-- ')} samples verdict/both: {sum(v for v,_ in per)}/{sum(v and k for v,k in per)} of {len(per)}")
        print(f"== {path}"); print("\n".join(rows))
        print(f"  TOTAL cases {tot['cases']}: voted verdict ok {tot['voted_verdict_ok']}, voted verdict+meaning ok {tot['voted_both_ok']}; "
              f"samples verdict ok {tot['verdict_ok']}/{tot['samples']}, both ok {tot['both_ok']}/{tot['samples']}")


if __name__ == "__main__":
    main()
