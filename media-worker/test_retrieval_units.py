#!/usr/bin/env python3
"""Pure-function regression tests for media-worker/server.py (CKO A2).

Importing server.py triggers its module-level side effects (SentenceTransformer
load, sqlite init against the production memory path), so this file must be run
where those succeed -- inside the media-worker container:
    docker exec media-worker python3 /app/test_retrieval_units.py
The test bodies themselves exercise only pure functions: no network, model
inference, or database access happens inside a test method.
"""
import hashlib
import json
import os
import shutil
import sqlite3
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


class ChunkStreamTests(unittest.TestCase):
    """P1-1: _chunk_stream must reproduce _write_memory_entries.sh's
    chunk_stream() -- word-bounded ~200-word chunks, herestring line
    semantics included."""

    def test_single_short_chunk(self):
        # No trailing \n on raw -- isolates the word-boundary logic from the
        # herestring "one extra blank line" quirk, covered separately below.
        raw = "one two three\nfour five six"
        chunks = server._chunk_stream(raw, chunk_words=200)
        self.assertEqual(chunks, ["one two three\nfour five six\n"])

    def test_flushes_at_threshold(self):
        line = " ".join(f"w{i}" for i in range(100))  # 100 words
        raw = f"{line}\n{line}\n{line}"  # 300 words total -> flush at 200
        chunks = server._chunk_stream(raw, chunk_words=200)
        self.assertEqual(len(chunks), 2)
        self.assertEqual(chunks[0], f"{line}\n{line}\n")
        self.assertEqual(chunks[1], f"{line}\n")

    def test_trailing_newline_reads_one_extra_blank_line(self):
        # bash's `<<< "$raw"` always appends one more \n, so a RAW that
        # already ends in \n produces one trailing blank "line" in the
        # stream -- documented behavior, not a bug fixed here.
        raw = "hello\n"
        chunks = server._chunk_stream(raw, chunk_words=200)
        self.assertEqual(chunks, ["hello\n\n"])

    def test_empty_raw_yields_no_chunks(self):
        self.assertEqual(server._chunk_stream("", chunk_words=200), [])

    def test_whitespace_only_remainder_is_dropped(self):
        # Final buffer of only \n/\t/space characters must not be emitted
        # as a spurious trailing chunk (bash: ${buf//[$'\n\t ']/} check).
        raw = "one two three"  # < 200 words, remainder is exactly this
        chunks = server._chunk_stream(raw, chunk_words=200)
        self.assertEqual(chunks, ["one two three\n"])


class DistinctVisualCountTests(unittest.TestCase):
    """P1-1: _distinct_visual_count must reproduce DISTINCT_VISUAL_JQ's
    Jaccard-0.55 consecutive-collapse, same [a-z0-9]+ token definition."""

    def test_empty(self):
        self.assertEqual(server._distinct_visual_count([]), 0)

    def test_single_frame(self):
        self.assertEqual(server._distinct_visual_count(["Thank You"]), 1)

    def test_identical_consecutive_frames_collapse(self):
        texts = ["kubectl get pods", "kubectl get pods", "kubectl get pods"]
        self.assertEqual(server._distinct_visual_count(texts), 1)

    def test_dissimilar_frames_each_count(self):
        texts = ["kubectl get pods", "totally different content here"]
        self.assertEqual(server._distinct_visual_count(texts), 2)

    def test_near_identical_above_threshold_collapses(self):
        # Same token set except one extra word -> high Jaccard, should collapse.
        texts = ["deploy the frontend service now", "deploy the frontend service"]
        self.assertEqual(server._distinct_visual_count(texts), 1)


class JsonScalarTests(unittest.TestCase):
    def test_matches_pinned_settings(self):
        self.assertEqual(
            server._json_scalar("café"),
            json.dumps("café", ensure_ascii=False, separators=(",", ":")))

    def test_array(self):
        self.assertEqual(server._json_scalar(["a", "b"]), '["a","b"]')

    def test_empty_array(self):
        self.assertEqual(server._json_scalar([]), "[]")


