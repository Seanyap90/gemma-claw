"""Unit tests for correction_anchors.py (CKO_CORRECTION_ANCHORS).

Pure: imports only correction_anchors and locator, so it runs without the
server's model/Flask side effects. Fixtures are synthetic and topic-free.
"""
import unittest

import correction_anchors as A

NOW = "2026-11-04T00:00:00Z"


def ch(ct, idx, loc, text, st="youtube_video"):
    return {"content_type": ct, "chunk_index": idx, "locator": loc, "text": text,
            "source_type": st}


def rec(ct, idx, orig, corr, created="2026-11-01T00:00:00Z", status="active"):
    return {"source_id": "src01", "content_type": ct, "chunk_index": idx,
            "original_text": orig, "corrected_text": corr, "reason": "r",
            "status": status, "created": created}


def legacy_by_key(records):
    """Exactly what server.py built before anchors existed."""
    out = {}
    for r in records:
        out.setdefault((r.get("content_type"), r.get("chunk_index")), []).append(r)
    return out


def anchored(records, chunks):
    anchors, _, _ = A.anchor_records(records, chunks, {}, NOW)
    return anchors


def status_of(report, orig):
    return next((r["status"], r["reason"], r["resolved_index"])
                for r in report if r["original_text"] == orig)


SLIDE = ("[14:44] The effect can be one of three values. The flag WidgetRestrictMode "
         "is shown on the slide next to the command line.")


class LegacyEquivalence(unittest.TestCase):
    """Turning the flag on must change nothing until chunks actually move."""

    def test_unchanged_chunks_resolve_to_the_legacy_keys(self):
        chunks = [ch("visual", 1, "[01:35]", "[01:35] alpha beta gamma delta"),
                  ch("visual", 2, "[02:06]", "[02:06] the value prefix is shown here"),
                  ch("transcript", 1, "[00:00]", "[00:00] welcome to the series CK 2024"),
                  ch("visual", 3, "[14:44]", SLIDE)]
        records = [rec("visual", 2, "value prefix", "value is optional"),
                   rec("transcript", 1, "CK 2024", "CKA 2024"),
                   rec("visual", 3, "WidgetRestrictMode", "WidgetEvict")]
        by_key, report = A.resolve(records, chunks, anchored(records, chunks))
        self.assertEqual(by_key, legacy_by_key(records))
        self.assertTrue(all(r["status"] == "in_place" for r in report))

    def test_unanchored_records_behave_exactly_as_before(self):
        chunks = [ch("visual", 1, "[01:00]", "[01:00] foo bar")]
        records = [rec("visual", 1, "foo", "baz"), rec("visual", 7, "zzz", "yyy")]
        by_key, report = A.resolve(records, chunks, {})
        self.assertEqual(by_key, legacy_by_key(records))
        self.assertEqual({r["status"] for r in report}, {"unanchored"})

    def test_unanchored_report_flags_corrections_already_doing_nothing(self):
        chunks = [ch("visual", 1, "[01:00]", "[01:00] foo bar")]
        records = [rec("visual", 1, "foo", "baz"),        # applies today
                   rec("visual", 1, "absent", "x"),       # text gone: silent no-op today
                   rec("visual", 7, "zzz", "yyy")]        # no chunk at all
        by_key, report = A.resolve(records, chunks, {})
        self.assertEqual(by_key, legacy_by_key(records))  # serving is unchanged
        self.assertEqual(A.summarize(report), {"unanchored": 1, "unanchored:text_absent": 1,
                                               "unanchored:no_chunk": 1})

    def test_inactive_records_pass_through_unreported(self):
        chunks = [ch("visual", 1, "[01:00]", "[01:00] foo bar")]
        records = [rec("visual", 1, "foo", "baz", status="proposed")]
        by_key, report = A.resolve(records, chunks, anchored(records, chunks))
        self.assertEqual(by_key, legacy_by_key(records))
        self.assertEqual(report, [])


