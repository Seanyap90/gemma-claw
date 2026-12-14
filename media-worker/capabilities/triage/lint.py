"""TR-1-5: pack lint. Pure and deterministic (I-TR2).

Per row: schema validity; every example matches its own row and NO other row of
the pack (the signature-collision check); an absent-only row has its positive
`within` marker in every example; I-TR6 completeness for rows meant to be active;
confused_with targets exist; the rank-1 row of a family carries family_meta.first_command.
"""
from . import match as _match, store


def _issue(row_id, code, msg):
    return {"row": row_id, "code": code, "message": msg}


def lint_row(row, others):
    """Issues for one row against the other rows of its pack."""
    rid, issues = row.get("id", "?"), []
    for e in store.validate_row(row):
        issues.append(_issue(rid, "schema", f"{e['field']}: {e['error']}"))
    if issues:
        return issues
    for i, it in enumerate(row["proves_it"]):
        t = it.get("text") or it.get("pattern") or ""
        if it["kind"] in ("contains", "absent") and len(t.strip()) < 3:
            issues.append(_issue(rid, "short-proof", f"proves_it[{i}] is too short to prove anything"))
    examples = row.get("examples") or []
    if not examples:
        issues.append(_issue(rid, "no-example", "needs at least one example"))
    if not row.get("sources"):
        issues.append(_issue(rid, "no-source", "needs at least one source quote (I-TR6)"))
    for i, ex in enumerate(examples):
        text = ex["text"]
        if _match.match_row(row, text, truncated=False)["state"] != "match":
            issues.append(_issue(rid, "example-no-match", f"example {i} does not satisfy this row's proves_it"))
        for other in others:
            if other["id"] == rid or other.get("status") in ("retired", "quarantined"):
                continue
            if _match.match_row(other, text, truncated=False)["state"] == "match":
                issues.append(_issue(rid, "collision", f"example {i} also matches row {other['id']}"))
        for it in row["proves_it"]:
            if it["kind"] == "absent":
                if it["within"] not in text:
                    issues.append(_issue(rid, "absent-no-marker", f"example {i} lacks the positive marker {it['within']!r}"))
    return issues


def lint_pack(rows):
    """Lint every non-retired row against the rest; family completeness included."""
    live = [r for r in rows if r.get("status") != "retired"]
    ids = {r["id"] for r in rows}
    issues = []
    for r in live:
        issues += lint_row(r, live)
        for c in r.get("confused_with") or []:
            if c.get("row") not in ids:
                issues.append(_issue(r["id"], "dangling-confused-with", f"confused_with {c.get('row')!r} is not in the pack"))
    fams = {}
    for r in live:
        fams.setdefault(r["family"], []).append(r)
    for fam, members in fams.items():
        top = min(members, key=lambda x: x["rank"])
        if not (top.get("family_meta") or {}).get("first_command"):
            issues.append(_issue(top["id"], "family-first-command", f"family {fam!r}: the rank-1 row needs family_meta.first_command"))
    return {"ok": not issues, "issues": issues}
