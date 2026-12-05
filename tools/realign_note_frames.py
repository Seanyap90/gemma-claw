#!/usr/bin/env python3
"""Check (and optionally fix) note frame blocks against the live CKO.

A note is a stored snapshot: each frame block holds a caption ("[08:17]") plus a
framePath/chunkIndex into that source's visual chunks. A re-ingest resamples and
renumbers those chunks, so the pointers can end up on the wrong image while the
captions stay put -- the images still load, they are just the wrong moment, so
nothing surfaces it. Regeneration does not repair this: blocks with no `genHash`
are `user-authored` to classifyBlock, and mergeBlocks never replaces or drops
those, so a regenerate appends a second body and leaves the stale frames.

Default is a read-only audit of every note. --apply repoints each drifted block
onto the visual entry whose OWN first timestamp equals that block's caption, via
PUT with If-Match so a concurrent edit in the app fails the write rather than
being clobbered. The mapping is always derived from the entries on disk, never
hardcoded; a caption with no matching entry, an ambiguous timestamp, or a
missing .jpg is reported and skipped rather than guessed at.

  python3 tools/realign_note_frames.py                 # audit everything
  python3 tools/realign_note_frames.py --source <sid>  # one source
  python3 tools/realign_note_frames.py --apply         # fix what drifted
"""
import argparse, json, re, subprocess, sys, urllib.error, urllib.request

REPO = "/home/seanai/gemma-openclaw"
BASE = "http://localhost:9000"
CONTAINER = "media-worker"
ENTRIES = "/home/goclaw/.goclaw/memory/entries"
FRAMES = "/home/goclaw/.goclaw/memory/frames"
TS_RE = re.compile(r"\[\d\d:\d\d\]")


def key():
    return subprocess.check_output(
        f"grep '^MEDIA_WORKER_API_KEY=' {REPO}/.env | cut -d= -f2",
        shell=True).decode().strip()


def dexec(cmd):
    return subprocess.run(["docker", "exec", CONTAINER, "sh", "-c", cmd],
                          check=True, capture_output=True, text=True).stdout


def api(path, method="GET", body=None, if_match=None, api_key=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"X-API-Key": api_key}
    if data:
        headers["Content-Type"] = "application/json"
    if if_match:
        headers["If-Match"] = if_match
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers=headers)
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r), r.headers.get("ETag")


def visual_index():
    """{sid: ({'[08:17]': ('stem', 16)}, {ambiguous timestamps})}"""
    out = dexec(f"cd {ENTRIES} && for f in *-visual-*.md; do printf '%s\\t' \"$f\"; "
                "grep -o '\\[[0-9][0-9]:[0-9][0-9]\\]' \"$f\" | head -1; done")
    per = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 2 or not parts[1]:
            continue
        stem = parts[0][:-3]
        sid, idx = stem.split("-visual-")[0], int(stem.rsplit("-", 1)[1])
        by_time, dupes = per.setdefault(sid, ({}, set()))
        if parts[1] in by_time:
            dupes.add(parts[1])
        by_time[parts[1]] = (stem, idx)
    for sid, (by_time, dupes) in per.items():
        for t in dupes:
            by_time.pop(t, None)
    return per


def frames_on_disk():
    out = dexec(f"ls {FRAMES}")
    return {d.strip(): {n.strip() for n in dexec(f"ls {FRAMES}/{d.strip()}").splitlines()
                        if n.strip()}
            for d in out.splitlines() if d.strip()}


def plan_for_note(note, by_time, dupes, jpgs):
    """-> (changes, problems) without mutating `note`."""
    changes, problems = [], []
    for i, b in enumerate(note.get("blocks", [])):
        if not b.get("framePath"):
            continue
        cap = TS_RE.search(b.get("text") or "")
        if not cap:
            problems.append(f"block {i}: frame block with no caption timestamp")
            continue
        cap = cap.group(0)
        if cap in dupes:
            problems.append(f"block {i}: {cap} maps to >1 entry, not guessing")
            continue
        target = by_time.get(cap)
        if not target:
            problems.append(f"block {i}: no visual entry at {cap}")
            continue
        stem, idx = target
        want = f"frames/{stem.split('-visual-')[0]}/{stem}.jpg"
        if f"{stem}.jpg" not in jpgs:
            problems.append(f"block {i}: target {stem}.jpg not on disk")
            continue
        if b["framePath"] != want or b.get("chunkIndex") != idx:
            changes.append((i, cap, b["framePath"], want, b.get("chunkIndex"), idx))
    return changes, problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", help="only this source_id")
    ap.add_argument("--apply", action="store_true", help="write the fixes")
    args = ap.parse_args()

    k = key()
    per_source = visual_index()
    jpgs_by_source = frames_on_disk()
    notes, _ = api("/artifacts/notes", api_key=k)
    notes = notes.get("notes", notes if isinstance(notes, list) else [])

    tot_blocks = tot_drift = tot_problem = fixed = 0
    for n in notes:
        sid = next((b.get("sourceId") for b in n.get("blocks", []) if b.get("sourceId")), None)
        if not sid or (args.source and sid != args.source):
            continue
        by_time, dupes = per_source.get(sid, ({}, set()))
        jpgs = jpgs_by_source.get(sid, set())
        nblocks = sum(1 for b in n.get("blocks", []) if b.get("framePath"))
        if not nblocks:
            continue
        tot_blocks += nblocks
        changes, problems = plan_for_note(n, by_time, dupes, jpgs)
        tot_drift += len(changes)
        tot_problem += len(problems)
        if not changes and not problems:
            continue

        print(f"\n{sid}  {str(n.get('title'))[:52]}")
        for i, cap, old_p, new_p, old_i, new_i in changes:
            print(f"  block {i:>3}  {cap}  {old_p.split('/')[-1]} -> {new_p.split('/')[-1]}"
                  f"   chunkIndex {old_i} -> {new_i}")
        for p in problems:
            print(f"  ! {p}")
        if not (args.apply and changes):
            continue

        # Re-fetch for a fresh ETag, re-plan against it, write only the two fields.
        note_id = n.get("id")
        fresh, etag = api(f"/artifacts/notes/{note_id}", api_key=k)
        changes2, problems2 = plan_for_note(fresh, by_time, dupes, jpgs)
        if problems2:
            print("  refusing to write: problems on re-fetch")
            continue
        for i, _cap, _op, new_p, _oi, new_i in changes2:
            fresh["blocks"][i]["framePath"] = new_p
            fresh["blocks"][i]["chunkIndex"] = new_i
        try:
            _, new_etag = api(f"/artifacts/notes/{note_id}", "PUT", fresh, etag, k)
            fixed += len(changes2)
            print(f"  written, etag={new_etag}")
        except urllib.error.HTTPError as e:
            print(f"  PUT failed {e.code}: {e.read().decode()[:200]}")

    scope = args.source or "all sources"
    print(f"\n{scope}: {tot_blocks} frame blocks, {tot_drift} misaligned, "
          f"{tot_problem} unresolvable"
          + (f", {fixed} repointed" if args.apply else ""))
    if tot_drift and not args.apply:
        print("re-run with --apply to repoint them")
    return 0


if __name__ == "__main__":
    sys.exit(main())
