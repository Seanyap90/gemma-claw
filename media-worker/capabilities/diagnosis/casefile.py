"""Case file P1 (eval/runs/harness-research/CASE-FILE-DESIGN.md): the stored facts rendered for the model, and
the holding place for a paste the app had to shorten.

render() rewrites the whole block every turn from the episode's merged facts: one line per object, each fact
with its turn, an earlier value shown when it changed, inside a line and character budget. Code writes it, the
model only reads it. Short on purpose: a first version that listed everything buried the facts that mattered
(eval/case_file/p1-probe.json: 0/3, against 3/3 for the same facts in five hand-written lines). So objects
sharing a name sit together, a row of a list shows only if it bears on something inspected or named, healthy
statuses are left out, and command answers are few: failures are the ones kept, listed in the order they ran
(leading with them made the model take an expected failure for the problem, p1-probe-v2.json). Topic-free: which keys are noise and which lead a line are DATA (`case_file.render_*` in
vocab/*.json).

stage()/take(): the app shortens a long paste for the model's context. The parser has no such limit, so the app
also posts the full text; the turn that then arrives with the shortened text reads its facts from the full one.
"""
import glob
import json
import os
import re
import threading
import time
from functools import lru_cache

from . import relations, status
from .parse import PORT_KEY, VOCAB_DIR

HEADER = (
    "Case file for this conversation: facts copied from the learner's own pastes, with the turn each came from. "
    "These describe the LEARNER'S environment and outrank the passages, which describe the instructor's. "
    "Where a value changed, the later one is current.")
MAX_LINES = 24           # fact lines, header not counted
MAX_CHARS = 3000         # whole block
MAX_KEYS = 5             # facts shown per object, in the vocabulary's order
MAX_PROBES = 4           # command answers shown (failures kept first, listed in turn order)
MAX_LINE_CHARS = 240
MAX_FILE_LINE_CHARS = 360    # the learner's own config is dense and has no description to lead it
MAX_VALUE_CHARS = 110
STAGE_TTL_S = 600
STAGE_MAX = 32
MAX_FULL_CHARS = 200_000

_REPLICA_RE = re.compile(r"-[a-z0-9]{4,10}$")     # a generated suffix: worker-d579577cc-kx776
_staged = {}
_lock = threading.Lock()


def stage(key, sent, full, now=None):
    """Hold the full text of a shortened message until its turn arrives."""
    if not key or not sent or not full or len(full) > MAX_FULL_CHARS:
        return False
    ts = now if now is not None else time.time()
    with _lock:
        for k, (_, _, at) in list(_staged.items()):
            if ts - at > STAGE_TTL_S:
                del _staged[k]
        while len(_staged) >= STAGE_MAX:
            del _staged[min(_staged, key=lambda k: _staged[k][2])]
        _staged[key] = (sent, full, ts)
    return True


def take(key, sent, now=None):
    """The full text for this turn, or None. Only an exact match of the shortened text counts, so a paste
    left over from a failed turn can never be read into another one."""
    ts = now if now is not None else time.time()
    with _lock:
        held = _staged.get(key)
        if not held or held[0] != sent or ts - held[2] > STAGE_TTL_S:
            return None
        del _staged[key]
        return held[1]


@lru_cache(maxsize=1)
def render_vocabulary():
    skip, first, zero, echo = set(), [], set(), set()
    for path in sorted(glob.glob(os.path.join(VOCAB_DIR, "*.json"))):
        try:
            with open(path) as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        sec = data.get("case_file") or {}
        skip.update(k.lower() for k in sec.get("render_skip_keys", []))
        first += [k.lower() for k in sec.get("render_first_keys", []) if k.lower() not in first]
        zero.update(k.lower() for k in data.get("zero_is_healthy_keys", []))
        echo.update(sec.get("render_echo_kinds", []))     # list rows that only repeat a description
    return skip, first, zero, echo


def _clip(s, limit):
    return s if len(s) <= limit else s[:limit - 1] + "…"


def _leaf(key):
    return key.rsplit(" > ", 1)[-1].lower()


