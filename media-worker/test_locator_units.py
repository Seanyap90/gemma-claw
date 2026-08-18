#!/usr/bin/env python3
"""Pure-function regression tests for media-worker/locator.py (IV2-0-1,
CKO-SPEC.md §4.4's locator ladder). No network, model inference, or database
access -- run directly: python3 /app/test_locator_units.py
"""
import unittest

import locator


class ParseMmssTests(unittest.TestCase):
    """youtube_video / course_recording share the [mm:ss] grammar."""

    def test_bracketed(self):
        self.assertEqual(locator.parse("youtube_video", "[12:34]"), (12, 34))

    def test_unbracketed(self):
        self.assertEqual(locator.parse("youtube_video", "12:34"), (12, 34))

    def test_course_recording_is_an_alias(self):
        self.assertEqual(
            locator.parse("course_recording", "[12:34]"),
            locator.parse("youtube_video", "[12:34]"))

    def test_ac1_unbounded_minutes(self):
        # AC-1 (CKO-SPEC.md §6): a source exceeding 99 minutes must produce
        # non-null locators -- unbounded minute width, not capped at 2 digits.
        for mins in (9, 59, 99, 100, 120, 185):
            self.assertEqual(
                locator.parse("youtube_video", f"[{mins}:30]"), (mins, 30))

    def test_seconds_must_be_exactly_valid_range(self):
        self.assertIsNone(locator.parse("youtube_video", "[12:60]"))
        self.assertIsNone(locator.parse("youtube_video", "[12:99]"))
        self.assertIsNotNone(locator.parse("youtube_video", "[12:59]"))

    def test_seconds_any_digit_width_accepted_by_the_lenient_core(self):
        # Deliberately more lenient than server.py's parse_ts_seconds (which
        # requires exactly 2 digits at the HTTP boundary) -- see
        # parse_ts_seconds' own docstring for why that divergence is
        # intentional and not a bug.
        self.assertEqual(locator.parse("youtube_video", "12:5"), (12, 5))

    def test_malformed(self):
        self.assertIsNone(locator.parse("youtube_video", "not-a-timestamp"))
        self.assertIsNone(locator.parse("youtube_video", ""))
        self.assertIsNone(locator.parse("youtube_video", None))
        self.assertIsNone(locator.parse("youtube_video", "12"))
        self.assertIsNone(locator.parse("youtube_video", "12:34:56"))


class ParseArticleTests(unittest.TestCase):
    def test_section_and_paragraph(self):
        self.assertEqual(
            locator.parse("article", "§Introduction#2"), ("Introduction", 2))

    def test_section_only_defaults_paragraph_to_zero(self):
        self.assertEqual(locator.parse("article", "§Introduction"), ("Introduction", 0))

    def test_malformed(self):
        self.assertIsNone(locator.parse("article", "Introduction#2"))  # no §
        self.assertIsNone(locator.parse("article", ""))
        self.assertIsNone(locator.parse("article", None))


class ParsePdfBornTests(unittest.TestCase):
    def test_page_and_paragraph(self):
        self.assertEqual(locator.parse("pdf_born", "p17¶3"), (17, 3))

    def test_page_only_defaults_paragraph_to_zero(self):
        self.assertEqual(locator.parse("pdf_born", "p17"), (17, 0))

    def test_malformed(self):
        self.assertIsNone(locator.parse("pdf_born", "17¶3"))  # no leading p
        self.assertIsNone(locator.parse("pdf_born", ""))


class ParsePdfOcrTests(unittest.TestCase):
    def test_page_and_region(self):
        self.assertEqual(locator.parse("pdf_ocr", "p17#r04"), (17, "r04"))

    def test_requires_region(self):
        self.assertIsNone(locator.parse("pdf_ocr", "p17"))  # no region

    def test_malformed(self):
        self.assertIsNone(locator.parse("pdf_ocr", ""))


class ParseRepoTests(unittest.TestCase):
    def test_path_and_line_range(self):
        self.assertEqual(
            locator.parse("repo", "src/x.py#L10-L20"), ("src/x.py", 10, 20))

    def test_malformed(self):
        self.assertIsNone(locator.parse("repo", "src/x.py"))  # no line range
        self.assertIsNone(locator.parse("repo", ""))


class ParseUnknownSourceTypeTests(unittest.TestCase):
    def test_unknown_source_type_returns_none(self):
        self.assertIsNone(locator.parse("something_new", "whatever"))


class UsesMinuteWindowingTests(unittest.TestCase):
    def test_youtube_and_course_recording_true(self):
        self.assertTrue(locator.uses_minute_windowing("youtube_video"))
        self.assertTrue(locator.uses_minute_windowing("course_recording"))

    def test_others_false(self):
        for st in ("article", "pdf_born", "pdf_ocr", "repo", "unknown"):
            self.assertFalse(locator.uses_minute_windowing(st))


class SortKeyTests(unittest.TestCase):
    def test_orders_mmss_ascending(self):
        key = locator.sort_key("youtube_video")
        values = ["[02:00]", "[00:30]", "[01:15]"]
        self.assertEqual(
            sorted(values, key=key), ["[00:30]", "[01:15]", "[02:00]"])

    def test_unparseable_sorts_last(self):
        key = locator.sort_key("youtube_video")
        values = ["[01:00]", "not-a-timestamp", "[00:30]"]
        self.assertEqual(
            sorted(values, key=key), ["[00:30]", "[01:00]", "not-a-timestamp"])

    def test_ac1_100_plus_minutes_orders_correctly(self):
        key = locator.sort_key("youtube_video")
        values = ["[9:00]", "[100:00]", "[59:00]"]
        self.assertEqual(
            sorted(values, key=key), ["[9:00]", "[59:00]", "[100:00]"])

    def test_article_orders_by_section_then_paragraph(self):
        key = locator.sort_key("article")
        values = ["§Intro#2", "§Intro#1", "§Background#1"]
        self.assertEqual(
            sorted(values, key=key),
            ["§Background#1", "§Intro#1", "§Intro#2"])

    def test_repo_orders_by_path_then_line(self):
        key = locator.sort_key("repo")
        values = ["b.py#L1-L2", "a.py#L10-L20", "a.py#L1-L5"]
        self.assertEqual(
            sorted(values, key=key),
            ["a.py#L1-L5", "a.py#L10-L20", "b.py#L1-L2"])


class CompareTests(unittest.TestCase):
    def test_matches_sort_key_ordering(self):
        self.assertEqual(locator.compare("youtube_video", "[00:30]", "[01:00]"), -1)
        self.assertEqual(locator.compare("youtube_video", "[01:00]", "[00:30]"), 1)
        self.assertEqual(locator.compare("youtube_video", "[01:00]", "[01:00]"), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
