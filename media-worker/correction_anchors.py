"""CKO correction anchors -- flag CKO_CORRECTION_ANCHORS (default off).

WHY. A correction is keyed by (source_id, content_type, chunk_index), and
chunk_index is POSITIONAL: for video it is a frame's rank among the frames
that did not come back NO_CONTENT. Any re-ingest that changes which frames
survive renumbers every later chunk, and the correction silently stops
applying (_apply_corrections only fires while original_text is still present
in the chunk at that index). Measured 2026-11-03 on a 20-source re-ingest dry
run: 164 of 168 visual corrections disabled, 65 of them because the text they
patched disappeared -- with nothing logged.

WHAT. An anchor records WHERE a correction's text lives in a form a re-ingest
does not renumber -- the chunk's LOCATOR (a video timestamp, a PDF
page/paragraph, an article section; see locator.py) -- plus up to CONTEXT
characters either side of the quoted text, in the shape of the W3C Web
Annotation TextQuoteSelector (exact + prefix + suffix). At read time each
correction is resolved to whichever CURRENT chunk holds its text at that
place; the stored chunk_index is only a hint.

WHERE THEY LIVE. In a per-source sidecar ({sid}-anchors.json), never in the
corrections file. Correction records are append-only history whose schema is
the contract between two writers in two containers (ADR-5, I-CKO2); this
design leaves that file byte-for-byte untouched, and deleting the sidecar is
a complete rollback.

NOTHING DETACHES SILENTLY. Every active record gets an explicit status:
  in_place    resolves to its stored chunk_index (identical to legacy behaviour)
  moved       resolves to a different chunk -- same place, or by quote+context
  not_needed  its text is gone but corrected_text is present at its place:
              the re-read fixed what the correction patched
  detached    cannot be placed safely, with a reason:
                place_gone      no chunk at its locator any more
                text_gone       chunk exists at its place, the patched text is gone
                ambiguous       the text exists elsewhere but cannot be placed safely
                lost            could not be anchored (its text was already absent
                                when anchoring ran) -- never re-applied by guesswork
                short_boundary  a short original_text (< QUOTE_SHORT_LEN) is present
                                only as a fragment of a longer run (e.g. 'COPY .'
                                inside a re-read's 'COPY ..'); applying would
                                mis-substitute, so it goes to the review list
  unanchored  no anchor recorded yet: keyed by stored chunk_index, exactly as
              before this module existed. Report-only reason: none if it still
              applies, else text_absent / no_chunk -- a correction that is
              already silently doing nothing today

This module is pure (no I/O, no Flask) so every rule is unit-testable; the
lock, the sidecar file and the HTTP wiring live in server.py.
"""
import json
from difflib import SequenceMatcher

import locator

SCHEMA_VERSION = 1

# Characters of context kept either side of the quoted text. 32 is the
# Hypothesis/Web-Annotation convention: enough to disambiguate a short string
# that recurs, short enough to survive small edits around it.
CONTEXT = 32

# Same-place tolerance for minute-grammar locators. A re-rendered frame keeps
# its time, but its label is int(round(i * stride)) over a re-probed duration,
# which drifted by one second in the 2026-11-03 dry run. Distinct uniform
# frames are a whole stride apart (~30 s), so 2 s cannot confuse two frames.
TIME_TOLERANCE_S = 2

# Quote-fallback acceptance (used only when nothing holds the text at the
# anchored place). Conservative by design: a wrong re-attachment is worse than
# a detachment, because a detachment is reported and a wrong fix is not.
QUOTE_MIN_SCORE = 0.8          # mean prefix/suffix similarity of the best occurrence
QUOTE_MIN_MARGIN = 0.15        # best must beat the runner-up by this much
QUOTE_SHORT_LEN = 15           # originals shorter than this need near-exact context
QUOTE_SHORT_MIN_SCORE = 0.95

ACTIVE = "active"


def record_key(rec):
    """The natural key of a correction record. chunk_index and created alone
    are not unique -- an oracle batch writes several records for one chunk in
    the same second (live: nwoS2tK2s6Q visual #13, 2026-11-01T09:12:23Z, two
    records) -- so original_text is part of the key."""
    return json.dumps([rec.get("content_type"), rec.get("chunk_index"),
                       rec.get("created"), rec.get("original_text")],
                      ensure_ascii=False)


def _seconds(parsed):
    return parsed[0] * 60 + parsed[1]


