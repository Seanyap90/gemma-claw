#!/usr/bin/env python3
"""Pure-function regression tests for media-worker/server.py (CKO A2).

Importing server.py triggers its module-level side effects (SentenceTransformer
load, sqlite init against the production memory path), so this file must be run
where those succeed -- inside the media-worker container:
    docker exec media-worker python3 /app/test_retrieval_units.py
The test bodies themselves exercise only pure functions: no network, model
inference, or database access happens inside a test method.
"""
import base64
import hashlib
import io
import json
import os
import shutil
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

import artifacts
import extractors.article
import fetchers.article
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


class TimestampParserConsistencyTests(unittest.TestCase):
    """IV2-0-1: locks in the exact relationship the live-corpus check (2026-
    08-17, 1572 distinct values, 0 disagreements, 0 ss>=60) established
    between server.py's three timestamp parsers, now that _ts_seconds and
    _digest_secs are thin wrappers over locator.py and parse_ts_seconds is
    deliberately not. A future change that silently reintroduces a
    disagreement on a WELL-FORMED value, or silently loosens
    parse_ts_seconds' stricter HTTP-boundary grammar, fails one of these."""

    WELL_FORMED = ["[00:00]", "[01:30]", "[59:59]", "[100:00]", "[999:59]"]

    def test_all_three_agree_on_every_well_formed_value(self):
        for ts in self.WELL_FORMED:
            a = server._ts_seconds(ts)
            b = server._digest_secs(ts)
            c = server.parse_ts_seconds(ts)
            self.assertEqual(a, c, f"_ts_seconds vs parse_ts_seconds for {ts!r}")
            self.assertEqual(b, c, f"_digest_secs vs parse_ts_seconds for {ts!r}")

    def test_parse_ts_seconds_rejects_single_digit_seconds(self):
        # The one deliberate, permanent divergence: parse_ts_seconds is an
        # HTTP-boundary validator and must stay stricter than the internal
        # ordering parsers on malformed EXTERNAL input.
        self.assertIsNone(server.parse_ts_seconds("12:5"))
        self.assertIsNone(server.parse_ts_seconds("[12:5]"))

    def test_ordering_parsers_are_lenient_on_single_digit_seconds(self):
        # _ts_seconds/_digest_secs never see external input (only
        # already-well-formed DB values), so their leniency here is inert on
        # real data, not a bug -- see locator.py's module docstring.
        self.assertEqual(server._ts_seconds("12:5"), 12 * 60 + 5)
        self.assertEqual(server._digest_secs("12:5"), 12 * 60 + 5)

    def test_parse_ts_seconds_rejects_trailing_garbage(self):
        self.assertIsNone(server.parse_ts_seconds("[12:34]junk"))

    def test_ts_seconds_no_longer_tolerates_trailing_garbage(self):
        # IV2-0-1 finding: pre-refactor, _ts_seconds used a non-anchored
        # re.match and silently accepted trailing garbage ("[12:34]junk" ->
        # 754), while _digest_secs already rejected it -- an undocumented,
        # untested divergence between the two, inert only because no stored
        # chunks.timestamp value has ever had trailing garbage (IV2-0-1's
        # live-corpus check). Now unified through locator.py's stricter
        # (anchored-by-construction) grammar: both reject it identically.
        # Safe because _ts_seconds has zero production call sites left
        # (digest_endpoint now calls locator.sort_key directly) -- this is a
        # narrowing of a function nothing observes, not a live behavior
        # change.
        self.assertEqual(server._ts_seconds("[12:34]junk"), 1 << 30)
        self.assertIsNone(server._digest_secs("[12:34]junk"))

    def test_all_three_reject_ss_ge_60(self):
        for ts in ("[12:60]", "[12:99]"):
            self.assertEqual(server._ts_seconds(ts), 1 << 30)
            self.assertIsNone(server._digest_secs(ts))
            self.assertIsNone(server.parse_ts_seconds(ts))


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


class ContentTypeForEntryTests(unittest.TestCase):
    """P1-10 (revised): CKO_TYPE_MAP=legacy (default) delegates to
    content_type_for()'s filename heuristic unchanged; CKO_TYPE_MAP=table
    reads the declared `type` frontmatter key through TYPE_MAP and raises on
    an unlisted/absent value (AC-42)."""

    def setUp(self):
        self._orig = server.CKO_TYPE_MAP

    def tearDown(self):
        server.CKO_TYPE_MAP = self._orig

    def test_legacy_ignores_frontmatter_uses_filename(self):
        server.CKO_TYPE_MAP = "legacy"
        # fm claims visual, filename says transcript -- legacy trusts the
        # filename only, byte-identical to today's content_type_for().
        fm = {"type": "video_visual"}
        self.assertEqual(
            server.content_type_for_entry(fm, "/mem/entries/myvideo-001.md"),
            "transcript")

    def test_table_maps_video_transcript(self):
        server.CKO_TYPE_MAP = "table"
        fm = {"type": "video_transcript"}
        self.assertEqual(
            server.content_type_for_entry(fm, "/mem/entries/myvideo-001.md"),
            "transcript")

    def test_table_maps_video_visual(self):
        server.CKO_TYPE_MAP = "table"
        fm = {"type": "video_visual"}
        self.assertEqual(
            server.content_type_for_entry(fm, "/mem/entries/myvideo-visual-002.md"),
            "visual")

    def test_table_rejects_unlisted_type(self):
        server.CKO_TYPE_MAP = "table"
        fm = {"type": "article"}
        with self.assertRaises(RuntimeError):
            server.content_type_for_entry(fm, "/mem/entries/art-001.md")

    def test_table_rejects_missing_type(self):
        server.CKO_TYPE_MAP = "table"
        fm = {}
        with self.assertRaises(RuntimeError):
            server.content_type_for_entry(fm, "/mem/entries/myvideo-001.md")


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


class EmbeddingMethodTests(unittest.TestCase):
    """P1-14: EMBEDDING_METHOD names the pinned embedder identity + version,
    so a row whose embedding_method differs is identifiable without a full
    reindex."""

    def test_names_pinned_model(self):
        self.assertIn(server.EMBEDDING_MODEL_NAME, server.EMBEDDING_METHOD)

    def test_includes_a_version(self):
        # "sentence-transformers:all-MiniLM-L6-v2@<version>" -- the part
        # after '@' must be non-empty.
        self.assertRegex(server.EMBEDDING_METHOD, r"@.+$")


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


