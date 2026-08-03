#!/usr/bin/env python3
"""P1-1 AC-23 differential (NITRO-CKO-BACKLOG.md): does write_cko_entries
(media-worker's ported CKO writer, CKO_WRITER=media-worker) reproduce the
goclaw bash path's exact output for real sources?

Runs INSIDE the media-worker container (`import server`), because it needs
server.py's real acquisition functions (fetch_metadata, try_captions,
whisper_transcribe, run_visual_pass) -- the actual pipeline, not a replay of
already-chunked disk output (which would double-apply the chunker's
here-string newline quirk and give a false signal).

Writes into a SCRATCH directory (never the production entries dir), so the
live corpus is never at risk. Diffs every produced file against the existing
goclaw-produced golden files, byte-for-byte, excluding the four fields AC-23
exempts (ingested, summary, tags, ingest_timestamp) which are either
wall-clock or model-generated and non-deterministic by construction.

Usage (from the host):
    docker cp eval/oracle/spike_ac23_differential.py media-worker:/app/
    docker exec media-worker python3 /app/spike_ac23_differential.py
"""
import glob
import json
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, "/app")
import server  # noqa: E402

EXEMPT_FRONTMATTER_KEYS = {"ingested", "summary", "tags"}
EXEMPT_MANIFEST_KEYS = {"ingest_timestamp"}

# Sources chosen per AC-23: the known degenerate-visual source, the largest
# source in the corpus by chunk count, and one moderate source. NOTE: no
# source in the current 59-source corpus exceeds 99 minutes (max observed:
# 2lcx74HUz1U at ~70 min by last transcript timestamp) -- the ">99 minutes"
# sub-requirement is UNSATISFIABLE against the current corpus and is recorded
# as a finding, not silently substituted.
SOURCES = ["Q9fHJLSyd7Q", "2lcx74HUz1U", "WcdMC3Lj4tU"]

DUMMY_GEN = {"summary": "", "tags": []}  # summary/tags are AC-23-exempt


def _acquire(vid, workdir):
    url = f"https://www.youtube.com/watch?v={vid}"
    meta = server.fetch_metadata(url)
    transcript = server.try_captions(url, workdir)
    source = "captions"
    if not transcript or len(transcript.strip()) < 20:
        transcript = server.whisper_transcribe(url, workdir)
        source = "whisper"
    video = server.download_video(url, workdir, max_height=480)
    visual = server.run_visual_pass(video, workdir, source_id=meta.get("video_id"))
    return meta, transcript, source, visual


def _diff_entry(sid, name, scratch_dir, mismatches):
    gold_path = f"{server.ENTRIES}/{name}"
    got_path = f"{scratch_dir}/{name}"
    gold_fm, gold_body = server.parse_md(gold_path)
    got_fm, got_body = server.parse_md(got_path)
    if gold_body != got_body:
        mismatches.append(f"{sid}/{name}: body differs")
    for key in set(gold_fm) | set(got_fm):
        if key in EXEMPT_FRONTMATTER_KEYS:
            continue
        if gold_fm.get(key) != got_fm.get(key):
            mismatches.append(
                f"{sid}/{name}: frontmatter[{key!r}] gold={gold_fm.get(key)!r} "
                f"got={got_fm.get(key)!r}")


def _diff_manifest(sid, scratch_dir, mismatches):
    with open(f"{server.ENTRIES}/{sid}-manifest.json", encoding="utf-8") as fh:
        gold = json.load(fh)
    with open(f"{scratch_dir}/{sid}-manifest.json", encoding="utf-8") as fh:
        got = json.load(fh)
    for key in set(gold) | set(got):
        if key in EXEMPT_MANIFEST_KEYS:
            continue
        if gold.get(key) != got.get(key):
            mismatches.append(
                f"{sid}: manifest[{key!r}] gold={gold.get(key)!r} got={got.get(key)!r}")


def run_one(sid):
    workdir = tempfile.mkdtemp(dir=server.SPOOL_DIR)
    scratch_dir = tempfile.mkdtemp(prefix=f"ac23-{sid}-")
    mismatches = []
    try:
        t0 = time.time()
        meta, transcript, source, visual = _acquire(sid, workdir)
        acquire_s = time.time() - t0

        server.write_cko_entries(meta, DUMMY_GEN, transcript, source, visual,
                                  mem_dir=scratch_dir)

        gold_names = sorted(os.path.basename(p) for p in
                            glob.glob(f"{server.ENTRIES}/{sid}-*.md"))
        got_names = sorted(os.path.basename(p) for p in
                           glob.glob(f"{scratch_dir}/{sid}-*.md"))
        if gold_names != got_names:
            mismatches.append(
                f"{sid}: filename set differs. gold-only="
                f"{sorted(set(gold_names) - set(got_names))} got-only="
                f"{sorted(set(got_names) - set(gold_names))}")
        else:
            for name in gold_names:
                _diff_entry(sid, name, scratch_dir, mismatches)
            _diff_manifest(sid, scratch_dir, mismatches)

        return {"source_id": sid, "acquire_seconds": round(acquire_s, 1),
                "chunks_compared": len(gold_names), "mismatches": mismatches,
                "verdict": "PASS" if not mismatches else "FAIL"}
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(scratch_dir, ignore_errors=True)


def main():
    results = [run_one(sid) for sid in SOURCES]
    for r in results:
        print(f"[{r['verdict']}] {r['source_id']} "
              f"({r['chunks_compared']} chunks, acquire {r['acquire_seconds']}s)")
        for m in r["mismatches"]:
            print(f"    {m}")

    n_pass = sum(1 for r in results if r["verdict"] == "PASS")
    print(f"\n=== AC-23 differential: {n_pass}/{len(results)} PASS ===")
    print("NOTE: no source in the current corpus exceeds 99 minutes (max "
          "~70 min, 2lcx74HUz1U) -- the '>99 minutes' AC-23 sub-requirement "
          "is unsatisfiable against the current corpus; this is a corpus gap, "
          "not something substituted around.")

    out = {"results": results, "verdict": f"{n_pass}/{len(results)} PASS",
           "gt_99_minute_source": "NONE IN CORPUS (max observed ~70 min)"}
    with open("/tmp/ac23_differential_result.json", "w") as fh:
        json.dump(out, fh, indent=2)


if __name__ == "__main__":
    main()
