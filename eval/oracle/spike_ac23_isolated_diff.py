#!/usr/bin/env python3
"""P1-1 AC-23 differential, isolated -- diff step. Compares
ac23-shared/py/<sid> (media-worker's Python writer) against
ac23-shared/bash/<sid> (the real bash writer), both run on the IDENTICAL
captured (meta, gen, transcript, source, visual) tuple. Excludes only
`ingested`/`ingest_timestamp` (wall-clock at write time; the two writers run
seconds apart in this test). No other field is exempt here, because both
sides were given the literal same DUMMY_GEN for summary/tags.

Run inside media-worker: docker exec media-worker python3 /app/spike_ac23_isolated_diff.py
"""
import glob
import json
import os
import sys

sys.path.insert(0, "/app")
import server  # noqa: E402

SOURCES = ["Q9fHJLSyd7Q", "2lcx74HUz1U", "WcdMC3Lj4tU"]
SHARED = "/home/goclaw/.goclaw/memory/ac23-shared"
EXEMPT_FRONTMATTER_KEYS = {"ingested"}
EXEMPT_MANIFEST_KEYS = {"ingest_timestamp"}


def diff_source(sid):
    py_dir = f"{SHARED}/py/{sid}"
    bash_dir = f"{SHARED}/bash/{sid}"
    mismatches = []

    py_names = sorted(os.path.basename(p) for p in glob.glob(f"{py_dir}/{sid}-*.md"))
    bash_names = sorted(os.path.basename(p) for p in glob.glob(f"{bash_dir}/{sid}-*.md"))
    if py_names != bash_names:
        mismatches.append(
            f"{sid}: filename set differs. py-only={sorted(set(py_names)-set(bash_names))} "
            f"bash-only={sorted(set(bash_names)-set(py_names))}")
        return {"source_id": sid, "chunks_compared": 0, "mismatches": mismatches}

    for name in py_names:
        py_fm, py_body = server.parse_md(f"{py_dir}/{name}")
        bash_fm, bash_body = server.parse_md(f"{bash_dir}/{name}")
        if py_body != bash_body:
            mismatches.append(f"{sid}/{name}: body differs")
        for key in set(py_fm) | set(bash_fm):
            if key in EXEMPT_FRONTMATTER_KEYS:
                continue
            if py_fm.get(key) != bash_fm.get(key):
                mismatches.append(
                    f"{sid}/{name}: frontmatter[{key!r}] py={py_fm.get(key)!r} "
                    f"bash={bash_fm.get(key)!r}")

    with open(f"{py_dir}/{sid}-manifest.json", encoding="utf-8") as fh:
        py_manifest = json.load(fh)
    with open(f"{bash_dir}/{sid}-manifest.json", encoding="utf-8") as fh:
        bash_manifest = json.load(fh)
    for key in set(py_manifest) | set(bash_manifest):
        if key in EXEMPT_MANIFEST_KEYS:
            continue
        if py_manifest.get(key) != bash_manifest.get(key):
            mismatches.append(
                f"{sid}: manifest[{key!r}] py={py_manifest.get(key)!r} "
                f"bash={bash_manifest.get(key)!r}")

    return {"source_id": sid, "chunks_compared": len(py_names), "mismatches": mismatches}


def main():
    results = []
    for sid in SOURCES:
        r = diff_source(sid)
        r["verdict"] = "PASS" if not r["mismatches"] else "FAIL"
        results.append(r)
        print(f"[{r['verdict']}] {sid} ({r['chunks_compared']} chunks)")
        for m in r["mismatches"]:
            print(f"    {m}")

    n_pass = sum(1 for r in results if r["verdict"] == "PASS")
    print(f"\n=== AC-23 isolated differential: {n_pass}/{len(results)} PASS ===")


if __name__ == "__main__":
    main()
