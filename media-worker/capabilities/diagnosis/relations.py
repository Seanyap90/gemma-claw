"""Case file P2 (eval/runs/harness-research/CASE-FILE-DESIGN.md): meanings computed from the learner's facts.

A rule is DATA (`case_file.relations` in vocab/*.json): it names a subject (an object kind and the keys holding a
value), a target, and the relation that must hold between them. When it does not hold, the rule's sentence is
emitted as a "proves" line, built only from the facts' own values. The engine knows shapes, not technologies:

  match  the subject's value is a label selector (k=v, alternatives split by ';'); it holds when some target
         object's labels contain every pair of an alternative. A failed alternative names the nearest value
         a target has for that key, else the values present.
  equal  the subject's value must equal the value the joined objects hold (e.g. a port). The join is either the
         objects another match rule selects for this subject (`through`), or the objects of the same name; an
         object also stands for the objects named after it (`vote` holds for `vote-687cc6977d-wtmtv`).

Only current values are compared (merge_case keeps the latest per key), so a meaning disappears once the learner
pastes the fixed state. A side that was never pasted gives no meaning: silent, never guessed.
"""
import difflib
import glob
import json
import os
import re
from functools import lru_cache

from .parse import VOCAB_DIR

MAX_MEANINGS = 8
MAX_NAMES = 3
MAX_PRESENT = 8
NEAR_RATIO = 0.8
HEADER = "What these facts mean (computed by comparing the facts above; each line is proved by them):"


@lru_cache(maxsize=1)
def load_rules():
    rules = []
    for path in sorted(glob.glob(os.path.join(VOCAB_DIR, "*.json"))):
        try:
            with open(path) as fh:
                rules += (json.load(fh).get("case_file") or {}).get("relations", [])
        except (OSError, ValueError):
            continue
    return rules


def _compile(spec):
    return ([re.compile(k, re.I) for k in spec.get("keys", [])],
            [re.compile(k, re.I) for k in spec.get("label_keys", [])])


def parse_selector(value):
    """'app=vote; app=worker' -> [{'app': 'vote'}, {'app': 'worker'}]; pairs without '=' are ignored."""
    alts = []
    for alt in value.split(";"):
        pairs = {}
        for part in alt.split(","):
            if "=" in part:
                k, v = part.split("=", 1)
                if k.strip() and v.strip():
                    pairs[k.strip()] = v.strip()
        if pairs:
            alts.append(pairs)
    return alts


def _port(value):
    m = re.match(r"\s*(\d+)", value or "")
    return m.group(1) if m else None


NORMALIZE = {"port": _port, "text": lambda v: (v or "").strip() or None}


def _objects(facts, kind):
    out = {}
    for f in facts:
        if f["kind"] == kind and f["kind"] != "probe":
            out.setdefault(f["object"], []).append(f)
    return out


def _value(obj_facts, spec):
    """The current value of a role on one object: (value, turn, from_file) or None. A plain key gives the value;
    `label_keys` (with one group = the label name) assemble a selector from a file's per-label keys. The latest
    turn wins; on a tie what the cluster printed beats the learner's file."""
    keys, label_keys = _compile(spec)
    cands = []
    for f in obj_facts:
        if any(k.fullmatch(f["key"]) for k in keys) and f["value"].strip():
            cands.append((f["turn"], f["source"] != "file", f["value"], f["source"] == "file"))
    assembled = {}
    for f in obj_facts:
        for k in label_keys:
            m = k.fullmatch(f["key"])
            if m and f["value"].strip():
                pairs, turn = assembled.get(f["source"], ({}, 0))
                pairs[m.group(1)] = f["value"].strip()
                assembled[f["source"]] = (pairs, max(turn, f["turn"]))
    for source, (pairs, turn) in assembled.items():
        cands.append((turn, source != "file", ",".join(f"{k}={v}" for k, v in sorted(pairs.items())),
                      source == "file"))
    if not cands:
        return None
    turn, _, value, from_file = max(cands, key=lambda c: (c[0], c[1]))
    return value, turn, from_file


def _labels(facts, spec):
    """{object: {label: value}} for the target kind."""
    out = {}
    for name, obj in _objects(facts, spec["kind"]).items():
        got = _value(obj, spec)
        if got:
            # a label set, however printed: 'a=1,b=2', 'a=1 b=2' or one per line
            alts = parse_selector(",".join(re.split(r"[,;\s]+", got[0])))
            if alts:
                out[name] = alts[0]
    return out


def _selected(alt, labels):
    return sorted(n for n, have in labels.items() if all(have.get(k) == v for k, v in alt.items()))


def _near(alt, labels):
    """For the first pair no target has: ('nearest', label, value, object) or ('present', label, [values])."""
    for k, v in alt.items():
        if any(have.get(k) == v for have in labels.values()):
            continue
        present = sorted({have[k] for have in labels.values() if k in have})
        scored = sorted(((difflib.SequenceMatcher(None, v, p).ratio(), p) for p in present), reverse=True)
        if scored and scored[0][0] >= NEAR_RATIO:
            p = scored[0][1]
            owner = sorted(n for n, have in labels.items() if have.get(k) == p)[0]
            return ("nearest", k, p, owner)
        return ("present", k, present)
    return None


def _family(name, objects):
    """The (kind, name) objects `name` stands for or belongs to: any kind with that name, and any object
    whose name it extends with '-'."""
    return {o for o in objects if o[1] == name or name.startswith(o[1] + "-")}


