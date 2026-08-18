"""IV2-3-1 (INGESTION-V2-BACKLOG.md, INGESTION-V2-SPEC.md §4.2): born-digital
PDF extractor.

PyMuPDF (`pymupdf` -- `fitz` is the deprecated import name for the same
package) reads each page as **blocks**, not plain text: `page.get_text
("text")` was verified empirically (2026-08-18, against pages built with
both `insert_text` at separate y-positions and `insert_textbox` with
blank-line-separated paragraphs) to NEVER emit a blank line between
paragraphs -- every line is joined by a single `\\n` regardless of the
vertical gap in the source. Blank-line paragraph splitting (article.py's
approach on markdown, which does have real blank lines) is therefore not a
signal PDF text extraction provides at all. `page.get_text("blocks")` does
give real per-paragraph boundaries (each `insert_textbox`/separate
`insert_text` call became its own block in that same test) and is already
in reading order, so it is the paragraph unit used here.

Chunking merges consecutive blocks up to INGEST_CHUNK_WORDS, never
straddling a page -- locator = `p<page>¶<para-in-page>` (locator.py's
`_PDF_BORN_RE`, already pinned in IV2-0-1 ahead of any real writer).

Text-layer emptiness (INGESTION-V2-SPEC.md §4.2): a PDF averaging under
EMPTY_TEXT_LAYER_CHARS_PER_PAGE extracted chars/page is scanned, not
born-digital, and needs OCR. Phase 4 (PaddleOCR-VL) is not built yet, so
there is no upgrade path to auto-route into -- this module raises
EmptyTextLayerError instead of guessing, matching the backlog's own stated
fallback ("Phase 3 returns fatal_content=empty_text_layer if Phase 4 not
enabled"). The caller decides the invariant-11 classification.
"""
INGEST_CHUNK_WORDS = 200
EMPTY_TEXT_LAYER_CHARS_PER_PAGE = 100

_TEXT_BLOCK_TYPE = 0  # page.get_text("blocks") tuple: (x0,y0,x1,y1,text,block_no,block_type)


class ExtractionError(Exception):
    """No usable content could be extracted from the given PDF bytes."""


class EmptyTextLayerError(ExtractionError):
    """Average extracted text per page fell below the born-digital
    threshold -- this PDF needs OCR (Phase 4, not built yet)."""


def extract(pdf_bytes, chunk_words=INGEST_CHUNK_WORDS):
    """Returns {"title": str | None, "entries": [{"locator": str, "text":
    str}, ...]} in reading order. Raises ExtractionError if the PDF can't be
    opened or has no extractable paragraphs; EmptyTextLayerError if the text
    layer looks scanned rather than born-digital."""
    import pymupdf  # imported lazily, mirrors extractors/article.py's
                     # deferred trafilatura import so this module imports
                     # cleanly even before the dependency lands in an image.

    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:  # noqa: BLE001 -- any open failure is fatal here
        raise ExtractionError(f"could not open PDF: {exc}") from exc

    if doc.page_count == 0:
        raise ExtractionError("PDF has zero pages")

    title = None
    meta_title = (doc.metadata or {}).get("title") or ""
    if meta_title.strip():
        title = meta_title.strip()

    pages_blocks = []
    total_chars = 0
    for page in doc:
        blocks = [b[4].strip() for b in page.get_text("blocks")
                  if b[6] == _TEXT_BLOCK_TYPE and b[4].strip()]
        pages_blocks.append(blocks)
        total_chars += sum(len(b) for b in blocks)

    avg_chars_per_page = total_chars / doc.page_count
    if avg_chars_per_page < EMPTY_TEXT_LAYER_CHARS_PER_PAGE:
        raise EmptyTextLayerError(
            f"average {avg_chars_per_page:.1f} chars/page over "
            f"{doc.page_count} pages (threshold "
            f"{EMPTY_TEXT_LAYER_CHARS_PER_PAGE})")

    entries = []
    for page_num, blocks in enumerate(pages_blocks, start=1):
        entries.extend(_chunk_page(page_num, blocks, chunk_words))

    if not entries:
        raise ExtractionError("no non-empty paragraphs found in PDF")

    return {"title": title, "entries": entries}


def _chunk_page(page_num, blocks, chunk_words):
    """Merges consecutive paragraph blocks up to chunk_words -- matches
    extractors/article.py's word-bounded convention. A block that alone
    exceeds chunk_words is kept whole rather than split mid-paragraph (same
    rare-overflow tolerance article.py's heading-triggered flush allows)."""
    entries = []
    para_index = 0
    buf_paras = []
    buf_words = 0

    def _flush():
        nonlocal para_index, buf_paras, buf_words
        chunk_text = "\n\n".join(buf_paras).strip()
        if chunk_text:
            entries.append({"locator": f"p{page_num}¶{para_index}",
                             "text": chunk_text})
            para_index += 1
        buf_paras = []
        buf_words = 0

    for para in blocks:
        words = len(para.split())
        if buf_words and buf_words + words > chunk_words:
            _flush()
        buf_paras.append(para)
        buf_words += words
        if buf_words >= chunk_words:
            _flush()

    _flush()
    return entries
