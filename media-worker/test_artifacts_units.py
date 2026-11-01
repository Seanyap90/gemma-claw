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


class WriteTransactionConcurrencyTests(unittest.TestCase):
    """P3-3a (NITRO-CKO-BACKLOG.md). A1: the read-modify-write race, reproduced
    with real threads and real connections -- not mocked, because the bug
    lives in SQLite's/Python's actual transaction semantics, and a mock would
    silently assume away the exact thing being tested. Verified live against
    this container's Python 3.10.12 / SQLite 3.37.2 before being written down
    here (NITRO-CKO-P3-3-EXPLAINER.md Sec 5.1).

    The scenario mirrors regeneration: a slow reader-then-writer (standing in
    for an LLM call between the read and the write) racing a fast
    reader-then-writer that finishes entirely inside the slow one's wait.
    """

    def setUp(self):
        self._dir = tempfile.mkdtemp()
        self._prev = artifacts.ARTIFACTS_DB
        artifacts.ARTIFACTS_DB = os.path.join(self._dir, "artifacts.db")
        conn = artifacts.connect()
        try:
            conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
            conn.execute("INSERT INTO t (id, v) VALUES (1, 'orig')")
            conn.commit()
        finally:
            conn.close()

    def tearDown(self):
        artifacts.ARTIFACTS_DB = self._prev

    def _run_race(self, slow_writer, fast_writer):
        """Runs `slow_writer` (starts immediately) and `fast_writer` (starts
        after a short head start, finishes well before the slow one) as real
        threads against the same database file, then returns the final
        value. Timings are generous (1.5s / 0.3s) precisely so this is not a
        flaky race that depends on scheduling luck -- the fast writer must
        reliably finish inside the slow writer's sleep for the test to prove
        anything."""
        import threading
        import time

        errors = []

        def run(target, delay):
            if delay:
                time.sleep(delay)
            try:
                target()
            except Exception as e:  # noqa: BLE001 -- captured for assertion, not swallowed
                errors.append(e)

        t_slow = threading.Thread(target=run, args=(slow_writer, 0))
        t_fast = threading.Thread(target=run, args=(fast_writer, 0.3))
        t_slow.start()
        t_fast.start()
        t_slow.join(timeout=10)
        t_fast.join(timeout=10)

        conn = artifacts.connect()
        try:
            final = conn.execute("SELECT v FROM t WHERE id=1").fetchone()["v"]
        finally:
            conn.close()
        return final, errors

    def test_plain_read_then_write_silently_loses_the_concurrent_update(self):
        """Pins the CURRENT (broken, pre-P3-3a) behavior of the naive shape
        this backlog task replaces -- exercises artifacts.connect() directly,
        the same connection every other read/write route in this module
        already uses, to prove the bug lives in the naive pattern and not in
        write_transaction() (which does not exist to be broken yet at this
        point in the test)."""
        import time

        def slow():
            conn = artifacts.connect()
            row = conn.execute("SELECT v FROM t WHERE id=1").fetchone()
            time.sleep(1.5)  # stands in for an LLM call between read and write
            conn.execute("UPDATE t SET v=? WHERE id=1", (row["v"] + "+SLOW",))
            conn.commit()
            conn.close()

        def fast():
            conn = artifacts.connect()
            row = conn.execute("SELECT v FROM t WHERE id=1").fetchone()
            conn.execute("UPDATE t SET v=? WHERE id=1", (row["v"] + "+FAST",))
            conn.commit()
            conn.close()

        final, errors = self._run_race(slow, fast)
        self.assertEqual(errors, [], "expected no exceptions -- the loss is silent")
        # THE BUG: slow's write is computed from a snapshot taken before fast
        # committed, so slow's commit overwrites fast's -- fast's edit is gone
        # with no error anywhere. This assertion documents today's actual
        # (wrong) behavior; it is not what P3-3a code should produce.
        self.assertEqual(final, "orig+SLOW", "if this fails, the naive race stopped losing updates")

    def test_write_transaction_preserves_both_concurrent_writes(self):
        """The fix. Must pass; this is what every /artifacts/* read-then-write
        route has to use instead of connect()."""
        import time

        def slow():
            with artifacts.write_transaction() as conn:
                row = conn.execute("SELECT v FROM t WHERE id=1").fetchone()
                time.sleep(1.5)
                conn.execute("UPDATE t SET v=? WHERE id=1", (row["v"] + "+SLOW",))

        def fast():
            with artifacts.write_transaction() as conn:
                row = conn.execute("SELECT v FROM t WHERE id=1").fetchone()
                conn.execute("UPDATE t SET v=? WHERE id=1", (row["v"] + "+FAST",))

        final, errors = self._run_race(slow, fast)
        self.assertEqual(errors, [], "a competing writer should block, not raise")
        # Both edits must survive. fast finishes and commits while slow is
        # still asleep; slow's BEGIN IMMEDIATE (taken before slow's own read)
        # forces fast to wait for slow, so fast's read -- once it finally
        # runs -- sees slow's already-committed value.
        self.assertEqual(final, "orig+SLOW+FAST")

    def test_write_transaction_rolls_back_on_exception(self):
        with self.assertRaises(ValueError):
            with artifacts.write_transaction() as conn:
                conn.execute("UPDATE t SET v='should not stick' WHERE id=1")
                raise ValueError("simulated failure mid-transaction")

        conn = artifacts.connect()
        try:
            row = conn.execute("SELECT v FROM t WHERE id=1").fetchone()
        finally:
            conn.close()
        self.assertEqual(row["v"], "orig", "a raised exception must roll back, not partially commit")

    def test_write_transaction_does_not_hold_the_lock_after_the_with_block(self):
        """Guards against a leaked lock (e.g. forgetting to close/commit)
        starving every other writer -- the exact WAL one-writer-at-a-time
        failure Sec 5.2 warns about."""
        with artifacts.write_transaction() as conn:
            conn.execute("UPDATE t SET v='inside' WHERE id=1")

        # A second write_transaction() immediately after must not block --
        # if it does, this test will hang or fail on the outer timeout.
        with artifacts.write_transaction() as conn:
            conn.execute("UPDATE t SET v='after' WHERE id=1")

        conn = artifacts.connect()
        try:
            row = conn.execute("SELECT v FROM t WHERE id=1").fetchone()
        finally:
            conn.close()
        self.assertEqual(row["v"], "after")