class Renumbering(unittest.TestCase):
    def setUp(self):
        self.before = [ch("visual", 12, "[07:22]", "[07:22] previous slide text"),
                       ch("visual", 13, "[14:44]", SLIDE)]
        self.records = [rec("visual", 13, "WidgetRestrictMode", "WidgetEvict")]
        self.anchors = anchored(self.records, self.before)

    def test_same_place_new_index_moves(self):
        # A re-read finds 7 more content frames earlier: the slide is now #20.
        after = [ch("visual", 13, "[09:00]", "[09:00] a frame that used to be silent"),
                 ch("visual", 20, "[14:44]", SLIDE)]
        by_key, report = A.resolve(self.records, after, self.anchors)
        self.assertEqual(status_of(report, "WidgetRestrictMode"), ("moved", "same_place", 20))
        self.assertIn(("visual", 20), by_key)
        self.assertNotIn(("visual", 13), by_key)

    def test_one_second_label_drift_is_the_same_place(self):
        after = [ch("visual", 20, "[14:43]", SLIDE.replace("[14:44]", "[14:43]"))]
        _, report = A.resolve(self.records, after, self.anchors)
        self.assertEqual(status_of(report, "WidgetRestrictMode")[:2], ("moved", "same_place"))

    def test_a_different_frame_is_not_the_same_place(self):
        self.assertFalse(A.same_place("youtube_video", "[14:44]", "[14:47]"))
        self.assertTrue(A.same_place("youtube_video", "[14:44]", "[14:46]"))

    def test_reread_fixed_it_is_not_needed(self):
        after = [ch("visual", 20, "[14:44]", SLIDE.replace("WidgetRestrictMode", "WidgetEvict"))]
        by_key, report = A.resolve(self.records, after, self.anchors)
        self.assertEqual(status_of(report, "WidgetRestrictMode")[:2],
                         ("not_needed", "corrected_text_present"))
        self.assertEqual(by_key, {})

    def test_text_gone_at_its_place_is_detached_and_reported(self):
        after = [ch("visual", 20, "[14:44]", "[14:44] an entirely different reading")]
        by_key, report = A.resolve(self.records, after, self.anchors)
        self.assertEqual(status_of(report, "WidgetRestrictMode")[:2], ("detached", "text_gone"))
        self.assertEqual(by_key, {})

    def test_place_gone_is_detached_and_reported(self):
        after = [ch("visual", 13, "[20:00]", "[20:00] unrelated")]
        by_key, report = A.resolve(self.records, after, self.anchors)
        self.assertEqual(status_of(report, "WidgetRestrictMode")[:2], ("detached", "place_gone"))
        self.assertEqual(by_key, {})


class MisAttachmentGuard(unittest.TestCase):
    """The failure the legacy key cannot prevent: after renumbering, a SHORT
    original_text happens to occur in whatever chunk now holds the stored
    index, at a different place. Legacy would apply it there; anchors must not."""

    def test_short_string_at_stored_index_but_wrong_place_is_not_applied(self):
        before = [ch("visual", 5, "[05:00]", "[05:00] run Test* against the suite of units")]
        records = [rec("visual", 5, "Test*", "Test")]
        anchors = anchored(records, before)
        after = [ch("visual", 5, "[02:00]", "[02:00] the menu lists Test* among several entries"),
                 ch("visual", 9, "[05:00]", "[05:00] the frame now reads something else")]
        by_key, report = A.resolve(records, after, anchors)
        # Legacy would have applied it at index 5, on the wrong frame:
        self.assertIn(("visual", 5), legacy_by_key(records))
        self.assertNotIn(("visual", 5), by_key)
        self.assertEqual(status_of(report, "Test*")[:2], ("detached", "ambiguous"))

    def test_short_string_recurring_with_similar_context_is_ambiguous(self):
        before = [ch("visual", 3, "[03:00]", "[03:00] version 1.0 released")]
        records = [rec("visual", 3, "1.0", "USERS")]
        anchors = anchored(records, before)
        after = [ch("visual", 4, "[04:00]", "[04:00] version 1.0 released"),
                 ch("visual", 8, "[08:00]", "[08:00] version 1.0 released")]
        by_key, report = A.resolve(records, after, anchors)
        self.assertEqual(by_key, {})
        self.assertEqual(status_of(report, "1.0")[:2], ("detached", "ambiguous"))

    def test_lost_anchor_is_never_applied(self):
        before = [ch("visual", 3, "[03:00]", "[03:00] no trace of the patched text")]
        records = [rec("visual", 3, "WidgetRestrictMode", "WidgetEvict")]
        anchors = anchored(records, before)
        self.assertTrue(next(iter(anchors.values()))["lost"])
        after = [ch("visual", 3, "[03:00]", SLIDE)]  # text now present by coincidence
        by_key, report = A.resolve(records, after, anchors)
        self.assertEqual(by_key, {})
        self.assertEqual(status_of(report, "WidgetRestrictMode")[:2], ("detached", "lost"))


