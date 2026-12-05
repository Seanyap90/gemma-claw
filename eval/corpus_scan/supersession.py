#!/usr/bin/env python3
"""Read-only corpus scan: "mistake, error on screen, then fix" inside one video.

Topic-agnostic. For each source, in timeline order over its visual (on-screen) chunks:
  - an ERROR FRAME is one whose text contains a generic failure word (error, invalid, failed, ...);
  - every `key: value` / `key=value` pair seen on screen is tracked per key;
  - flag when a key shows value v1 before an error frame and a *similar but different* value v2 in or after it
    (edit distance <= 2, or same text in a different case), within MAX_GAP seconds.
    Small edits right after an error are what typo-fixes look like; unrelated values are ignored.
Flagged v1 chunks are candidates for "superseded by the later fix", for review, not applied.

  python3 eval/corpus_scan/supersession.py <entries_dir> > report.json
"""
import collections, glob, json, os, re, sys

MAX_GAP = 300
ERROR_WORDS = re.compile(r"\b(error|invalid|failed|failure|forbidden|denied|refused|unable to|cannot|not found|"
                         r"unknown (?:flag|field|command)|already exists|not allowed|exception)\b", re.I)
TS = re.compile(r"^\[(\d+):(\d\d)(?::(\d\d))?\]\s?(.*)$")
PAIR = re.compile(r"(?<![\w.-])([A-Za-z][\w.-]{1,40})\s*(?::|=)\s*\"?([A-Za-z0-9][\w./:-]{0,40})")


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


def lev(a, b):
    if abs(len(a) - len(b)) > 2:
        return 3
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def similar(a, b):
    return a != b and (a.lower() == b.lower() or (len(a) >= 3 and lev(a, b) <= 2))


def events(entries):
    by_src = collections.defaultdict(list)
    for f in glob.glob(os.path.join(entries, "*-visual-*.md")):
        txt = open(f, errors="replace").read()
        m = re.search(r"^source_id:\s*(\S+)", txt, re.M)
        if not m:
            continue
        for t, block in timed_blocks(txt):
            by_src[m.group(1)].append((t, os.path.basename(f), block))
    return by_src


def main():
    flags = []
    src = events(sys.argv[1])
    for sid, evs in src.items():
        evs.sort()
        errors = [(t, f, txt) for t, f, txt in evs if ERROR_WORDS.search(txt)]
        last = {}  # key -> (value, time, file)
        for t, f, txt in evs:
            pairs = PAIR.findall(txt)
            is_err = ERROR_WORDS.search(txt) is not None
            for k, v in pairs:
                prev = last.get(k)
                if prev and similar(prev[0], v) and t - prev[1] <= MAX_GAP:
                    err = [e for e in errors if prev[1] <= e[0] <= t]
                    if err or is_err:
                        e = err[0] if err else (t, f, txt)
                        flags.append({"source_id": sid, "key": k, "before": prev[0], "after": v,
                                      "before_at": prev[1], "after_at": t, "before_file": prev[2], "after_file": f,
                                      "error_at": e[0], "error_text": ERROR_WORDS.search(e[2]).group(0) + ": " +
                                      e[2][:160]})
            for k, v in pairs:
                last[k] = (v, t, f)
    seen, uniq = set(), []
    for x in flags:
        key = (x["source_id"], x["key"], x["before"], x["after"])
        if key not in seen:
            seen.add(key); uniq.append(x)
    print(json.dumps({"sources_scanned": len(src), "flags": len(uniq), "items": uniq}, indent=1))


if __name__ == "__main__":
    main()