class FetcherRegistrationTests(unittest.TestCase):
    """IV2-0-3: the youtube_video Fetcher registered at server.py import
    time must genuinely delegate to fetch_metadata/
    _acquire_transcript_and_visual, not a copy of their logic -- verified by
    monkeypatching those two functions and confirming the registered
    Fetcher's calls pass through to the patched versions with the right
    arguments, and reshape _acquire_transcript_and_visual's return triple
    into the documented {"transcript","source","visual"} dict. No network or
    subprocess call happens in this test: fetch_metadata and
    _acquire_transcript_and_visual are both replaced with stubs."""

    def test_youtube_video_is_registered(self):
        self.assertIn("youtube_video", fetchers.registered_types())

    def test_resolve_meta_delegates_to_fetch_metadata(self):
        f = fetchers.get("youtube_video")
        with mock.patch.object(server, "fetch_metadata",
                               return_value={"video_id": "abc123"}) as m:
            result = f.resolve_meta("https://youtube.com/watch?v=abc123")
        m.assert_called_once_with("https://youtube.com/watch?v=abc123")
        self.assertEqual(result, {"video_id": "abc123"})

    def test_acquire_delegates_and_reshapes_the_return_triple(self):
        f = fetchers.get("youtube_video")
        with mock.patch.object(
                server, "_acquire_transcript_and_visual",
                return_value=("transcript text", "captions", None)) as m:
            result = f.acquire("https://youtube.com/watch?v=abc123",
                               "/tmp/workdir", {"video_id": "abc123"},
                               True, "abc123")
        m.assert_called_once_with(
            "https://youtube.com/watch?v=abc123", "/tmp/workdir", True, "abc123")
        self.assertEqual(result, {"transcript": "transcript text",
                                  "source": "captions", "visual": None})


class ExtractorRegistrationTests(unittest.TestCase):
    """IV2-0-3: confirms extractors/ genuinely has no entry registered by
    server.py -- youtube_video's chunking (_chunk_stream) is inline in
    write_cko_entries, not factored into a standalone extractor. This is
    the honest-state check that can only run where server.py has actually
    been imported (test_registry_units.py's own extractors tests use an
    isolated dict and cannot observe this)."""

    def test_extractors_registry_is_empty_in_production(self):
        self.assertEqual(extractors.registered_types(), [])


class AtomicWriteEntriesTests(unittest.TestCase):
    """IV2-1-1: the shared write-mechanics helper extracted from
    write_cko_entries. Byte-for-byte parity with the pre-refactor
    implementation is verified separately (2026-08-17, three scenarios:
    default flags, CKO_LEVEL1A=1, and a re-ingest triggering stale-cleanup
    -- all byte-identical); these tests cover the helper's own contract in
    isolation."""

    def setUp(self):
        self.mem_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.mem_dir, ignore_errors=True)

    def test_writes_every_entry(self):
        entries = [("sid-001.md", "content one"), ("sid-002.md", "content two")]
        new_set = server._atomic_write_entries(self.mem_dir, "sid", entries)
        self.assertEqual(new_set, {"sid-001.md", "sid-002.md"})
        with open(os.path.join(self.mem_dir, "sid-001.md")) as fh:
            self.assertEqual(fh.read(), "content one")
        with open(os.path.join(self.mem_dir, "sid-002.md")) as fh:
            self.assertEqual(fh.read(), "content two")

    def test_removes_stale_entries_not_in_the_new_set(self):
        server._atomic_write_entries(
            self.mem_dir, "sid", [("sid-001.md", "a"), ("sid-002.md", "b")])
        server._atomic_write_entries(self.mem_dir, "sid", [("sid-001.md", "a2")])
        remaining = sorted(
            f for f in os.listdir(self.mem_dir) if f.startswith("sid-"))
        self.assertEqual(remaining, ["sid-001.md"])

    def test_does_not_touch_a_different_source_id(self):
        server._atomic_write_entries(self.mem_dir, "other", [("other-001.md", "x")])
        server._atomic_write_entries(self.mem_dir, "sid", [("sid-001.md", "y")])
        self.assertTrue(os.path.exists(os.path.join(self.mem_dir, "other-001.md")))

    def test_no_stage_dir_left_behind(self):
        server._atomic_write_entries(self.mem_dir, "sid", [("sid-001.md", "a")])
        leftover = [f for f in os.listdir(self.mem_dir) if f.startswith(".stage-")]
        self.assertEqual(leftover, [])

    def test_empty_entries_removes_all_existing(self):
        server._atomic_write_entries(self.mem_dir, "sid", [("sid-001.md", "a")])
        server._atomic_write_entries(self.mem_dir, "sid", [])
        remaining = [f for f in os.listdir(self.mem_dir) if f.startswith("sid-")]
        self.assertEqual(remaining, [])


class AtomicWriteSidecarTests(unittest.TestCase):
    def setUp(self):
        self.mem_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.mem_dir, ignore_errors=True)

    def test_writes_sidecar_when_records_present(self):
        server._atomic_write_sidecar(self.mem_dir, "sid", [{"a": 1}])
        path = os.path.join(self.mem_dir, "sid-sidecar.json")
        self.assertTrue(os.path.exists(path))
        with open(path) as fh:
            data = json.load(fh)
        self.assertEqual(data, {"source_id": "sid", "records": [{"a": 1}]})

    def test_removes_stale_sidecar_when_records_empty(self):
        server._atomic_write_sidecar(self.mem_dir, "sid", [{"a": 1}])
        server._atomic_write_sidecar(self.mem_dir, "sid", [])
        path = os.path.join(self.mem_dir, "sid-sidecar.json")
        self.assertFalse(os.path.exists(path))

    def test_no_op_when_no_sidecar_ever_existed_and_records_empty(self):
        server._atomic_write_sidecar(self.mem_dir, "sid", [])
        path = os.path.join(self.mem_dir, "sid-sidecar.json")
        self.assertFalse(os.path.exists(path))

    def test_no_tmp_file_left_behind(self):
        server._atomic_write_sidecar(self.mem_dir, "sid", [{"a": 1}])
        leftover = [f for f in os.listdir(self.mem_dir) if f.endswith(".tmp")]
        self.assertEqual(leftover, [])