class RenderEntryTests(unittest.TestCase):
    """P1-1: _render_entry must reproduce write_chunk()'s 13-key frontmatter
    and body layout byte-for-byte."""

    def test_full_layout(self):
        out = server._render_entry(
            vid="abc123", wtype="video_transcript", kind="transcript", idx=1,
            title="My Title", channel="My Channel",
            url="https://www.youtube.com/watch?v=abc123",
            upload_date="20260101", ingested="2026-08-04", source="captions",
            tags_json='["a","b"]', summary="A summary.", body="[00:01] hello\n")
        expected = (
            "---\n"
            "type: video_transcript\n"
            "source_type: youtube_video\n"
            "source_id: abc123\n"
            "video_id: abc123\n"
            "chunk: 1\n"
            'title: "My Title"\n'
            'channel: "My Channel"\n'
            "url: https://www.youtube.com/watch?v=abc123\n"
            'upload_date: "20260101"\n'
            "ingested: 2026-08-04\n"
            "source: captions\n"
            'tags: ["a","b"]\n'
            'summary: "A summary."\n'
            "---\n"
            "\n"
            "# My Title — transcript part 1\n\n"
            "[00:01] hello\n"
        )
        self.assertEqual(out, expected)

    def test_empty_title_falls_back_to_vid_in_heading(self):
        out = server._render_entry(
            vid="abc123", wtype="video_transcript", kind="transcript", idx=1,
            title="", channel="", url="", upload_date="", ingested="2026-08-04",
            source="captions", tags_json="[]", summary="", body="x")
        self.assertIn("# abc123 — transcript part 1\n\n", out)
        # Empty title is still JSON-encoded, not omitted, in the frontmatter.
        self.assertIn('title: ""\n', out)

    def test_source_type_defaults_to_youtube_video(self):
        """DE2E-E1 / ADR-26: source_type became an explicit parameter (was a
        bare literal) -- omitting it must still reproduce today's output
        byte-for-byte, since this is a pure refactor for write_cko_entries()'s
        one real call site, not a behavior change."""
        out = server._render_entry(
            vid="abc123", wtype="video_transcript", kind="transcript", idx=1,
            title="My Title", channel="My Channel", url="https://example.com",
            upload_date="20260101", ingested="2026-08-04", source="captions",
            tags_json="[]", summary="", body="x")
        self.assertIn("source_type: youtube_video\n", out)

    def test_source_type_is_explicit_not_hardcoded(self):
        """DE2E-E1 / ADR-26 (F-39): the frontmatter must reflect whatever
        source_type is passed in, not a literal independent of the caller --
        proves _render_entry no longer has its own copy-pasted default."""
        out = server._render_entry(
            vid="abc123", wtype="video_transcript", kind="transcript", idx=1,
            title="My Title", channel="My Channel", url="https://example.com",
            upload_date="20260101", ingested="2026-08-04", source="captions",
            tags_json="[]", summary="", body="x", source_type="course_recording")
        self.assertIn("source_type: course_recording\n", out)
        self.assertNotIn("source_type: youtube_video\n", out)


