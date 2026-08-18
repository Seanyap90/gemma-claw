"""IV2-0-1 (INGESTION-V2-BACKLOG.md) / CKO-SPEC.md §4.4: the locator ladder,
one canonical parser per source_type family.

server.py had THREE independent mm:ss parsers before this module existed
(_ts_seconds, _digest_secs, parse_ts_seconds), each with a documented reason
to differ (AC-39 byte-parity with digest.sh; the "sorts last" ordering
sentinel; an HTTP-boundary 400 on malformed input). Before unifying them,
every one of the 1572 distinct `chunks.timestamp` values in the live corpus
was checked: all three agreed on all of them, and none has ss>=60 (IV2-0-1
verification, 2026-08-17) -- so routing them through one shared core changes
no behavior actually observed today, and additionally closes a latent
inconsistency (only parse_ts_seconds enforced ss<60; the two ordering-only
parsers silently accepted it). _ts_seconds and _digest_secs become thin
wrappers over this module's parse(); parse_ts_seconds is deliberately NOT
wrapped (see its own docstring in server.py -- its grammar is a strict
input validator, not equivalent to this module's lenient internal-ordering
core). /digest's own sort call site no longer calls _ts_seconds at all: it
calls this module's sort_key(source_type) directly, since it must order by
whichever locator form the source actually has, not just youtube_video's.
_ts_seconds is retained as a standalone, separately-unit-tested pure
function (AC-2's regression-coverage requirement, and its own historical
name referenced elsewhere) even though no production call site invokes it
anymore.

course_recording shares youtube_video's exact locator form (CKO-SPEC.md
§4.4) and is therefore an alias throughout this module, never a separate
case.

Only youtube_video/course_recording are exercised against real chunk rows
today; article/pdf_born/pdf_ocr/repo are unimplemented ladder entries
(INGESTION-V2-SPEC.md §2.6) pinned here, ahead of any real source of that
type existing, so their grammar is unit-tested before Phase 2+ writes the
first real locator of that shape.
"""
import re

_ARTICLE_RE = re.compile(r"^§(?P<sec>[^#]+?)(?:#(?P<p>\d+))?$")
_PDF_BORN_RE = re.compile(r"^p(?P<pg>\d+)(?:¶(?P<p>\d+))?$")
_PDF_OCR_RE = re.compile(r"^p(?P<pg>\d+)#(?P<r>[A-Za-z0-9_-]+)$")
_REPO_RE = re.compile(r"^(?P<path>[^#]+)#L(?P<a>\d+)-L(?P<b>\d+)$")

# CKO-SPEC.md §4.4: both share the [mm:ss] (unbounded minutes) form.
_MMSS_TYPES = frozenset({"youtube_video", "course_recording"})

# _ts_seconds' historical "sorts last" sentinel, preserved verbatim so a
# caller matching on the exact int value (if any exists outside this module)
# keeps working.
SENTINEL_LAST = 1 << 30


def _parse_mmss(loc):
    """Canonical mm:ss core -- the byte-for-byte port of digest.sh's `secs`
    (AC-39): strips at most one leading '[' and one trailing ']'
    (independently), splits on ':', requires exactly two all-digit parts of
    any width. Additionally validates ss<60 (see module docstring: verified
    against the live corpus to change no observed behavior)."""
    if not loc:
        return None
    s = loc
    if s.startswith("["):
        s = s[1:]
    if s.endswith("]"):
        s = s[:-1]
    parts = s.split(":")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        return None
    mm, ss = int(parts[0]), int(parts[1])
    if ss >= 60:
        return None
    return (mm, ss)


def parse(source_type, loc):
    """Returns a comparable tuple for `loc` under `source_type`'s grammar,
    or None if it does not parse. None means "no position could be
    determined" -- callers decide the policy (sorts last, an "unplaced"
    bucket, an HTTP 400); this function never silently coerces to zero."""
    if source_type in _MMSS_TYPES:
        return _parse_mmss(loc)
    if source_type == "article":
        m = _ARTICLE_RE.match(loc or "")
        if not m:
            return None
        return (m.group("sec"), int(m.group("p")) if m.group("p") else 0)
    if source_type == "pdf_born":
        m = _PDF_BORN_RE.match(loc or "")
        if not m:
            return None
        return (int(m.group("pg")), int(m.group("p")) if m.group("p") else 0)
    if source_type == "pdf_ocr":
        m = _PDF_OCR_RE.match(loc or "")
        if not m:
            return None
        return (int(m.group("pg")), m.group("r"))
    if source_type == "repo":
        m = _REPO_RE.match(loc or "")
        if not m:
            return None
        return (m.group("path"), int(m.group("a")), int(m.group("b")))
    return None


def uses_minute_windowing(source_type):
    """True for the source types whose locator is minute-based -- /digest's
    windowing gate (render_windowed_digest) is only meaningful for these;
    every other source_type falls back to plain locator-sort order with no
    window buckets (INGESTION-V2-SPEC.md §3.2). Gated on LOCATOR FORM, not
    the literal string "youtube_video": course_recording shares the same
    form (CKO-SPEC.md §4.4) and must windowed too."""
    return source_type in _MMSS_TYPES


def sort_key(source_type):
    """Returns callable(loc) -> comparable, for use as a sort key.
    Unparseable sorts LAST -- mirrors _ts_seconds' historical sentinel
    (verified byte-identical against the live corpus) -- rather than
    raising, so ordering always produces a total order over whatever is
    actually stored, including a malformed or legacy row."""
    def _key(loc):
        parsed = parse(source_type, loc)
        return (0, parsed) if parsed is not None else (1, SENTINEL_LAST)
    return _key


def compare(source_type, a, b):
    """-1/0/1 comparator, consistent with sort_key's ordering."""
    ka, kb = sort_key(source_type)(a), sort_key(source_type)(b)
    return (ka > kb) - (ka < kb)