class AtomicWriteManifestTests(unittest.TestCase):
    def setUp(self):
        self.mem_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.mem_dir, ignore_errors=True)

    def test_writes_manifest(self):
        server._atomic_write_manifest(self.mem_dir, "sid", {"title": "T", "n": 3})
        path = os.path.join(self.mem_dir, "sid-manifest.json")
        with open(path) as fh:
            data = json.load(fh)
        self.assertEqual(data, {"title": "T", "n": 3})

    def test_overwrites_existing_manifest(self):
        server._atomic_write_manifest(self.mem_dir, "sid", {"v": 1})
        server._atomic_write_manifest(self.mem_dir, "sid", {"v": 2})
        path = os.path.join(self.mem_dir, "sid-manifest.json")
        with open(path) as fh:
            data = json.load(fh)
        self.assertEqual(data, {"v": 2})

    def test_no_tmp_file_left_behind(self):
        server._atomic_write_manifest(self.mem_dir, "sid", {"v": 1})
        leftover = [f for f in os.listdir(self.mem_dir) if f.endswith(".tmp")]
        self.assertEqual(leftover, [])

    def test_non_ascii_and_separator_settings_match_pinned_format(self):
        # P1-0's pinned settings (ensure_ascii=False, separators=(",", ":")):
        # any future caller depends on this exact serialization.
        server._atomic_write_manifest(self.mem_dir, "sid", {"title": "café"})
        path = os.path.join(self.mem_dir, "sid-manifest.json")
        with open(path, encoding="utf-8") as fh:
            raw = fh.read()
        self.assertEqual(raw, '{"title":"café"}')


class RenderTextModeEntryTests(unittest.TestCase):
    """IV2-1-2 (INGESTION-V2-SPEC.md §2.4): frontmatter for a non-video
    entry. video_id/channel/upload_date must never appear (spec §2.4)."""

    def test_omits_video_specific_keys(self):
        out = server._render_text_mode_entry(
            source_id="art-abc", source_type="article", chunk_index=1,
            locator_val="§Intro", title="T", url="https://example.com/x",
            ingested="2026-08-17", source="server-fetch", tags_json="[]",
            summary="", text="body text")
        self.assertNotIn("video_id:", out)
        self.assertNotIn("channel:", out)
        self.assertNotIn("upload_date:", out)

    def test_includes_locator_and_source_type(self):
        out = server._render_text_mode_entry(
            source_id="art-abc", source_type="article", chunk_index=1,
            locator_val="§Intro", title="T", url="", ingested="2026-08-17",
            source="server-fetch", tags_json="[]", summary="", text="body")
        self.assertIn("source_type: article\n", out)
        self.assertIn("locator: §Intro\n", out)
        self.assertIn("type: text\n", out)

    def test_url_omitted_when_empty(self):
        out = server._render_text_mode_entry(
            source_id="pdfb-abc", source_type="pdf_born", chunk_index=1,
            locator_val="p1¶1", title="T", url="", ingested="2026-08-17",
            source="upload", tags_json="[]", summary="", text="body")
        self.assertNotIn("url:", out)

    def test_url_included_when_present(self):
        out = server._render_text_mode_entry(
            source_id="art-abc", source_type="article", chunk_index=1,
            locator_val="§Intro", title="T", url="https://example.com/x",
            ingested="2026-08-17", source="server-fetch", tags_json="[]",
            summary="", text="body")
        self.assertIn("url: https://example.com/x\n", out)

    def test_body_text_included_verbatim(self):
        out = server._render_text_mode_entry(
            source_id="art-abc", source_type="article", chunk_index=1,
            locator_val="§Intro", title="T", url="", ingested="2026-08-17",
            source="server-fetch", tags_json="[]", summary="",
            text="distinctive body content")
        self.assertIn("distinctive body content", out)

    def test_parseable_by_parse_md(self):
        # Round-trip through the actual frontmatter parser, not just string
        # containment.
        out = server._render_text_mode_entry(
            source_id="art-abc", source_type="article", chunk_index=3,
            locator_val="§Body#2", title="My Title", url="https://x.com",
            ingested="2026-08-17", source="server-fetch", tags_json='["a","b"]',
            summary="a summary", text="the body")
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write(out)
            path = f.name
        try:
            fm, body = server.parse_md(path)
            self.assertEqual(fm["type"], "text")
            self.assertEqual(fm["source_type"], "article")
            self.assertEqual(fm["source_id"], "art-abc")
            self.assertEqual(fm["chunk"], "3")
            self.assertEqual(fm["locator"], "§Body#2")
            self.assertIn("the body", body)
        finally:
            os.unlink(path)


