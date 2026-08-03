#!/usr/bin/env python3
"""P1-1 AC-23 differential, isolated (NITRO-CKO-BACKLOG.md).

The first attempt (spike_ac23_differential.py) re-ran acquisition twice --
once historically (the golden corpus) and once now -- and diffed the
results. That conflates two things: whether write_cko_entries ports the
write path correctly, and whether the visual pass (Qwen3VL at
SMOLVLM_TEMPERATURE=0.3, no seed pinned -- deliberately non-deterministic,
server.py:538-554) reproduces the same words twice. It doesn't, by design,
so that differential could never pass regardless of port correctness.

This version acquires ONCE per source (real fetch_metadata/try_captions/
run_visual_pass -- the actual pipeline), then feeds the IDENTICAL captured
(meta, transcript, source, visual) tuple into media-worker's Python writer
here. A companion shell step (spike_ac23_bash_write.sh, run in the goclaw
container) feeds the SAME captured tuple into the bash writer
(_write_memory_entries.sh + transcribe_and_store.sh's manifest assembly).
Only then are the two outputs diffed -- isolating the write-path port from
acquisition's inherent nondeterminism.

Run inside media-worker: docker exec media-worker python3 /app/spike_ac23_capture_and_write.py
"""
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, "/app")
import server  # noqa: E402

SOURCES = ["Q9fHJLSyd7Q", "2lcx74HUz1U", "WcdMC3Lj4tU"]
DUMMY_GEN = {"summary": "", "tags": []}
SHARED = "/home/goclaw/.goclaw/memory/ac23-shared"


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


def main():
    os.makedirs(SHARED, exist_ok=True)
    py_dir = f"{SHARED}/py"
    input_dir = f"{SHARED}/input"
    os.makedirs(py_dir, exist_ok=True)
    os.makedirs(input_dir, exist_ok=True)

    for sid in SOURCES:
        workdir = tempfile.mkdtemp(dir=server.SPOOL_DIR)
        t0 = time.time()
        meta, transcript, source, visual = _acquire(sid, workdir)
        print(f"{sid}: acquired in {time.time()-t0:.1f}s "
              f"({len(transcript)} chars transcript, "
              f"{(visual or {}).get('frames_with_content')} content frames)")

        # Save the captured input so the bash side can replay the SAME data.
        with open(f"{input_dir}/{sid}.json", "w", encoding="utf-8") as fh:
            json.dump({"meta": meta, "gen": DUMMY_GEN, "transcript": transcript,
                       "source": source, "visual": visual}, fh)

        # Write via the Python port, into a source-specific scratch dir.
        scratch = f"{py_dir}/{sid}"
        os.makedirs(scratch, exist_ok=True)
        n = server.write_cko_entries(meta, DUMMY_GEN, transcript, source, visual,
                                      mem_dir=scratch)
        print(f"{sid}: python writer wrote {n} chunks to {scratch}")

    print("\nCaptured inputs at", input_dir)
    print("Python output at", py_dir)
    print("Next: run spike_ac23_bash_write.sh inside goclaw, then diff.")


if __name__ == "__main__":
    main()
