"""DD-3-4 (DD-BACKLOG.md): generic, topic-free checks over a parsed attempt.

Exact and deterministic (I-DD4) -- no model. Each finding is
{kind, text, refs}; `text` is a sentence the evidence block can state as
verified. Topic knowledge (e.g. what a Service selector is) is NOT here; that
belongs to optional packs (DD-6). These checks only cross-reference what the
learner WROTE against what the learner OBSERVED and what the course EXAMPLES
contain.

Noise control (measured on the DD-0 fixtures): pairs are cross-referenced only
when they sit in a nested map (depth >= 2, e.g. a labels/selector/env map of
user-chosen keys) or when their key also shows up in the observed output.
Fixed schema fields at depth 0-1 (kind, type, name ...) are skipped.
"""
import re

from . import flags, status
from .parse import is_identifier, kv_from_output


def _depth(kv):
    return len([p for p in kv.path.split(".") if p]) if kv.path else 0


def _candidate(kv, observed_keys):
    return is_identifier(kv.value) and (_depth(kv) >= 2 or kv.key in observed_keys)


def mismatch_pairs(artifact_kv, observed_kv):
    """(artifact KV, observed KV) pairs where the value matches but the key
    differs -- shared by same_value_other_key and the DD-6-1 key-mismatch fix."""
    observed_keys = {o.key for o in observed_kv}
    pairs, seen = [], set()
    for a in artifact_kv:
        if not _candidate(a, observed_keys):
            continue
        others = [o for o in observed_kv if o.value == a.value and o.key != a.key]
        if not others or (a.key, a.value) in seen:
            continue
        seen.add((a.key, a.value))
        pairs.append((a, others[0]))
    return pairs


def same_value_other_key(artifact_kv, observed_kv):
    """The learner's file pairs value V with key K, but the output they showed
    pairs V with a different key. Keys and values must both match, so this is
    the most common copy-and-edit slip (the value was changed, the key wasn't)."""
    findings = []
    for a, other in mismatch_pairs(artifact_kv, observed_kv):
        where = f"{a.path}." if a.path else ""
        findings.append({
            "kind": "same_value_other_key",
            "text": (f"The learner's file has `{where}{a.key}: {a.value}`, but in the output they showed, "
                     f"`{a.value}` appears with the key `{other.key}` (`{other.line}`), not `{a.key}`. "
                     f"A key/value match needs both to be identical."),
            "refs": {"artifact_line": a.line, "observed_line": other.line},
        })
    return findings


def _pair_in(text, key, value):
    """Written (`key: value`, `key=value`, `"key": "value"`) or SPOKEN: course
    passages are often speech transcripts ("label is ENV equal to demo",
    "ENV demo"), so the key followed by the value within three words counts."""
    written = (r"(?<![\w.\-/])[\"']?" + re.escape(key) + r"[\"']?\s*[:=]\s*[\"']?" + re.escape(value) +
               r"[\"']?(?![\w.\-/])")
    spoken = (r"(?<![\w.\-/])" + re.escape(key) + r"(?:\W+\w+){0,3}?\W+" + re.escape(value) +
              r"(?![\w.\-/])")
    return re.search(written, text) is not None or re.search(spoken, text, re.I) is not None


def copied_from_example(artifact_kv, passages, observed_kv, observed_text, has_state):
    """A key/value pair in the learner's file appears in exactly one course
    source's passages (an example) and NOT in anything the learner observed. With state,
    that is evidence the pair came from the example rather than the learner's
    environment; without state it is a caution to check."""
    observed_keys = {o.key for o in observed_kv}
    findings, seen = [], set()
    for a in artifact_kv:
        if not _candidate(a, observed_keys) or (a.key, a.value) in seen:
            continue
        hits = [p for p in passages if _pair_in(p.get("text", ""), a.key, a.value)]
        if not hits:
            continue
        # A pair spread across several sources is a convention (a stock image
        # name, a common default), not one example's environment-specific value.
        if len({p.get("source_id") for p in hits}) > 1:
            continue
        hit = hits[0]
        if has_state and re.search(r"(?<![\w.\-/])" + re.escape(a.value) + r"(?![\w.\-/])", observed_text):
            continue
        seen.add((a.key, a.value))
        ref = f"source_id {hit.get('source_id')} chunk {hit.get('chunk_index')}"
        if has_state:
            text = (f"`{a.key}: {a.value}` in the learner's file also appears in a course example ({ref}), "
                    f"but `{a.value}` appears nowhere in the output the learner showed: it was likely copied "
                    f"from the example and does not exist in their environment.")
        else:
            text = (f"`{a.key}: {a.value}` in the learner's file also appears in a course example ({ref}). "
                    f"Example values are specific to the instructor's environment; the learner should check "
                    f"their own environment actually has `{a.key}: {a.value}`.")
        findings.append({"kind": "copied_from_example", "text": text, "refs": {"passage": ref}})
    return findings