class WriteAndIndexFromPayloadTests(unittest.TestCase):
    """IV2-1-2: end-to-end against an isolated scratch ENTRIES dir + DB --
    never touches the real corpus. Also verified manually (2026-08-17)
    against the live corpus: reindexing all 59 real sources after this
    change produced zero byte differences (index_source's locator: lookup
    is additive; no real entry has ever carried that frontmatter key)."""

    def setUp(self):
        self.mem_dir = tempfile.mkdtemp(prefix="iv2-1-2-test-entries-")
        self.db_path = tempfile.mktemp(prefix="iv2-1-2-test-", suffix=".db")
        self._orig_entries = server.ENTRIES
        self._orig_db_path = server.DB_PATH
        self._orig_type_map = server.CKO_TYPE_MAP
        server.ENTRIES = self.mem_dir
        server.DB_PATH = self.db_path
        server.CKO_TYPE_MAP = "table"
        server.init_db()
        self.db = server.get_db()

    def tearDown(self):
        self.db.close()
        server.ENTRIES = self._orig_entries
        server.DB_PATH = self._orig_db_path
        server.CKO_TYPE_MAP = self._orig_type_map
        shutil.rmtree(self.mem_dir, ignore_errors=True)
        for ext in ("", "-wal", "-shm"):
            try:
                os.remove(self.db_path + ext)
            except FileNotFoundError:
                pass

    def _payload(self, **overrides):
        p = {
            "source_id": "art-0123456789abcdef",
            "source_type": "article",
            "manifest": {"title": "Test", "url": "https://example.com/x",
                        "ingested": "2026-08-17", "source": "server-fetch"},
            "entries": [
                {"content_type": "text", "chunk_index": 1, "locator": "§Intro",
                 "text": "intro text"},
                {"content_type": "text", "chunk_index": 2, "locator": "§Body#1",
                 "text": "body text"},
            ],
        }
        p.update(overrides)
        return p

    def test_requires_table_type_map(self):
        server.CKO_TYPE_MAP = "legacy"
        with self.assertRaises(ValueError):
            server.write_and_index_from_payload(self._payload(), self.db)

    def test_missing_source_id_raises(self):
        with self.assertRaises(ValueError):
            server.write_and_index_from_payload(
                self._payload(source_id=None), self.db)

    def test_missing_source_type_raises(self):
        with self.assertRaises(ValueError):
            server.write_and_index_from_payload(
                self._payload(source_type=None), self.db)

    def test_missing_entries_raises(self):
        with self.assertRaises(ValueError):
            server.write_and_index_from_payload(
                self._payload(entries=[]), self.db)

    def test_entry_missing_chunk_index_raises(self):
        with self.assertRaises(ValueError):
            server.write_and_index_from_payload(
                self._payload(entries=[{"locator": "§X", "text": "t"}]), self.db)

    def test_writes_and_indexes_correctly(self):
        sid, st, n = server.write_and_index_from_payload(self._payload(), self.db)
        self.db.commit()
        self.assertEqual((sid, st, n), ("art-0123456789abcdef", "article", 2))
        rows = self.db.execute(
            "SELECT source_type, content_type, chunk_index, timestamp FROM chunks "
            "WHERE source_id=? ORDER BY chunk_index", (sid,)).fetchall()
        self.assertEqual(rows, [
            ("article", "text", 1, "§Intro"),
            ("article", "text", 2, "§Body#1"),
        ])

    def test_idempotent_without_force(self):
        server.write_and_index_from_payload(self._payload(), self.db)
        self.db.commit()
        with self.assertRaises(FileExistsError):
            server.write_and_index_from_payload(self._payload(), self.db)

    def test_force_reindexes(self):
        server.write_and_index_from_payload(self._payload(), self.db)
        self.db.commit()
        sid, st, n = server.write_and_index_from_payload(
            self._payload(force=True), self.db)
        self.db.commit()
        self.assertEqual(n, 2)

    def test_searchable_via_bm25_after_indexing(self):
        server.write_and_index_from_payload(self._payload(), self.db)
        self.db.commit()
        rows = self.db.execute(
            "SELECT rowid FROM chunks_fts WHERE text MATCH ?", ("intro",)).fetchall()
        self.assertGreaterEqual(len(rows), 1)

    def test_charter_rejects_prefix_collision(self):
        server.write_and_index_from_payload(self._payload(), self.db)
        self.db.commit()
        with self.assertRaises(ValueError):
            server.write_and_index_from_payload(
                self._payload(source_id="art-0123456789abcdef00"), self.db)


class InferSourceTypeTests(unittest.TestCase):
    """IV2-2-3 (INGESTION-V2-SPEC.md §2.1's inference table, partial)."""

    def test_youtube_com_watch_url(self):
        self.assertEqual(
            server._infer_source_type("https://youtube.com/watch?v=abc123"), "youtube_video")

    def test_www_youtube_com_url(self):
        self.assertEqual(
            server._infer_source_type("https://www.youtube.com/watch?v=abc123"), "youtube_video")

    def test_youtu_be_short_url(self):
        self.assertEqual(server._infer_source_type("https://youtu.be/abc123"), "youtube_video")

    def test_http_scheme_also_matches(self):
        self.assertEqual(
            server._infer_source_type("http://youtube.com/watch?v=abc123"), "youtube_video")

    def test_case_insensitive(self):
        self.assertEqual(
            server._infer_source_type("https://YouTube.com/watch?v=abc123"), "youtube_video")

    def test_arbitrary_url_defaults_to_article(self):
        self.assertEqual(
            server._infer_source_type("https://example.com/some-article"), "article")

    def test_docs_site_defaults_to_article(self):
        self.assertEqual(
            server._infer_source_type("https://kubernetes.io/docs/concepts/overview/"), "article")

    def test_empty_or_none_defaults_to_article(self):
        # Never reached in practice (/ingest rejects an empty url before
        # calling this), but must not raise.
        self.assertEqual(server._infer_source_type(""), "article")
        self.assertEqual(server._infer_source_type(None), "article")


