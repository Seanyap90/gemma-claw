#!/usr/bin/env python3
"""Apply the gated correction plan (aggregate_audit.py output) via /correct.

Deliberately exercises BOTH code paths on real data as a backward-compat +
new-feature check, not just a write:
  - status=active (agreement==K/K): status omitted from the request, letting
    the endpoint's PRE-EXISTING substring-vs-whole-chunk heuristic decide.
    All of these are substring matches, so the old heuristic independently
    computes "active" too -- if it doesn't, that's a regression, not a
    successful apply.
  - status=proposed (majority, not unanimous): status IS passed explicitly,
    because the old heuristic alone would call these substring matches
    "active" too -- only the new override forces "proposed". If a record
    comes back "active" here, the override isn't wired correctly.
Records dropped ones and any unresolvable ones. Refuses to run if the plan's
video_id doesn't match --video-id, so this can't accidentally fire the wrong
plan file into the wrong source.

Usage: python3 eval/oracle/apply_corrections.py <video_id> [--version TAG] [--dry-run]
"""
import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

RUNS_DIR = Path(__file__).resolve().parents[1] / "runs" / "oracle"
MW_API_KEY = os.environ.get("MEDIA_WORKER_API_KEY", "")


def post_correct(source_id, content_type, wrong, correct, reason, locator,
                  status, version, author):
    body = {"source_id": source_id, "content_type": content_type,
            "original_text": wrong, "corrected_text": correct, "reason": reason,
            "locator": locator, "version": version, "author": author}
    if status:
        body["status"] = status
    out = subprocess.run(
        ["docker", "exec", "goclaw", "curl", "-s", "-X", "POST",
         "http://media-worker:9000/correct", "-H", "Content-Type: application/json",
         "-H", f"X-API-Key: {MW_API_KEY}",
         "-d", json.dumps(body)],
        capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        return {"status": "transport_error", "answer": out.stderr[:300]}
    try:
        return json.loads(out.stdout)
    except json.JSONDecodeError:
        return {"status": "unreadable", "answer": out.stdout[:300]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video_id")
    ap.add_argument("--version", default=None,
                     help="defaults to gemini-oracle-<video_id>-<UTC date>")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    plan_path = RUNS_DIR / args.video_id / "audit-plan.json"
    plan_doc = json.loads(plan_path.read_text())
    if plan_doc["video_id"] != args.video_id:
        sys.exit(f"plan video_id {plan_doc['video_id']!r} != {args.video_id!r}, refusing")

    version = args.version or f"gemini-oracle-{args.video_id}-{datetime.now(timezone.utc):%Y%m%d}"
    author = "gemini-oracle"

    kept = [p for p in plan_doc["plan"] if p["status"] != "dropped"]
    print(f"{len(kept)} corrections to apply (version={version!r}), "
          f"{'DRY RUN' if args.dry_run else 'LIVE'}\n")

    results = []
    for p in kept:
        # Deliberate: only pass status explicitly for the majority/"proposed"
        # tier, to exercise the override path; unanimous/"active" tier omits
        # it and relies on the pre-existing heuristic (see module docstring).
        explicit_status = p["status"] if p["status"] == "proposed" else None
        print(f"[{p['agreement']}] {p['content_type']:10} {p['wrong_span'][:40]!r} "
              f"-> {p['correct_span'][:40]!r}  (explicit_status={explicit_status})")
        if args.dry_run:
            continue
        resp = post_correct(args.video_id, p["content_type"], p["wrong_span"],
                            p["correct_span"], p["reason"], p["locator"],
                            explicit_status, version, author)
        expected = p["status"]
        got = resp.get("correction_status") or resp.get("status")
        ok = resp.get("status") == "ok" and got == expected
        tag = "OK" if ok else "MISMATCH"
        print(f"    -> {tag}: http_status={resp.get('status')} "
              f"correction_status={resp.get('correction_status')} "
              f"chunk_index={resp.get('chunk_index')} expected={expected}")
        results.append({"expected": expected, "response": resp, "ok": ok})

    if not args.dry_run:
        n_ok = sum(1 for r in results if r["ok"])
        print(f"\n{n_ok}/{len(results)} applied as expected")
        (RUNS_DIR / args.video_id / "apply-result.json").write_text(
            json.dumps({"video_id": args.video_id, "version": version,
                       "results": results}, indent=2))
        if n_ok != len(results):
            sys.exit(1)


if __name__ == "__main__":
    main()
