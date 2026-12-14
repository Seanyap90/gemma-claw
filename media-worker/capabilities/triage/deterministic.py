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

from . import lint, match, tidy

DRAFT_PACK = "draft"   # placeholder: the pack is chosen when the operator accepts a row
_TS_RE = re.compile(r"\[(\d{1,3}):(\d{2})\]")


def _norm(s):
    return re.sub(r"\s+", " ", s or "").strip().lower()


_SCAFFOLD = re.compile(r"^\s*(===|---\s*$|\(no indexed content|write one section|frame:|corrected:)", re.I)


def _clean(text):
    """The source as the learner's material, without the digest renderer's own scaffolding (window headers,
    separators, frame paths, correction notes), so nothing is 'verified' against text the renderer wrote."""
    return "\n".join(l for l in text.splitlines() if not _SCAFFOLD.match(l))


def _exact(text, s):
    """The source's own wording of `s` (whitespace/case-insensitive match), or None. Stored values come from here,
    so they are byte-verbatim, not the model's re-typing."""
    parts = (s or "").split()
    if not parts:
        return None
    m = re.search(r"\s+".join(re.escape(p) for p in parts), text, re.I)
    return m.group(0) if m else None


MIN_PROOF_CHARS = 6


_LEAD = re.compile(r"^\s*[\d/]+\s+")
_TRAIL = re.compile(r"[\s.;,:]+$")


def _trim(s):
    """Edge noise a model copies along with a phrase: a leading count ('3 Insufficient cpu.') or trailing punctuation.
    A substring of a verbatim string is verbatim, so trimming never invents text."""
    return _TRAIL.sub("", _LEAD.sub("", s or "")).strip()


def _generic(cmd):
    """Drop a trailing positional word that carries a digit (an object or file name from the example, e.g. `item-1`):
    the check a learner needs is the command, not the example's own object. A prefix of verbatim text is verbatim."""
    toks = cmd.split()
    if len(toks) > 1 and not toks[-1].startswith("-") and re.search(r"\d", toks[-1]):
        toks = toks[:-1]
    return " ".join(toks)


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
    verified = context.get("drafts")
    if not isinstance(verified, dict):
        return None
    text = _clean(((context.get("windowed") or {}).get("text")) or "")
    plain = re.sub(r"(?m)^\[\d{1,3}:\d{2}\]", "", text)   # same text without the time anchors: sections are judged on it
    sid = source_id or "pasted"
    out, dropped, seen = [], {"no_proof": 0, "commands": 0}, set()
    for n, d in enumerate(verified.get("triage_rows") or []):
        if not isinstance(d, dict):
            continue
        proves = []
        for p in d.get("proves_it") or []:
            if not isinstance(p, dict) or p.get("kind") not in ("contains", "absent"):
                continue
            if p["kind"] == "contains":
                exact = _exact(text, _trim(p.get("text")))
                if exact and len(exact.strip()) >= MIN_PROOF_CHARS:
                    proves.append({"kind": "contains", "text": exact})
            else:
                within = _exact(plain, p.get("within"))
                needle = (p.get("text") or "").strip()
                if not within or len(needle) < MIN_PROOF_CHARS:
                    continue
                # an absence sign must really be absent: the text may not occur inside that section of the source
                secs = match._sections(plain, within.strip())
                if secs is None or any(b is None or needle.lower() in b.lower() for b in secs):
                    continue
                proves.append({"kind": "absent", "text": needle, "within": within.strip()})
        if not proves:
            dropped["no_proof"] += 1
            continue
        # the source anchor is the proving text itself (verbatim by construction), never a model-chosen quote
        quote = next((p["text"] for p in proves if p["kind"] == "contains"), proves[0].get("within", ""))
        examples = []
        for e in d.get("examples") or []:
            exact = _exact(text, e.get("text")) if isinstance(e, dict) else None
            if exact:
                examples.append({"text": tidy.tidy(exact), "from": {"source_id": sid, "t_sec": _t_sec(text, exact.splitlines()[0])}})
        cmds = []
        for c in d.get("next_command") or []:
            exact = _exact(text, c.split("|")[0]) if isinstance(c, str) else None   # a pipeline is cut at the first pipe
            if exact and exact.strip():
                cmds.append(_generic(exact.strip()))
            else:
                dropped["commands"] += 1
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
            "next_command": cmds,
            "fix": (d.get("fix") or "").strip(), "verify": "", "docs": "none-known",
            "sources": [{"source_id": sid, "t_sec": _t_sec(text, quote.splitlines()[0]), "quote": quote.strip()}],
            "examples": examples,
        }
        row["lint_issues"] = lint.lint_row(row, [])
        out.append(row)
    # rows of one family are what a learner confuses: link them, with a difference built only from their own proofs
    for r in out:
        r["confused_with"] = [{"row": o["id"], "differs": sibling_difference(r, o)}
                              for o in out if o["family"] == r["family"] and o["id"] != r["id"]]
    # draft default for the family's first command: the rank-1 row's own first check (the operator reviews it)
    top = {}
    for r in out:
        if r["next_command"] and (r["family"] not in top or r["rank"] < top[r["family"]]["rank"]):
            top[r["family"]] = r
    for r in top.values():
        r["family_meta"] = {"first_command": [r["next_command"][0]]}
        r["lint_issues"] = lint.lint_row(r, [])
    return {"triage_rows": out, "dropped": dropped, "source_id": sid}


def _proof(r):
    return " + ".join(p["text"] if p.get("text") else "a line matching a pattern" for p in r["proves_it"])


def sibling_difference(a, b):
    """Why `a` is not `b`, from the two rows' own proof phrases (verbatim, no model)."""
    return f"{a['cause']}: look for `{_proof(a)}`. {b['cause']}: look for `{_proof(b)}`."


def register():
    """Add the stage fn to the substrate registry if the app (`server`) is loaded; a no-op otherwise."""
    srv = sys.modules.get("server")
    if srv is not None and hasattr(srv, "register_deterministic_fn"):
        srv.register_deterministic_fn("triage_draft_lint", triage_draft_lint)
        return True
    return False
