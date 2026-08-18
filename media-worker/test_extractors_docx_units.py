#!/usr/bin/env python3
"""Unit tests for media-worker/extractors/docx.py (IV2-3-1). No network and
no committed binary fixtures: DOCX files are built on the fly with
python-docx itself, mirroring test_extractors_pdf_born_units.py's approach.
Run directly:
    python3 /app/test_extractors_docx_units.py

Real-world verification (2026-08-18, one-off, not part of this automated
suite): built a doc with two H1 sections, a table, and a trailing
paragraph -- confirmed headings each land in their own chunk, paragraphs
between headings merge, a table never shares a chunk with its neighbors,
and paragraph indices run continuously across the whole document (there is
no per-page reset since DOCX carries no page concept -- see the module
docstring).
"""
import io
import unittest

import docx as pydocx

from extractors import docx as docx_extractor


def _build_docx(title=None, add=lambda doc: None):
    doc = pydocx.Document()
    if title:
        doc.core_properties.title = title
    add(doc)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


class ExtractTests(unittest.TestCase):
    def test_headings_paragraphs_and_table_in_order(self):
        def _add(doc):
            doc.add_heading("Introduction", level=1)
            doc.add_paragraph("This is the intro paragraph.")
            doc.add_heading("Details", level=1)
            doc.add_paragraph("First details paragraph.")
            doc.add_paragraph("Second details paragraph.")
            table = doc.add_table(rows=2, cols=2)
            table.cell(0, 0).text = "H1"
            table.cell(0, 1).text = "H2"
            table.cell(1, 0).text = "v1"
            table.cell(1, 1).text = "v2"
            doc.add_paragraph("Paragraph after the table.")

        result = docx_extractor.extract(_build_docx(add=_add))
        locators = [e["locator"] for e in result["entries"]]
        # Every heading starts its own chunk; the two "Details" paragraphs
        # merge (no heading between them); the table is its own chunk; the
        # trailing paragraph starts a fresh one straight after the table.
        self.assertEqual(locators,
                          ["p1¶0", "p1¶1", "p1¶2", "p1¶3", "p1¶4", "p1¶5"])
        texts = [e["text"] for e in result["entries"]]
        self.assertEqual(texts[0], "Introduction")
        self.assertEqual(texts[1], "This is the intro paragraph.")
        self.assertEqual(texts[2], "Details")
        self.assertIn("First details paragraph.", texts[3])
        self.assertIn("Second details paragraph.", texts[3])
        self.assertIn("H1 | H2", texts[4])
        self.assertIn("v1 | v2", texts[4])
        self.assertEqual(texts[5], "Paragraph after the table.")

    def test_title_from_core_properties(self):
        docx_bytes = _build_docx(title="My Doc Title",
                                  add=lambda doc: doc.add_paragraph("hi"))
        result = docx_extractor.extract(docx_bytes)
        self.assertEqual(result["title"], "My Doc Title")

    def test_no_title_when_blank(self):
        docx_bytes = _build_docx(add=lambda doc: doc.add_paragraph("hi"))
        result = docx_extractor.extract(docx_bytes)
        self.assertIsNone(result["title"])

    def test_chunk_words_cap_splits_across_paragraphs(self):
        def _add(doc):
            for i in range(5):
                doc.add_paragraph(f"paragraph number {i} with a few words")

        result = docx_extractor.extract(_build_docx(add=_add), chunk_words=15)
        # 5 paragraphs of 7 words each (35 words total) capped at 15/chunk
        # must split into more than one chunk; no single chunk may swallow
        # every paragraph.
        self.assertGreater(len(result["entries"]), 1)
        self.assertLess(len(result["entries"]), 5)

    def test_empty_document_raises(self):
        with self.assertRaises(docx_extractor.ExtractionError):
            docx_extractor.extract(_build_docx())

    def test_malformed_bytes_raise_extraction_error(self):
        with self.assertRaises(docx_extractor.ExtractionError):
            docx_extractor.extract(b"not a docx at all")

    def test_para_index_continuous_across_document(self):
        def _add(doc):
            doc.add_paragraph("alpha")
            doc.add_paragraph("beta")
            doc.add_paragraph("gamma")

        result = docx_extractor.extract(_build_docx(add=_add), chunk_words=1)
        locators = [e["locator"] for e in result["entries"]]
        self.assertEqual(locators, ["p1¶0", "p1¶1", "p1¶2"])


if __name__ == "__main__":
    unittest.main()