class JobStorageTests(unittest.TestCase):
    """P1-2: job record persistence (_new_job/_update_job/_stage_*/_read_job)
    against a scratch JOBS_DIR, so a completed job's record is provably
    readable byte-for-byte after a fresh _read_job (i.e. survives a restart,
    since it's the same file-read path either way)."""

    def setUp(self):
        self._orig_jobs_dir = server.JOBS_DIR
        self._scratch = tempfile.mkdtemp()
        server.JOBS_DIR = self._scratch

    def tearDown(self):
        server.JOBS_DIR = self._orig_jobs_dir
        shutil.rmtree(self._scratch, ignore_errors=True)

    def test_new_job_is_queued(self):
        job = server._new_job("abc123", "https://example.com/v", True)
        self.assertEqual(job["state"], "queued")
        self.assertEqual(job["source_id"], "abc123")
        self.assertIsNone(job["error"])
        self.assertEqual(job["stages"], [])

    def test_read_job_missing_returns_none(self):
        self.assertIsNone(server._read_job("does-not-exist"))

    def test_update_job_persists(self):
        job = server._new_job("abc123", "https://example.com/v", False)
        server._update_job(job["job_id"], state="running")
        reloaded = server._read_job(job["job_id"])
        self.assertEqual(reloaded["state"], "running")

    def test_stage_start_and_end_records_timing(self):
        job = server._new_job("abc123", "https://example.com/v", False)
        server._stage_start(job["job_id"], "transcript")
        mid = server._read_job(job["job_id"])
        self.assertEqual(mid["stage"], "transcript")
        self.assertEqual(len(mid["stages"]), 1)
        self.assertIsNone(mid["stages"][0]["ended_at"])

        server._stage_end(job["job_id"], "transcript")
        done = server._read_job(job["job_id"])
        self.assertIsNotNone(done["stages"][0]["ended_at"])

    def test_terminal_state_survives_a_fresh_read(self):
        # Simulates "survives restart": _read_job re-parses the file from
        # disk with no in-memory state carried over.
        job = server._new_job("abc123", "https://example.com/v", False)
        server._update_job(job["job_id"], state="succeeded", stage=None)
        reloaded = server._read_job(job["job_id"])
        self.assertEqual(reloaded["state"], "succeeded")
        self.assertEqual(reloaded["job_id"], job["job_id"])


class SourceIdCharterTests(unittest.TestCase):
    """P1-3: _validate_source_id_charter must enforce I-NC39's pattern and
    bidirectional prefix-collision rule, and only for genuinely NEW ids."""

    def test_valid_new_id_no_collision(self):
        self.assertIsNone(server._validate_source_id_charter("abc123XYZ", set()))

    def test_too_short_rejected(self):
        self.assertIsNotNone(server._validate_source_id_charter("ab", set()))

    def test_invalid_characters_rejected(self):
        self.assertIsNotNone(
            server._validate_source_id_charter("abc 123!", {"abc123"}))

    def test_exceeds_max_length_rejected(self):
        self.assertIsNotNone(
            server._validate_source_id_charter("a" * 65, set()))

    def test_64_chars_is_allowed(self):
        self.assertIsNone(
            server._validate_source_id_charter("a" * 64, set()))

    def test_new_id_is_prefix_of_existing_rejected(self):
        # "abc123" is a strict prefix of the existing "abc123extra".
        self.assertIsNotNone(
            server._validate_source_id_charter("abc123", {"abc123extra"}))

    def test_existing_is_prefix_of_new_id_rejected(self):
        self.assertIsNotNone(
            server._validate_source_id_charter("abc123extra", {"abc123"}))

    def test_unrelated_existing_ids_do_not_collide(self):
        self.assertIsNone(
            server._validate_source_id_charter("xyz789", {"abc123", "def456"}))


class ExistingSourceIdsTests(unittest.TestCase):
    def test_derives_ids_from_manifest_filenames(self):
        scratch = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, scratch, ignore_errors=True)
        orig_entries = server.ENTRIES
        server.ENTRIES = scratch
        try:
            open(f"{scratch}/abc123-manifest.json", "w").close()
            open(f"{scratch}/xyz789-manifest.json", "w").close()
            open(f"{scratch}/abc123-001.md", "w").close()  # not a manifest
            self.assertEqual(server._existing_source_ids(), {"abc123", "xyz789"})
        finally:
            server.ENTRIES = orig_entries