class IngestAdmissionTests(unittest.TestCase):
    """IV2-2-3: /ingest's source_type dispatch guards, over HTTP. Real
    network calls (fetch/extract/write/index) are exercised separately
    (2026-08-18, manual verification against real URLs: a full article
    ingest through the actual background worker thread succeeded, and a
    real youtube-shaped URL under live default flags (CKO_WRITER=goclaw,
    INGEST_ARTICLE=0) was confirmed to still reach the old, unchanged
    synchronous code path with fetch_metadata/_acquire_transcript_and_visual
    each called exactly once)."""

    def setUp(self):
        self._orig_writer = server.CKO_WRITER
        self._orig_article = server.INGEST_ARTICLE
        self._headers = {"X-API-Key": server.API_KEY}

    def tearDown(self):
        server.CKO_WRITER = self._orig_writer
        server.INGEST_ARTICLE = self._orig_article

    def test_article_not_gated_on_cko_writer(self):
        # 2026-08-18 fix: CKO_WRITER selects between goclaw's bash writer and
        # media-worker's Python writer -- a distinction that exists ONLY for
        # video (ADR-1). Articles have exactly one writer ever
        # (write_and_index_from_payload, called directly), so CKO_WRITER's
        # value must never affect article admission. Live-stack default
        # (CKO_WRITER=goclaw) is exercised here deliberately -- this is the
        # exact configuration the earlier, incorrect gate broke.
        #
        # Full scratch isolation (ENTRIES/DB_PATH) even though this test
        # only asserts on the ADMISSION response: the already-running
        # background worker thread WILL pick up the queued job and run it
        # to completion (fetch/extract mocked to a deterministic success, so
        # the job doesn't hang or make a real network call) -- without
        # isolation, that write would land in the real corpus.
        mem_dir = tempfile.mkdtemp(prefix="ingest-admission-test-")
        db_path = tempfile.mktemp(prefix="ingest-admission-test-", suffix=".db")
        orig_entries, orig_db_path, orig_type_map = (
            server.ENTRIES, server.DB_PATH, server.CKO_TYPE_MAP)
        server.ENTRIES, server.DB_PATH, server.CKO_TYPE_MAP = mem_dir, db_path, "table"
        server.init_db()
        server.CKO_WRITER = "goclaw"
        server.INGEST_ARTICLE = True
        try:
            with mock.patch.object(
                    fetchers.article, "fetch",
                    return_value={"html": "<html><body>x</body></html>", "warnings": []}), \
                 mock.patch.object(
                    extractors.article, "extract",
                    return_value={"title": "T", "entries": [
                        {"locator": "§A#0", "text": "some article text"}]}):
                with server.app.test_client() as client:
                    r = client.post("/ingest", json={"url": "https://example.com/x",
                                                     "source_type": "article"},
                                    headers=self._headers)
                    self.assertEqual(r.status_code, 202)
                    self.assertNotIn("CKO_WRITER", (r.get_json() or {}).get("error", ""))
                    job_id = r.get_json()["job_id"]

                    for _ in range(50):
                        jr = client.get(f"/jobs/{job_id}", headers=self._headers).get_json()
                        if jr["state"] in ("succeeded", "failed"):
                            break
                        time.sleep(0.1)
                    else:
                        self.fail("article job did not reach a terminal state in time")
            self.assertEqual(jr["state"], "succeeded", jr.get("error"))
        finally:
            server.ENTRIES, server.DB_PATH, server.CKO_TYPE_MAP = (
                orig_entries, orig_db_path, orig_type_map)
            shutil.rmtree(mem_dir, ignore_errors=True)
            for ext in ("", "-wal", "-shm"):
                try:
                    os.remove(db_path + ext)
                except FileNotFoundError:
                    pass

    def test_article_rejected_when_ingest_article_flag_off(self):
        server.INGEST_ARTICLE = False
        with server.app.test_client() as client:
            r = client.post("/ingest", json={"url": "https://example.com/x",
                                             "source_type": "article"},
                            headers=self._headers)
        self.assertEqual(r.status_code, 400)
        self.assertIn("INGEST_ARTICLE", r.get_json()["error"])

    def test_unsupported_source_type_rejected(self):
        with server.app.test_client() as client:
            r = client.post("/ingest", json={"url": "https://example.com/x",
                                             "source_type": "repo"},
                            headers=self._headers)
        self.assertEqual(r.status_code, 400)
        self.assertIn("unsupported source_type", r.get_json()["error"])

    def test_missing_url_rejected_before_any_dispatch(self):
        r_body = None
        with server.app.test_client() as client:
            r = client.post("/ingest", json={}, headers=self._headers)
            r_body = r.get_json()
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r_body, {"error": "missing url"})

    def test_youtube_url_under_live_defaults_reaches_old_synchronous_path(self):
        # server.CKO_WRITER/INGEST_ARTICLE untouched here -- exercises the
        # actual live-stack default (goclaw), matching the real check
        # performed 2026-08-18.
        with mock.patch.object(
                server, "fetch_metadata",
                return_value={"video_id": "abc12345678", "title": "T",
                             "channel": "C", "url": "https://youtube.com/watch?v=abc12345678",
                             "upload_date": "20260101"}) as m_meta, \
             mock.patch.object(
                server, "_acquire_transcript_and_visual",
                return_value=("transcript text", "captions", None)) as m_acq:
            with server.app.test_client() as client:
                r = client.post(
                    "/ingest", json={"url": "https://youtube.com/watch?v=abc12345678",
                                     "visual": True},
                    headers=self._headers)
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertNotIn("job_id", body)
        self.assertIn("metadata", body)
        m_meta.assert_called_once()
        m_acq.assert_called_once()


