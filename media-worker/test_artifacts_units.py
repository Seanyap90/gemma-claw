#!/usr/bin/env python3
"""Round-trip tests for media-worker/artifacts.py (P3-1, NITRO-CKO-BACKLOG.md).

Unlike test_retrieval_units.py, this imports ONLY artifacts.py -- which pulls in
nothing heavier than json/os/sqlite3 -- so it runs on the host as well as in the
container:
    python3 media-worker/test_artifacts_units.py
    docker exec media-worker python3 /app/test_artifacts_units.py

What is actually being tested is ADR-4's reversibility claim. artifacts.py
normalizes an embedded block array into rows and splits optional fields across
typed columns; every one of those transformations is a chance to silently drop
something. A rollback that loses a field is not a rollback, so the bar here is
byte-equality of the snapshot after a full trip through SQLite, not "looks
about right".
"""
import copy
import json
import os
import tempfile
import unittest

import artifacts


def library_snapshot():
    """Deliberately built around the traps: falsy-but-present values, the
    False/absent split, null-vs-absent, and block ordering."""
    return {
        "kind": artifacts.SNAPSHOT_KIND,
        "version": artifacts.SNAPSHOT_VERSION,
        "folders": [{"id": "fold-1", "name": "Biology", "createdAt": 1700000000000}],
        "notes": [
            {
                "id": "note-1",
                "title": "Photosynthesis",
                "sourceKind": "youtube",
                "sourceText": "",
                "sourceId": "abc123XYZ_-",
                "sourceMeta": {"url": "https://youtu.be/abc123XYZ_-", "visualStatus": "complete"},
                "folderId": "fold-1",
                "createdAt": 1700000100000,
                "updatedAt": 1700000200000,
                "lastOpenedAt": 1700000300000,
                "blocks": [
                    {"id": "b1", "type": "heading1", "text": "Overview"},
                    {"id": "b2", "type": "paragraph", "text": "Verbatim from chunk zero.",
                     "sourceId": "abc123XYZ_-", "contentType": "transcript",
                     "chunkIndex": 0, "verbatim": True},
                    {"id": "b3", "type": "paragraph", "text": "Synthesized.",
                     "sourceId": "abc123XYZ_-", "verbatim": False},
                    {"id": "b4", "type": "todo", "text": "Revise", "checked": False},
                    {"id": "b5", "type": "todo", "text": "Re-watch", "checked": True},
                    {"id": "b6", "type": "table", "text": "",
                     "rows": [["Input", "Output"], ["CO2", "Glucose"]]},
                    {"id": "b7", "type": "frame", "text": "[03:45]",
                     "framePath": "frames/abc123XYZ_-/f_007.jpg"},
                ],
            },
            {
                "id": "note-2", "title": "Hand-written", "sourceKind": "blank",
                "sourceText": "", "blocks": [{"id": "b8", "type": "paragraph", "text": "Mine."}],
                "createdAt": 1700000400000, "updatedAt": 1700000400000,
                "lastOpenedAt": 1700000400000,
            },
        ],
        "cards": [
            {"id": "card-1", "noteId": "note-1", "front": "What drives photosynthesis?",
             "back": "Light", "topic": "Light", "due": 1800000000000,
             "stability": 37.4219, "difficulty": 5.1234, "reps": 5, "lapses": 1,
             "lastReview": 1799000000000, "state": "review",
             "sourceId": "abc123XYZ_-", "contentType": "transcript", "chunkIndex": 0,
             "framePath": None, "verbatim": True},
            {"id": "card-2", "noteId": "note-1", "front": "Which pigment?",
             "back": "Chlorophyll", "topic": "Pigments", "due": 1700000500000,
             "stability": 0, "difficulty": 0, "reps": 0, "lapses": 0, "state": "new"},
        ],
        "chat": [
            {"id": "t1", "noteId": "note-1", "role": "user",
             "content": "Why blue and red?", "at": 1700000600000},
            {"id": "t2", "noteId": "note-1", "role": "assistant",
             "content": "Chlorophyll absorbs there.", "at": 1700000600500},
        ],
    }


class ArtifactsRoundTripTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.mkdtemp()
        self._prev = artifacts.ARTIFACTS_DB
        artifacts.ARTIFACTS_DB = os.path.join(self._dir, "artifacts.db")
        artifacts.init_db()

    def tearDown(self):
        artifacts.ARTIFACTS_DB = self._prev

    def test_import_reports_per_table_counts(self):
        counts = artifacts.import_snapshot(library_snapshot())
        self.assertEqual(counts, {"notes": 2, "blocks": 8, "cards": 2,
                                  "chat": 2, "folders": 1})
        self.assertEqual(artifacts.stats(), {"folders": 1, "notes": 2, "blocks": 8,
                                             "cards": 2, "chat_turns": 2})

    def test_full_round_trip_is_exact(self):
        """The whole point of P3-1: what comes out equals what went in."""
        original = library_snapshot()
        artifacts.import_snapshot(copy.deepcopy(original))
        out = artifacts.export_snapshot()

        self.assertEqual(out["kind"], original["kind"])
        self.assertEqual(out["version"], original["version"])
        for key in ("notes", "folders", "cards", "chat"):
            self.assertEqual(out[key], original[key], f"{key} did not round-trip exactly")

    def test_falsy_and_absent_values_survive(self):
        artifacts.import_snapshot(library_snapshot())
        note = next(n for n in artifacts.export_snapshot()["notes"] if n["id"] == "note-1")
        by_id = {b["id"]: b for b in note["blocks"]}

        # chunk 0 is a real chunk, not a missing one.
        self.assertEqual(by_id["b2"]["chunkIndex"], 0)
        self.assertIs(by_id["b2"]["verbatim"], True)
        # verbatim False must stay False, never collapse into absent.
        self.assertIs(by_id["b3"]["verbatim"], False)
        # todo state is user state (I-NC10).
        self.assertIs(by_id["b4"]["checked"], False)
        self.assertIs(by_id["b5"]["checked"], True)
        # I-NC18: a missing merge key IS the user-authored signal and must come
        # back missing, not as None/"".
        for block in note["blocks"]:
            self.assertNotIn("genHash", block)
            self.assertNotIn("stableKey", block)

    def test_block_order_survives_normalization(self):
        artifacts.import_snapshot(library_snapshot())
        note = next(n for n in artifacts.export_snapshot()["notes"] if n["id"] == "note-1")
        self.assertEqual([b["id"] for b in note["blocks"]],
                         ["b1", "b2", "b3", "b4", "b5", "b6", "b7"])
        self.assertEqual(by_rows(note), [["Input", "Output"], ["CO2", "Glucose"]])

    def test_fsrs_scheduling_survives_on_a_five_review_card(self):
        """P3-1's stated acceptance bar: >=1 card with >=5 reviews."""
        artifacts.import_snapshot(library_snapshot())
        card = next(c for c in artifacts.export_snapshot()["cards"] if c["id"] == "card-1")
        self.assertEqual(card["reps"], 5)
        self.assertEqual(card["lapses"], 1)
        self.assertEqual(card["due"], 1800000000000)
        self.assertEqual(card["lastReview"], 1799000000000)
        self.assertEqual(card["state"], "review")
        # Floats must not drift through REAL columns / JSON.
        self.assertEqual(card["stability"], 37.4219)
        self.assertEqual(card["difficulty"], 5.1234)
        # An explicit null framePath is distinct from having no provenance.
        self.assertIsNone(card["framePath"])
        self.assertIn("framePath", card)
        # ...and a card with no provenance at all carries none of those keys.
        plain = next(c for c in artifacts.export_snapshot()["cards"] if c["id"] == "card-2")
        for key in ("sourceId", "contentType", "chunkIndex", "framePath", "verbatim"):
            self.assertNotIn(key, plain)

    def test_import_is_replace_all_not_append(self):
        artifacts.import_snapshot(library_snapshot())
        smaller = library_snapshot()
        smaller["notes"] = smaller["notes"][:1]
        smaller["cards"] = []
        smaller["chat"] = []
        artifacts.import_snapshot(smaller)
        stats = artifacts.stats()
        self.assertEqual(stats["notes"], 1)
        self.assertEqual(stats["cards"], 0)
        self.assertEqual(stats["chat_turns"], 0)
        # blocks belonging to the dropped note must go with it, not orphan.
        self.assertEqual(stats["blocks"], 7)

    def test_reimport_is_idempotent(self):
        artifacts.import_snapshot(library_snapshot())
        first = artifacts.export_snapshot()
        artifacts.import_snapshot(library_snapshot())
        self.assertEqual(artifacts.export_snapshot(), first)

    def test_rejects_foreign_or_future_payloads(self):
        with self.assertRaises(ValueError):
            artifacts.import_snapshot({"kind": "something-else", "version": 1})
        with self.assertRaises(ValueError):
            artifacts.import_snapshot({"kind": artifacts.SNAPSHOT_KIND, "version": 99})
        with self.assertRaises(ValueError):
            artifacts.import_snapshot([])

    def test_a_rejected_import_leaves_the_store_untouched(self):
        artifacts.import_snapshot(library_snapshot())
        before = artifacts.export_snapshot()
        with self.assertRaises(ValueError):
            artifacts.import_snapshot({"kind": "nope", "version": 1})
        self.assertEqual(artifacts.export_snapshot(), before)

    def test_a_failed_import_rolls_back_wholesale(self):
        """One transaction: a snapshot that blows up partway must not leave a
        half-migrated library behind (the state an operator cannot reason
        about)."""
        artifacts.import_snapshot(library_snapshot())
        before = artifacts.export_snapshot()

        broken = library_snapshot()
        del broken["notes"][1]["id"]  # KeyError mid-insert, after note-1 landed
        with self.assertRaises(KeyError):
            artifacts.import_snapshot(broken)

        self.assertEqual(artifacts.export_snapshot(), before)

    def test_columns_are_populated_for_p3_4_and_p3_5_queries(self):
        """raw_json carries fidelity; the typed columns SPEC §6.6 names have to
        actually be queryable, or staleness/regeneration can't use them."""
        artifacts.import_snapshot(library_snapshot())
        conn = artifacts.connect()
        try:
            row = conn.execute(
                "SELECT source_id, content_type, chunk_index, verbatim, gen_hash, stable_key "
                "FROM blocks WHERE id='b2'").fetchone()
            self.assertEqual(row["source_id"], "abc123XYZ_-")
            self.assertEqual(row["content_type"], "transcript")
            self.assertEqual(row["chunk_index"], 0)
            self.assertEqual(row["verbatim"], 1)
            self.assertIsNone(row["gen_hash"])    # I-NC18 user-authored signal
            self.assertIsNone(row["stable_key"])
            self.assertIs(
                conn.execute("SELECT verbatim FROM blocks WHERE id='b3'").fetchone()[0], 0)
            card = conn.execute(
                "SELECT reps, state, due FROM cards WHERE id='card-1'").fetchone()
            self.assertEqual((card["reps"], card["state"], card["due"]),
                             (5, "review", 1800000000000))
            self.assertEqual(
                [r["id"] for r in conn.execute(
                    "SELECT id FROM blocks WHERE note_id='note-1' ORDER BY position")],
                ["b1", "b2", "b3", "b4", "b5", "b6", "b7"])
        finally:
            conn.close()

    def test_export_of_an_empty_store_is_a_valid_empty_snapshot(self):
        out = artifacts.export_snapshot()
        self.assertEqual(out["kind"], artifacts.SNAPSHOT_KIND)
        self.assertEqual((out["notes"], out["folders"], out["cards"], out["chat"]),
                         ([], [], [], []))


def by_rows(note):
    return next(b for b in note["blocks"] if b["id"] == "b6")["rows"]


if __name__ == "__main__":
    unittest.main(verbosity=2)