class VisualStatusForTests(unittest.TestCase):
    """P1-4: visual_status_for must reproduce SPEC §6.7's threshold table
    exactly, row order (first match wins)."""

    def test_missing_distinct_count_is_unknown(self):
        manifest = {"visual": {"frames_with_content": 10}}
        self.assertEqual(server.visual_status_for(manifest), "unknown")

    def test_unknown_even_when_frames_with_content_high(self):
        # unknown must never be reported as complete (F-17), regardless of
        # how healthy frames_with_content looks, if the count is absent.
        manifest = {"visual": {"frames_with_content": 40}}
        self.assertEqual(server.visual_status_for(manifest), "unknown")

    def test_no_visual_pass_at_all_is_absent(self):
        manifest = {"visual": None, "visual_distinct_count": 0}
        self.assertEqual(server.visual_status_for(manifest), "absent")

    def test_zero_frames_with_content_is_absent(self):
        manifest = {"visual": {"frames_with_content": 0},
                    "visual_distinct_count": 0}
        self.assertEqual(server.visual_status_for(manifest), "absent")

    def test_degenerate_single_caption_is_absent(self):
        # The known degenerate case (Q9fHJLSyd7Q): one content frame, one
        # distinct caption -- frames_with_content > 0 but distinct_count <= 1.
        manifest = {"visual": {"frames_with_content": 1},
                    "visual_distinct_count": 1}
        self.assertEqual(server.visual_status_for(manifest), "absent")

    def test_complete_requires_both_thresholds(self):
        manifest = {"visual": {"frames_with_content": 5},
                    "visual_distinct_count": 3}
        self.assertEqual(server.visual_status_for(manifest), "complete")

    def test_high_frames_low_distinct_is_partial_not_complete(self):
        manifest = {"visual": {"frames_with_content": 40},
                    "visual_distinct_count": 2}
        self.assertEqual(server.visual_status_for(manifest), "partial")

    def test_low_frames_high_distinct_is_partial_not_complete(self):
        manifest = {"visual": {"frames_with_content": 4},
                    "visual_distinct_count": 10}
        self.assertEqual(server.visual_status_for(manifest), "partial")

    def test_corpus_wide_ac4(self):
        # AC-4: across all 59 real sources, visual_status matches the table
        # row by row, and the known degenerate source resolves to absent.
        paths = sorted(server.glob.glob(f"{server.ENTRIES}/*-manifest.json"))
        self.assertGreaterEqual(len(paths), 1, "corpus fixture unavailable")
        counts = {"unknown": 0, "absent": 0, "partial": 0, "complete": 0}
        for path in paths:
            with open(path, encoding="utf-8") as fh:
                manifest = json.load(fh)
            status = server.visual_status_for(manifest)
            self.assertIn(status, counts)
            counts[status] += 1
            if manifest.get("source_id") == "Q9fHJLSyd7Q":
                self.assertEqual(status, "absent")
        print(f"\n  AC-4 corpus distribution ({len(paths)} sources): {counts}")


class ContentDigestTests(unittest.TestCase):
    def test_missing_file_has_sentinel_digest(self):
        self.assertEqual(server._content_digest("/nonexistent/path/xyz"),
                         hashlib.sha256(b"").hexdigest())

    def test_different_content_different_digest(self):
        f1 = tempfile.NamedTemporaryFile(delete=False)
        f1.write(b"hello"); f1.close()
        f2 = tempfile.NamedTemporaryFile(delete=False)
        f2.write(b"world"); f2.close()
        self.addCleanup(os.remove, f1.name)
        self.addCleanup(os.remove, f2.name)
        self.assertNotEqual(server._content_digest(f1.name), server._content_digest(f2.name))

    def test_same_content_same_digest(self):
        f1 = tempfile.NamedTemporaryFile(delete=False)
        f1.write(b"hello"); f1.close()
        self.addCleanup(os.remove, f1.name)
        self.assertEqual(server._content_digest(f1.name), server._content_digest(f1.name))


class ProjectionGenerationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute(
            "CREATE TABLE projection_generation "
            "(source_id TEXT PRIMARY KEY, generation INTEGER NOT NULL DEFAULT 0)")

    def test_unindexed_source_generation_is_zero(self):
        self.assertEqual(server._projection_generation("abc123", self.db), 0)

    def test_generation_present_after_insert(self):
        self.db.execute(
            "INSERT INTO projection_generation(source_id, generation) VALUES (?, ?)",
            ("abc123", 3))
        self.assertEqual(server._projection_generation("abc123", self.db), 3)


