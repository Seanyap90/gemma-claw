"""Lab-gap corpus corrections (LAB-GAP-PROGRAM.md sections 10 and 11.3).

Runs INSIDE the media-worker container (reads retrieval.db read-only, POSTs to
its own /correct). Dry run by default; --apply writes.

Each rule is (source_id, content_type, pattern, corrected, reason, exclude):
the rule is expanded to one /correct record per chunk that contains the
pattern, with the chunk's own timestamp as the locator, so the snapshot
resolver lands on exactly that chunk. Before posting, every occurrence of the
original in the chunk must be token-boundary clean (no digit/letter directly
before or after), or the chunk is skipped and reported -- the same hazard the
short-original anchor guard protects against.

    docker cp eval/corpus_scan/apply_corrections.py media-worker:/tmp/
    docker exec media-worker python /tmp/apply_corrections.py            # dry run
    docker exec media-worker python /tmp/apply_corrections.py --apply
"""
import json
import os
import sqlite3
import sys
import urllib.request

DB = "file:/home/goclaw/.goclaw/memory/retrieval.db?mode=ro"
URL = "http://127.0.0.1:9000/correct"
AUTHOR = "operator-scan"
VERSION = "lab-gap-corpus-scan-1"

DAY9_NOTE = ("instructor's typo: outside the valid NodePort range 30000-32767; "
             "the instructor got that error and fixed it to 30001 at 15:54")

CAPTION = "caption number formatting; the screen shows {}"
OCR = "frame OCR misread; the same screen reads {} elsewhere in the video"

# (sid, content_type, original, corrected, reason, excluded chunk indexes)
RULES = [
    # --- caption digit errors, verified against on-screen values ---------------
    ("roc8gzDeSmE", "transcript", "300080", "30080", CAPTION.format("nodePort 30080"), ()),
    ("roc8gzDeSmE", "transcript", "300081", "30081", CAPTION.format("nodePort 30081"), ()),
    ("2lcx74HUz1U", "transcript", "300080", "30080", CAPTION.format("nodePort 30080"), ()),
    ("2lcx74HUz1U", "transcript", "300081", "30081", CAPTION.format("nodePort 30081"), ()),
    # same videos, the same ports captioned with a digit dropped
    ("roc8gzDeSmE", "transcript", "3080", "30080", CAPTION.format("nodePort 30080"), ()),
    ("roc8gzDeSmE", "transcript", "3081", "30081", CAPTION.format("nodePort 30081"), ()),
    ("roc8gzDeSmE", "transcript", "3082", "30082",
     CAPTION.format("controller.service.nodePorts.http=30082 at 12:01"), ()),
    ("2lcx74HUz1U", "transcript", "3080", "30080", CAPTION.format("nodePort 30080"), ()),
    ("2lcx74HUz1U", "transcript", "3081", "30081", CAPTION.format("nodePort 30081"), ()),
    # Day 9 caption slips around the 30001 NodePort
    ("tHAQWLKMTB0", "transcript", "colon 3001", "colon 30001",
     CAPTION.format("nodePort 30001 / localhost:30001"), ()),
    ("tHAQWLKMTB0", "transcript", "localhost\n[25:58] 3001", "localhost\n[25:58] 30001",
     CAPTION.format("localhost:30001"), ()),
    ("tHAQWLKMTB0", "transcript", "exposed on port 3000, 3001 to", "exposed on port 30001 to",
     CAPTION.format("172.168.9.x:30001 on the diagram at 39:17"), ()),
    # Day 9: the caption renders the on-screen 300001 as "30,001", which tells
    # the learner 30001 is out of range -- the opposite of the lesson
    ("tHAQWLKMTB0", "transcript", "value 30,001 is not in the valid range",
     "value 300001 is not in the valid range",
     CAPTION.format("nodePort: 300001 in the YAML at 14:58"), ()),
    ("tHAQWLKMTB0", "transcript", "And what did we use? 30,001.",
     "And what did we use? 300001.",
     CAPTION.format("nodePort: 300001 in the YAML at 14:58"), ()),
    # Day 9 frame 15: "Invalid value: 30000" is a dropped digit -- 30000 is in
    # range, so the error cannot be about it; the YAML just before shows 300001
    ("tHAQWLKMTB0", "visual", "Invalid value: 30000:", "Invalid value: 300001:",
     "frame OCR dropped a digit: 30000 is inside the valid range, and the YAML at 14:58 shows 300001", ()),

    # --- Day 9 typo-then-fix: annotate, do not rewrite --------------------------
    ("tHAQWLKMTB0", "visual", 'port "300001"', f'port "300001" [{DAY9_NOTE}]', DAY9_NOTE, ()),
    ("tHAQWLKMTB0", "visual", '"300001", "service"', f'"300001" [{DAY9_NOTE}], "service"', DAY9_NOTE, ()),
    ("tHAQWLKMTB0", "visual", '"nodeport" (300001)', f'"nodeport" (300001 [{DAY9_NOTE}])', DAY9_NOTE, ()),
    ("tHAQWLKMTB0", "visual", "nodePort: 300001", f"nodePort: 300001  # {DAY9_NOTE}", DAY9_NOTE, ()),
    # Day 9 frame 19 caught the kind config mid-edit (cursor Ln 7 Col 19); the
    # saved file reads hostPort: 30001 at 22:27 and 23:23. Annotate, as above.
    ("tHAQWLKMTB0", "visual", "- hostPort: 3000\n",
     "- hostPort: 3000  # frame caught mid-edit; the saved file reads hostPort: 30001 (22:27)\n",
     "frame caught mid-edit; the saved kind config reads hostPort: 30001 at 22:27 and 23:23", ()),

    # --- clear frame OCR misreads -----------------------------------------------
    ("eVtnevr3Rao", "visual", "name=mysq1", "name=mysql", OCR.format("mysql"), ()),
    ("yRiFq1ykBxc", "visual", "busbox:1.28", "busybox:1.28", OCR.format("busybox:1.28"), ()),
    ("x2e6pIBLKzw", "visual", "registry.k8s.io/goprox:0.1", "registry.k8s.io/goproxy:0.1",
     OCR.format("registry.k8s.io/goproxy:0.1"), ()),
    ("x2e6pIBLKzw", "visual", "registry.k8s.io/goprox:y0.1", "registry.k8s.io/goproxy:0.1",
     OCR.format("registry.k8s.io/goproxy:0.1"), ()),
    ("x2e6pIBLKzw", "visual", "name: goprox\n", "name: goproxy\n", OCR.format("name: goproxy"), ()),
    ("x2e6pIBLKzw", "visual", "container goprox\n", "container goproxy\n", OCR.format("goproxy"), ()),
    ("Q-mk6EZVX_Q", "visual", "men-example", "mem-example",
     OCR.format("mem-example (k get pod -n men-example returned the pods)"), ()),
    # kubect1 -> kubectl corpus-wide, except where the frame shows the
    # instructor's REAL typo (RORhczcOrWs 44: "kubctl: command not found") or
    # the frame reader already flagged it as a typo (_f9ql2Y5Xcc 22)
    ("*", "visual", "kubect1", "kubectl", OCR.format("kubectl"),
     (("RORhczcOrWs", 44), ("_f9ql2Y5Xcc", 22))),
]