def _rank(fact, first):
    """Where a fact stands in its object's line: the vocabulary's order, matched on the key's last part,
    else on a part above it (`spec.selector.role` is a selector)."""
    parts = [p for p in re.split(r" > |\.", fact["key"].lower()) if p]
    if parts and parts[-1] in first:
        return first.index(parts[-1])
    above = [first.index(p) for p in parts[:-1] if p in first]
    if above:
        return min(above) + 0.5
    return len(first) + (0 if not fact["value"] else 1)


def _objects(facts):
    """[{kind, name, source, facts:[...]}] with noise keys dropped and keys that
    differ only in letter case (a table's TYPE, a record's Type) shown once."""
    skip, first, zero, _ = render_vocabulary()
    groups = {}
    for f in sorted(facts, key=lambda x: x["turn"]):
        key = f["key"].lower()
        if key in skip or _leaf(key) in skip or (key in zero and f["value"] == "0"):
            continue
        # a healthy status says nothing is wrong there; it stays when it replaced something else
        if f.get("table") and not f.get("history") and status.value_state(key, f["value"]) in ("healthy", "complete"):
            continue
        # a document without a name is its own object each time it is pasted
        extra = f["turn"] if len(f["id"]) > 4 else None
        g = groups.setdefault((f["id"][0], f["object"], f["source"], extra),
                              {"kind": f["kind"], "name": f["object"], "source": f["source"], "facts": {}})
        g["facts"][key] = f
    out = []
    for g in groups.values():
        # what a description says leads; the columns of a list fill what is left
        described = any(not f.get("table") for f in g["facts"].values())
        g["facts"] = sorted(g["facts"].values(),
                            key=lambda f: (bool(f.get("table")) and described, _rank(f, first)))
        if g["source"] != "file":
            g["facts"] = g["facts"][:MAX_KEYS]
        g["turn"] = max(f["turn"] for f in g["facts"])
        g["names"] = [g["name"]]
        out.append(g)
    return out


def _merge_replicas(objects):
    """Rows that differ only in a generated name suffix and say the same become one line."""
    merged = {}
    for g in objects:
        base = _REPLICA_RE.sub("", g["name"])
        said = tuple((f["key"], f["value"]) for f in g["facts"])
        k = (g["kind"], base, g["source"], said) if base != g["name"] and g["kind"] != "probe" else id(g)
        if k in merged:
            merged[k]["names"].append(g["name"])
        else:
            merged[k] = g
    return list(merged.values())


def _base(g, anchors=()):
    """The inspected or named thing a row belongs to (its name, or a name it extends), else its own."""
    for a in sorted(anchors, key=len, reverse=True):
        if g["name"] == a or g["name"].startswith(a + "-"):
            return a
    return _REPLICA_RE.sub("", g["name"])


def _named(g, text):
    base = _REPLICA_RE.sub("", g["name"])
    return g["kind"] != "probe" and len(base) >= 3 and \
        re.search(rf"(?<![\w\-]){re.escape(base)}(?![\w\-])", text) is not None


def _failed(g):
    """A command whose answer reads as a failure, was cut off, or was nothing."""
    value = g["facts"][0]["value"]
    words = re.findall(r"[a-z]+", value.lower())
    return value in ("", "^C") or any(w in words for w in ("error", "cannot", "denied", "refused", "timeout")) \
        or "can't" in value or any(w in status.vocabulary()["unhealthy_status_words"] for w in words)


def _troubled(g):
    """A list row reporting something not healthy: shown even if nothing else points at it."""
    unhealthy = status.vocabulary()["unhealthy_status_words"]
    return any(w in unhealthy for f in g["facts"] for w in re.findall(r"[a-z]+", f["value"].lower()))


