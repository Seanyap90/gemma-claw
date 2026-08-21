"""IV2-2-2 (INGESTION-V2-BACKLOG.md, INGESTION-V2-SPEC.md §4.1): article
extractor.

trafilatura (markdown output) is the sole extraction path. Verified
2026-08-17 against three real pages: kubernetes.io/docs (12 headings,
clean), a blog post (12 H2/H3 headings, clean), and elastic.co/docs (tables
+ fenced code both preserved) -- no real failure observed yet, so the
BeautifulSoup fallback INGESTION-V2-SPEC.md §4.1 describes is deliberately
NOT built here (deferred, not silently dropped): building a fallback for a
failure mode with zero real evidence risks designing the wrong thing, the
same caution already applied elsewhere in this program (IV2-0-1's digest
windowing gate, IV2-0-3's extractors registry).

Chunking is WORD-BOUNDED (matches server.py's _chunk_stream convention),
NOT heading-bounded: the elastic.co/docs page above had exactly one H1 and
NO H2/H3 across 50KB of content -- heading-bounded chunking would have
produced one 50KB chunk, violating INGEST_CHUNK_WORDS entirely. Heading
text is used only to build a MEANINGFUL locator section anchor when
headings exist (falling back to "document" before the first one); it never
gates where a chunk boundary is drawn. A chunk never straddles a heading
boundary, though -- a new heading always starts a fresh chunk immediately,
even mid-count, so a section's content never bleeds into a neighbor's
locator.
"""
import re

INGEST_CHUNK_WORDS = 200

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")


class ExtractionError(Exception):
    """No usable content could be extracted from the given HTML."""


def extract(html, chunk_words=INGEST_CHUNK_WORDS):
    """Returns {"title": str | None, "entries": [{"locator": str, "text":
    str}, ...]} in reading order. Raises ExtractionError if trafilatura
    produced nothing usable. title extraction (trafilatura.extract_metadata,
    verified 2026-08-17 against a real page -- "Overview" for
    kubernetes.io/docs/concepts/overview/) failing is NOT itself a reason to
    fail the whole extraction: a missing title degrades to None, same
    principle as I-CKO3 (enrichment failure never blocks the deterministic
    content)."""
    import trafilatura  # imported lazily: this module must import cleanly
                        # even before trafilatura is installed in the image
                        # (requirements.txt already declares it; deferred
                        # import avoids a hard failure for anything that
                        # merely imports this package without calling extract).
    md = trafilatura.extract(
        html, output_format="markdown", include_tables=True,
        include_formatting=True, include_links=False)
    if not md or not md.strip():
        raise ExtractionError("trafilatura produced no extractable content")

    title = None
    try:
        meta = trafilatura.extract_metadata(html)
        title = meta.title if meta else None
    except Exception:  # noqa: BLE001 -- metadata is a bonus, never fatal
        title = None

    return {"title": title, "entries": _chunk_markdown(md, chunk_words=chunk_words)}


def _chunk_markdown(md, chunk_words=INGEST_CHUNK_WORDS):
    entries = []
    section = "document"  # fallback locator section before the first heading
    para_index = 0
    buf_lines: list[str] = []
    buf_words = 0

    def _flush():
        nonlocal para_index, buf_lines, buf_words
        text = "\n".join(buf_lines).strip()
        if text:
            entries.append({"locator": f"§{section}#{para_index}", "text": text})
            para_index += 1
        buf_lines = []
        buf_words = 0

    for line in md.split("\n"):
        m = _HEADING_RE.match(line)
        if m:
            _flush()
            section = m.group(2).strip()
            para_index = 0
            continue
        buf_lines.append(line)
        buf_words += len(line.split())
        if buf_words >= chunk_words:
            _flush()

    _flush()
    return entries