class NoteGetPutTests(unittest.TestCase):
    """P3-3 core CRUD, first slice (NITRO-CKO-BACKLOG.md): get_note/put_note/
    note_etag. Exercises P3-3a (write_transaction), P3-3b (If-Match/412) and
    P3-3d (raw_json coupling) together, since the real PUT handler needs all
    three at once."""

    def setUp(self):
        self._dir = tempfile.mkdtemp()
        self._prev = artifacts.ARTIFACTS_DB
        artifacts.ARTIFACTS_DB = os.path.join(self._dir, "artifacts.db")
        artifacts.init_db()

    def tearDown(self):
        artifacts.ARTIFACTS_DB = self._prev

    def _note(self, **over):
        note = copy.deepcopy(library_snapshot()["notes"][0])
        note.update(over)
        return note

    def test_get_note_returns_none_for_a_missing_note(self):
        self.assertIsNone(artifacts.get_note("does-not-exist"))

    def test_note_etag_returns_none_for_a_missing_note(self):
        self.assertIsNone(artifacts.note_etag("does-not-exist"))

    def test_put_note_creates_a_new_note(self):
        note = self._note()
        etag, status = artifacts.put_note(note)
        self.assertEqual(status, "ok")
        self.assertIsInstance(etag, str)

        fetched = artifacts.get_note(note["id"])
        self.assertEqual(fetched["title"], note["title"])
        self.assertEqual([b["id"] for b in fetched["blocks"]], [b["id"] for b in note["blocks"]])

    def test_put_note_upserts_an_existing_note_and_replaces_its_blocks(self):
        note = self._note()
        artifacts.put_note(note)

        updated = copy.deepcopy(note)
        updated["title"] = "Photosynthesis, revised"
        updated["blocks"] = [{"id": "new-block", "type": "paragraph", "text": "Only this survives."}]
        artifacts.put_note(updated)

        fetched = artifacts.get_note(note["id"])
        self.assertEqual(fetched["title"], "Photosynthesis, revised")
        self.assertEqual([b["id"] for b in fetched["blocks"]], ["new-block"])
        self.assertEqual(fetched["blocks"][0]["text"], "Only this survives.")

    def test_raw_json_round_trips_a_field_the_typed_columns_do_not_model(self):
        """P3-3d, exercised through the real write path this time (A5-style,
        not just the property tested against import_snapshot)."""
        note = self._note(sourceMeta={"url": "https://youtu.be/abc123XYZ_-",
                                       "visualStatus": "complete"})
        artifacts.put_note(note)
        fetched = artifacts.get_note(note["id"])
        self.assertEqual(fetched["sourceMeta"], note["sourceMeta"])

    def test_etag_is_stable_when_nothing_changed_and_changes_when_something_did(self):
        note = self._note()
        artifacts.put_note(note)
        e1 = artifacts.note_etag(note["id"])
        e2 = artifacts.note_etag(note["id"])
        self.assertEqual(e1, e2, "reading twice with no write between must not change the ETag")

        changed = copy.deepcopy(note)
        changed["title"] = "different"
        artifacts.put_note(changed)
        e3 = artifacts.note_etag(note["id"])
        self.assertNotEqual(e1, e3)

    def test_if_match_with_the_current_etag_succeeds(self):
        note = self._note()
        etag, _ = artifacts.put_note(note)

        updated = copy.deepcopy(note)
        updated["title"] = "edited"
        new_etag, status = artifacts.put_note(updated, if_match=etag)
        self.assertEqual(status, "ok")
        self.assertNotEqual(new_etag, etag)
        self.assertEqual(artifacts.get_note(note["id"])["title"], "edited")

    def test_if_match_with_a_stale_etag_is_rejected_and_writes_nothing(self):
        """The exact §4.7 scenario, closed: a write computed from a stale
        read must not silently land."""
        note = self._note()
        stale_etag, _ = artifacts.put_note(note)

        # Someone else's edit lands first, advancing the ETag.
        someone_elses_edit = copy.deepcopy(note)
        someone_elses_edit["title"] = "someone else's edit"
        artifacts.put_note(someone_elses_edit)

        # A regeneration computed from the now-stale `stale_etag` tries to land.
        my_write = copy.deepcopy(note)
        my_write["title"] = "regenerated from stale data"
        result_etag, status = artifacts.put_note(my_write, if_match=stale_etag)

        self.assertEqual(status, "precondition_failed")
        self.assertIsNone(result_etag)
        # The someone-else edit must survive untouched.
        self.assertEqual(artifacts.get_note(note["id"])["title"], "someone else's edit")

    def test_if_match_omitted_writes_unconditionally(self):
        """Same opt-in posture as /correct's own If-Match: a caller that
        sends none gets today's (unconditional) behavior."""
        note = self._note()
        artifacts.put_note(note)
        updated = copy.deepcopy(note)
        updated["title"] = "no if-match sent"
        etag, status = artifacts.put_note(updated, if_match=None)
        self.assertEqual(status, "ok")
        self.assertEqual(artifacts.get_note(note["id"])["title"], "no if-match sent")

    def test_concurrent_edit_and_regeneration_via_if_match(self):
        """The full §4.7 timeline with real concurrency, not just sequential
        calls: two 'clients' read the same note, one is a slow regeneration
        (holds a stale ETag across simulated LLM latency), the other is a
        fast user edit that lands first. The slow one must be rejected, not
        silently overwrite the edit."""
        import threading
        import time

        note = self._note()
        artifacts.put_note(note)
        read_etag = artifacts.note_etag(note["id"])

        outcomes = {}

        def slow_regeneration():
            time.sleep(0.5)  # stands in for the LLM call
            payload = copy.deepcopy(note)
            payload["title"] = "regenerated"
            _, status = artifacts.put_note(payload, if_match=read_etag)
            outcomes["regen"] = status

        def fast_user_edit():
            payload = copy.deepcopy(note)
            payload["title"] = "user edit"
            _, status = artifacts.put_note(payload, if_match=read_etag)
            outcomes["edit"] = status

        t1 = threading.Thread(target=slow_regeneration)
        t2 = threading.Thread(target=fast_user_edit)
        t1.start(); t2.start()
        t1.join(timeout=10); t2.join(timeout=10)

        self.assertEqual(outcomes["edit"], "ok")
        self.assertEqual(outcomes["regen"], "precondition_failed")
        self.assertEqual(artifacts.get_note(note["id"])["title"], "user edit")

    def test_if_match_race_100_iterations(self):
        """AC-P3-3b, literally: two clients GET the same note (same ETag),
        both PUT concurrently -- exactly one 200 and one 412, every time,
        100 iterations, zero silent overwrites. The two threads above prove
        the mechanism once with an artificial 0.5s gap; this proves it holds
        up under real contention with no gap at all, repeatedly -- the kind
        of intermittent failure a single run can miss."""
        import threading

        note = self._note()

        for i in range(100):
            payload = copy.deepcopy(note)
            payload["title"] = f"iteration {i}"
            artifacts.put_note(payload)  # unconditional reset each round
            read_etag = artifacts.note_etag(note["id"])

            outcomes = []
            lock = threading.Lock()

            def writer(label):
                p = copy.deepcopy(note)
                p["title"] = label
                _, status = artifacts.put_note(p, if_match=read_etag)
                with lock:
                    outcomes.append(status)

            ta = threading.Thread(target=writer, args=("writer-a",))
            tb = threading.Thread(target=writer, args=("writer-b",))
            ta.start(); tb.start()
            ta.join(timeout=5); tb.join(timeout=5)

            self.assertEqual(
                sorted(outcomes), ["ok", "precondition_failed"],
                f"iteration {i}: expected exactly one winner and one 412, got {outcomes}",
            )
            final_title = artifacts.get_note(note["id"])["title"]
            self.assertIn(final_title, ("writer-a", "writer-b"),
                          f"iteration {i}: final title {final_title!r} was neither writer's value")