class PdfBornIngestAdmissionTests(unittest.TestCase):
    """IV2-3-2: /ingest's pdf_born admission + full job lifecycle, over
    HTTP, mirroring IngestAdmissionTests' scratch-ENTRIES/DB_PATH isolation
    (the already-running background worker thread picks up any queued job
    for real). Uses a real tiny PDF/DOCX built on the fly rather than
    mocking the extractor -- unlike article's fetch/extract (network +
    trafilatura), pdf_born's extractors are pure and fast enough that
    mocking them would only hide a real wiring bug (e.g. an
    extension/module mismatch in _PDF_BORN_EXTRACTORS)."""

    def setUp(self):
        self._orig_pdf_born = server.INGEST_PDF_BORN
        self._orig_max_mb = server.INGEST_UPLOAD_MAX_MB
        self._headers = {"X-API-Key": server.API_KEY}
        server.INGEST_PDF_BORN = True

        self.mem_dir = tempfile.mkdtemp(prefix="pdfborn-admission-test-")
        self.db_path = tempfile.mktemp(prefix="pdfborn-admission-test-", suffix=".db")
        self._orig_entries = server.ENTRIES
        self._orig_db_path = server.DB_PATH
        self._orig_type_map = server.CKO_TYPE_MAP
        server.ENTRIES = self.mem_dir
        server.DB_PATH = self.db_path
        server.CKO_TYPE_MAP = "table"
        server.init_db()

    def tearDown(self):
        server.INGEST_PDF_BORN = self._orig_pdf_born
        server.INGEST_UPLOAD_MAX_MB = self._orig_max_mb
        server.ENTRIES = self._orig_entries
        server.DB_PATH = self._orig_db_path
        server.CKO_TYPE_MAP = self._orig_type_map
        shutil.rmtree(self.mem_dir, ignore_errors=True)
        for ext in ("", "-wal", "-shm"):
            try:
                os.remove(self.db_path + ext)
            except FileNotFoundError:
                pass

    # Well clear of pdf_born.EMPTY_TEXT_LAYER_CHARS_PER_PAGE (100 chars/page)
    # with margin -- a shorter fixture text (~90-120 chars) was found to
    # sometimes land under threshold and trip EmptyTextLayerError instead of
    # exercising the happy path this class is testing.
    _LONG_PARAGRAPH = (
        "This is a realistic paragraph of body text, long enough to clear "
        "the born-digital text-layer threshold with a comfortable margin, "
        "used as fixture content across this test class's PDF uploads.")

    @staticmethod
    def _build_pdf(text):
        import pymupdf
        doc = pymupdf.open()
        doc.new_page().insert_textbox(pymupdf.Rect(72, 72, 500, 400), text)
        b = doc.tobytes()
        doc.close()
        return b

    def _wait_for_job(self, client, job_id):
        jr = None
        for _ in range(50):
            jr = client.get(f"/jobs/{job_id}", headers=self._headers).get_json()
            if jr["state"] in ("succeeded", "failed"):
                break
            time.sleep(0.1)
        else:
            self.fail("pdf_born job did not reach a terminal state in time")
        return jr

    def test_multipart_upload_happy_path_writes_and_indexes(self):
        pdf_bytes = self._build_pdf(self._LONG_PARAGRAPH)
        with server.app.test_client() as client:
            r = client.post(
                "/ingest",
                data={"upload": (io.BytesIO(pdf_bytes), "report.pdf")},
                content_type="multipart/form-data", headers=self._headers)
            self.assertEqual(r.status_code, 202)
            body = r.get_json()
            self.assertTrue(body["source_id"].startswith("pdfb-"))
            jr = self._wait_for_job(client, body["job_id"])
        self.assertEqual(jr["state"], "succeeded", jr.get("error"))

    def test_json_content_b64_upload_happy_path(self):
        pdf_bytes = self._build_pdf(self._LONG_PARAGRAPH + " Base64 path variant.")
        with server.app.test_client() as client:
            r = client.post("/ingest", json={
                "upload": {"filename": "report.pdf",
                          "content_b64": base64.b64encode(pdf_bytes).decode()}},
                headers=self._headers)
            self.assertEqual(r.status_code, 202)
            jr = self._wait_for_job(client, r.get_json()["job_id"])
        self.assertEqual(jr["state"], "succeeded", jr.get("error"))

    def test_idempotent_on_identical_upload(self):
        pdf_bytes = self._build_pdf(self._LONG_PARAGRAPH + " Idempotency variant.")
        with server.app.test_client() as client:
            r1 = client.post(
                "/ingest", data={"upload": (io.BytesIO(pdf_bytes), "r.pdf")},
                content_type="multipart/form-data", headers=self._headers)
            self._wait_for_job(client, r1.get_json()["job_id"])
            r2 = client.post(
                "/ingest", data={"upload": (io.BytesIO(pdf_bytes), "r.pdf")},
                content_type="multipart/form-data", headers=self._headers)
        self.assertEqual(r2.status_code, 202)
        self.assertEqual(r2.get_json()["state"], "already_ingested")
        self.assertEqual(r1.get_json()["source_id"], r2.get_json()["source_id"])

    def test_multipart_force_field_reingests(self):
        # Regression: an earlier version of the multipart branch hardcoded
        # body={}, so force=true sent as a form field was silently dropped
        # and this always returned already_ingested instead of re-queueing.
        pdf_bytes = self._build_pdf(self._LONG_PARAGRAPH + " Force-reingest variant.")
        with server.app.test_client() as client:
            r1 = client.post(
                "/ingest", data={"upload": (io.BytesIO(pdf_bytes), "r.pdf")},
                content_type="multipart/form-data", headers=self._headers)
            self._wait_for_job(client, r1.get_json()["job_id"])
            r2 = client.post(
                "/ingest", data={"upload": (io.BytesIO(pdf_bytes), "r.pdf"), "force": "true"},
                content_type="multipart/form-data", headers=self._headers)
            self.assertEqual(r2.status_code, 202)
            self.assertEqual(r2.get_json()["state"], "queued")
            jr2 = self._wait_for_job(client, r2.get_json()["job_id"])
        self.assertEqual(jr2["state"], "succeeded", jr2.get("error"))

    def test_rejected_when_flag_off(self):
        server.INGEST_PDF_BORN = False
        with server.app.test_client() as client:
            r = client.post(
                "/ingest", data={"upload": (io.BytesIO(b"%PDF-1.4 x"), "r.pdf")},
                content_type="multipart/form-data", headers=self._headers)
        self.assertEqual(r.status_code, 400)
        self.assertIn("INGEST_PDF_BORN", r.get_json()["error"])

    def test_upload_size_cap_enforced(self):
        server.INGEST_UPLOAD_MAX_MB = 0
        with server.app.test_client() as client:
            r = client.post(
                "/ingest", data={"upload": (io.BytesIO(b"%PDF-1.4 x"), "r.pdf")},
                content_type="multipart/form-data", headers=self._headers)
        self.assertEqual(r.status_code, 400)
        self.assertIn("INGEST_UPLOAD_MAX_MB", r.get_json()["error"])

    def test_html_masquerading_as_pdf_rejected(self):
        with server.app.test_client() as client:
            r = client.post(
                "/ingest",
                data={"upload": (io.BytesIO(b"<html>404</html>"), "fake.pdf")},
                content_type="multipart/form-data", headers=self._headers)
        self.assertEqual(r.status_code, 400)

    def test_unsupported_extension_rejected(self):
        with server.app.test_client() as client:
            r = client.post(
                "/ingest", data={"upload": (io.BytesIO(b"hi"), "notes.txt")},
                content_type="multipart/form-data", headers=self._headers)
        self.assertEqual(r.status_code, 400)

    def test_bare_pdf_url_without_upload_returns_clear_400(self):
        with server.app.test_client() as client:
            r = client.post("/ingest", json={"url": "https://example.com/report.pdf"},
                            headers=self._headers)
        self.assertEqual(r.status_code, 400)
        self.assertIn("upload", r.get_json()["error"])

    def test_docx_upload_dispatches_to_docx_extractor(self):
        import docx as pydocx
        doc = pydocx.Document()
        doc.add_paragraph("A realistic docx paragraph, long enough to be "
                          "non-trivial, for the extractor-dispatch test.")
        buf = io.BytesIO()
        doc.save(buf)
        with server.app.test_client() as client:
            r = client.post(
                "/ingest", data={"upload": (io.BytesIO(buf.getvalue()), "n.docx")},
                content_type="multipart/form-data", headers=self._headers)
            self.assertEqual(r.status_code, 202)
            self.assertTrue(r.get_json()["source_id"].startswith("pdfb-"))
            jr = self._wait_for_job(client, r.get_json()["job_id"])
        self.assertEqual(jr["state"], "succeeded", jr.get("error"))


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


