"""IV2-3-1 (INGESTION-V2-BACKLOG.md, INGESTION-V2-SPEC.md §4.2): DOCX
extractor.

python-docx walks paragraphs and tables in document order (its own object
model has no ready-made "iterate body in order" helper, hence
`_iter_block_items` below -- the standard recipe for it). DOCX carries no
page concept without a layout engine (page breaks are a rendering-time
property, not stored per-paragraph in the XML), so every entry uses a fixed
`PAGE = 1` -- locator.py's `_PDF_BORN_RE` already treats `para` as the only
required-to-vary component (page is just a required prefix), so this
degrades gracefully to para-only ordering within one page bucket. Building
real pagination (would need a rendering pass) is deferred, not silently
dropped, matching extractors/article.py's own documented caution about not
building a fallback with zero real evidence it's needed.

Chunking is word-bounded, capped at INGEST_CHUNK_WORDS, and never straddles
a heading: a heading paragraph always starts a fresh chunk immediately,
mirroring article.py's heading-triggered flush. A table never shares a
chunk with surrounding paragraph text; each table becomes its own chunk,
rendered as pipe-delimited rows so its structure survives even though it
isn't literal markdown (INGESTION-V2-SPEC.md only requires "table
preservation", not a specific rendering).
"""
INGEST_CHUNK_WORDS = 200
PAGE = 1  # DOCX has no page concept pre-render; see module docstring.


class ExtractionError(Exception):
    """No usable content could be extracted from the given DOCX bytes."""


def extract(docx_bytes, chunk_words=INGEST_CHUNK_WORDS):
    """Returns {"title": str | None, "entries": [{"locator": str, "text":
    str}, ...]} in reading order. Raises ExtractionError if the file can't
    be opened or has no extractable paragraphs/tables."""
    import io

    import docx  # python-docx; imported lazily, mirrors extractors/article.py

    try:
        document = docx.Document(io.BytesIO(docx_bytes))
    except Exception as exc:  # noqa: BLE001 -- any open failure is fatal here
        raise ExtractionError(f"could not open DOCX: {exc}") from exc

    title = None
    core_title = (document.core_properties.title or "").strip()
    if core_title:
        title = core_title

    entries = []
    para_index = 0
    buf_lines = []
    buf_words = 0

    def _flush():
        nonlocal para_index, buf_lines, buf_words
        text = "\n".join(buf_lines).strip()
        if text:
            entries.append({"locator": f"p{PAGE}¶{para_index}", "text": text})
            para_index += 1
        buf_lines = []
        buf_words = 0

    from docx.table import Table as _Table

    for block in _iter_block_items(document):
        if not isinstance(block, _Table):  # Paragraph
            text = block.text.strip()
            if not text:
                continue
            is_heading = (block.style.name or "").lower().startswith("heading")
            if is_heading:
                _flush()
            buf_lines.append(text)
            buf_words += len(text.split())
            if is_heading or buf_words >= chunk_words:
                _flush()
        else:  # Table
            _flush()
            rows = [" | ".join(cell.text.strip() for cell in row.cells)
                    for row in block.rows]
            table_text = "\n".join(r for r in rows if r.strip())
            if table_text:
                entries.append({"locator": f"p{PAGE}¶{para_index}",
                                 "text": table_text})
                para_index += 1

    _flush()
    if not entries:
        raise ExtractionError("no non-empty paragraphs or tables found in DOCX")

    return {"title": title, "entries": entries}


def _iter_block_items(document):
    """Yields Paragraph and Table objects from the document body in the
    order they actually appear -- python-docx's `document.paragraphs` and
    `document.tables` are each in-order within their own kind, but neither
    preserves the interleaving between the two, which loses a table's
    position relative to the paragraphs around it."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    for child in document.element.body.iterchildren():
        if child.tag.endswith("}p"):
            yield Paragraph(child, document)
        elif child.tag.endswith("}tbl"):
            yield Table(child, document)