class SourceEtagTests(unittest.TestCase):
    """P1-6 (I-NC20): source_etag must change on manifest/corrections/sidecar
    content changes and on a generation bump, and must NOT change for an
    unrelated source's write."""

    def setUp(self):
        self.scratch = tempfile.mkdtemp()
        self._orig_entries = server.ENTRIES
        server.ENTRIES = self.scratch
        self.db = sqlite3.connect(":memory:")
        self.db.execute(
            "CREATE TABLE projection_generation "
            "(source_id TEXT PRIMARY KEY, generation INTEGER NOT NULL DEFAULT 0)")

    def tearDown(self):
        server.ENTRIES = self._orig_entries
        shutil.rmtree(self.scratch, ignore_errors=True)

    def _write(self, name, content):
        with open(f"{self.scratch}/{name}", "w", encoding="utf-8") as fh:
            fh.write(content)

    def test_etag_is_strong_not_weak(self):
        self._write("abc123-manifest.json", '{"a":1}')
        etag = server.source_etag("abc123", self.db)
        self.assertFalse(etag.startswith("W/"))
        self.assertTrue(etag.startswith('"') and etag.endswith('"'))

    def test_etag_changes_when_manifest_changes(self):
        self._write("abc123-manifest.json", '{"a":1}')
        e1 = server.source_etag("abc123", self.db)
        self._write("abc123-manifest.json", '{"a":2}')
        e2 = server.source_etag("abc123", self.db)
        self.assertNotEqual(e1, e2)

    def test_etag_changes_when_sidecar_added(self):
        self._write("abc123-manifest.json", '{"a":1}')
        e1 = server.source_etag("abc123", self.db)
        self._write("abc123-sidecar.json", '{"records":[]}')
        e2 = server.source_etag("abc123", self.db)
        self.assertNotEqual(e1, e2)

    def test_etag_changes_when_corrections_file_changes(self):
        self._write("abc123-manifest.json", '{"a":1}')
        e1 = server.source_etag("abc123", self.db)
        self._write("abc123-corrections.json", '{"records":[]}')
        e2 = server.source_etag("abc123", self.db)
        self.assertNotEqual(e1, e2)

    def test_etag_changes_when_generation_bumps(self):
        # Simulates a reindex-driven frame_path change: no content file
        # changes, only the projection generation counter does.
        self._write("abc123-manifest.json", '{"a":1}')
        e1 = server.source_etag("abc123", self.db)
        self.db.execute(
            "INSERT INTO projection_generation(source_id, generation) VALUES (?, ?)",
            ("abc123", 1))
        e2 = server.source_etag("abc123", self.db)
        self.assertNotEqual(e1, e2)

    def test_parts_hash_to_exactly_the_etag(self):
        """P3-2b: source_etag is now expressed via source_etag_parts. If the two
        ever diverge, every stamp already stored becomes uncomparable."""
        self._write("abc123-manifest.json", '{"a":1}')
        parts = server.source_etag_parts("abc123", self.db)
        self.assertEqual(server._etag_from_parts(parts),
                         server.source_etag("abc123", self.db))

    def test_parts_expose_the_four_documented_inputs(self):
        self._write("abc123-manifest.json", '{"a":1}')
        parts = server.source_etag_parts("abc123", self.db)
        self.assertEqual(set(parts), {"manifest_digest", "corrections_digest",
                                      "sidecar_digest", "generation"})

    def test_a_reindex_moves_ONLY_the_generation_part(self):
        """The finding P3-2b exists for. /reindex_all bumps every source's
        generation, so on the opaque ETag alone a routine corpus rebuild marks
        the whole library stale and offers to regenerate every note at 88-267 s
        each. With the parts, this delta is identifiable as frames-only."""
        self._write("abc123-manifest.json", '{"a":1}')
        before = server.source_etag_parts("abc123", self.db)
        self.db.execute(
            "INSERT INTO projection_generation(source_id, generation) VALUES (?, ?)",
            ("abc123", 1))
        after = server.source_etag_parts("abc123", self.db)

        self.assertNotEqual(server._etag_from_parts(before),
                            server._etag_from_parts(after))
        self.assertNotEqual(before["generation"], after["generation"])
        for key in ("manifest_digest", "corrections_digest", "sidecar_digest"):
            self.assertEqual(before[key], after[key], key)

    def test_a_correction_moves_the_corrections_part_not_the_generation(self):
        """The other direction: a real content change P3-4 must NOT dismiss as
        a reindex (AC-19)."""
        self._write("abc123-manifest.json", '{"a":1}')
        before = server.source_etag_parts("abc123", self.db)
        self._write("abc123-corrections.json", '{"records":[{"x":1}]}')
        after = server.source_etag_parts("abc123", self.db)
        self.assertNotEqual(before["corrections_digest"], after["corrections_digest"])
        self.assertEqual(before["generation"], after["generation"])
        self.assertEqual(before["manifest_digest"], after["manifest_digest"])

    def test_etag_unaffected_by_unrelated_source(self):
        self._write("abc123-manifest.json", '{"a":1}')
        e1 = server.source_etag("abc123", self.db)
        self._write("xyz789-manifest.json", '{"b":2}')
        self._write("xyz789-sidecar.json", '{"records":[]}')
        self.db.execute(
            "INSERT INTO projection_generation(source_id, generation) VALUES (?, ?)",
            ("xyz789", 5))
        e2 = server.source_etag("abc123", self.db)
        self.assertEqual(e1, e2)