def same_place(source_type, a, b):
    """True when locators a and b denote the same place in a source.
    Minute-grammar types: within TIME_TOLERANCE_S. Every other type: the
    parsed locators are equal. An unparseable locator falls back to exact
    string equality; a missing one never matches."""
    if a is None or b is None:
        return False
    pa, pb = locator.parse(source_type, a), locator.parse(source_type, b)
    if pa is None or pb is None:
        return a == b
    if locator.uses_minute_windowing(source_type):
        return abs(_seconds(pa) - _seconds(pb)) <= TIME_TOLERANCE_S
    return pa == pb


def make_anchor(chunk, original_text, anchored_at):
    """Anchor for a record whose text is present in `chunk` (a dict with
    locator/text). If the text is absent, the record is already not applying
    today; it is marked lost rather than given a quote it does not have."""
    text = chunk.get("text") or ""
    i = text.find(original_text) if original_text else -1
    if i < 0:
        return {"locator": chunk.get("locator"), "lost": True,
                "anchored_at": anchored_at}
    j = i + len(original_text)
    return {"locator": chunk.get("locator"),
            "prefix": text[max(0, i - CONTEXT):i],
            "suffix": text[j:j + CONTEXT],
            "anchored_at": anchored_at}


def anchor_records(records, chunks, anchors_by_key, anchored_at):
    """Anchor every record that has no anchor yet, against the chunks as they
    are NOW. Called immediately before a source's chunks are replaced, so the
    text each record was written against is still present. Records already
    anchored keep their anchor unchanged (an anchor is written once).

    records: correction records for one source. chunks: dicts with
    content_type, chunk_index, locator, text. Returns (new anchors dict,
    number newly anchored, number newly marked lost)."""
    by_pos = {(c["content_type"], c["chunk_index"]): c for c in chunks}
    out = dict(anchors_by_key)
    added = lost = 0
    for rec in records:
        k = record_key(rec)
        if k in out:
            continue
        chunk = by_pos.get((rec.get("content_type"), rec.get("chunk_index")))
        if chunk is None:
            out[k] = {"locator": None, "lost": True, "anchored_at": anchored_at}
            lost += 1
            continue
        a = make_anchor(chunk, rec.get("original_text") or "", anchored_at)
        out[k] = a
        if a.get("lost"):
            lost += 1
        else:
            added += 1
    return out, added, lost


def context_score(text, original_text, anchor):
    """Best mean similarity, over every occurrence of original_text in text,
    between the anchor's prefix/suffix and the text around that occurrence.
    None when the anchor carries no context (nothing to compare)."""
    pre, suf = anchor.get("prefix") or "", anchor.get("suffix") or ""
    if not pre and not suf:
        return None
    best, start, n = 0.0, 0, len(original_text)
    while original_text:
        i = text.find(original_text, start)
        if i < 0:
            break
        parts = []
        if pre:
            parts.append(SequenceMatcher(None, text[max(0, i - len(pre)):i], pre).ratio())
        if suf:
            parts.append(SequenceMatcher(None, text[i + n:i + n + len(suf)], suf).ratio())
        best = max(best, sum(parts) / len(parts))
        start = i + 1
    return best


def _pick(cands, original_text, anchor, stored_index):
    """Among chunks that all hold the text at the anchored place, prefer the
    stored index (stability), then the best context, then the lowest index."""
    for c in cands:
        if c["chunk_index"] == stored_index:
            return c
    return max(cands, key=lambda c: ((context_score(c["text"], original_text, anchor) or 0.0),
                                     -c["chunk_index"]))


def _same_class(a, b):
    """Two adjacent characters 'continue' each other -- so a match boundary
    between them is NOT a real token boundary -- when both are alphanumeric (a
    word runs on) or both are the same non-space symbol (a symbol run like '..'
    runs on). An empty side (start/end of text) or whitespace is always a clean
    boundary."""
    if not a or not b:
        return False
    if a.isalnum() and b.isalnum():
        return True
    return a == b and not a.isspace()


def _occurrence_clean(text, orig):
    """True if the FIRST occurrence of orig in text is token-boundary aligned.
    _apply_corrections replaces the first occurrence, so that is the one that
    matters: a short orig matching only as a fragment of a longer run (e.g.
    'COPY .' inside 'COPY ..') would be mis-substituted into 'COPY . ..', so
    such a match is not a safe hit."""
    i = text.find(orig)
    if i < 0:
        return False
    before = text[i - 1] if i > 0 else ""
    after = text[i + len(orig)] if i + len(orig) < len(text) else ""
    return not _same_class(before, orig[0]) and not _same_class(after, orig[-1])


