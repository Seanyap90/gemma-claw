"""IV2-3-1 (INGESTION-V2-BACKLOG.md, INGESTION-V2-SPEC.md §4.2): PPTX
extractor.

python-pptx, one chunk per slide (spec's explicit rule -- unlike the
paragraph-bounded pdf_born/docx siblings, a slide's whole text is always
one locator's content, with no INGEST_CHUNK_WORDS cap): every text-frame's
paragraphs are concatenated in shape order, which is the slide's own
z-order/reading order as pptx exposes it -- no cross-slide reflow. Locator
= `p<slide>¶0` (locator.py's `_PDF_BORN_RE`; para is always 0 since a slide
never splits into more than one chunk).
"""


class ExtractionError(Exception):
    """No usable content could be extracted from the given PPTX bytes."""


def extract(pptx_bytes):
    """Returns {"title": str | None, "entries": [{"locator": str, "text":
    str}, ...]} in slide order. Raises ExtractionError if the file can't be
    opened or every slide is empty of text."""
    import io

    from pptx import Presentation  # python-pptx; imported lazily, mirrors
                                    # extractors/article.py's deferred import

    try:
        prs = Presentation(io.BytesIO(pptx_bytes))
    except Exception as exc:  # noqa: BLE001 -- any open failure is fatal here
        raise ExtractionError(f"could not open PPTX: {exc}") from exc

    title = None
    core_title = (prs.core_properties.title or "").strip()
    if core_title:
        title = core_title

    entries = []
    for slide_num, slide in enumerate(prs.slides, start=1):
        lines = []
        for shape in slide.shapes:
            if not shape.has_text_frame:
                continue
            for para in shape.text_frame.paragraphs:
                text = "".join(run.text for run in para.runs).strip()
                if text:
                    lines.append(text)
        slide_text = "\n".join(lines).strip()
        if slide_text:
            entries.append({"locator": f"p{slide_num}¶0", "text": slide_text})

    if not entries:
        raise ExtractionError("no non-empty slides found in PPTX")

    return {"title": title, "entries": entries}