def boundary_ok(text, orig):
    """Every occurrence must not continue a digit/letter run on either side."""
    i = text.find(orig)
    while i != -1:
        b = text[i - 1] if i > 0 else ""
        a = text[i + len(orig)] if i + len(orig) < len(text) else ""
        if (orig[0].isalnum() and b.isalnum()) or (orig[-1].isalnum() and a.isalnum()):
            return False
        i = text.find(orig, i + 1)
    return True


def main():
    apply = "--apply" in sys.argv
    key = os.environ.get("MEDIA_WORKER_API_KEY", "")
    db = sqlite3.connect(DB, uri=True)
    rows = db.execute(
        "SELECT source_id, content_type, chunk_index, timestamp, text FROM chunks").fetchall()
    plan, skipped = [], []
    for sid, ct, orig, corr, reason, excl in RULES:
        n = 0
        for rsid, rct, idx, ts, text in rows:
            if (sid != "*" and rsid != sid) or rct != ct or orig not in (text or ""):
                continue
            if (rsid, idx) in excl:
                skipped.append((rsid, ct, idx, orig, "excluded"))
                continue
            if not boundary_ok(text, orig):
                skipped.append((rsid, ct, idx, orig, "boundary"))
                continue
            plan.append(dict(source_id=rsid, content_type=ct, chunk_index=idx, locator=ts,
                             original_text=orig, corrected_text=corr, reason=reason,
                             occurrences=text.count(orig)))
            n += 1
        if n == 0:
            skipped.append((sid, ct, None, orig, "no_match"))

    # Idempotent: a record this script already wrote (same chunk, same
    # original -> corrected) is never written twice.
    existing = {}
    for sid in {p["source_id"] for p in plan}:
        req = urllib.request.Request(f"{URL}/{sid}", headers={"X-API-Key": key})
        with urllib.request.urlopen(req, timeout=30) as r:
            existing[sid] = {(c.get("content_type"), c.get("chunk_index"), c.get("original_text"),
                              c.get("corrected_text")) for c in json.load(r).get("records", [])}
    results = []
    for p in plan:
        if (p["content_type"], p["chunk_index"], p["original_text"],
                p["corrected_text"]) in existing[p["source_id"]]:
            results.append(dict(p, status="already_recorded", ok=True))
            continue
        if not apply:
            results.append(dict(p, status="dry_run"))
            continue
        body = {k: p[k] for k in ("source_id", "content_type", "locator",
                                  "original_text", "corrected_text", "reason")}
        body.update(status="active", author=AUTHOR, version=VERSION)
        req = urllib.request.Request(URL, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-API-Key": key})
        with urllib.request.urlopen(req, timeout=30) as r:
            resp = json.load(r)
        ok = resp.get("status") == "ok" and resp.get("chunk_index") == p["chunk_index"]
        results.append(dict(p, status=resp.get("status"), landed=resp.get("chunk_index"),
                            correction_status=resp.get("correction_status"), ok=ok))

    print(json.dumps({"apply": apply, "planned": len(plan), "skipped": skipped,
                      "results": results}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
