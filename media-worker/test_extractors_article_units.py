#!/usr/bin/env python3
"""Unit tests for media-worker/extractors/article.py (IV2-2-2). No network:
_chunk_markdown is exercised directly with synthetic markdown; extract()'s
own tests mock trafilatura.extract. Run directly:
    python3 /app/test_extractors_article_units.py

Real-world verification (2026-08-17, one-off, not part of this automated
suite -- matches fetchers/article.py's own "no network in tests"
discipline): trafilatura.extract tested against three real fetched pages
(kubernetes.io/docs, a blog post, elastic.co/docs) confirmed headings,
tables, and fenced code all survive extraction, and that a real page can
have a single H1 with zero H2/H3 across 50KB -- the finding that drove this
module's word-bounded (not heading-bounded) chunking design.
"""
import unittest
from unittest import mock

from extractors import article


class ChunkMarkdownTests(unittest.TestCase):
    def test_single_short_section(self):
        md = "# Title\n\nSome short body text."
        entries = article._chunk_markdown(md)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["locator"], "§Title#0")
        self.assertIn("Some short body text.", entries[0]["text"])

    def test_preamble_before_first_heading_uses_document_fallback(self):
        md = "Some preamble with no heading yet.\n\n# Title\n\nBody."
        entries = article._chunk_markdown(md)
        self.assertEqual(entries[0]["locator"], "§document#0")
        self.assertEqual(entries[1]["locator"], "§Title#0")

    def test_multiple_sections_each_reset_paragraph_index(self):
        md = "# First\n\nbody one\n\n# Second\n\nbody two"
        entries = article._chunk_markdown(md)
        locators = [e["locator"] for e in entries]
        self.assertEqual(locators, ["§First#0", "§Second#0"])

    def test_h2_and_h3_both_start_new_sections(self):
        md = "## Section A\n\ntext a\n\n### Subsection B\n\ntext b"
        entries = article._chunk_markdown(md)
        locators = [e["locator"] for e in entries]
        self.assertEqual(locators, ["§Section A#0", "§Subsection B#0"])

    def test_long_section_with_no_headings_word_bounds_into_multiple_chunks(self):
        # The real-world finding this design exists for (verified against
        # an actual 50KB elastic.co/docs page, 2026-08-17): a page with ONE
        # H1 and no H2/H3 at all -- must never collapse into one giant
        # chunk. Paragraphs are separated by blank lines, matching real
        # trafilatura markdown output (a single unbroken multi-thousand-word
        # line does not occur in practice; this is what makes the
        # per-line word accumulation actually subdivide the content).
        paragraphs = ["word " * 40 for _ in range(25)]  # 25 paragraphs, 40 words each = 1000 words
        md = "# Title\n\n" + "\n\n".join(paragraphs)
        entries = article._chunk_markdown(md, chunk_words=200)
        self.assertGreater(len(entries), 1)
        for e in entries:
            self.assertTrue(e["locator"].startswith("§Title#"))
        # paragraph index increments within the one section
        indices = [int(e["locator"].split("#")[1]) for e in entries]
        self.assertEqual(indices, list(range(len(entries))))

    def test_single_paragraph_exceeding_cap_becomes_one_oversized_chunk(self):
        # The genuine, benign edge case: ONE paragraph alone longer than the
        # cap lands entirely in one chunk (checked at line granularity, not
        # sub-word) -- matches server.py's _chunk_stream's own established
        # convention (same per-line cap check, same tolerance).
        one_giant_line = "word " * 1000
        md = f"# Title\n\n{one_giant_line}"
        entries = article._chunk_markdown(md, chunk_words=200)
        self.assertEqual(len(entries), 1)
        self.assertEqual(len(entries[0]["text"].split()), 1000)

    def test_chunk_never_straddles_a_heading_boundary(self):
        # A short amount of text before a heading must flush immediately,
        # even though it hasn't hit the word cap -- content from two
        # sections must never share one chunk.
        md = "# A\n\nfirst section body\n\n# B\n\nsecond section body"
        entries = article._chunk_markdown(md, chunk_words=200)
        self.assertEqual(len(entries), 2)
        self.assertIn("first section body", entries[0]["text"])
        self.assertNotIn("second section body", entries[0]["text"])
        self.assertIn("second section body", entries[1]["text"])
        self.assertNotIn("first section body", entries[1]["text"])

    def test_heading_lines_excluded_from_body_text(self):
        md = "# Title\n\nbody text only"
        entries = article._chunk_markdown(md)
        self.assertNotIn("#", entries[0]["text"])

    def test_empty_section_between_two_headings_produces_no_entry(self):
        md = "# A\n\n# B\n\nbody"
        entries = article._chunk_markdown(md)
        locators = [e["locator"] for e in entries]
        self.assertEqual(locators, ["§B#0"])  # section A's empty body dropped

    def test_empty_markdown_produces_no_entries(self):
        self.assertEqual(article._chunk_markdown(""), [])

    def test_whitespace_only_markdown_produces_no_entries(self):
        self.assertEqual(article._chunk_markdown("   \n\n   "), [])

    def test_table_and_code_content_preserved_verbatim(self):
        md = ("# Title\n\n"
              "```python\nprint('hi')\n```\n\n"
              "| a | b |\n|---|---|\n| 1 | 2 |")
        entries = article._chunk_markdown(md)
        combined = "\n".join(e["text"] for e in entries)
        self.assertIn("print('hi')", combined)
        self.assertIn("| a | b |", combined)