class CreateNoteForSourceTests(unittest.TestCase):
    """P3-3f (NITRO-CKO-BACKLOG.md): one note per CKO source, enforced by the
    partial UNIQUE index, not by a check-then-act read."""

    def setUp(self):
        self._dir = tempfile.mkdtemp()
        self._prev = artifacts.ARTIFACTS_DB
        artifacts.ARTIFACTS_DB = os.path.join(self._dir, "artifacts.db")
        artifacts.init_db()

    def tearDown(self):
        artifacts.ARTIFACTS_DB = self._prev

    def _candidate(self, note_id, source_id, title="candidate"):
        return {
            "id": note_id, "title": title, "sourceKind": "youtube",
            "sourceId": source_id, "createdAt": 1, "updatedAt": 1,
            "lastOpenedAt": 1,
            "blocks": [{"id": f"{note_id}-b1", "type": "paragraph", "text": title}],
        }

    def test_requires_a_sourceId(self):
        with self.assertRaises(ValueError):
            artifacts.create_note_for_source(
                {"id": "n1", "title": "blank note", "sourceKind": "blank",
                 "createdAt": 1, "updatedAt": 1, "lastOpenedAt": 1, "blocks": []})

    def test_first_call_creates(self):
        note, created = artifacts.create_note_for_source(self._candidate("n1", "src-A"))
        self.assertTrue(created)
        self.assertEqual(note["id"], "n1")
        fetched = artifacts.get_note("n1")
        self.assertEqual(fetched["sourceId"], "src-A")
        self.assertEqual(len(fetched["blocks"]), 1)

    def test_second_call_for_the_same_source_returns_the_existing_note(self):
        first, created1 = artifacts.create_note_for_source(self._candidate("n1", "src-A", "first"))
        self.assertTrue(created1)

        second, created2 = artifacts.create_note_for_source(self._candidate("n2", "src-A", "second"))
        self.assertFalse(created2)
        self.assertEqual(second["id"], "n1", "the FIRST note must win, not the caller's own candidate")
        self.assertEqual(second["title"], "first")

        # The loser's candidate id must never have been inserted at all.
        self.assertIsNone(artifacts.get_note("n2"))
        # Exactly one row exists for this source.
        conn = artifacts.connect()
        try:
            count = conn.execute(
                "SELECT COUNT(*) AS n FROM notes WHERE source_id='src-A'").fetchone()["n"]
        finally:
            conn.close()
        self.assertEqual(count, 1)

    def test_many_notes_with_no_source_id_coexist(self):
        # sourceId is required by create_note_for_source (a non-CKO note has
        # no source to create-or-get against), so this exercises the partial
        # index itself directly against the schema, not that function.
        conn = artifacts.connect()
        try:
            for i in range(5):
                conn.execute(
                    "INSERT INTO notes (id, title, source_kind, source_id, "
                    "created_at, updated_at, last_opened_at, raw_json) "
                    "VALUES (?,?,?,NULL,?,?,?,?)",
                    (f"blank-{i}", f"blank {i}", "blank", 1, 1, 1, "{}"))
            conn.commit()
            count = conn.execute(
                "SELECT COUNT(*) AS n FROM notes WHERE source_id IS NULL").fetchone()["n"]
        finally:
            conn.close()
        self.assertEqual(count, 5, "multiple NULL source_id notes must coexist")

    def test_concurrent_backfill_from_two_devices_yields_one_note(self):
        """The exact §3.9 race: two 'devices' both see no note for this
        source and both call create_note_for_source at the same time.
        Exactly one note must exist afterward, and the loser's candidate
        (its own id, its own freshly generated blocks) must be discarded,
        not partially inserted."""
        import threading

        results = {}

        def device(label, note_id):
            note, created = artifacts.create_note_for_source(
                self._candidate(note_id, "src-race", f"generated by {label}"))
            results[label] = (note["id"], created)

        t1 = threading.Thread(target=device, args=("laptop", "laptop-note"))
        t2 = threading.Thread(target=device, args=("phone", "phone-note"))
        t1.start(); t2.start()
        t1.join(timeout=10); t2.join(timeout=10)

        winners = [r[1] for r in results.values()]
        self.assertEqual(sorted(winners), [False, True], "exactly one device must have created")

        conn = artifacts.connect()
        try:
            rows = conn.execute(
                "SELECT id FROM notes WHERE source_id='src-race'").fetchall()
        finally:
            conn.close()
        self.assertEqual(len(rows), 1, "exactly one note must exist for the source")

        # Both devices must agree on which note won.
        self.assertEqual(results["laptop"][0], results["phone"][0])