class QuoteFallback(unittest.TestCase):
    def test_long_text_with_identical_context_follows_a_rewindowed_transcript(self):
        line = ("so first we create the namespace and then the quota object is applied "
                "and we check it with describe")
        before = [ch("transcript", 4, "[03:35]", "[03:35] " + line)]
        records = [rec("transcript", 4, "the quota object is applied", "the quota is applied")]
        anchors = anchored(records, before)
        after = [ch("transcript", 4, "[03:00]", "[03:00] intro words here"),
                 ch("transcript", 5, "[04:10]", "[04:10] " + line)]
        by_key, report = A.resolve(records, after, anchors)
        self.assertEqual(status_of(report, "the quota object is applied"), ("moved", "quote", 5))
        self.assertIn(("transcript", 5), by_key)


class MediaAgnostic(unittest.TestCase):
    def test_pdf_and_article_locators(self):
        self.assertTrue(A.same_place("pdf_born", "p3¶0", "p3¶0"))
        self.assertFalse(A.same_place("pdf_born", "p3¶0", "p3¶1"))
        self.assertTrue(A.same_place("article", "§Intro#0", "§Intro#0"))
        self.assertFalse(A.same_place("article", "§Intro#0", "§Setup#0"))
        self.assertFalse(A.same_place("pdf_born", None, "p3¶0"))

    def test_pdf_renumbered_paragraph_moves_by_place(self):
        para = "Section text: the retention window defaults to seven days for all logs."
        before = [ch("text", 4, "p3¶2", para, st="pdf_born")]
        records = [rec("text", 4, "seven days", "fourteen days")]
        anchors = anchored(records, before)
        after = [ch("text", 2, "p2¶0", "Earlier page now extracted.", st="pdf_born"),
                 ch("text", 6, "p3¶2", para, st="pdf_born")]
        by_key, report = A.resolve(records, after, anchors)
        self.assertEqual(status_of(report, "seven days"), ("moved", "same_place", 6))


class Anchoring(unittest.TestCase):
    def test_anchor_carries_locator_and_context(self):
        a = A.make_anchor(ch("visual", 1, "[14:44]", SLIDE), "WidgetRestrictMode", NOW)
        self.assertEqual(a["locator"], "[14:44]")
        self.assertTrue(SLIDE.find(a["prefix"] + "WidgetRestrictMode" + a["suffix"]) >= 0)
        self.assertLessEqual(len(a["prefix"]), A.CONTEXT)
        self.assertLessEqual(len(a["suffix"]), A.CONTEXT)
        self.assertNotIn("lost", a)

    def test_missing_chunk_and_absent_text_are_marked_lost(self):
        chunks = [ch("visual", 1, "[01:00]", "[01:00] foo")]
        records = [rec("visual", 1, "absent", "x"), rec("visual", 9, "foo", "x")]
        anchors, added, lost = A.anchor_records(records, chunks, {}, NOW)
        self.assertEqual((added, lost), (0, 2))
        self.assertTrue(all(a["lost"] for a in anchors.values()))

    def test_anchoring_is_idempotent_and_never_rewrites_an_anchor(self):
        chunks = [ch("visual", 1, "[01:00]", "[01:00] foo bar")]
        records = [rec("visual", 1, "foo", "baz")]
        first, added, _ = A.anchor_records(records, chunks, {}, NOW)
        self.assertEqual(added, 1)
        moved = [ch("visual", 1, "[01:00]", "[01:00] totally different now")]
        second, added2, lost2 = A.anchor_records(records, moved, first, "LATER")
        self.assertEqual((added2, lost2), (0, 0))
        self.assertEqual(second, first)

    def test_record_key_separates_same_second_records_on_one_chunk(self):
        a = rec("visual", 13, "one", "x", created="2026-11-01T09:12:23Z")
        b = rec("visual", 13, "two", "y", created="2026-11-01T09:12:23Z")
        self.assertNotEqual(A.record_key(a), A.record_key(b))