class ExtractTests(unittest.TestCase):
    def test_extract_delegates_to_trafilatura_and_chunks_result(self):
        with mock.patch("trafilatura.extract",
                        return_value="# Title\n\nsome body text"), \
             mock.patch("trafilatura.extract_metadata", return_value=None):
            result = article.extract("<html>whatever</html>")
        entries = result["entries"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["locator"], "§Title#0")

    def test_extract_returns_title_from_metadata(self):
        meta = mock.Mock(title="A Real Title")
        with mock.patch("trafilatura.extract",
                        return_value="# Title\n\nbody"), \
             mock.patch("trafilatura.extract_metadata", return_value=meta):
            result = article.extract("<html>whatever</html>")
        self.assertEqual(result["title"], "A Real Title")

    def test_extract_title_none_when_metadata_missing(self):
        with mock.patch("trafilatura.extract",
                        return_value="# Title\n\nbody"), \
             mock.patch("trafilatura.extract_metadata", return_value=None):
            result = article.extract("<html>whatever</html>")
        self.assertIsNone(result["title"])

    def test_extract_title_none_when_metadata_raises(self):
        with mock.patch("trafilatura.extract",
                        return_value="# Title\n\nbody"), \
             mock.patch("trafilatura.extract_metadata",
                       side_effect=RuntimeError("boom")):
            result = article.extract("<html>whatever</html>")
        self.assertIsNone(result["title"])
        self.assertEqual(len(result["entries"]), 1)  # extraction still succeeds

    def test_extract_raises_when_trafilatura_returns_none(self):
        with mock.patch("trafilatura.extract", return_value=None):
            with self.assertRaises(article.ExtractionError):
                article.extract("<html>whatever</html>")

    def test_extract_raises_when_trafilatura_returns_empty_string(self):
        with mock.patch("trafilatura.extract", return_value=""):
            with self.assertRaises(article.ExtractionError):
                article.extract("<html>whatever</html>")

    def test_extract_raises_when_trafilatura_returns_whitespace_only(self):
        with mock.patch("trafilatura.extract", return_value="   \n  "):
            with self.assertRaises(article.ExtractionError):
                article.extract("<html>whatever</html>")


if __name__ == "__main__":
    unittest.main(verbosity=2)
