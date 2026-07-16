# media-worker/backfill.py — run once
import json, re, glob, os, datetime
ENTRIES = "/home/goclaw/.goclaw/memory/entries"

def frontmatter(text):
    # only parse the region between the first two '---' lines
    parts = text.split("\n---", 2)
    return parts[0] if text.startswith("---") else ""

by_source = {}
for p in sorted(glob.glob(f"{ENTRIES}/*-[0-9][0-9][0-9].md")):
    text = open(p).read()
    fm = frontmatter(text)
    if "source_type:" in fm:          # frontmatter-scoped guard (not whole body)
        pass
    else:
        m = re.search(r'^video_id:\s*(\S+)', fm, re.M)
        if m:
            vid = m.group(1)
            patched = text.replace("---\n",
                f"---\nsource_type: youtube_video\nsource_id: {vid}\n", 1)
            open(p, "w").write(patched)
    m = re.search(r'^video_id:\s*(\S+)', fm, re.M)
    if m:
        by_source.setdefault(m.group(1), []).append(os.path.basename(p))

# Synthesize manifests for pre-M0a videos (spec §6 checks these exist)
for vid, files in by_source.items():
    man = f"{ENTRIES}/{vid}-manifest.json"
    if os.path.exists(man):
        continue
    first = open(f"{ENTRIES}/{files[0]}").read()
    title = (re.search(r'^title:\s*"?(.*?)"?\s*$', first, re.M) or [None,""])[1]
    json.dump({"source_id": vid, "source_type": "youtube_video", "title": title,
               "ingest_timestamp": None, "transcript_source": "unknown",
               "chunks_written": len(files), "visual_pass": False,
               "backfilled": True}, open(man, "w"))