def reported_errors(errors, tracebacks, limit=3):
    findings = []
    for tb in tracebacks[:limit]:
        last = [ln for ln in tb.splitlines() if ln.strip()][-1].strip()
        findings.append({"kind": "traceback", "text": f"The learner's output ends in this error: `{last}`.",
                         "refs": {}})
    for e in errors[:limit]:
        findings.append({"kind": "error_line", "text": f"The learner's output contains: `{e[:240]}`.",
                         "refs": {}})
    return findings


STATUS_KEYS = re.compile(r"^(status|state|last state|reason|phase|ready|active|exit code|restart count|restarts)$", re.I)


def status_lines(parsed, limit=10):
    """Quote the status-bearing lines of the learner's output (Status / State
    / Reason / Ready / Active ...), each with its nearest section header, so
    the model reasons from what the tool reported. Key names shared by most
    status-printing tools; no topic knowledge.

    DD-6-1 (flag DIAGNOSIS_STATUS_NEGATIVE): when every reported item is
    healthy, one negative finding replaces the list (listing healthy statuses
    is noise that invites the model to over-read them)."""
    quoted, entries = [], []
    for c in parsed.outputs:
        stack = []  # (indent, header) of the enclosing section headers
        for line in c.output.splitlines():
            m = re.match(r"^(\s*)([A-Za-z][\w .()/\-]*?):\s*(.*)$", line)
            if not m:
                continue
            indent, key, val = len(m.group(1)), m.group(2).strip(), m.group(3).strip()
            while stack and stack[-1][0] >= indent:
                stack.pop()
            if not val:
                stack.append((indent, key))
                continue
            if STATUS_KEYS.match(key):
                section = stack[-1][1] if stack else ""
                q = (f"{section} > " if section else "") + f"{key}: {val}"
                if q not in quoted:
                    quoted.append(q)
                    entries.append((section, key, val))
        for kv in kv_from_output(c.output):
            if kv.path and STATUS_KEYS.match(kv.key):
                q = f"{kv.path} > {kv.key}: {kv.value}"
                if q not in quoted:
                    quoted.append(q)
                    entries.append((kv.path, kv.key, kv.value))
    if not quoted:
        return []
    if flags.enabled(flags.STATUS_NEGATIVE):
        negative = status.all_healthy_finding(entries)
        if negative:
            return [negative]
    shown = "; ".join(f"`{q}`" for q in quoted[:limit])
    return [{"kind": "status_lines", "text": f"Status reported in the learner's output: {shown}.", "refs": {}}]


def run_all(parsed_now, artifact_kv, observed_kv, observed_text, has_state, passages):
    """All generic checks. artifact/observed come from the merged episode view
    (this turn plus earlier turns), so a file pasted in one turn and its output
    in the next are still cross-referenced."""
    out = []
    out += same_value_other_key(artifact_kv, observed_kv)
    out += copied_from_example(artifact_kv, passages, observed_kv, observed_text, has_state)
    status = status_lines(parsed_now)
    out += status
    quoted = status[0]["text"] if status else ""
    out += [e for e in reported_errors(parsed_now.errors, parsed_now.tracebacks)
            if e["kind"] != "error_line" or e["text"].split("`")[1].split(": ", 1)[-1] not in quoted]
    return out