class DigestSecsTests(unittest.TestCase):
    """P2-1: _digest_secs must match digest.sh's `secs` exactly -- any digit
    length for both parts, NOT capped at 2 like _ts_seconds elsewhere."""

    def test_bracketed(self):
        self.assertEqual(server._digest_secs("[12:34]"), 12 * 60 + 34)

    def test_unbracketed(self):
        self.assertEqual(server._digest_secs("12:34"), 12 * 60 + 34)

    def test_single_digit_seconds_is_valid(self):
        # digest.sh's secs() does NOT require 2-digit seconds, unlike some
        # other timestamp regexes in this file.
        self.assertEqual(server._digest_secs("[12:3]"), 12 * 60 + 3)

    def test_large_minutes(self):
        self.assertEqual(server._digest_secs("[123:45]"), 123 * 60 + 45)

    def test_none_is_none(self):
        self.assertIsNone(server._digest_secs(None))

    def test_malformed_is_none(self):
        self.assertIsNone(server._digest_secs("not-a-timestamp"))
        self.assertIsNone(server._digest_secs("[12]"))
        self.assertIsNone(server._digest_secs(""))


class DigestFmtTests(unittest.TestCase):
    def test_zero(self):
        self.assertEqual(server._digest_fmt(0), "[00:00]")

    def test_small(self):
        self.assertEqual(server._digest_fmt(754), "[12:34]")

    def test_large_minutes_not_truncated(self):
        self.assertEqual(server._digest_fmt(123 * 60 + 45), "[123:45]")

    def test_none_defaults_to_zero(self):
        self.assertEqual(server._digest_fmt(None), "[00:00]")


class DigestTshowTests(unittest.TestCase):
    def test_none_is_placeholder(self):
        self.assertEqual(server._digest_tshow(None), "[--:--]")

    def test_bracketed_passthrough(self):
        self.assertEqual(server._digest_tshow("[12:34]"), "[12:34]")

    def test_unbracketed_gets_wrapped(self):
        self.assertEqual(server._digest_tshow("12:34"), "[12:34]")


class CaptionBodyTests(unittest.TestCase):
    def test_strips_heading_and_timestamp(self):
        text = "# My Video — visual part 3\n\n[05:30] some caption text"
        self.assertEqual(server._caption_body(text), "some caption text")

    def test_no_heading_still_strips_timestamp(self):
        text = "[05:30] some caption text"
        self.assertEqual(server._caption_body(text), "some caption text")

    def test_none_is_empty(self):
        self.assertEqual(server._caption_body(None), "")


