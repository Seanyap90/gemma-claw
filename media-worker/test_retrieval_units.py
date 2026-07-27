#!/usr/bin/env python3
"""Pure-function regression tests for media-worker/server.py (CKO A2).

Importing server.py triggers its module-level side effects (SentenceTransformer
load, sqlite init against the production memory path), so this file must be run
where those succeed -- inside the media-worker container:
    docker exec media-worker python3 /app/test_retrieval_units.py
The test bodies themselves exercise only pure functions: no network, model
inference, or database access happens inside a test method.
"""
import os
import tempfile
import unittest

import server


class FirstTimestampTests(unittest.TestCase):
    def test_minutes_various(self):
        for mins in (9, 59, 99, 100, 120, 185):
            body = f"text [{mins}:30] more"
            self.assertEqual(server.first_timestamp(body), f"[{mins:02d}:30]")

    def test_missing(self):
        self.assertIsNone(server.first_timestamp("no timestamp here"))

    def test_malformed(self):
        self.assertIsNone(server.first_timestamp("[12:3] bad seconds width"))
        self.assertIsNone(server.first_timestamp("[ab:cd] not digits"))


class ParseTsSecondsTests(unittest.TestCase):
    def test_bracketed_various_minutes(self):
        for mins in (9, 59, 99, 100, 120, 185):
            self.assertEqual(server.parse_ts_seconds(f"[{mins}:30]"), mins * 60 + 30)

    def test_unbracketed_various_minutes(self):
        for mins in (9, 59, 99, 100, 120, 185):
            self.assertEqual(server.parse_ts_seconds(f"{mins}:30"), mins * 60 + 30)

    def test_missing(self):
        self.assertIsNone(server.parse_ts_seconds(""))
        self.assertIsNone(server.parse_ts_seconds(None))

    def test_malformed(self):
        self.assertIsNone(server.parse_ts_seconds("[12:99]"))  # seconds >= 60
        self.assertIsNone(server.parse_ts_seconds("not-a-timestamp"))
        self.assertIsNone(server.parse_ts_seconds("[12:3]"))  # seconds not 2 digits


class TsSecondsTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(server._ts_seconds("[01:30]"), 90)
        self.assertEqual(server._ts_seconds("[120:05]"), 120 * 60 + 5)

    def test_none(self):
        self.assertEqual(server._ts_seconds(None), 1 << 30)

    def test_unparseable_sorts_last(self):
        self.assertEqual(server._ts_seconds("not-a-timestamp"), 1 << 30)
        self.assertEqual(server._ts_seconds(""), 1 << 30)


class SourceIdOfTests(unittest.TestCase):
    def test_plain_chunk(self):
        self.assertEqual(server.source_id_of("/mem/entries/myvideo-001.md"), "myvideo")

    def test_visual_chunk(self):
        self.assertEqual(server.source_id_of("/mem/entries/myvideo-visual-002.md"), "myvideo")

    def test_source_id_with_hyphens_and_digits(self):
        # Documents actual behaviour of the non-greedy SRC_RE (it is not "fixed" here).
        self.assertEqual(
            server.source_id_of("/mem/entries/abc-123-video-045.md"), "abc-123-video")

    def test_ge_1000_chunk_filename(self):
        # Known-deferred limitation (CKO-BACKLOG "Known deferred items"): SRC_RE's
        # \d{3}\.md$ suffix cannot match a 4+-digit chunk index, so source_id_of
        # returns None for chunk_index >= 1000. This documents current behaviour;
        # it is NOT a fix (fixed when Phase F unblocks per the backlog).
        self.assertIsNone(server.source_id_of("/mem/entries/myvideo-1000.md"))
        self.assertIsNone(server.source_id_of("/mem/entries/myvideo-1005.md"))


class ContentTypeForTests(unittest.TestCase):
    def test_transcript(self):
        self.assertEqual(server.content_type_for("/mem/entries/myvideo-001.md"), "transcript")

    def test_visual(self):
        self.assertEqual(
            server.content_type_for("/mem/entries/myvideo-visual-002.md"), "visual")


class ParseMdTests(unittest.TestCase):
    def _write(self, content):
        fd, path = tempfile.mkstemp(suffix=".md")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        self.addCleanup(os.remove, path)
        return path

    def test_frontmatter_present(self):
        path = self._write("---\ntitle: Test Video\nsource_id: abc\n---\nBody text here.\n")
        fm, body = server.parse_md(path)
        self.assertEqual(fm["title"], "Test Video")
        self.assertEqual(fm["source_id"], "abc")
        self.assertEqual(body, "Body text here.\n")

    def test_frontmatter_absent(self):
        path = self._write("Just a body, no frontmatter.\n")
        fm, body = server.parse_md(path)
        self.assertEqual(fm, {})
        self.assertEqual(body, "Just a body, no frontmatter.\n")

    def test_quoted_value(self):
        path = self._write('---\ntitle: "Quoted Title"\n---\nBody\n')
        fm, _ = server.parse_md(path)
        self.assertEqual(fm["title"], "Quoted Title")

    def test_value_containing_colon(self):
        path = self._write("---\ntitle: Chapter 3: The Reckoning\n---\nBody\n")
        fm, _ = server.parse_md(path)
        # parse_md partitions on the first colon only, so the rest of the value
        # (including the embedded colon) is preserved verbatim.
        self.assertEqual(fm["title"], "Chapter 3: The Reckoning")


class RrfFuseTests(unittest.TestCase):
    def test_both_arms_populated(self):
        bm25 = [(1, 0.9), (2, 0.5)]
        vec = [(2, 0.8), (3, 0.4)]
        result = server.rrf_fuse(bm25, vec, k=60, top_n=5)
        # rowid 2 appears in both arms -> highest combined RRF score -> ranked first.
        self.assertEqual(result[0], 2)
        self.assertEqual(set(result), {1, 2, 3})

    def test_one_arm_empty(self):
        bm25 = [(1, 0.9), (2, 0.5)]
        result = server.rrf_fuse(bm25, [], k=60, top_n=5)
        self.assertEqual(result, [1, 2])

    def test_both_empty(self):
        self.assertEqual(server.rrf_fuse([], [], k=60, top_n=5), [])

    def test_ties(self):
        bm25 = [(1, 0.9)]
        vec = [(2, 0.9)]
        result = server.rrf_fuse(bm25, vec, k=60, top_n=5)
        # Both rowids get an identical 1/(k+1) RRF score; Python's sort is
        # stable so insertion order (bm25 arm first) is preserved on a tie.
        self.assertEqual(result, [1, 2])


if __name__ == "__main__":
    unittest.main(verbosity=2)
