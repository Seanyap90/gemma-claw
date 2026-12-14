"""TR-1-4: the deterministic matcher (ADR-TR4, I-TR2). Pure, CPU, milliseconds.

Signatures are data on each row (`proves_it`, ALL must hold):
  contains / regex  -- a substring (case-insensitive) or a regex over the paste
  field             -- a key/value from the paste, via diagnosis/parse.py (read-only, BC-13)
  absent            -- text NOT inside a named section; only decidable when the section
                       marker is present and the input is whole (I-TR5), else `unknown`.
No model is ever consulted.
"""
import re

from capabilities.diagnosis import parse as _parse

# Markers prepareLearnerText leaves when it collapses or caps a paste (noteChat.ts).
TRUNCATION_RE = re.compile(r"\[(?:\.\.\. )?KnowledgeOS[: ]")
MAX_TEXT_CHARS = 60000   # beyond this the input is treated as capped for `absent`


def _sections(text, marker):
    """Every section opened by a line that STARTS with the marker (header position, not prose):
    the marker line's remainder plus the following lines indented deeper than it. Returns a list of
    bodies, or None when no header line carries the marker. A header with no body at all (flush-left
    paste that lost its indentation) yields None for that body, so the caller cannot prove absence."""
    lines = text.splitlines()
    out, found = [], False
    for i, line in enumerate(lines):
        if line.strip().startswith(marker):
            found = True
            indent = len(line) - len(line.lstrip())
            rest = line.strip()[len(marker):]
            body = [rest]
            for nxt in lines[i + 1:]:
                if nxt.strip() and (len(nxt) - len(nxt.lstrip())) <= indent:
                    break
                body.append(nxt)
            out.append("\n".join(body) if "\n".join(body).strip() else None)
    return out if found else None


def _line_of(text, needle):
    for line in text.splitlines():
        if needle.lower() in line.lower():
            return line.strip()
    return needle


def _line_at(text, pos):
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    return text[start:end if end != -1 else len(text)].strip()


def _kv(text):
    p = _parse.parse(text)
    return list(p.artifact_kv()) + list(p.observed_kv())


def _eval_item(item, text, truncated):
    """-> ("hold", quote) | ("fail", None) | ("unknown", reason)"""
    kind = item["kind"]
    if kind == "contains":
        if item["text"].lower() in text.lower():
            return "hold", _line_of(text, item["text"])
        return "fail", None
    if kind == "regex":
        m = re.search(item["pattern"], text, re.MULTILINE)
        if m:
            return "hold", _line_at(text, m.start())
        return "fail", None
    if kind == "field":
        want = str(item["equals"]).strip()
        for kv in _kv(text):
            if kv.key.strip().lower() == item["key"].strip().lower() and str(kv.value).strip() == want:
                return "hold", kv.line.strip()
        return "fail", None
    if kind == "absent":
        secs = _sections(text, item["within"])
        if secs is None:
            return "unknown", f"section {item['within']!r} not in the input"
        if truncated:
            return "unknown", "input was collapsed or capped; absence cannot be proven"
        if any(b is None for b in secs):
            return "unknown", f"section {item['within']!r} is empty or lost its indentation"
        if any(item["text"].lower() in b.lower() for b in secs):
            return "fail", None
        return "hold", _line_of(text, item["within"])
    return "fail", None


def is_truncated(text, flag=False):
    return bool(flag) or bool(TRUNCATION_RE.search(text)) or len(text) > MAX_TEXT_CHARS


def match_row(row, text, truncated=False):
    """-> {"state": "match"|"unknown"|"none", "quotes": [...], "reason": str|None}"""
    quotes, reason = [], None
    for item in row["proves_it"]:
        state, info = _eval_item(item, text, truncated)
        if state == "fail":
            return {"state": "none", "quotes": [], "reason": None}
        if state == "unknown":
            reason = reason or info
        else:
            quotes.append(info)
    if reason:
        return {"state": "unknown", "quotes": quotes, "reason": reason}
    return {"state": "match", "quotes": quotes, "reason": None}


def match(rows, text, truncated=False):
    """Run active rows against a paste. -> {matches:[{row, quotes}], unknown:[{row, reason}], truncated}"""
    trunc = is_truncated(text or "", truncated)
    out = {"matches": [], "unknown": [], "truncated": trunc}
    for row in rows:
        if row.get("status") != "active":
            continue
        r = match_row(row, text or "", trunc)
        if r["state"] == "match":
            out["matches"].append({"row": row["id"], "quotes": r["quotes"]})
        elif r["state"] == "unknown":
            out["unknown"].append({"row": row["id"], "reason": r["reason"]})
    return out
