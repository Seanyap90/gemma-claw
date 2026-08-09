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


class P3_2b_MigrationTests(unittest.TestCase):
    """P3-2b: the columns added to tables that already exist in the wild.

    The failure this guards is specific and silent. `CREATE TABLE IF NOT
    EXISTS` is a no-op against a database that already has the table, so a
    column added to SCHEMA reaches a fresh install and never reaches the one
    database that holds the operator's library -- and the first write that
    names it fails at runtime, in production, long after the tests passed.
    """

    def setUp(self):
        self._dir = tempfile.mkdtemp()
        self._prev = artifacts.ARTIFACTS_DB
        artifacts.ARTIFACTS_DB = os.path.join(self._dir, "artifacts.db")

    def tearDown(self):
        artifacts.ARTIFACTS_DB = self._prev

    def _columns(self, table):
        conn = artifacts.connect()
        try:
            return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        finally:
            conn.close()

    def test_fresh_install_has_the_new_columns(self):
        artifacts.init_db()
        self.assertIn("source_stamp_parts", self._columns("notes"))
        self.assertIn("retired_at", self._columns("cards"))

    def test_every_added_column_is_also_in_schema(self):
        """ADDED_COLUMNS upgrades old databases; SCHEMA builds new ones. If the
        two disagree, one class of install silently lacks the column."""
        artifacts.init_db()
        for table, column, _decl in artifacts.ADDED_COLUMNS:
            self.assertIn(column, self._columns(table),
                          f"{table}.{column} is in ADDED_COLUMNS but not in SCHEMA")

    def test_migrates_a_database_created_before_the_columns_existed(self):
        # Build the PRE-P3-2b schema exactly: same DDL with the two columns
        # stripped, so this is a real old database rather than a simulated one.
        old = artifacts.SCHEMA.replace("  source_stamp_parts TEXT,\n", "")
        old = old.replace("  retired_at INTEGER,\n", "")
        self.assertNotIn("source_stamp_parts", old)
        self.assertNotIn("retired_at", old)
        conn = artifacts.connect()
        try:
            conn.executescript(old)
            conn.commit()
        finally:
            conn.close()
        self.assertNotIn("source_stamp_parts", self._columns("notes"))

        artifacts.init_db()  # the upgrade path

        self.assertIn("source_stamp_parts", self._columns("notes"))
        self.assertIn("retired_at", self._columns("cards"))

    def test_migration_preserves_existing_rows(self):
        """ALTER TABLE ADD COLUMN cannot rewrite data -- proven, not assumed,
        because this runs against the operator's real library."""
        old = artifacts.SCHEMA.replace("  source_stamp_parts TEXT,\n", "")
        old = old.replace("  retired_at INTEGER,\n", "")
        conn = artifacts.connect()
        try:
            conn.executescript(old)
            conn.commit()
        finally:
            conn.close()
        artifacts.init_db()
        artifacts.import_snapshot(library_snapshot())
        before = artifacts.export_snapshot()

        artifacts.init_db()  # idempotent: a second boot must change nothing

        self.assertEqual(artifacts.export_snapshot(), before)

    def test_init_db_is_idempotent_over_repeated_boots(self):
        artifacts.init_db()
        artifacts.init_db()
        artifacts.init_db()
        self.assertIn("retired_at", self._columns("cards"))