def resolve(records, chunks, anchors_by_key):
    """Re-key correction records onto the chunks that hold their text now.

    Returns (by_key, report). by_key maps (content_type, chunk_index) to the
    list of records to apply there -- the exact shape _apply_corrections
    already consumes. report has one row per ACTIVE record with its status.
    Inactive records (e.g. `proposed`) pass through at their stored key and
    are not reported: _apply_corrections never applies them anyway."""
    pools = {}
    for c in chunks:
        pools.setdefault(c["content_type"], []).append(c)

    by_key, report = {}, []

    def put(rec, idx):
        by_key.setdefault((rec.get("content_type"), idx), []).append(rec)

    def row(rec, status, reason=None, resolved=None, anchor=None):
        report.append({
            "content_type": rec.get("content_type"),
            "chunk_index": rec.get("chunk_index"),
            "created": rec.get("created"),
            "original_text": rec.get("original_text"),
            "corrected_text": rec.get("corrected_text"),
            "status": status,
            "reason": reason,
            "resolved_index": resolved,
            "locator": (anchor or {}).get("locator"),
        })

    for rec in records:
        ct, idx = rec.get("content_type"), rec.get("chunk_index")
        if rec.get("status") != ACTIVE:
            put(rec, idx)
            continue
        a = anchors_by_key.get(record_key(rec))
        if a is None:
            # Applied exactly as before. The reason is REPORT-ONLY: it makes a
            # correction that is already doing nothing today visible before its
            # source is ever re-indexed (live 2026-11-04: 10 of 417).
            put(rec, idx)
            here = next((c for c in pools.get(ct, []) if c["chunk_index"] == idx), None)
            orig = rec.get("original_text") or ""
            why = ("no_chunk" if here is None
                   else None if (orig and orig in here["text"]) else "text_absent")
            row(rec, "unanchored", why, resolved=idx)
            continue
        if a.get("lost"):
            row(rec, "detached", "lost", anchor=a)
            continue

        orig = rec.get("original_text") or ""
        corr = rec.get("corrected_text") or ""
        pool = pools.get(ct, [])
        at_place = [c for c in pool
                    if same_place(c.get("source_type"), c.get("locator"), a.get("locator"))]

        # 1. The text is still at its place: apply there.
        hits = [c for c in at_place if orig and orig in c["text"]]
        # Short-original guard: a short orig can match only as a fragment of a
        # longer run at its place (e.g. a re-read's 'COPY ..' contains 'COPY .');
        # _apply_corrections would mis-substitute the first occurrence. Keep only
        # boundary-clean occurrences; if the text is present but every occurrence
        # is such a fragment, detach for review rather than apply a mangled edit.
        if orig and len(orig) < QUOTE_SHORT_LEN and hits:
            clean = [c for c in hits if _occurrence_clean(c["text"], orig)]
            if not clean:
                row(rec, "detached", "short_boundary", anchor=a)
                continue
            hits = clean
        if hits:
            best = _pick(hits, orig, a, idx)
            put(rec, best["chunk_index"])
            row(rec, "in_place" if best["chunk_index"] == idx else "moved",
                None if best["chunk_index"] == idx else "same_place",
                best["chunk_index"], a)
            continue

        # 2. Its place now reads correctly: the re-read fixed it.
        if corr and any(corr in c["text"] for c in at_place):
            row(rec, "not_needed", "corrected_text_present", anchor=a)
            continue

        # 3. The text moved elsewhere: re-attach only on strong, unique context.
        cands = [c for c in pool if orig and orig in c["text"]]
        if cands:
            scored = sorted(((context_score(c["text"], orig, a), c) for c in cands),
                            key=lambda sc: (sc[0] or 0.0), reverse=True)
            best_s, best_c = scored[0]
            second = scored[1][0] if len(scored) > 1 else None
            need = QUOTE_SHORT_MIN_SCORE if len(orig) < QUOTE_SHORT_LEN else QUOTE_MIN_SCORE
            if (best_s is not None and best_s >= need
                    and (second is None or best_s - (second or 0.0) >= QUOTE_MIN_MARGIN)):
                # Same short-original guard as branch 1: never apply a short orig
                # that only matches as a fragment of a longer run at the target.
                if len(orig) < QUOTE_SHORT_LEN and not _occurrence_clean(best_c["text"], orig):
                    row(rec, "detached", "short_boundary", anchor=a)
                else:
                    put(rec, best_c["chunk_index"])
                    row(rec, "moved", "quote", best_c["chunk_index"], a)
            else:
                row(rec, "detached", "ambiguous", anchor=a)
            continue

        # 4. Nothing holds the text any more.
        row(rec, "detached", "text_gone" if at_place else "place_gone", anchor=a)

    return by_key, report


def summarize(report):
    """Counts by status, plus detached counts by reason."""
    out = {}
    for r in report:
        key = (f"{r['status']}:{r['reason']}"
               if r["status"] in ("detached", "unanchored") and r["reason"] else r["status"])
        out[key] = out.get(key, 0) + 1
    return out
