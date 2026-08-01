#!/usr/bin/env python3
"""Playlist orchestrator (request 2). Chains the already-validated single-video
pipeline (gemini_oracle.py -> aggregate_audit.py -> apply_corrections.py ->
compare_answer.py) across every video in a YouTube playlist.

Deliberately shells out to the exact same CLI entry points already proven on
one video, rather than reimplementing their logic via imports -- guarantees
the batch runner behaves identically to what was already validated, with zero
risk of drift between "what the tested single-video flow does" and "what the
playlist runner does".

TWO EXPLICIT PHASES, not one combined per-video pass:

  Phase 1 (ingest): transcribe_and_store.sh for every video, direct docker
    exec -- deterministic, no reason to route through the chat LLM's tool-call
    judgment for a scripted batch job. 100% local (Whisper/SmolVLM), NEVER
    calls Gemini, so it can never be blocked by a Gemini rate limit or
    exhausted credits/quota.

  Phase 2 (audit -> aggregate -> apply -> compare): everything that touches
    Gemini, run only against videos phase 1 already ingested.

Why split, not the original single combined pass: with one combined pass,
video N's Gemini-stage failure (retried up to ~8 min of backoff per call, see
_gemini_client.py) had to fully play out and fail before video N+1's
INGESTION -- which doesn't even touch Gemini -- could start. If Gemini credits
are actually exhausted (not just rate-limited), every remaining video would
pay that ~8-minute doomed-retry tax before its own ingestion could even begin.
Splitting means ingestion for the whole playlist always completes regardless
of Gemini's state, and a circuit breaker (below) stops wasting retry budget
on Gemini calls once failure looks systemic rather than per-video.

Circuit breaker: after CONSECUTIVE_FAIL_LIMIT videos in a row fail at an
ACTUAL Gemini call (audit or compare -- not aggregate/apply_corrections,
which don't call Gemini and can fail for unrelated reasons like a
media-worker hiccup), phase 2 stops attempting further Gemini stages for the
rest of THIS run. Remaining videos are marked "pending_gemini" (already
ingested, not yet processed) rather than each burning its own retry budget on
a call that's going to fail the same way. Re-running the identical command
after topping up credits skips every already-"done" video and every
already-ingested video, and picks up exactly the "pending_gemini" ones.

Usage:
  set -a; source .env; set +a
  python3 eval/oracle/run_playlist.py <playlist-url-or-id> [--k 2] \\
      [--max-videos N] [--force] [--skip-correct] [--skip-compare] [--yes]

Without --yes, prints the video count + a cost estimate and stops -- rerun
with --yes (or answer the prompt) to actually spend the API budget. The
estimate only counts REMAINING work (excludes already-"done" videos from a
prior run), so re-running after a credit top-up shows the smaller, accurate
remaining cost, not the whole playlist's cost again.
"""
import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

EVAL_ROOT = Path(__file__).resolve().parents[1]
RUNS_DIR = EVAL_ROOT / "runs" / "oracle"
ORACLE_DIR = Path(__file__).resolve().parent

CONSECUTIVE_FAIL_LIMIT = 2  # see module docstring: trip after this many
                            # consecutive audit/compare failures, not per-video

# gemini-3.1-pro-preview rate card (confirmed 2026-07-30, under-200K-token
# tier -- both audit and compare calls fall well under 200K prompt tokens):
# $2.00/1M cache-miss input, $0.20/1M cached input, $12.00/1M output.
PRICE_IN_MISS = 2.00 / 1_000_000
PRICE_IN_CACHED = 0.20 / 1_000_000
PRICE_OUT = 12.00 / 1_000_000

# Measured this session on one real video's K=3 audit run (audit-run1/2/3.json):
# a cold (first) call and a warm (repeat-within-batch, ~99% cache hit) call.
# compare/judge calls now persist usage too (compare_answer.py fix), but this
# estimate still scales from audit's cost by the measured total-token ratio
# for simplicity -- flagged as an estimate, not a measured figure, every print.
COLD_CALL_COST = 123351 * PRICE_IN_MISS + (1226 + 5209) * PRICE_OUT       # ~$0.324
WARM_CALL_COST = ((123351 - 121980) * PRICE_IN_MISS + 121980 * PRICE_IN_CACHED
                  + (1025 + 4835) * PRICE_OUT)                            # ~$0.098
COMPARE_SCALE = 118056 / 123351  # compare calls run ~4% fewer total tokens than audit


def sh(cmd, timeout=None):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def extract_playlist_id(arg):
    m = re.search(r"[?&]list=([A-Za-z0-9_-]+)", arg)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{10,}", arg):
        return arg
    raise SystemExit(f"could not parse a playlist id from: {arg!r}")


