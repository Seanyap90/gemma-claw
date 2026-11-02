"""DD-6-1 (DD-BACKLOG.md, DD-6-0 entry #1 gap b): the negative status finding.

When every status item the learner's output reports is healthy, say so once
("all 3 items report a healthy status (`Running`/`Completed`)") instead of
quoting every healthy line. Topic-free: the status words are DATA
(vocab/core.json, plus any optional vocab/<topic>.json pack, unioned), and the
value shapes are generic -- a word, an `n/m` ratio, a zero count.

An item is a status-reporting thing: a table row (its first cell) or a section
of key/value output. It is healthy when every status value it reports is
healthy, where a partial ratio (`0/1`) is accepted only next to a completion
word (a finished job is not "ready"). Anything unrecognised makes the whole
output "not all healthy", and the caller keeps today's listing.
"""
import glob
import json
import os
import re
from functools import lru_cache

VOCAB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vocab")
_LISTS = ("healthy_status_words", "complete_status_words", "unhealthy_status_words",
          "zero_is_healthy_keys", "primary_status_keys")


@lru_cache(maxsize=1)
def vocabulary():
    """Union of vocab/core.json and every optional pack beside it."""
    out = {k: set() for k in _LISTS}
    for path in sorted(glob.glob(os.path.join(VOCAB_DIR, "*.json"))):
        try:
            with open(path) as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        for k in _LISTS:
            out[k].update(str(w).lower() for w in data.get(k, []) or [])
    return out


RATIO_RE = re.compile(r"^(\d+)/(\d+)$")


def _words(val):
    return re.findall(r"[a-z][a-z0-9]*", val.lower())


def value_state(key, val, vocab=None):
    """'healthy' | 'complete' | 'partial' | 'other' for one status value."""
    vocab = vocab or vocabulary()
    v = val.strip()
    words = _words(v)
    if any(w in vocab["unhealthy_status_words"] for w in words):
        return "other"
    m = RATIO_RE.match(v)
    if m:
        n, total = int(m.group(1)), int(m.group(2))
        return "healthy" if total > 0 and n == total else ("partial" if n < total else "other")
    if v == "0" and key.lower() in vocab["zero_is_healthy_keys"]:
        return "healthy"
    if words and words[0] in vocab["complete_status_words"]:
        return "complete"
    if words and words[0] in vocab["healthy_status_words"]:
        return "healthy"
    return "other"


def all_healthy_finding(entries):
    """entries: [(item, key, value)] as quoted by checks.status_lines.
    Returns the negative finding, or None when anything is not healthy."""
    if not entries:
        return None
    vocab = vocabulary()
    items = {}
    for item, key, val in entries:
        items.setdefault(item, []).append((key, val, value_state(key, val, vocab)))
    for vals in items.values():
        states = [s for _, _, s in vals]
        if "other" in states:
            return None
        if "partial" in states and "complete" not in states:
            return None
    words = []
    for vals in items.values():
        for key, val, _ in vals:
            if key.lower() in vocab["primary_status_keys"]:
                w = val.split()[0]
                if w not in words:
                    words.append(w)
    if not words:  # no primary status key: show the distinct values themselves
        for vals in items.values():
            for _, val, _ in vals:
                if val not in words:
                    words.append(val)
    n = len(items)
    noun = "its 1 item reports" if n == 1 else f"all {n} items report"
    shown = "/".join(f"`{w}`" for w in words[:6])
    return {
        "kind": "status_negative",
        "text": (f"Status reported in the learner's output: {noun} a healthy status ({shown}); "
                 f"none is failing or pending."),
        "refs": {"items": n, "words": words},
    }