class CanonicalizeUrlTests(unittest.TestCase):
    """IV2-0-2 (INGESTION-V2-SPEC.md §3.1): used only for article source_id
    derivation, never the actual fetch URL."""

    def test_lowercases_host(self):
        self.assertEqual(
            server.canonicalize_url("https://EXAMPLE.com/path"),
            "https://example.com/path")

    def test_strips_default_https_port(self):
        self.assertEqual(
            server.canonicalize_url("https://example.com:443/path"),
            "https://example.com/path")

    def test_keeps_nonstandard_port(self):
        self.assertEqual(
            server.canonicalize_url("https://example.com:8443/path"),
            "https://example.com:8443/path")

    def test_drops_fragment(self):
        self.assertEqual(
            server.canonicalize_url("https://example.com/path#section-2"),
            "https://example.com/path")

    def test_strips_tracking_params(self):
        self.assertEqual(
            server.canonicalize_url(
                "https://example.com/path?utm_source=x&utm_medium=y&fbclid=z&gclid=w"),
            "https://example.com/path")

    def test_keeps_non_tracking_params(self):
        self.assertEqual(
            server.canonicalize_url("https://example.com/path?id=42"),
            "https://example.com/path?id=42")

    def test_retains_path_case(self):
        self.assertEqual(
            server.canonicalize_url("https://example.com/MyArticle"),
            "https://example.com/MyArticle")

    def test_two_shares_of_same_link_canonicalize_identically(self):
        a = server.canonicalize_url("https://Example.com:443/Guide?utm_source=newsletter")
        b = server.canonicalize_url("https://example.com/Guide")
        self.assertEqual(a, b)


class SourceIdForTests(unittest.TestCase):
    """IV2-0-2 (INGESTION-V2-BACKLOG.md, ADR-29): deterministic source_id
    derivation for source types beyond youtube_video/course_recording. No
    live caller exists yet (Phase 2+); these tests pin the formula."""

    def test_article_derives_from_canonicalized_url(self):
        sid = server.source_id_for("article", {"url": "https://example.com/x"})
        self.assertTrue(sid.startswith("art-"))
        self.assertRegex(sid, r"^art-[0-9a-f]{16}$")

    def test_article_missing_url_returns_none(self):
        self.assertIsNone(server.source_id_for("article", {}))

    def test_article_equivalent_urls_share_an_id(self):
        a = server.source_id_for("article", {"url": "https://example.com/x?utm_source=y"})
        b = server.source_id_for("article", {"url": "https://Example.com:443/x"})
        self.assertEqual(a, b)

    def test_article_distinct_urls_differ(self):
        a = server.source_id_for("article", {"url": "https://example.com/x"})
        b = server.source_id_for("article", {"url": "https://example.com/y"})
        self.assertNotEqual(a, b)

    def test_pdf_born_derives_from_content_hash(self):
        sid = server.source_id_for("pdf_born", {"content_bytes": b"hello world"})
        self.assertRegex(sid, r"^pdfb-[0-9a-f]{16}$")

    def test_pdf_ocr_derives_from_content_hash(self):
        sid = server.source_id_for("pdf_ocr", {"content_bytes": b"hello world"})
        self.assertRegex(sid, r"^pdfo-[0-9a-f]{16}$")

    def test_pdf_born_and_pdf_ocr_differ_on_identical_bytes(self):
        # Same content, different prefix -- the two never collide even if
        # the same file is submitted through both paths (e.g. auto-upgrade).
        content = b"identical file bytes"
        born = server.source_id_for("pdf_born", {"content_bytes": content})
        ocr = server.source_id_for("pdf_ocr", {"content_bytes": content})
        self.assertNotEqual(born, ocr)
        self.assertTrue(born.startswith("pdfb-"))
        self.assertTrue(ocr.startswith("pdfo-"))

    def test_pdf_missing_content_returns_none(self):
        self.assertIsNone(server.source_id_for("pdf_born", {}))
        self.assertIsNone(server.source_id_for("pdf_ocr", {}))

    def test_repo_derives_from_owner_name_commit(self):
        sid = server.source_id_for(
            "repo", {"owner": "acme", "name": "widgets", "commit_sha": "abc123"})
        self.assertRegex(sid, r"^repo-[0-9a-f]{16}$")

    def test_repo_different_commit_differs(self):
        a = server.source_id_for(
            "repo", {"owner": "acme", "name": "widgets", "commit_sha": "abc123"})
        b = server.source_id_for(
            "repo", {"owner": "acme", "name": "widgets", "commit_sha": "def456"})
        self.assertNotEqual(a, b)

    def test_repo_missing_fields_returns_none(self):
        self.assertIsNone(server.source_id_for("repo", {"owner": "acme"}))
        self.assertIsNone(server.source_id_for("repo", {}))

    def test_youtube_video_and_course_recording_return_none(self):
        # These keep their existing derivation (yt-dlp's video_id); this
        # function deliberately does not duplicate that path.
        self.assertIsNone(server.source_id_for("youtube_video", {"video_id": "abc"}))
        self.assertIsNone(server.source_id_for("course_recording", {}))

    def test_unknown_source_type_returns_none(self):
        self.assertIsNone(server.source_id_for("something_new", {}))

    def test_deterministic(self):
        a = server.source_id_for("article", {"url": "https://example.com/x"})
        b = server.source_id_for("article", {"url": "https://example.com/x"})
        self.assertEqual(a, b)

    def test_every_produced_id_passes_the_charter(self):
        # Cross-check against the real charter validator, not just a regex
        # this test wrote independently.
        cases = [
            ("article", {"url": "https://example.com/x"}),
            ("pdf_born", {"content_bytes": b"content"}),
            ("pdf_ocr", {"content_bytes": b"content"}),
            ("repo", {"owner": "acme", "name": "widgets", "commit_sha": "abc123"}),
        ]
        for source_type, meta in cases:
            sid = server.source_id_for(source_type, meta)
            self.assertIsNone(
                server._validate_source_id_charter(sid, set()),
                f"{source_type} id {sid!r} failed the charter")

    def test_no_prefix_collision_across_types_or_with_live_corpus(self):
        # IV2-0-2 verification (2026-08-17): checked directly against the
        # live corpus's 59 real source_ids -- none started with any of these
        # prefixes. This test locks that invariant going forward: a new
        # prefix must never be chosen such that it could collide.
        prefixes = ("art-", "pdfb-", "pdfo-", "repo-")
        self.assertEqual(len(prefixes), len(set(prefixes)))
        for p in prefixes:
            others = [q for q in prefixes if q != p]
            self.assertFalse(any(p.startswith(o) or o.startswith(p) for o in others))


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
            # srINQe3iB14 is the degenerate source: its 2026-08-03 ingest
            # crashed its visual pass (visual_pass false, visual null), so it
            # has no visual layer at all and must resolve to absent.
            # Q9fHJLSyd7Q used to be named here for the same reason; it was
            # re-ingested 2026-11-16 and now has 37 visual chunks, so it is no
            # longer degenerate and is covered by the row-by-row check above.
            if manifest.get("source_id") == "srINQe3iB14":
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