def by_rows(note):
    return next(b for b in note["blocks"] if b["id"] == "b6")["rows"]


class StoreCutoverCrudTests(unittest.TestCase):
    """P3-3 store cutover (NITRO-CKO-BACKLOG.md): the per-row CRUD that lets
    HttpStore implement Store's flat get/put/delete/all/where/clear across
    folders, cards and chat turns -- the three collections P3-3a-f's
    note-scoped routes never touched."""

    def setUp(self):
        self._dir = tempfile.mkdtemp()
        self._prev = artifacts.ARTIFACTS_DB
        artifacts.ARTIFACTS_DB = os.path.join(self._dir, "artifacts.db")
        artifacts.init_db()

    def tearDown(self):
        artifacts.ARTIFACTS_DB = self._prev

    def _note(self, note_id="note-1"):
        note = copy.deepcopy(library_snapshot()["notes"][0])
        note["id"] = note_id
        note["sourceId"] = f"src-{note_id}"
        for b in note["blocks"]:
            b["id"] = f"{note_id}-{b['id']}"
        return note

    def _card(self, **over):
        card = copy.deepcopy(library_snapshot()["cards"][0])
        card.update(over)
        return card

    def _turn(self, **over):
        turn = copy.deepcopy(library_snapshot()["chat"][0])
        turn.update(over)
        return turn

    # -- list_notes / delete_note --

    def test_list_notes_returns_every_note_with_its_blocks(self):
        artifacts.put_note(self._note("note-1"))
        artifacts.put_note(self._note("note-2"))
        notes = artifacts.list_notes()
        self.assertEqual(sorted(n["id"] for n in notes), ["note-1", "note-2"])
        self.assertTrue(all("blocks" in n for n in notes))

    def test_list_notes_empty_store_returns_empty_list(self):
        self.assertEqual(artifacts.list_notes(), [])

    def test_delete_note_removes_the_note_and_its_blocks(self):
        artifacts.put_note(self._note("note-1"))
        artifacts.delete_note("note-1")
        self.assertIsNone(artifacts.get_note("note-1"))
        conn = artifacts.connect()
        try:
            rows = conn.execute(
                "SELECT COUNT(*) AS n FROM blocks WHERE note_id='note-1'").fetchone()
        finally:
            conn.close()
        self.assertEqual(rows["n"], 0)

    def test_delete_note_missing_is_a_silent_no_op(self):
        artifacts.delete_note("does-not-exist")  # must not raise

    # -- folders --

    def test_folder_get_put_delete_round_trip(self):
        self.assertIsNone(artifacts.get_folder("fold-1"))
        folder = {"id": "fold-1", "name": "Biology", "createdAt": 1700000000000}
        artifacts.put_folder(folder)
        self.assertEqual(artifacts.get_folder("fold-1"), folder)
        self.assertEqual(artifacts.list_folders(), [folder])

        artifacts.delete_folder("fold-1")
        self.assertIsNone(artifacts.get_folder("fold-1"))
        self.assertEqual(artifacts.list_folders(), [])

    def test_put_folder_upserts_by_id(self):
        folder = {"id": "fold-1", "name": "Biology", "createdAt": 1700000000000}
        artifacts.put_folder(folder)
        renamed = {"id": "fold-1", "name": "Life Sciences", "createdAt": 1700000000000}
        artifacts.put_folder(renamed)
        self.assertEqual(artifacts.list_folders(), [renamed])

    # -- P11-2 reparent-on-delete (ADR-20) --

    def test_delete_folder_reparent_missing_returns_none(self):
        self.assertIsNone(artifacts.delete_folder_reparent("does-not-exist"))

    def test_delete_folder_reparent_moves_children_to_grandparent(self):
        root = {"id": "root", "name": "Root", "createdAt": 1}
        mid = {"id": "mid", "name": "Mid", "createdAt": 1, "parentId": "root"}
        leaf = {"id": "leaf", "name": "Leaf", "createdAt": 1, "parentId": "mid"}
        for f in (root, mid, leaf):
            artifacts.put_folder(f)
        note = {"id": "note-1", "title": "N", "sourceKind": "text",
                "sourceText": "", "blocks": [], "folderId": "mid",
                "createdAt": 1, "updatedAt": 1, "lastOpenedAt": 1}
        artifacts.put_note(note)

        result = artifacts.delete_folder_reparent("mid")
        self.assertEqual(result, {
            "reparentedFolders": ["leaf"], "reparentedNotes": ["note-1"],
        })

        self.assertIsNone(artifacts.get_folder("mid"))
        self.assertEqual(artifacts.get_folder("leaf")["parentId"], "root")
        moved_note = artifacts.get_note("note-1")
        self.assertEqual(moved_note["folderId"], "root")

    def test_delete_folder_reparent_root_folder_drops_parent_id(self):
        top = {"id": "top", "name": "Top", "createdAt": 1}
        child = {"id": "child", "name": "Child", "createdAt": 1, "parentId": "top"}
        artifacts.put_folder(top)
        artifacts.put_folder(child)
        note = {"id": "note-2", "title": "N", "sourceKind": "text",
                "sourceText": "", "blocks": [], "folderId": "top",
                "createdAt": 1, "updatedAt": 1, "lastOpenedAt": 1}
        artifacts.put_note(note)

        artifacts.delete_folder_reparent("top")

        self.assertNotIn("parentId", artifacts.get_folder("child"))
        self.assertIsNone(artifacts.get_note("note-2").get("folderId"))

    def test_delete_folder_reparent_leaf_with_no_children_is_a_plain_delete(self):
        leaf = {"id": "leaf-only", "name": "Leaf", "createdAt": 1}
        artifacts.put_folder(leaf)
        result = artifacts.delete_folder_reparent("leaf-only")
        self.assertEqual(result, {"reparentedFolders": [], "reparentedNotes": []})
        self.assertIsNone(artifacts.get_folder("leaf-only"))

    # -- cards --

    def test_card_get_put_delete_round_trip(self):
        self.assertIsNone(artifacts.get_card("c1"))
        card = self._card(id="c1", noteId="note-1")
        artifacts.put_card(card)
        self.assertEqual(artifacts.get_card("c1"), card)

        artifacts.delete_card("c1")
        self.assertIsNone(artifacts.get_card("c1"))

    def test_cards_for_note_scopes_by_note_id_only(self):
        artifacts.put_card(self._card(id="c1", noteId="note-1"))
        artifacts.put_card(self._card(id="c2", noteId="note-1"))
        artifacts.put_card(self._card(id="c3", noteId="note-2"))

        for_note_1 = artifacts.cards_for_note("note-1")
        self.assertEqual(sorted(c["id"] for c in for_note_1), ["c1", "c2"])
        self.assertEqual([c["id"] for c in artifacts.cards_for_note("note-2")], ["c3"])
        self.assertEqual(artifacts.cards_for_note("note-3"), [])

    def test_cards_for_note_includes_retired_cards(self):
        """Retirement filtering is Repo.cardsFor's job, client-side (P3-3e) --
        the store-layer read must not pre-filter, or allCards' export/import
        round trip (P3-1) would silently lose retired cards."""
        artifacts.put_card(self._card(id="c1", noteId="note-1", retiredAt=12345))
        self.assertEqual([c["id"] for c in artifacts.cards_for_note("note-1")], ["c1"])

    def test_put_card_upserts_by_id_and_preserves_fsrs_fields(self):
        card = self._card(id="c1", noteId="note-1", due=1000, reps=2)
        artifacts.put_card(card)
        reviewed = copy.deepcopy(card)
        reviewed["due"] = 2000
        reviewed["reps"] = 3
        artifacts.put_card(reviewed)
        fetched = artifacts.get_card("c1")
        self.assertEqual(fetched["due"], 2000)
        self.assertEqual(fetched["reps"], 3)

    # -- chat turns --

    def test_chat_turn_get_put_delete_round_trip(self):
        self.assertIsNone(artifacts.get_chat_turn("t1"))
        turn = self._turn(id="t1", noteId="note-1")
        artifacts.put_chat_turn(turn)
        self.assertEqual(artifacts.get_chat_turn("t1"), turn)

        artifacts.delete_chat_turn("t1")
        self.assertIsNone(artifacts.get_chat_turn("t1"))

    def test_chat_for_note_scopes_by_note_id_and_orders_by_at(self):
        artifacts.put_chat_turn(self._turn(id="t2", noteId="note-1", at=2000))
        artifacts.put_chat_turn(self._turn(id="t1", noteId="note-1", at=1000))
        artifacts.put_chat_turn(self._turn(id="t3", noteId="note-2", at=1500))

        self.assertEqual([t["id"] for t in artifacts.chat_for_note("note-1")], ["t1", "t2"])
        self.assertEqual([t["id"] for t in artifacts.chat_for_note("note-2")], ["t3"])
        self.assertEqual(artifacts.chat_for_note("note-3"), [])

    # -- clear_chat_for_note --

    def _with_hook(self, fn):
        artifacts.CHAT_CLEAR_HOOKS.append(fn)
        self.addCleanup(artifacts.CHAT_CLEAR_HOOKS.remove, fn)

    def test_clear_chat_removes_only_that_notes_turns(self):
        artifacts.put_chat_turn(self._turn(id="t1", noteId="note-1", at=1000))
        artifacts.put_chat_turn(self._turn(id="t2", noteId="note-1", at=2000))
        artifacts.put_chat_turn(self._turn(id="t3", noteId="note-2", at=1500))
        # A note id that extends another must not match it.
        artifacts.put_chat_turn(self._turn(id="t4", noteId="note-1-b", at=1500))

        self.assertEqual(artifacts.clear_chat_for_note("note-1"), {"turns_deleted": 2})

        self.assertEqual(artifacts.chat_for_note("note-1"), [])
        self.assertEqual([t["id"] for t in artifacts.chat_for_note("note-2")], ["t3"])
        self.assertEqual([t["id"] for t in artifacts.chat_for_note("note-1-b")], ["t4"])

    def test_clear_chat_is_idempotent(self):
        artifacts.put_chat_turn(self._turn(id="t1", noteId="note-1"))
        artifacts.clear_chat_for_note("note-1")
        self.assertEqual(artifacts.clear_chat_for_note("note-1"), {"turns_deleted": 0})
        self.assertEqual(artifacts.clear_chat_for_note("never-existed"), {"turns_deleted": 0})

    def test_clear_chat_touches_no_other_table(self):
        """Every table but the two a clear owns keeps its exact row count."""
        artifacts.put_note(self._note("note-1"))
        artifacts.put_card(self._card(id="c1", noteId="note-1"))
        captured = self._card(id="c2", noteId="note-1", origin="chat")
        artifacts.put_card(captured)
        artifacts.put_chat_turn(self._turn(id="t1", noteId="note-1"))
        conn = artifacts.connect()
        conn.execute("INSERT INTO diagnosis_episodes (id, conversation_key, created_at, updated_at, raw_json) "
                     "VALUES ('e1', 'scope-x', 1, 1, '{}')")
        conn.execute("INSERT INTO capability_gaps (id, requested_name, created_at) VALUES ('g1', 'n', 'now')")
        conn.commit()
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        counts = lambda: {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
        before = counts()

        artifacts.clear_chat_for_note("note-1")

        after = counts()
        self.assertEqual(after.pop("chat_turns"), before.pop("chat_turns") - 1)
        self.assertEqual(after, before)
        conn.close()
        self.assertEqual(artifacts.get_card("c2"), captured)

    def test_clear_chat_hook_runs_in_the_same_transaction(self):
        artifacts.put_chat_turn(self._turn(id="t1", noteId="note-1"))
        seen = []
        self._with_hook(lambda conn, note_id: seen.append(
            (note_id, conn.in_transaction,
             conn.execute("SELECT COUNT(*) FROM chat_turns").fetchone()[0])))

        artifacts.clear_chat_for_note("note-1")

        self.assertEqual(seen, [("note-1", True, 0)])

    def test_clear_chat_hook_failure_rolls_the_turns_back(self):
        artifacts.put_chat_turn(self._turn(id="t1", noteId="note-1"))
        def boom(conn, note_id):
            raise RuntimeError("hook failed")
        self._with_hook(boom)

        with self.assertRaises(RuntimeError):
            artifacts.clear_chat_for_note("note-1")

        self.assertEqual([t["id"] for t in artifacts.chat_for_note("note-1")], ["t1"])

    # -- clear_collection --

    def test_clear_collection_notes_wipes_notes_and_their_blocks(self):
        artifacts.put_note(self._note("note-1"))
        artifacts.clear_collection("notes")
        self.assertEqual(artifacts.list_notes(), [])
        conn = artifacts.connect()
        try:
            n = conn.execute("SELECT COUNT(*) AS n FROM blocks").fetchone()["n"]
        finally:
            conn.close()
        self.assertEqual(n, 0)

    def test_clear_collection_leaves_other_collections_untouched(self):
        artifacts.put_folder({"id": "fold-1", "name": "Biology", "createdAt": 1})
        artifacts.put_card(self._card(id="c1", noteId="note-1"))
        artifacts.clear_collection("folders")
        self.assertEqual(artifacts.list_folders(), [])
        self.assertIsNotNone(artifacts.get_card("c1"))

    def test_clear_collection_unknown_collection_raises(self):
        with self.assertRaises(KeyError):
            artifacts.clear_collection("jobs")


class CapabilityPromotionTests(unittest.TestCase):
    """ADR-19 (NITRO-CKO-BACKLOG.md, SPEC 6.9 item 2): the durable half of
    capability promotion, since the registry root the manifest's own
    `status` field lives in is baked into the image, not a bind mount."""

    def setUp(self):
        self._dir = tempfile.mkdtemp()
        self._prev = artifacts.ARTIFACTS_DB
        artifacts.ARTIFACTS_DB = os.path.join(self._dir, "artifacts.db")
        artifacts.init_db()

    def tearDown(self):
        artifacts.ARTIFACTS_DB = self._prev

    def test_no_promotion_means_not_active(self):
        self.assertIsNone(artifacts.get_active_promotion("generate_notes", 1))

    def test_promote_then_active(self):
        artifacts.promote_capability("promo-1", "generate_notes", 1, "run-1", "2026-08-14T00:00:00Z")
        promo = artifacts.get_active_promotion("generate_notes", 1)
        self.assertIsNotNone(promo)
        self.assertEqual(promo["evidence_run_id"], "run-1")
        self.assertIsNone(promo["revoked_at"])

    def test_promotion_is_scoped_to_the_exact_version(self):
        """SPEC 6.9 item 2: version is part of a run's identity. Promoting
        v1 must not make v2 (an edited, unreviewed manifest) active."""
        artifacts.promote_capability("promo-1", "generate_notes", 1, "run-1", "2026-08-14T00:00:00Z")
        self.assertIsNone(artifacts.get_active_promotion("generate_notes", 2))

    def test_revoke_clears_active_promotion_but_keeps_the_record(self):
        artifacts.promote_capability("promo-1", "generate_notes", 1, "run-1", "2026-08-14T00:00:00Z")
        revoked = artifacts.revoke_promotion("generate_notes", 1, "2026-08-14T01:00:00Z")
        self.assertTrue(revoked)
        self.assertIsNone(artifacts.get_active_promotion("generate_notes", 1))
        history = artifacts.list_promotions(manifest_name="generate_notes")
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["evidence_run_id"], "run-1")
        self.assertIsNotNone(history[0]["revoked_at"])

    def test_revoke_with_no_active_promotion_is_a_noop(self):
        self.assertFalse(artifacts.revoke_promotion("generate_notes", 1, "2026-08-14T00:00:00Z"))

    def test_promote_after_revoke_creates_a_second_evidence_row(self):
        """Append-only (ADR-5's rejected-alternative reasoning, reapplied
        here): re-promoting does not resurrect or overwrite the revoked
        row -- it is a fresh, independently-attributable record."""
        artifacts.promote_capability("promo-1", "generate_notes", 1, "run-1", "2026-08-14T00:00:00Z")
        artifacts.revoke_promotion("generate_notes", 1, "2026-08-14T01:00:00Z")
        artifacts.promote_capability("promo-2", "generate_notes", 1, "run-2", "2026-08-14T02:00:00Z")
        self.assertIsNotNone(artifacts.get_active_promotion("generate_notes", 1))
        history = artifacts.list_promotions(manifest_name="generate_notes")
        self.assertEqual(len(history), 2)

    def test_list_promotions_scoped_by_manifest_name(self):
        artifacts.promote_capability("promo-1", "generate_notes", 1, "run-1", "2026-08-14T00:00:00Z")
        artifacts.promote_capability("promo-2", "generate_flashcards", 1, "run-2", "2026-08-14T00:00:00Z")
        self.assertEqual(len(artifacts.list_promotions(manifest_name="generate_notes")), 1)
        self.assertEqual(len(artifacts.list_promotions()), 2)


