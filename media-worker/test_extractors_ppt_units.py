#!/usr/bin/env python3
"""Unit tests for media-worker/extractors/ppt.py (IV2-3-1). No network and
no committed binary fixtures: PPTX files are built on the fly with
python-pptx itself, mirroring the pdf_born/docx sibling test suites. Run
directly:
    python3 /app/test_extractors_ppt_units.py

Real-world verification (2026-08-18, one-off, not part of this automated
suite): a 3-slide deck (title+body, title+two-bullet-body, and a blank
layout with no text frames) confirmed the blank slide is silently skipped
rather than producing an empty-text locator, and that title/body concatenate
in shape order within a slide.
"""
import io
import unittest

from pptx import Presentation

from extractors import ppt as ppt_extractor


def _build_pptx(title=None, add=lambda prs: None):
    prs = Presentation()
    if title:
        prs.core_properties.title = title
    add(prs)
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


class ExtractTests(unittest.TestCase):
    def test_slides_concatenate_shapes_and_skip_blank_slide(self):
        def _add(prs):
            layout = prs.slide_layouts[1]  # title + content
            slide1 = prs.slides.add_slide(layout)
            slide1.shapes.title.text = "Slide One Title"
            slide1.placeholders[1].text = "Body text for slide one."

            slide2 = prs.slides.add_slide(layout)
            slide2.shapes.title.text = "Slide Two Title"
            tf = slide2.placeholders[1].text_frame
            tf.text = "First bullet"
            tf.add_paragraph().text = "Second bullet"

            prs.slides.add_slide(prs.slide_layouts[6])  # blank, no text

        result = ppt_extractor.extract(_build_pptx(add=_add))
        locators = [e["locator"] for e in result["entries"]]
        # The blank third slide contributes no entry -- locators skip p3.
        self.assertEqual(locators, ["p1¶0", "p2¶0"])
        self.assertIn("Slide One Title", result["entries"][0]["text"])
        self.assertIn("Body text for slide one.", result["entries"][0]["text"])
        self.assertIn("First bullet", result["entries"][1]["text"])
        self.assertIn("Second bullet", result["entries"][1]["text"])

    def test_title_from_core_properties(self):
        def _add(prs):
            slide = prs.slides.add_slide(prs.slide_layouts[1])
            slide.shapes.title.text = "Hi"

        result = ppt_extractor.extract(_build_pptx(title="My Deck", add=_add))
        self.assertEqual(result["title"], "My Deck")

    def test_no_title_when_blank(self):
        def _add(prs):
            slide = prs.slides.add_slide(prs.slide_layouts[1])
            slide.shapes.title.text = "Hi"

        result = ppt_extractor.extract(_build_pptx(add=_add))
        self.assertIsNone(result["title"])

    def test_all_slides_blank_raises(self):
        def _add(prs):
            prs.slides.add_slide(prs.slide_layouts[6])

        with self.assertRaises(ppt_extractor.ExtractionError):
            ppt_extractor.extract(_build_pptx(add=_add))

    def test_no_slides_raises(self):
        with self.assertRaises(ppt_extractor.ExtractionError):
            ppt_extractor.extract(_build_pptx())

    def test_malformed_bytes_raise_extraction_error(self):
        with self.assertRaises(ppt_extractor.ExtractionError):
            ppt_extractor.extract(b"not a pptx at all")


if __name__ == "__main__":
    unittest.main()