def _names(names):
    shown = ", ".join(names[:MAX_NAMES])
    return shown + (f" and {len(names) - MAX_NAMES} more" if len(names) > MAX_NAMES else "")


def _match(rule, facts):
    labels = _labels(facts, rule["target"])
    out, selected, holds = [], {}, []
    for name, obj in sorted(_objects(facts, rule["subject"]["kind"]).items()):
        got = _value(obj, rule["subject"])
        if not got:
            continue
        value, turn, from_file = got
        alts = parse_selector(value)
        if not alts or not labels:
            continue
        hit = set()
        for alt in alts:
            sel = _selected(alt, labels)
            hit.update(sel)
            if sel:
                shown = ",".join(f"{k}={v}" for k, v in alt.items())
                if rule.get("say_holds"):
                    holds.append({"rule": rule["name"], "subject_kind": rule["subject"]["kind"], "subject": name,
                                  "value": shown, "turn": turn, "holds": True,
                                  "text": rule["say_holds"].format(subject_kind=rule["subject"]["kind"], subject=name,
                                                                   value=shown, target_kind=rule["target"]["kind"],
                                                                   targets=_names(sel))})
                continue
            shown = ",".join(f"{k}={v}" for k, v in alt.items())
            text = rule["say"].format(subject_kind=rule["subject"]["kind"], subject=name, value=shown,
                                      target_kind=rule["target"]["kind"])
            near = _near(alt, labels)
            if near and near[0] == "nearest":
                text += rule["say_near"].format(target_kind=rule["target"]["kind"], near_object=near[3],
                                                near=f"{near[1]}={near[2]}")
            elif near:
                text += rule["say_present"].format(target_kind=rule["target"]["kind"], label=near[1],
                                                   present=", ".join(near[2][:MAX_PRESENT]))
            if from_file:
                text += " (in the learner's file)"
            out.append({"rule": rule["name"], "subject_kind": rule["subject"]["kind"], "subject": name,
                        "value": shown, "turn": turn,
                        "near": f"{near[1]}={near[2]}" if near and near[0] == "nearest" else None,
                        "text": text})
        selected[name] = hit
    return out, selected, holds


def _equal(rule, facts, selections):
    norm = NORMALIZE[rule.get("normalize", "text")]
    every = {}     # (kind, name) -> facts: two kinds sharing a name are two objects
    for f in facts:
        if f["kind"] != "probe":
            every.setdefault((f["kind"], f["object"]), []).append(f)
    kind = rule["subject"]["kind"]
    out, holds = [], []
    for name, obj in sorted(_objects(facts, kind).items()):
        got = _value(obj, rule["subject"])
        if not got or norm(got[0]) is None:
            continue
        want = norm(got[0])
        through = rule.get("through")
        joined = selections.get(through, {}).get(name, set()) if through else {name}
        holders = set()
        for j in joined:
            holders |= _family(j, every)
        holders.discard((kind, name))      # the subject never answers for itself
        have = {}
        for h in sorted(holders):
            v = _value(every[h], rule["target"])
            if v and norm(v[0]) is not None:
                have[h] = norm(v[0])
        if not have:
            continue
        if want in have.values():
            if rule.get("say_holds"):
                holder_kind, holder = sorted(h for h, v in have.items() if v == want)[0]
                holds.append({"rule": rule["name"], "subject_kind": kind, "subject": name, "value": want,
                              "turn": got[1], "holds": True,
                              "text": rule["say_holds"].format(subject_kind=kind, subject=name, value=want,
                                                               holder_kind=holder_kind, holder=holder)})
            continue
        holder_kind, holder = sorted(have)[0]
        others = sorted(set(have.values()))
        out.append({"rule": rule["name"], "subject_kind": kind, "subject": name, "value": want,
                    "other": ",".join(others),
                    "turn": max(got[1], max(f["turn"] for h in have for f in every[h])),
                    "text": rule["say"].format(subject_kind=kind, subject=name, value=want,
                                               holder_kind=holder_kind, holder=holder,
                                               other=" or ".join(others))})
    return out, holds


def evaluate(facts, rules=None, holds=False):
    """Every meaning the rules prove from these facts, match rules first (equal rules may join through them).
    With `holds`, an object that has a broken relation also gets the relations of its that hold, so the reader
    knows what to change on it and what to leave alone; objects with nothing broken get no lines."""
    rules = load_rules() if rules is None else rules
    out, kept, selections = [], [], {}
    for rule in rules:
        if rule.get("relation") == "match":
            found, sel, ok = _match(rule, facts)
            out += found
            kept += ok
            selections[rule["name"]] = sel
    for rule in rules:
        if rule.get("relation") == "equal":
            found, ok = _equal(rule, facts, selections)
            out += found
            kept += ok
    if holds:
        broken = {(m["subject_kind"], m["subject"]) for m in out}
        out += [h for h in kept if (h["subject_kind"], h["subject"]) in broken]
    return out


def render(meanings):
    """Lines for the case file, or [] when nothing is proved: objects with the newest evidence first, each
    object's broken relations before the ones that hold."""
    if not meanings:
        return []
    newest = {}
    for m in meanings:
        k = (m.get("subject_kind"), m["subject"])
        newest[k] = max(newest.get(k, 0), m["turn"])
    ordered = sorted(meanings, key=lambda m: (-newest[(m.get("subject_kind"), m["subject"])], m["subject"],
                                              bool(m.get("holds")), -m["turn"]))[:MAX_MEANINGS]
    return [HEADER] + [f"- {m['text']} (proves)" for m in ordered]