def _select(objects, question):
    """Order objects (what the message names, what was inspected, command answers, list rows), keeping
    those with the same name together, and drop rows that bear on nothing inspected or named."""
    echo = render_vocabulary()[3]
    inspected = {g["name"] for g in objects if g["kind"] != "probe" and _tier(g) == 1}
    anchors = inspected | {_REPLICA_RE.sub("", g["name"]) for g in objects if _named(g, question)}
    named = {_base(g, anchors) for g in objects if _named(g, question)}
    probes = sorted((g for g in objects if g["kind"] == "probe"), key=lambda g: (not _failed(g), -g["turn"]))
    things = [g for g in objects if g["kind"] != "probe"]
    if inspected:
        things = [g for g in things if _tier(g) < 3 or _troubled(g) or
                  (_base(g, anchors) in anchors and not (g["kind"] in echo and _base(g, anchors) in inspected))]
    best = {}
    for g in things:
        base = _base(g, anchors)
        rank = (0 if base in named else _tier(g), -g["turn"])
        best[base] = min(rank, best.get(base, rank))
    things.sort(key=lambda g: (best[_base(g, anchors)], _base(g, anchors), _tier(g), -g["turn"]))
    first = [g for g in things if best[_base(g, anchors)][0] < 3]
    kept = sorted(probes[:MAX_PROBES], key=lambda g: g["turn"])
    return first + kept + [g for g in things if best[_base(g, anchors)][0] >= 3]


def _tier(g):
    """1 = looked at closely (a description, a file, a port), 3 = only a row in a list."""
    if g["source"] == "file" or any(f["key"] == PORT_KEY or not f.get("table") for f in g["facts"]):
        return 1
    return 3


def _fact_text(f, line_turn):
    value = _clip(f["value"], MAX_VALUE_CHARS) or "(empty)"
    note = []
    old = f["history"][-1] if f.get("history") else None
    if old and not old["value"].endswith(" " + f["value"]):     # the same thing written more briefly is no change
        note.append(f"was {_clip(old['value'], 60) or '(empty)'} at turn {old['turn']}")
    if f["turn"] != line_turn:
        note.insert(0, f"turn {f['turn']}")
    return f"{f['key']}: {value}" + (f" ({'; '.join(note)})" if note else "")


def _line(g):
    if g["kind"] == "probe":
        f = g["facts"][0]
        answer = _clip(f["value"], MAX_VALUE_CHARS) or "(printed nothing)"
        was = f" (earlier answer, turn {f['history'][-1]['turn']}: " \
              f"{_clip(f['history'][-1]['value'], 50) or '(nothing)'})" if f.get("history") else ""
        return f"- ran `{_clip(g['name'], 100)}` -> {answer}{was} [turn {g['turn']}]"
    names = g["name"] if len(g["names"]) == 1 else \
        f"{_REPLICA_RE.sub('', g['name'])}-* ({len(g['names'])} alike)"
    label = " ".join(filter(None, (g["kind"] if g["kind"] != "fragment" else "config", names)))
    if g["source"] == "file":
        label += " (the learner's file, pasted before the latest output)" if g.get("older") else \
            " (the learner's file)"
    head, tail = f"- {label}: ", f" [turn {g['turn']}]"
    room, parts = (MAX_FILE_LINE_CHARS if g["source"] == "file" else MAX_LINE_CHARS) - len(head) - len(tail), []
    for f in g["facts"]:
        text = _fact_text(f, g["turn"])
        if parts and len("; ".join(parts + [text])) > room:
            break
        parts.append(text)
    return head + "; ".join(parts) + tail


def render(facts, question="", rules=False, holds=False):
    """The block for this turn, or "" when there is nothing to say. With `rules` (P2) the meanings the relation
    pack proves from these facts follow them; they are budgeted first, so facts never crowd them out.
    `holds` adds, for objects with a broken relation, the relations of theirs that hold."""
    meaning_lines = relations.render(relations.evaluate(facts, holds=holds)) if rules else []
    objects = _merge_replicas(_objects(facts))
    if not objects:
        return "\n".join(meaning_lines)
    live = {}
    for g in objects:
        if g["source"] != "file":
            live[(g["kind"], g["name"])] = max(g["turn"], live.get((g["kind"], g["name"]), 0))
    for g in objects:
        g["older"] = g["source"] == "file" and live.get((g["kind"], g["name"]), 0) > g["turn"]
    objects = _select(objects, question)
    lines, used = [], len(HEADER) + sum(len(m) + 1 for m in meaning_lines)
    for g in objects:
        if len(lines) == MAX_LINES:
            break
        text = _line(g)
        if used + len(text) + 1 > MAX_CHARS:
            continue
        lines.append(text)
        used += len(text) + 1
    return "\n".join([HEADER] + lines + meaning_lines)