class ShortBoundaryGuard(unittest.TestCase):
    """A short original_text must not be applied when it matches only as a
    fragment of a longer run at its place (the live 'COPY .' into 'COPY ..'
    mangling). It goes to the review list instead."""

    def test_same_class_boundaries(self):
        self.assertTrue(A._same_class(".", "."))     # symbol run continues
        self.assertTrue(A._same_class("a", "b"))     # word continues
        self.assertFalse(A._same_class(" ", "."))    # whitespace is a boundary
        self.assertFalse(A._same_class("a", "."))    # class change is a boundary
        self.assertFalse(A._same_class("", "."))     # start/end of text

    def test_occurrence_clean(self):
        self.assertFalse(A._occurrence_clean("WORKDIR /app COPY .. RUN", "COPY ."))
        self.assertTrue(A._occurrence_clean("WORKDIR /app COPY . RUN", "COPY ."))
        self.assertTrue(A._occurrence_clean("series CK 2024 and", "CK 2024"))
        self.assertFalse(A._occurrence_clean("a DECK 2024 x", "CK 2024"))

    def test_short_fragment_at_place_detaches_for_review(self):
        # Anchored against the old read; the re-read renders the same line as a
        # longer run ('COPY ..') at the same place, renumbered 12 -> 16.
        old = [ch("visual", 12, "[16:02]", "[16:02] WORKDIR /app COPY . RUN yarn")]
        new = [ch("visual", 16, "[16:02]", "[16:02] WORKDIR /app COPY .. RUN yarn")]
        records = [rec("visual", 12, "COPY .", "COPY . .")]
        by_key, report = A.resolve(records, new, anchored(records, old))
        self.assertEqual(status_of(report, "COPY ."), ("detached", "short_boundary", None))
        self.assertEqual(by_key, {})  # not applied anywhere

    def test_short_clean_at_place_still_applies(self):
        # Control: the re-read keeps the clean, space-bounded 'COPY . ' -> apply.
        old = [ch("visual", 12, "[16:02]", "[16:02] WORKDIR /app COPY . RUN yarn")]
        new = [ch("visual", 16, "[16:02]", "[16:02] WORKDIR /app COPY . RUN yarn")]
        records = [rec("visual", 12, "COPY .", "COPY . .")]
        by_key, report = A.resolve(records, new, anchored(records, old))
        self.assertEqual(status_of(report, "COPY ."), ("moved", "same_place", 16))
        self.assertEqual(by_key, {("visual", 16): records})

    def test_short_space_bounded_word_still_applies(self):
        # 'CK 2024' (7 chars) is short but space-bounded -> must keep applying.
        old = [ch("transcript", 1, "[00:00]", "[00:00] welcome to the series CK 2024 today")]
        new = [ch("transcript", 1, "[00:00]", "[00:00] welcome to the series CK 2024 today")]
        records = [rec("transcript", 1, "CK 2024", "CKA 2024")]
        _by_key, report = A.resolve(records, new, anchored(records, old))
        self.assertEqual(status_of(report, "CK 2024"), ("in_place", None, 1))

    def test_long_original_fragment_is_not_guarded(self):
        # The guard is scoped to short originals; a >= QUOTE_SHORT_LEN original
        # that happens to be a fragment still applies (unchanged behaviour).
        long_orig = "COPY everything ."       # 17 chars, >= QUOTE_SHORT_LEN
        old = [ch("visual", 2, "[02:00]", "[02:00] COPY everything . here")]
        new = [ch("visual", 2, "[02:00]", "[02:00] COPY everything .. here")]
        records = [rec("visual", 2, long_orig, long_orig + " .")]
        by_key, report = A.resolve(records, new, anchored(records, old))
        self.assertEqual(status_of(report, long_orig)[0], "in_place")
        self.assertEqual(by_key, {("visual", 2): records})

    def test_short_fragment_moved_elsewhere_detaches(self):
        # Branch 3 (quote move): the short original only exists as a fragment at
        # a different chunk -> must detach, never apply the mangled move.
        old = [ch("visual", 5, "[05:00]", "[05:00] alpha COPY . omega unique-tail-xyz")]
        new = [ch("visual", 5, "[05:00]", "[05:00] totally different content here"),
               ch("visual", 9, "[09:00]", "[09:00] alpha COPY .. omega unique-tail-xyz")]
        records = [rec("visual", 5, "COPY .", "COPY . .")]
        by_key, report = A.resolve(records, new, anchored(records, old))
        st, reason, _ = status_of(report, "COPY .")
        self.assertEqual(st, "detached")
        self.assertIn(reason, ("short_boundary", "text_gone", "place_gone", "ambiguous"))
        self.assertEqual(by_key, {})  # never applied


if __name__ == "__main__":
    unittest.main()