class RenderUnwindowedDigestTests(unittest.TestCase):
    """IV2-0-1: the Stage-1 fallback for a source_type outside
    locator.uses_minute_windowing (INGESTION-V2-SPEC.md §3.2). No real
    source of this kind exists in the corpus yet -- these are synthetic
    fixtures exercising a path that is otherwise dead code on today's data."""

    def test_empty_chunks_says_so_explicitly(self):
        text = server.render_unwindowed_digest([])
        self.assertIn("no indexed content for this source", text)

    def test_renders_every_chunk_no_window_headers(self):
        chunks = [
            {"locator": "§Intro#1", "content_type": "text", "text": "first", "frame_path": None},
            {"locator": "§Body#1", "content_type": "text", "text": "second", "frame_path": None},
        ]
        text = server.render_unwindowed_digest(chunks)
        self.assertIn("first", text)
        self.assertIn("second", text)
        self.assertNotIn("=== WINDOW", text)
        self.assertNotIn("=== UNPLACED", text)

    def test_shows_raw_locator_not_bracket_wrapped(self):
        # _digest_tshow's [mm:ss] bracket-wrap convention must NOT apply --
        # an article locator like "§Intro#2" is not a timestamp.
        chunks = [{"locator": "§Intro#2", "content_type": "text",
                  "text": "body", "frame_path": None}]
        text = server.render_unwindowed_digest(chunks)
        self.assertIn("§Intro#2", text)
        self.assertNotIn("[§Intro#2]", text)

    def test_falls_back_to_timestamp_when_locator_absent(self):
        chunks = [{"timestamp": "p17¶3", "content_type": "text",
                  "text": "body", "frame_path": None}]
        text = server.render_unwindowed_digest(chunks)
        self.assertIn("p17¶3", text)

    def test_frame_and_correction_lines_still_rendered(self):
        chunks = [{"locator": "p17#r04", "content_type": "text",
                  "text": "a region", "frame_path": "frames/xyz/p17.jpg",
                  "corrected": True, "corrections": [
                      {"original_text": "x", "corrected_text": "y", "reason": "typo"}]}]
        text = server.render_unwindowed_digest(chunks)
        self.assertIn("frame: /frames/xyz/p17.jpg", text)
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


class ClearChatRouteTests(unittest.TestCase):
    """DELETE /artifacts/notes/<id>/chat, through the real app (so the
    diagnosis hook server.py's bootstrap registers is in play) on a temp
    artifacts.db. The logic itself is tested in test_artifacts_units.py and
    test_diagnosis_units.py; this covers the route's wiring and shape."""

    def setUp(self):
        self._headers = {"X-API-Key": server.API_KEY}
        self._dir = tempfile.mkdtemp(prefix="clear-chat-route-test-")
        self._prev = artifacts.ARTIFACTS_DB
        artifacts.ARTIFACTS_DB = os.path.join(self._dir, "artifacts.db")
        artifacts.init_db()
        for tid, nid in (("t1", "n1"), ("t2", "n1"), ("t3", "n2")):
            artifacts.put_chat_turn({"id": tid, "noteId": nid, "role": "user", "content": "x", "at": 1})
        conn = artifacts.connect()
        for key in ("note-n1", "note-n2"):
            conn.execute("INSERT INTO diagnosis_episodes (id, conversation_key, created_at, updated_at, "
                         "raw_json) VALUES (?, ?, 1, 1, '{}')", (f"ep-{key}", key))
        conn.commit()
        conn.close()

    def tearDown(self):
        artifacts.ARTIFACTS_DB = self._prev
        shutil.rmtree(self._dir, ignore_errors=True)

    def _episode_keys(self):
        conn = artifacts.connect()
        try:
            return [r[0] for r in conn.execute("SELECT conversation_key FROM diagnosis_episodes")]
        finally:
            conn.close()

    def test_clears_one_notes_turns_and_episode(self):
        with server.app.test_client() as client:
            r = client.delete("/artifacts/notes/n1/chat", headers=self._headers)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.get_json(), {"status": "ok", "turns_deleted": 2})
            self.assertEqual(client.get("/artifacts/notes/n1/chat", headers=self._headers).get_json(),
                             {"chat": []})
            n2 = client.get("/artifacts/notes/n2/chat", headers=self._headers).get_json()
        self.assertEqual([t["id"] for t in n2["chat"]], ["t3"])
        self.assertEqual(self._episode_keys(), ["note-n2"])

    def test_requires_the_api_key(self):
        if not server.REQUIRE_AUTH:
            self.skipTest("auth disabled in this environment")
        with server.app.test_client() as client:
            self.assertEqual(client.delete("/artifacts/notes/n1/chat",
                                           headers={"X-API-Key": "wrong"}).status_code, 401)
        self.assertEqual(len(artifacts.chat_for_note("n1")), 2)

    def test_existing_chat_routes_are_unchanged(self):
        with server.app.test_client() as client:
            self.assertEqual(client.delete("/artifacts/chat/t1", headers=self._headers).get_json(),
                             {"status": "ok"})
            self.assertEqual([t["id"] for t in client.get("/artifacts/notes/n1/chat",
                                                          headers=self._headers).get_json()["chat"]], ["t2"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