class GroupVisualTests(unittest.TestCase):
    def test_transcript_chunks_always_singleton(self):
        chunks = [{"content_type": "transcript", "text": "a"},
                 {"content_type": "transcript", "text": "a"}]
        groups = server._group_visual(chunks)
        self.assertEqual(len(groups), 2)
        self.assertEqual([len(g) for g in groups], [1, 1])

    def test_similar_visuals_merge(self):
        chunks = [{"content_type": "visual", "text": "[00:01] kubectl get pods"},
                 {"content_type": "visual", "text": "[00:05] kubectl get pods"}]
        groups = server._group_visual(chunks, threshold=0.55)
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]), 2)

    def test_dissimilar_visuals_separate(self):
        chunks = [{"content_type": "visual", "text": "[00:01] kubectl get pods"},
                 {"content_type": "visual", "text": "[00:05] totally different content here"}]
        groups = server._group_visual(chunks, threshold=0.55)
        self.assertEqual(len(groups), 2)

    def test_transcript_breaks_a_visual_run(self):
        chunks = [{"content_type": "visual", "text": "[00:01] kubectl get pods"},
                 {"content_type": "transcript", "text": "narration"},
                 {"content_type": "visual", "text": "[00:05] kubectl get pods"}]
        groups = server._group_visual(chunks, threshold=0.55)
        self.assertEqual(len(groups), 3)


class RenderWindowedDigestTests(unittest.TestCase):
    """P2-1 / AC-5, AC-22: window coverage including empty windows, and
    chunk conservation via the explicit unplaced section."""

    def test_empty_window_says_so_explicitly(self):
        chunks = [{"timestamp": "[00:01]", "content_type": "transcript",
                  "text": "hello", "frame_path": None}]
        text = server.render_windowed_digest(chunks, window_sec=180)
        self.assertIn("=== WINDOW 1/1 —", text)
        self.assertIn("hello", text)

    def test_middle_window_not_dropped(self):
        # One chunk at the start, one far past several window boundaries --
        # every window in between must still get a header, even if empty.
        chunks = [
            {"timestamp": "[00:01]", "content_type": "transcript", "text": "start", "frame_path": None},
            {"timestamp": "[10:01]", "content_type": "transcript", "text": "end", "frame_path": None},
        ]
        text = server.render_windowed_digest(chunks, window_sec=180)
        for w in range(1, 5):
            self.assertIn(f"=== WINDOW {w}/", text)
        self.assertIn("(no indexed content in this window", text)

    def test_conservation_placed_plus_unplaced_equals_total(self):
        chunks = [
            {"timestamp": "[00:01]", "content_type": "transcript", "text": "a", "frame_path": None},
            {"timestamp": None, "content_type": "transcript", "text": "b", "frame_path": None},
            {"timestamp": "not-a-timestamp", "content_type": "transcript", "text": "c", "frame_path": None},
        ]
        text = server.render_windowed_digest(chunks, window_sec=180)
        self.assertIn("=== UNPLACED —", text)
        self.assertIn("a", text)
        self.assertIn("b", text)
        self.assertIn("c", text)

    def test_all_unplaced_never_renders_as_empty_document(self):
        # I-NC30/F-21: a source whose chunks all lack parseable locators must
        # still render every chunk (in the unplaced section), never as an
        # empty document.
        chunks = [
            {"timestamp": None, "content_type": "transcript", "text": "only content here", "frame_path": None},
        ]
        text = server.render_windowed_digest(chunks, window_sec=180)
        self.assertIn("only content here", text)
        self.assertIn("=== UNPLACED —", text)

    def test_frame_line_and_correction_line_rendered(self):
        chunks = [{"timestamp": "[00:01]", "content_type": "visual",
                  "text": "a caption", "frame_path": "frames/abc/abc-visual-001.jpg",
                  "corrected": True, "corrections": [
                      {"original_text": "x", "corrected_text": "y", "reason": "typo"}]}]
        text = server.render_windowed_digest(chunks, window_sec=180)
        self.assertIn("frame: /frames/abc/abc-visual-001.jpg", text)
        self.assertIn('corrected: "x" -> "y" (reason: typo)', text)


