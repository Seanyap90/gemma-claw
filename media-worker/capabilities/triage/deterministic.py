"""TR-4-2: `triage_draft_lint`, the deterministic stage of draft_triage_rows. Turns the model's draft
into full rows and keeps only what the source text can back: every proving text and example must occur
verbatim in the source, each row gets its source anchor (source id, time, quote), and the pack lint runs
on it. Nothing here asks a model anything (I-TR2); a draft is always `draft`, never active (ADR-TR6).

Registered into the substrate's DETERMINISTIC_FNS by name when the app (or a test that loaded `server`)
is present. Deleting capabilities/triage/ leaves the manifest naming an unregistered fn, which fails
at run time with the substrate's own clear error (ADR-27 contract) and changes nothing else (I-TR4).
"""
import re
import sys

from . import lint

DRAFT_PACK = "draft"   # placeholder: the pack is chosen when the operator accepts a row
_TS_RE = re.compile(r"\[(\d{1,3}):(\d{2})\]")


def _norm(s):
    return re.sub(r"\s+", " ", s or "").strip().lower()


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")[:48] or "x"


def _t_sec(text, snippet):
    """Seconds of the nearest [mm:ss] anchor at or before the line holding `snippet`; 0 if none."""
    key = _norm(snippet)[:60]
    t = 0
    for line in text.splitlines():
        m = _TS_RE.search(line)
        if m:
            t = int(m.group(1)) * 60 + int(m.group(2))
        if key and key in _norm(line):
            return t
    return 0


def triage_draft_lint(context, source_id, args=None):
    verified = context.get("verified")
    if not isinstance(verified, dict):
        return None
    text = ((context.get("windowed") or {}).get("text")) or ""
    hay = _norm(text)
    sid = source_id or "pasted"
    out, dropped, seen = [], {"quote": 0, "no_proof": 0}, set()
    dropped["quote"] = int(verified.get("_quotes_dropped") or 0)
    for n, d in enumerate(verified.get("triage_rows") or []):
        if not isinstance(d, dict):
            continue
        proves = []
        for p in d.get("proves_it") or []:
            if not isinstance(p, dict) or not _norm(p.get("text")):
                continue
            item = {"kind": p["kind"], "text": p["text"].strip()}
            if p["kind"] == "absent":
                # the text of an absence sign is by definition not in the output; the SECTION it is missing
                # from must be in the source, and the operator reviews the claim before accepting
                if not _norm(p.get("within")) or _norm(p["within"]) not in hay:
                    continue
                item["within"] = p["within"].strip()
            elif _norm(p["text"]) not in hay:
                continue
            proves.append(item)
        if not proves:
            dropped["no_proof"] += 1
            continue
        examples = []
        for e in d.get("examples") or []:
            if isinstance(e, dict) and _norm(e.get("text")) and _norm(e["text"]) in hay:
                examples.append({"text": e["text"], "from": {"source_id": sid, "t_sec": _t_sec(text, e["text"].splitlines()[0])}})
        base = f"{_slug(d.get('family'))}/{_slug(d.get('cause'))}"
        rid, k = base, 2
        while rid in seen:
            rid, k = f"{base}-{k}", k + 1
        seen.add(rid)
        row = {
            "id": rid, "pack": DRAFT_PACK, "version": 1, "status": "draft",
            "layer": (d.get("layer") or "unsorted").strip() or "unsorted",
            "family": _slug(d.get("family")), "rank": max(1, int(d.get("rank") or n + 1)),
            "symptom": (d.get("symptom") or "").strip(), "cause": (d.get("cause") or "").strip(),
            "proves_it": proves, "confused_with": [],
            "next_command": [c.strip() for c in d.get("next_command") or [] if isinstance(c, str) and c.strip()],
            "fix": (d.get("fix") or "").strip(), "verify": "", "docs": "none-known",
            "sources": [{"source_id": sid, "t_sec": _t_sec(text, d["source_quote"]), "quote": d["source_quote"].strip()}],
            "examples": examples,
        }
        row["lint_issues"] = lint.lint_row(row, [])
        out.append(row)
    return {"triage_rows": out, "dropped": dropped, "source_id": sid}


def register():
    """Add the stage fn to the substrate registry if the app (`server`) is loaded; a no-op otherwise."""
    srv = sys.modules.get("server")
    if srv is not None and hasattr(srv, "register_deterministic_fn"):
        srv.register_deterministic_fn("triage_draft_lint", triage_draft_lint)
        return True
    return False
