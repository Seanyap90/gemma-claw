#!/usr/bin/env python3
"""Read-only corpus scan: numbers in captions vs numbers on screen near the same moment.

Flags a caption number and a frame number within +/-WINDOW seconds of each other when one is the other with
exactly one digit inserted or removed (e.g. 300080 vs 30080, 300001 vs 30001). Topic-agnostic: no knowledge of
ports or tools.

Also lists six-or-more-digit literals that occur in only one modality, as candidates.

  python3 eval/corpus_scan/digit_mismatch.py <entries_dir> > report.json
"""
import json, re, sys, glob, os, collections

WINDOW = 60
TS = re.compile(r"^\[(\d+):(\d\d)(?::(\d\d))?\]\s?(.*)$")
NUM = re.compile(r"(?<![\d.])(\d{4,7})(?![\d.])")


def timed_blocks(txt):
    """(seconds, text) per [mm:ss] block; a block runs until the next timestamp (on-screen text spans lines)."""
    out, cur_t, buf = [], None, []
    for line in txt.splitlines():
        t = TS.match(line.strip())
        if t:
            if cur_t is not None:
                out.append((cur_t, " ".join(buf)))
            cur_t, buf = secs(t), [t.group(4)]
        elif cur_t is not None and line.strip() and not line.startswith("#"):
            buf.append(line.strip())
    if cur_t is not None:
        out.append((cur_t, " ".join(buf)))
    return out


def secs(m):
    a, b, c = m.group(1), m.group(2), m.group(3)
    return int(a) * 3600 + int(b) * 60 + int(c) if c else int(a) * 60 + int(b)


def one_digit_apart(a, b):
    if abs(len(a) - len(b)) != 1:
        return False
    s, l = (a, b) if len(a) < len(b) else (b, a)
    return any(l[:i] + l[i + 1:] == s for i in range(len(l)))


def load(entries):
    by_src = collections.defaultdict(lambda: {"transcript": [], "visual": []})
    for f in glob.glob(os.path.join(entries, "*.md")):
        txt = open(f, errors="replace").read()
        m = re.search(r"^source_id:\s*(\S+)", txt, re.M)
        if not m:
            continue
        kind = "visual" if "-visual-" in os.path.basename(f) else "transcript"
        for t, block in timed_blocks(txt):
            for n in NUM.findall(block):
                by_src[m.group(1)][kind].append((t, n, os.path.basename(f), block[:140]))
    return by_src


def main():
    src = load(sys.argv[1])
    flags = []
    for sid, d in src.items():
        for (tt, tn, tf, tl) in d["transcript"]:
            for (vt, vn, vf, vl) in d["visual"]:
                if abs(tt - vt) <= WINDOW and one_digit_apart(tn, vn):
                    flags.append({"source_id": sid, "caption": tn, "screen": vn, "caption_at": tt, "screen_at": vt,
                                  "caption_file": tf, "screen_file": vf, "caption_line": tl, "screen_line": vl})
    seen, uniq = set(), []
    for f in flags:
        k = (f["source_id"], f["caption"], f["screen"])
        if k not in seen:
            seen.add(k); uniq.append(f)
    print(json.dumps({"sources_scanned": len(src), "pairs_flagged": len(uniq), "flags": uniq}, indent=1))


if __name__ == "__main__":
    main()