def list_playlist_videos(playlist_id):
    url = f"https://www.youtube.com/playlist?list={playlist_id}"
    r = sh(["docker", "exec", "media-worker", "yt-dlp", "--flat-playlist",
            "--print", "id", url], timeout=120)
    if r.returncode != 0:
        raise SystemExit(f"yt-dlp playlist listing failed:\n{r.stderr[-2000:]}")
    ids = [line.strip() for line in r.stdout.splitlines() if line.strip()]
    if not ids:
        raise SystemExit(f"playlist {playlist_id} returned zero videos "
                         f"(private/deleted/empty?):\n{r.stderr[-500:]}")
    return ids


def already_ingested(video_id):
    r = sh(["docker", "exec", "goclaw", "test", "-f",
            f"/home/goclaw/.goclaw/memory/entries/{video_id}-manifest.json"])
    return r.returncode == 0


def load_state(path):
    if path.exists():
        return json.loads(path.read_text())
    return {"videos": {}}


def save_state(path, state):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(path)


def run_stage(name, cmd, timeout):
    t0 = time.time()
    try:
        r = sh(cmd, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        # A slow-but-alive Gemini call (e.g. a heavy thinking budget on a
        # dense video) must degrade into a normal failed-stage result so the
        # circuit breaker and per-video state saving still work -- letting
        # this propagate crashes the whole orchestrator process, losing the
        # rest of the playlist run's progress bookkeeping for no reason.
        elapsed = round(time.time() - t0, 1)
        out = (e.stdout or "") if isinstance(e.stdout, str) else (e.stdout or b"").decode(errors="replace")
        err = (e.stderr or "") if isinstance(e.stderr, str) else (e.stderr or b"").decode(errors="replace")
        return {"stage": name, "ok": False, "elapsed_s": elapsed, "returncode": None,
               "tail": (out[-1500:] + err[-1500:] + f"\nTIMEOUT after {timeout}s")}
    elapsed = round(time.time() - t0, 1)
    ok = r.returncode == 0
    return {"stage": name, "ok": ok, "elapsed_s": elapsed,
           "returncode": r.returncode,
           "tail": (r.stdout[-1500:] + r.stderr[-1500:]) if not ok else r.stdout[-500:]}


def ingest_video(video_id, force):
    """Phase 1. Local only -- never touches Gemini. Returns (status, log_entry)
    with status in {'ingested', 'ingest_failed'}."""
    if not force and already_ingested(video_id):
        return "ingested", {"stage": "ingest", "ok": True, "skipped": "already ingested"}
    url = f"https://www.youtube.com/watch?v={video_id}"
    res = run_stage("ingest", ["docker", "exec", "goclaw",
                    "transcribe_and_store.sh", url], timeout=900)
    return ("ingested" if res["ok"] else "ingest_failed"), res


def run_gemini_stages(video_id, k, skip_correct, skip_compare):
    """Phase 2, for one already-ingested video. Returns (status, log,
    gemini_call_failed). gemini_call_failed is True only when the failing
    stage was audit or compare (an ACTUAL Gemini call) -- aggregate and
    apply_corrections don't call Gemini, so their failures don't feed the
    circuit breaker in main(), which exists specifically to detect exhausted
    Gemini credits/quota, not unrelated local-pipeline problems."""
    log = []

    if not skip_correct:
        res = run_stage("audit", ["python3", str(ORACLE_DIR / "gemini_oracle.py"),
                        video_id, "audit", "--k", str(k)], timeout=2000)
        log.append(res)
        if not res["ok"]:
            return "pending_gemini", log, True

        res = run_stage("aggregate", ["python3", str(ORACLE_DIR / "aggregate_audit.py"),
                        video_id, "--k", str(k)], timeout=120)
        log.append(res)
        if not res["ok"]:
            return "pending_gemini", log, False

        res = run_stage("apply_corrections", ["python3",
                        str(ORACLE_DIR / "apply_corrections.py"), video_id], timeout=120)
        log.append(res)
        # Deliberately non-blocking: apply_corrections.py exits 1 whenever ANY
        # single correction fails to apply (e.g. a paraphrase mismatch against
        # the stored chunk, or a "flag only, no replacement" finding with an
        # empty corrected_text), even when the rest applied cleanly. Gating
        # the whole video on 100% clean apply would strand it in
        # pending_gemini forever on a re-run, since these mismatches are
        # deterministic. See apply-result.json for the per-correction detail.

    if not skip_compare:
        res = run_stage("compare", ["python3", str(ORACLE_DIR / "compare_answer.py"),
                        video_id, "--k", str(k), "--session-key",
                        f"ws_playlist_{video_id[:8]}"], timeout=2000)
        log.append(res)
        if not res["ok"]:
            return "pending_gemini", log, True

    return "done", log, False


def _stage_cost_range(k):
    """(low, high) $ for K calls of ONE stage against ONE video: low assumes
    the first call is cold and calls 2..K each hit the warm/cached price
    (observed behavior, not guaranteed -- implicit caching is opportunistic);
    high assumes every call is cold (caching never triggers)."""
    if k <= 0:
        return 0.0, 0.0
    low = COLD_CALL_COST + (k - 1) * WARM_CALL_COST
    high = k * COLD_CALL_COST
    return low, high


def print_estimate(pending_video_ids, total_n, k, skip_correct, skip_compare):
    """pending_video_ids: videos NOT already 'done' -- the actual remaining
    Gemini spend. total_n may be larger on a resumed run; both are shown so
    it's clear this is a remaining-cost estimate, not the whole playlist's."""
    calls_per_video = 0
    if not skip_correct:
        calls_per_video += k  # audit
    if not skip_compare:
        calls_per_video += k  # judge
    n = len(pending_video_ids)
    total_calls = n * calls_per_video

    per_video_low = per_video_high = 0.0
    if not skip_correct:
        lo, hi = _stage_cost_range(k)
        per_video_low += lo
        per_video_high += hi
    if not skip_compare:
        lo, hi = _stage_cost_range(k)
        per_video_low += lo * COMPARE_SCALE
        per_video_high += hi * COMPARE_SCALE

    print(f"\nPlaylist has {total_n} videos total"
         f"{f', {total_n - n} already done (skipped)' if total_n != n else ''}.")
    print(f"{n} video(s) remaining to process.")
    print(f"K={k}, correct={'off' if skip_correct else 'on'}, "
          f"compare={'off' if skip_compare else 'on'}")
    print(f"Estimated Gemini calls: {total_calls} ({calls_per_video}/video)")
    print(f"Estimated cost: ${per_video_low*n:,.2f} to ${per_video_high*n:,.2f} "
          f"(${per_video_low:.2f}-${per_video_high:.2f}/video)")
    print(f"  low end assumes Gemini's implicit per-video cache holds across "
          f"repeat calls within a video's K samples (measured this session, "
          f"not contractually guaranteed); high end assumes it never triggers.")
    print(f"  compare-stage $ is SCALED from audit's measured cost, not itself "
          f"measured yet on a fresh run.")
    print(f"  gemini-3.1-pro-preview rate card as of 2026-07-30; re-check if "
          f"pricing or model changes.")
    print(f"Plus {n} local ingestions (whisper/SmolVLM, no external cost) for "
         f"any of those {n} not already ingested.\n")


def summarize(state):
    videos = state["videos"]
    done = [v for v in videos.values() if v.get("status") == "done"]
    # Two distinct reasons a video is ingested but not "done": Phase 2 was
    # attempted and failed at a Gemini call (status == "pending_gemini"), or
    # Phase 2 was never attempted at all (status absent -- e.g. an
    # ingest-only run via --skip-correct --skip-compare). Both need a future
    # real run to process them, so both count here; distinguished in the
    # printed detail since "never attempted" isn't a failure to explain.
    pending = {vid: v for vid, v in videos.items()
              if v.get("ingest_status") == "ingested" and v.get("status") != "done"}
    ingest_failed = {vid: v for vid, v in videos.items()
                     if v.get("ingest_status") == "ingest_failed"}
    print(f"\n=== playlist run summary ===")
    print(f"{len(done)} done, {len(pending)} pending gemini "
         f"(ingested, not yet processed), {len(ingest_failed)} ingest failed, "
         f"{len(videos)} total")
    if pending:
        print("\nPENDING GEMINI (ingested OK; re-run this same command after "
             "topping up credits to process just these):")
        for vid, v in pending.items():
            if v.get("status") == "pending_gemini":
                note = v.get("note", "")
                print(f"  {vid}{': ' + note if note else ''}")
            else:
                print(f"  {vid}: never attempted (ingest-only run)")
    if ingest_failed:
        print("\nINGEST FAILED (not a credit issue -- check the video/URL/captions):")
        for vid, v in ingest_failed.items():
            print(f"  {vid}")
    print(f"\nPer-video artifacts: eval/runs/oracle/<video_id>/"
         f"{{audit-plan,apply-result,compare-result}}.json")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("playlist", help="playlist URL or bare playlist id")
    ap.add_argument("--k", type=int, default=2)
    ap.add_argument("--max-videos", type=int, default=None)
    ap.add_argument("--force", action="store_true", help="re-ingest even if already present")
    ap.add_argument("--skip-correct", action="store_true")
    ap.add_argument("--skip-compare", action="store_true")
    ap.add_argument("--yes", action="store_true", help="skip the cost-estimate confirmation")
    ap.add_argument("--state-file", default=None)
    args = ap.parse_args()

    playlist_id = extract_playlist_id(args.playlist)
    print(f"Resolving playlist {playlist_id}...")
    video_ids = list_playlist_videos(playlist_id)
    if args.max_videos:
        video_ids = video_ids[:args.max_videos]

    state_path = Path(args.state_file) if args.state_file else \
        RUNS_DIR / f"playlist-{playlist_id}-state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state = load_state(state_path)

    pending_ids = [vid for vid in video_ids
                  if state["videos"].get(vid, {}).get("status") != "done"]
    print_estimate(pending_ids, len(video_ids), args.k, args.skip_correct, args.skip_compare)
    if not args.yes:
        print("Re-run with --yes to execute (or add --max-videos N to try a subset first).")
        sys.exit(0)

    # === Phase 1: ingest every video. Local only -- never blocked by Gemini. ===
    print(f"=== Phase 1: ingest ({len(video_ids)} videos) ===")
    for i, vid in enumerate(video_ids, 1):
        v = state["videos"].setdefault(vid, {})
        if v.get("ingest_status") == "ingested" and not args.force:
            print(f"[{i}/{len(video_ids)}] {vid}: already ingested, skipping")
            continue
        print(f"[{i}/{len(video_ids)}] {vid}: ingesting...")
        t0 = time.time()
        ingest_status, ingest_log = ingest_video(vid, args.force)
        v["ingest_status"] = ingest_status
        v["ingest_log"] = ingest_log
        v["ingest_elapsed_s"] = round(time.time() - t0, 1)
        v["updated"] = datetime.now(timezone.utc).isoformat()
        save_state(state_path, state)
        print(f"    {ingest_status} in {v['ingest_elapsed_s']}s")

    # === Phase 2: Gemini-dependent stages, only for videos that ingested OK. ===
    # When both --skip-correct and --skip-compare are set, there are no stages
    # left to run at all -- run_gemini_stages would fall through to `return
    # "done", ...` unconditionally, which previously overwrote every eligible
    # video's status to "done" with an empty gemini_log even though nothing
    # Gemini-related had happened. That silently strands a video: a later real
    # run filters on `status != "done"` and would skip it forever. Skip Phase 2
    # entirely in this mode instead -- don't touch status/gemini_log at all.
    if args.skip_correct and args.skip_compare:
        print("\n=== Phase 2: skipped entirely (--skip-correct and --skip-compare "
             "both set -- ingest-only run, no video's status is modified) ===")
        save_state(state_path, state)
        summarize(state)
        print(f"\nstate: {state_path}")
        return

    to_process = [vid for vid in video_ids
                 if state["videos"].get(vid, {}).get("ingest_status") == "ingested"
                 and state["videos"].get(vid, {}).get("status") != "done"]
    print(f"\n=== Phase 2: audit / correct / compare ({len(to_process)} videos) ===")

    consecutive_gemini_failures = 0
    breaker_tripped = False

    for i, vid in enumerate(to_process, 1):
        v = state["videos"][vid]
        if breaker_tripped:
            v["status"] = "pending_gemini"
            v["note"] = (f"skipped: {CONSECUTIVE_FAIL_LIMIT} consecutive Gemini failures "
                        f"earlier this run (likely exhausted credits/quota). Already "
                        f"ingested -- re-run this same command after topping up.")
            v["updated"] = datetime.now(timezone.utc).isoformat()
            continue

        print(f"[{i}/{len(to_process)}] {vid}: gemini stages...")
        t0 = time.time()
        status, log, gemini_failed = run_gemini_stages(
            vid, args.k, args.skip_correct, args.skip_compare)
        v["status"] = status
        v["gemini_log"] = log
        v["gemini_elapsed_s"] = round(time.time() - t0, 1)
        v["updated"] = datetime.now(timezone.utc).isoformat()
        v.pop("note", None)
        save_state(state_path, state)

        if gemini_failed:
            consecutive_gemini_failures += 1
            print(f"    {status} in {v['gemini_elapsed_s']}s "
                 f"(consecutive Gemini failures: "
                 f"{consecutive_gemini_failures}/{CONSECUTIVE_FAIL_LIMIT})")
            if consecutive_gemini_failures >= CONSECUTIVE_FAIL_LIMIT:
                breaker_tripped = True
                print(f"    *** {CONSECUTIVE_FAIL_LIMIT} consecutive Gemini failures --"
                     f" assuming credits/quota exhausted. Stopping further Gemini calls"
                     f" this run. Remaining videos are already ingested and will show"
                     f" as 'pending_gemini' -- re-run this exact command after topping"
                     f" up to process just those. ***")
        else:
            consecutive_gemini_failures = 0
            print(f"    {status} in {v['gemini_elapsed_s']}s")

    save_state(state_path, state)
    summarize(state)
    print(f"\nstate: {state_path}")


if __name__ == "__main__":
    main()
