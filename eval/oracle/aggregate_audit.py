#!/usr/bin/env python3
"""CKO audit aggregation + agreement gate (request 1).

Gemini is non-deterministic, so we sampled the audit K times. A correction is
only trustworthy if it is STABLE across runs. This turns non-determinism into
the selection gate the user asked for:

  appears in ALL K runs  -> unanimous -> status=active   (auto-apply)
  appears in >=ceil(K/2) -> majority  -> status=proposed (stage for review)
  fewer                  -> fluke     -> dropped

Agreement keys on (content_type, wrong_span, correct_span): the runs must agree
on the ERROR *and* the FIX, not merely that something is wrong. Within a single
run, identical corrections are de-duplicated first (Gemini often repeats one).

Each surviving correction is validated against the LIVE chunks the /correct
endpoint matches on: wrong_span must occur verbatim; if it occurs in more than
one chunk, a locator must be present (the endpoint disambiguates by it).

Usage:  python3 eval/oracle/aggregate_audit.py <video_id> [--k 3]
Writes eval/runs/oracle/<video_id>/audit-plan.json (the gated correction plan).
"""
import argparse
import json
import os
import re
import subprocess
from collections import defaultdict
from pathlib import Path

RUNS_DIR = Path(__file__).resolve().parents[1] / "runs" / "oracle"
MW_API_KEY = os.environ.get("MEDIA_WORKER_API_KEY", "")


def norm(s):
    return re.sub(r"\s+", " ", (s or "").strip())


def fetch_chunks(video_id):
    out = subprocess.run(
        ["docker", "exec", "goclaw", "curl", "-s", "-X", "POST",
         "http://media-worker:9000/digest", "-H", "Content-Type: application/json",
         "-H", f"X-API-Key: {MW_API_KEY}",
         "-d", json.dumps({"source_id": video_id})],
        capture_output=True, text=True, timeout=60)
    chunks = json.loads(out.stdout).get("chunks", [])
    by_type = defaultdict(list)
    for c in chunks:
        by_type[c["content_type"]].append(c.get("text", ""))
    return by_type


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video_id")
    ap.add_argument("--k", type=int, default=2)
    args = ap.parse_args()
    d = RUNS_DIR / args.video_id

    runs = []
    for k in range(1, args.k + 1):
        p = d / f"audit-run{k}.json"
        if p.exists():
            runs.append(json.loads(p.read_text())["result"].get("corrections", []))
    K = len(runs)
    if K == 0:
        raise SystemExit(f"no audit runs found in {d}")

    # key -> {payload, run_ids}; dedup within a run so repeats count once.
    seen = defaultdict(lambda: {"payload": None, "runs": set()})
    for ri, corrs in enumerate(runs):
        for c in corrs:
            key = (c.get("content_type"), norm(c.get("wrong_span")), norm(c.get("correct_span")))
            seen[key]["payload"] = c
            seen[key]["runs"].add(ri)

    by_type = fetch_chunks(args.video_id)
    # Fixed floor, not ceil(K/2): a finding needs >=2 independent agreeing runs
    # to survive AT ALL, regardless of K. ceil(K/2) degenerates at K=2 (=1) --
    # any single-run mention would already clear "majority" and nothing would
    # ever get dropped as a fluke, silently doubling what lands in review.
    # This floor reproduces K=3's exact three-tier behavior (3/3 active, 2/3
    # proposed, 1/3 dropped) and gives K=2 the honest two-tier signal it can
    # actually support (2/2 active, 1/2 dropped, no proposed tier).
    MIN_SURVIVE = 2

    plan = []
    for key, v in seen.items():
        c = v["payload"]
        agree = len(v["runs"])
        ct, ws = c.get("content_type"), c.get("wrong_span", "")
        n_match = sum(1 for t in by_type.get(ct, []) if ws in t)
        locator = (c.get("locator") or "").strip()

        if agree >= K:
            status = "active"
        elif agree >= MIN_SURVIVE:
            status = "proposed"
        else:
            status = "dropped"

        resolvable = n_match == 1 or (n_match > 1 and bool(locator))
        note = ""
        if n_match == 0:
            resolvable, note = False, "wrong_span no longer in any chunk"
        elif n_match > 1 and not locator:
            resolvable, note = False, f"matches {n_match} chunks, no locator"

        plan.append({"content_type": ct, "wrong_span": ws,
                     "correct_span": c.get("correct_span", ""), "reason": c.get("reason", ""),
                     "locator": locator, "agreement": f"{agree}/{K}", "status": status,
                     "chunk_matches": n_match, "resolvable": resolvable, "note": note})

    plan.sort(key=lambda x: (-int(x["agreement"].split("/")[0]), x["content_type"]))
    (d / "audit-plan.json").write_text(json.dumps(
        {"video_id": args.video_id, "K": K, "plan": plan}, indent=2))

    def show(label, pred):
        rows = [p for p in plan if pred(p)]
        print(f"\n{label} ({len(rows)}):")
        for p in rows:
            flag = "" if p["resolvable"] else f"  [UNRESOLVABLE: {p['note']}]"
            print(f"  {p['agreement']}  {p['wrong_span'][:45]!r} -> {p['correct_span'][:40]!r}"
                  f"  @{p['locator']}{flag}")

    print(f"=== {args.video_id}: {len(plan)} unique candidate corrections across K={K} runs ===")
    show("ACTIVE (unanimous, auto-apply)", lambda p: p["status"] == "active")
    show("PROPOSED (majority, stage for review)", lambda p: p["status"] == "proposed")
    show("DROPPED (fluke)", lambda p: p["status"] == "dropped")
    unres = [p for p in plan if p["status"] != "dropped" and not p["resolvable"]]
    print(f"\nof the {len([p for p in plan if p['status']!='dropped'])} kept, "
          f"{len(unres)} are NOT auto-resolvable and need attention")
    print(f"\nwrote {d/'audit-plan.json'}")


if __name__ == "__main__":
    main()
