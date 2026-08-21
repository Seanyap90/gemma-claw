"""IV2-X-1 (INGESTION-V2-BACKLOG.md) -- the DE2E fixture for source_type=
pdf_born. Hand-built, uncompressed single-page PDF (no pymupdf/reportlab
dependency needed on the host, matching requirements-test.txt's stated
policy of zero host-side deps beyond pytest/httpx) with two real,
independently-extractable paragraph blocks -- verified against the live
media-worker container's PyMuPDF (2026-08-19): 2 blocks, correct
/Title, well over extractors/pdf_born.py's EMPTY_TEXT_LAYER_CHARS_PER_PAGE
threshold.

Deterministic by construction (no timestamps, no random IDs), so
PDF_BYTES's sha1 -- and therefore SOURCE_ID (server.py's source_id_for,
"pdfb-" + sha1(content)[:16]) -- never changes across runs, giving the
same idempotent-fixture guarantee conftest.py's youtube fixtures get from
being committed files."""
import hashlib

_PARAGRAPHS = (
    "This is the first paragraph of the DE2E pdf_born fixture document. "
    "It exists to give PyMuPDF's text-layer extraction a real, "
    "deterministic paragraph of born-digital text to chunk and index.",
    "This is the second paragraph, distinct from the first, so the "
    "extractor's block-per-paragraph chunking has more than one entry "
    "to work with when this fixture is ingested through the pdf_born "
    "path end to end.",
)
TITLE = "DE2E Fixture PDF"


def _build_minimal_pdf(paragraphs, title):
    lines = []
    y = 750
    for para in paragraphs:
        esc = para.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        lines.append(f"BT /F1 12 Tf 72 {y} Td ({esc}) Tj ET")
        y -= 40
    content = "\n".join(lines).encode("latin-1")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n"
        + content + b"\nendstream",
        b"<< /Title (" + title.encode("latin-1") + b") >>",
    ]

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"

    xref_offset = len(out)
    n = len(objects) + 1
    out += f"xref\n0 {n}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += b"trailer\n"
    out += f"<< /Size {n} /Root 1 0 R /Info 6 0 R >>\n".encode()
    out += b"startxref\n"
    out += f"{xref_offset}\n".encode()
    out += b"%%EOF"
    return bytes(out)


PDF_BYTES = _build_minimal_pdf(_PARAGRAPHS, TITLE)
FILENAME = "de2e-fixture.pdf"
SOURCE_ID = "pdfb-" + hashlib.sha1(PDF_BYTES).hexdigest()[:16]