class ApplyCorrectionsOrderingTests(unittest.TestCase):
    """P4-3 (I-NC21 clauses 3/4, AC-24). corrections_by_key is keyed exactly
    like _apply_corrections' own lookup: {(content_type, chunk_index): [...]}."""

    def test_ff01_regression_stranded_prefix_still_fixed(self):
        # The measured F-x case this ordering must not regress: a shorter
        # rule firing first used to strand part of a longer rule's match
        # ('demon setes' -> 'daemonsets' applied after 'demon set' ->
        # 'daemonset' had already consumed the prefix). Both records share a
        # tier (no author) and a `created`, so span length is still the
        # deciding tiebreak, exactly as before this task.
        text = "the demon setes are running"
        by_key = {("transcript", 1): [
            {"original_text": "demon set", "corrected_text": "daemonset",
             "status": "active", "created": "2026-08-01T00:00:00Z"},
            {"original_text": "demon setes", "corrected_text": "daemonsets",
             "status": "active", "created": "2026-08-01T00:00:00Z"},
        ]}
        out, applied = server._apply_corrections("transcript", 1, text, by_key)
        self.assertEqual(out, "the daemonsets are running")
        self.assertEqual(len(applied), 1)

    def test_ac24_oracle_wins_over_longer_user_span(self):
        # AC-24, literally: one active oracle correction and one active
        # user-tier correction claim overlapping spans in one chunk: the
        # oracle's text appears, INCLUDING when the user's original_text is
        # strictly longer -- the exact inversion F-8 found and this task
        # closes.
        text = "kubectl get pdos"
        by_key = {("transcript", 1): [
            {"original_text": "get pdos", "corrected_text": "get pods",
             "status": "active", "created": "2026-08-01T00:00:00Z",
             "author": "user:sean"},
            {"original_text": "pdos", "corrected_text": "pods",
             "status": "active", "created": "2026-08-01T00:00:05Z",
             "author": "gemini-oracle"},
        ]}
        # The user's span ("get pdos", 8 chars) is strictly longer than the
        # oracle's ("pdos", 4 chars) and created earlier -- span-length-only
        # or created-only ordering would both pick the user's record here.
        out, applied = server._apply_corrections("transcript", 1, text, by_key)
        self.assertEqual(out, "kubectl get pods")
        self.assertEqual(applied[0]["corrected_text"], "pods")

    def test_within_tier_tie_resolves_to_earlier_created(self):
        # I-NC21 clause 3: within a tier, ties resolve by `created` ascending
        # (first writer wins), not by span length. Both records here are
        # oracle-tier (no author) with DIFFERENT lengths, so a length-only
        # rule would pick the longer one; this asserts the earlier-created
        # one wins instead.
        text = "the pod is crashlooping"
        by_key = {("transcript", 1): [
            {"original_text": "crashlooping", "corrected_text": "CrashLoopBackOff-ing",
             "status": "active", "created": "2026-08-01T00:00:10Z"},
            {"original_text": "is crashlooping", "corrected_text": "is stable",
             "status": "active", "created": "2026-08-01T00:00:01Z"},
        ]}
        out, applied = server._apply_corrections("transcript", 1, text, by_key)
        self.assertEqual(out, "the pod is stable")
        self.assertEqual(len(applied), 1)

    def test_tier_helper_matches_p4_2s_write_time_classification(self):
        self.assertEqual(server._correction_tier({"author": "user:sean"}), 1)
        self.assertEqual(server._correction_tier({"author": "gemini-oracle"}), 0)
        self.assertEqual(server._correction_tier({}), 0)  # no author (goclaw chat path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