class CapabilityGapTests(unittest.TestCase):
    """P9-1 (NITRO-CKO-BACKLOG.md, ADR-10): the durable half of gap
    recording -- server.py's /capability_gaps routes are the only callers."""

    def setUp(self):
        self._dir = tempfile.mkdtemp()
        self._prev = artifacts.ARTIFACTS_DB
        artifacts.ARTIFACTS_DB = os.path.join(self._dir, "artifacts.db")
        artifacts.init_db()

    def tearDown(self):
        artifacts.ARTIFACTS_DB = self._prev

    def test_record_and_list_a_gap(self):
        artifacts.record_gap("gap-1", "summarize_playlist", {"source_id": "abc"},
                              "2026-08-14T00:00:00Z")
        gaps = artifacts.list_gaps()
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["requested_name"], "summarize_playlist")
        self.assertEqual(gaps[0]["arguments"], {"source_id": "abc"})

    def test_gap_with_no_arguments_round_trips_as_none(self):
        artifacts.record_gap("gap-1", "summarize_playlist", None, "2026-08-14T00:00:00Z")
        self.assertIsNone(artifacts.list_gaps()[0]["arguments"])

    def test_repeated_requests_are_not_deduplicated(self):
        """Append-only, matching capability_runs' own posture: this is raw
        material for a human to review, not a counter."""
        artifacts.record_gap("gap-1", "summarize_playlist", None, "2026-08-14T00:00:00Z")
        artifacts.record_gap("gap-2", "summarize_playlist", None, "2026-08-14T00:01:00Z")
        self.assertEqual(len(artifacts.list_gaps()), 2)

    def test_list_gaps_most_recent_first(self):
        artifacts.record_gap("gap-1", "first", None, "2026-08-14T00:00:00Z")
        artifacts.record_gap("gap-2", "second", None, "2026-08-14T00:01:00Z")
        gaps = artifacts.list_gaps()
        self.assertEqual([g["requested_name"] for g in gaps], ["second", "first"])

    def test_empty_store_returns_empty_list(self):
        self.assertEqual(artifacts.list_gaps(), [])

    def test_record_gap_with_drafts_round_trips(self):
        artifacts.record_gap("gap-1", "summarize_playlist", None, "2026-08-14T00:00:00Z",
                              draft_name="summarize_playlist", draft_manifest='{"name":"x"}',
                              draft_prompt="do X", draft_schema='{"type":"object"}')
        gap = artifacts.list_gaps()[0]
        self.assertEqual(gap["draft_name"], "summarize_playlist")
        self.assertEqual(gap["draft_manifest"], '{"name":"x"}')
        self.assertEqual(gap["draft_prompt"], "do X")
        self.assertEqual(gap["draft_schema"], '{"type":"object"}')
        self.assertIsNone(gap["authored_at"])

    def test_update_gap_drafts_only_touches_given_fields(self):
        artifacts.record_gap("gap-1", "x", None, "2026-08-14T00:00:00Z",
                              draft_prompt="original prompt", draft_schema="{}")
        artifacts.update_gap_drafts("gap-1", draft_prompt="edited prompt")
        gap = artifacts.get_gap("gap-1")
        self.assertEqual(gap["draft_prompt"], "edited prompt")
        self.assertEqual(gap["draft_schema"], "{}")

    def test_clear_gap_drafts_discards_all_four(self):
        artifacts.record_gap("gap-1", "x", None, "2026-08-14T00:00:00Z",
                              draft_name="n", draft_manifest="m", draft_prompt="p",
                              draft_schema="s")
        artifacts.clear_gap_drafts("gap-1")
        gap = artifacts.get_gap("gap-1")
        self.assertIsNone(gap["draft_name"])
        self.assertIsNone(gap["draft_manifest"])
        self.assertIsNone(gap["draft_prompt"])
        self.assertIsNone(gap["draft_schema"])

    def test_mark_gap_authored_sets_timestamp(self):
        artifacts.record_gap("gap-1", "x", None, "2026-08-14T00:00:00Z")
        artifacts.mark_gap_authored("gap-1", "2026-08-14T01:00:00Z")
        self.assertEqual(artifacts.get_gap("gap-1")["authored_at"], "2026-08-14T01:00:00Z")

    def test_get_gap_missing_returns_none(self):
        self.assertIsNone(artifacts.get_gap("nope"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