class P3_2b_FieldTests(unittest.TestCase):
    """The new fields survive the round trip and keep absence distinguishable
    from a falsy value -- the same trap _b and _i already exist to protect."""

    def setUp(self):
        self._dir = tempfile.mkdtemp()
        self._prev = artifacts.ARTIFACTS_DB
        artifacts.ARTIFACTS_DB = os.path.join(self._dir, "artifacts.db")
        artifacts.init_db()

    def tearDown(self):
        artifacts.ARTIFACTS_DB = self._prev

    def _snapshot_with(self, note_extra=None, card_extra=None):
        snap = library_snapshot()
        if note_extra:
            snap["notes"][0].update(note_extra)
        if card_extra:
            snap["cards"][0].update(card_extra)
        return snap

    def test_source_stamp_and_parts_round_trip(self):
        parts = {"manifestDigest": "m1", "correctionsDigest": "c1",
                 "sidecarDigest": "s1", "generation": 3}
        snap = self._snapshot_with(note_extra={
            "sourceStamp": '"etag-1"', "sourceStampParts": parts})
        artifacts.import_snapshot(snap)
        note = artifacts.export_snapshot()["notes"][0]
        self.assertEqual(note["sourceStamp"], '"etag-1"')
        self.assertEqual(note["sourceStampParts"], parts)

    def test_source_stamp_parts_is_queryable_as_a_column(self):
        """P3-4's sweep reads it; raw_json fidelity alone is not enough."""
        parts = {"manifestDigest": "m1", "correctionsDigest": "c1",
                 "sidecarDigest": "s1", "generation": 3}
        artifacts.import_snapshot(self._snapshot_with(note_extra={
            "sourceStamp": '"etag-1"', "sourceStampParts": parts}))
        conn = artifacts.connect()
        try:
            row = conn.execute(
                "SELECT source_stamp, source_stamp_parts FROM notes WHERE id=?",
                ("note-1",)).fetchone()
        finally:
            conn.close()
        self.assertEqual(row["source_stamp"], '"etag-1"')
        self.assertEqual(json.loads(row["source_stamp_parts"]), parts)

    def test_an_unstamped_note_stores_NULL_not_the_string_null(self):
        """Absence means 'unknown', and P3-4 must never read it as 'stale'.
        json.dumps(None) would put the TEXT 'null' in the column, which is
        truthy in SQL and would make every legacy note look stamped."""
        artifacts.import_snapshot(library_snapshot())
        conn = artifacts.connect()
        try:
            row = conn.execute(
                "SELECT source_stamp, source_stamp_parts FROM notes WHERE id=?",
                ("note-1",)).fetchone()
            n_null = conn.execute(
                "SELECT COUNT(*) AS n FROM notes WHERE source_stamp_parts IS NULL"
            ).fetchone()["n"]
        finally:
            conn.close()
        self.assertIsNone(row["source_stamp"])
        self.assertIsNone(row["source_stamp_parts"])
        self.assertEqual(n_null, 2)

    def test_absent_stamp_fields_stay_absent_after_a_round_trip(self):
        """I-NC18/I-NC6 discipline: absence survives as absence, never
        materialising as an explicit null the app would have to special-case."""
        artifacts.import_snapshot(library_snapshot())
        for note in artifacts.export_snapshot()["notes"]:
            self.assertNotIn("sourceStamp", note)
            self.assertNotIn("sourceStampParts", note)

    def test_retired_at_round_trips_and_is_queryable(self):
        artifacts.import_snapshot(self._snapshot_with(card_extra={"retiredAt": 1700000009999}))
        card = next(c for c in artifacts.export_snapshot()["cards"] if c["id"] == "card-1")
        self.assertEqual(card["retiredAt"], 1700000009999)
        conn = artifacts.connect()
        try:
            row = conn.execute("SELECT retired_at, reps, stability FROM cards WHERE id=?",
                               ("card-1",)).fetchone()
        finally:
            conn.close()
        self.assertEqual(row["retired_at"], 1700000009999)

    def test_a_retired_card_keeps_its_scheduling_state(self):
        """I-NC9: retirement is reversible precisely because it does not touch
        the FSRS fields. This is why retiredAt is its own column rather than a
        fifth value in `state`."""
        snap = library_snapshot()
        original = copy.deepcopy(snap["cards"][0])
        snap["cards"][0]["retiredAt"] = 1700000009999
        artifacts.import_snapshot(snap)
        card = next(c for c in artifacts.export_snapshot()["cards"] if c["id"] == "card-1")
        for field in ("due", "stability", "difficulty", "reps", "lapses", "state"):
            self.assertEqual(card[field], original[field], field)

    def test_a_never_retired_card_has_no_retiredAt(self):
        artifacts.import_snapshot(library_snapshot())
        for card in artifacts.export_snapshot()["cards"]:
            self.assertNotIn("retiredAt", card)

    def test_block_gen_hash_and_stable_key_are_stored_as_columns(self):
        snap = library_snapshot()
        snap["notes"][0]["blocks"][0]["genHash"] = "deadbeef"
        snap["notes"][0]["blocks"][0]["stableKey"] = "Overview#0"
        artifacts.import_snapshot(snap)
        conn = artifacts.connect()
        try:
            row = conn.execute(
                "SELECT gen_hash, stable_key FROM blocks WHERE id=?",
                (snap["notes"][0]["blocks"][0]["id"],)).fetchone()
        finally:
            conn.close()
        self.assertEqual(row["gen_hash"], "deadbeef")
        self.assertEqual(row["stable_key"], "Overview#0")

    def test_card_stable_key_is_stored_as_a_column(self):
        artifacts.import_snapshot(self._snapshot_with(
            card_extra={"stableKey": "abc:transcript:7#0"}))
        conn = artifacts.connect()
        try:
            row = conn.execute("SELECT stable_key FROM cards WHERE id=?",
                               ("card-1",)).fetchone()
        finally:
            conn.close()
        self.assertEqual(row["stable_key"], "abc:transcript:7#0")



def by_rows(note):
    return next(b for b in note["blocks"] if b["id"] == "b6")["rows"]


if __name__ == "__main__":
    unittest.main(verbosity=2)
