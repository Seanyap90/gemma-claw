#!/usr/bin/env python3
"""Unit tests for media-worker/extractors/pdf_born.py (IV2-3-1). No network
and no committed binary fixtures: PDFs are built on the fly with pymupdf
itself (the same library extract() reads with), mirroring
test_extractors_article_units.py's "exercise the pure function directly"
discipline and note-formation.spec.ts's buildMinimalPdf() pattern for
avoiding binary fixtures in git. Run directly:
    python3 /app/test_extractors_pdf_born_units.py

Real-world verification (2026-08-18, one-off, not part of this automated
suite): page.get_text("text") was confirmed to never emit a blank line
between paragraphs regardless of source vertical gap -- the finding that
drove _chunk_page to consume page.get_text("blocks") instead, which does
give real per-paragraph boundaries.
"""
import unittest

import pymupdf

from extractors import pdf_born

# Long enough to individually clear EMPTY_TEXT_LAYER_CHARS_PER_PAGE (100
# chars) so tests aren't accidentally exercising the empty-layer path.
PARA_A = ("This is the first paragraph of a realistic page of text, long "
          "enough on its own to clear the born-digital text-layer threshold.")
PARA_B = ("This is a second paragraph on the same page, continuing the "
          "thought and adding enough words to be interesting for chunking.")
PARA_C = ("Page two starts here with its own single paragraph of body "
          "text, again long enough to clear the per-page character floor.")


def _build_pdf(pages, title=None):
    """pages: list[list[str]] -- one sub-list of paragraph strings per page.
    Each paragraph becomes its own textbox (and therefore its own block,
    per the get_text("blocks") verification above)."""
    doc = pymupdf.open()
    for paras in pages:
        page = doc.new_page()
        y = 72
        for para in paras:
            page.insert_textbox(pymupdf.Rect(72, y, 500, y + 200), para)
            y += 250
    if title:
        doc.set_metadata({"title": title})
    b = doc.tobytes()
    doc.close()
    return b


class ExtractTests(unittest.TestCase):
    def test_two_pages_two_paragraphs_locators_and_order(self):
        # pymupdf's textbox line-wraps within the box, inserting its own
        # internal '\n's at wrap points -- normalize whitespace before
        # comparing, since exact newline placement isn't this extractor's
        # concern (get_text("blocks") already made the paragraph boundary).
        pdf_bytes = _build_pdf([[PARA_A, PARA_B], [PARA_C]])
        result = pdf_born.extract(pdf_bytes)
        locators = [e["locator"] for e in result["entries"]]
        self.assertEqual(locators, ["p1¶0", "p2¶0"])
        page1_text = " ".join(result["entries"][0]["text"].split())
        self.assertIn(" ".join(PARA_A.split()), page1_text)
        self.assertIn(" ".join(PARA_B.split()), page1_text)
        self.assertEqual(" ".join(result["entries"][1]["text"].split()),
                          " ".join(PARA_C.split()))

    def test_title_from_metadata(self):
        pdf_bytes = _build_pdf([[PARA_A]], title="My Test PDF")
        result = pdf_born.extract(pdf_bytes)
        self.assertEqual(result["title"], "My Test PDF")

    def test_no_title_when_metadata_blank(self):
        pdf_bytes = _build_pdf([[PARA_A]])
        result = pdf_born.extract(pdf_bytes)
        self.assertIsNone(result["title"])

    def test_empty_text_layer_raises(self):
        blank_pdf = _build_pdf([[], []])
        with self.assertRaises(pdf_born.EmptyTextLayerError):
            pdf_born.extract(blank_pdf)

    def test_malformed_bytes_raise_extraction_error(self):
        with self.assertRaises(pdf_born.ExtractionError):
            pdf_born.extract(b"not a real pdf at all")

    def test_empty_text_layer_is_extraction_error_subclass(self):
        self.assertTrue(issubclass(pdf_born.EmptyTextLayerError,
                                    pdf_born.ExtractionError))


class ChunkPageTests(unittest.TestCase):
    """Exercises the block-merging boundary logic directly with synthetic
    block lists, avoiding pymupdf textbox-rendering fragility for word-count
    edge cases (real page.insert_textbox silently drops overflow text when a
    rect is too small, which makes rendering exact word counts unreliable)."""

    def test_merges_small_blocks_into_one_chunk(self):
        entries = pdf_born._chunk_page(1, ["one two three", "four five six"],
                                        chunk_words=200)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["locator"], "p1¶0")
        self.assertEqual(entries[0]["text"], "one two three\n\nfour five six")

    def test_splits_when_cap_exceeded(self):
        block_a = " ".join(f"a{i}" for i in range(150))
        block_b = " ".join(f"b{i}" for i in range(150))
        entries = pdf_born._chunk_page(3, [block_a, block_b], chunk_words=200)
        locators = [e["locator"] for e in entries]
        self.assertEqual(locators, ["p3¶0", "p3¶1"])
        self.assertEqual(entries[0]["text"], block_a)
        self.assertEqual(entries[1]["text"], block_b)

    def test_oversized_single_block_kept_whole(self):
        block = " ".join(f"w{i}" for i in range(500))
        entries = pdf_born._chunk_page(1, [block], chunk_words=200)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["text"], block)

    def test_empty_blocks_produce_no_entries(self):
        self.assertEqual(pdf_born._chunk_page(1, [], chunk_words=200), [])

    def test_paragraph_index_resets_per_page_call(self):
        entries = pdf_born._chunk_page(5, ["x"] * 1, chunk_words=1)
        self.assertEqual(entries[0]["locator"], "p5¶0")


if __name__ == "__main__":
    unittest.main()
