"""artifacts.db -- the view/user-class artifact store (ADR-4, I-NC29, SPEC 6.6).

P3-1 (NITRO-CKO-BACKLOG.md). This is the store that notes, blocks, cards, chat
turns and folders move into when they leave the browser's IndexedDB. ADR-4
calls that move "the first step in the program that is not reversible by a
flag", so this module exists to make the move *reversible by tooling*: the
round trip IndexedDB -> snapshot -> these tables -> snapshot -> IndexedDB must
be lossless before anything is allowed to depend on the server copy.

Three hard boundaries, all from the SPEC, all structural rather than
conventional:

  1. SEPARATE FILE, SEPARATE LIFECYCLE (ADR-4). This database lives on its own
     Docker volume (ARTIFACTS_DB, default /artifacts/artifacts.db), NOT in the
     corpus volume next to retrieval.db. CKO-SPEC.md 4.5 forbids per-user state
     in the CKO or its sidecars, and FSRS review history is exactly that. It
     also means the corpus volume can be wiped and restored from the P0-7
     backup without touching a single card's scheduling state, and the goclaw
     container -- which mounts the corpus volume -- has no path to user data.
  2. NEVER TOUCHED BY /reindex_all (I-NC29). retrieval.db is a derived
     projection that the documented recovery procedure rebuilds from entries/;
     anything stored there is destroyed by that procedure. Nothing in this
     module is reachable from server.py's indexing path, and nothing in the
     indexing path opens this file.
  3. OWN EXPORT/RESTORE (SPEC 7.3 item 2). tools/export_artifacts.sh and
     tools/restore_artifacts.sh are the operator-facing half; export_snapshot()
     below is the application-facing half that produces a snapshot the browser
     can restore into IndexedDB.

Schema note -- typed columns AND raw_json, deliberately both. SPEC 6.6 requires
specific fields to be *stored, not recomputed*, and queryable: the I-NC6
provenance triple, `genHash` per block (I-NC18), `stableKey` per block and card
(I-NC19, I-NC9), `sourceStamp` per generated artifact (I-NC20). Those are real
columns because P3-4's staleness sweep and P3-5's regeneration merge have to
query them. `raw_json` alongside them is the fidelity guarantee for the
rollback path: it holds the exact object the browser sent, so a field this
schema does not model yet still survives the round trip instead of being
silently dropped. Export reads raw_json; the columns are a projection of it.

  CONSTRAINT FOR P3-3, stated here because it is easy to miss: today the only
  writer is import_snapshot(), so columns and raw_json cannot diverge. The
  moment the server becomes authoritative and starts accepting individual
  writes, every such write MUST update raw_json too, or export starts handing
  back stale objects. That is a P3-3 obligation, not a P3-1 one.

`capability_runs` (P5-3/P5-4, NITRO-CKO-BACKLOG.md, I-NC32, SPEC 6.6/6.9).
Reopened now that the P5 capability layer exists to produce records. NOT in
TABLES and NOT part of the import/export snapshot family below -- like `Job`
(see next paragraph), a run is operational history the executor writes, never
something a browser created or needs restored, so it has its own dedicated
read/write helpers instead of joining the notes/cards/blocks round trip.

Also absent from the snapshot on purpose: `Job`. SPEC 2.4 assigns it to the
"media-worker job table" as ephemeral state, not to artifacts.db, so jobs are
not part of a snapshot and a rollback does not carry them.
"""

import json
import os
import sqlite3

# Own volume, not the corpus volume (see boundary 1 above).
ARTIFACTS_DB = os.environ.get("ARTIFACTS_DB", "/artifacts/artifacts.db")

# Snapshot wire format. Mirrors the `kind` + `version` guard the two existing
# bundle formats already use (lib/import.ts, lib/cko/importBundle.ts) so a
# mis-typed or unrelated JSON file fails cleanly instead of half-importing.
SNAPSHOT_KIND = "knowledgeos-artifacts-snapshot"
SNAPSHOT_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS folders (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  raw_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notes (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  source_kind TEXT NOT NULL,
  source_id TEXT,
  folder_id TEXT,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  last_opened_at INTEGER NOT NULL,
  source_stamp TEXT,
  source_stamp_parts TEXT,
  raw_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS blocks (
  id TEXT PRIMARY KEY,
  note_id TEXT NOT NULL,
  position INTEGER NOT NULL,
  type TEXT NOT NULL,
  source_id TEXT,
  content_type TEXT,
  chunk_index INTEGER,
  verbatim INTEGER,
  gen_hash TEXT,
  stable_key TEXT,
  raw_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cards (
  id TEXT PRIMARY KEY,
  note_id TEXT NOT NULL,
  due INTEGER NOT NULL,
  stability REAL NOT NULL,
  difficulty REAL NOT NULL,
  reps INTEGER NOT NULL,
  lapses INTEGER NOT NULL,
  last_review INTEGER,
  state TEXT NOT NULL,
  source_id TEXT,
  content_type TEXT,
  chunk_index INTEGER,
  frame_path TEXT,
  verbatim INTEGER,
  stable_key TEXT,
  retired_at INTEGER,
  raw_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_turns (
  id TEXT PRIMARY KEY,
  note_id TEXT NOT NULL,
  at INTEGER NOT NULL,
  raw_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS blocks_note ON blocks(note_id, position);
CREATE INDEX IF NOT EXISTS cards_note ON cards(note_id);
CREATE INDEX IF NOT EXISTS chat_note ON chat_turns(note_id, at);

-- P5-3/P5-4: I-NC32's "recorded, bounded act". One row per capability run,
-- written at creation and updated as stages complete -- including failures
-- (P5-3's acceptance test: "A run record is written for every run including
-- failures"). `stages` is the per-stage timing/outcome array as JSON; typed
-- columns cover only what run-listing and staleness-style queries need,
-- mirroring the notes/cards typed-columns-plus-raw_json split above.
CREATE TABLE IF NOT EXISTS capability_runs (
  id TEXT PRIMARY KEY,
  manifest_name TEXT NOT NULL,
  manifest_version INTEGER NOT NULL,
  source_id TEXT,
  state TEXT NOT NULL,
  stages TEXT NOT NULL,
  output_json TEXT,
  error TEXT,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS capability_runs_manifest
  ON capability_runs(manifest_name, created_at);
"""

TABLES = ("folders", "notes", "blocks", "cards", "chat_turns")


def connect():
    os.makedirs(os.path.dirname(ARTIFACTS_DB), exist_ok=True)
    conn = sqlite3.connect(ARTIFACTS_DB)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


# P3-2b: columns added to tables that already exist in the wild. CREATE TABLE
# IF NOT EXISTS is a no-op against a live artifacts.db, so a column added to
# SCHEMA above reaches a fresh install and NEVER reaches the one database that
# actually holds the operator's library. Every entry here must therefore also
# be present in SCHEMA -- SCHEMA builds new databases, this upgrades old ones,
# and the round-trip test asserts the two agree.
ADDED_COLUMNS = (
    ("notes", "source_stamp_parts", "TEXT"),
    ("cards", "retired_at", "INTEGER"),
)


def _migrate(conn):
    """Add any column in ADDED_COLUMNS that this database does not have yet.

    Additive only, by construction: SQLite's ALTER TABLE ADD COLUMN cannot
    rewrite or drop existing data, and every added column is nullable with no
    default, so an existing row reads back exactly as before with the new field
    NULL. NULL is the correct starting value for both -- an unstamped note and
    a card that was never retired -- and matches how absence is already handled
    everywhere else here (I-NC18: absence is a state, never fabricated).
    """
    for table, column, decl in ADDED_COLUMNS:
        existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def init_db():
    """Idempotent (IF NOT EXISTS throughout, plus _migrate); safe on every boot."""
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.commit()
    finally:
        conn.close()


def _b(value):
    """SQLite integer <- optional bool, preserving the absent/False split.

    `verbatim: false` and `checked: false` are meaningful values; absent means
    "never computed" (I-NC6: absence is a valid state, never fabricated). A
    truthiness test would collapse the two, so None is checked explicitly.
    """
    return None if value is None else (1 if value else 0)


def _i(value):
    """SQLite integer <- optional int. `chunk_index: 0` is a real chunk, so
    this must not use truthiness either."""
    return None if value is None else int(value)


def _j(value):
    """SQLite TEXT <- optional JSON-serializable value (P3-2b).

    None stays NULL rather than becoming the string "null", so "this note was
    never stamped" and "this note was stamped with nothing" stay distinguishable
    -- the same absent/falsy split _b and _i exist to protect."""
    return None if value is None else json.dumps(value)


def import_snapshot(snapshot):
    """Replace the whole store with `snapshot`. Returns per-table counts.

    Full-library replace, in ONE transaction, so re-running a migration is
    idempotent rather than duplicating -- the same "replace, not duplicate"
    semantics the playlist and CKO bundle importers already use. A partial
    snapshot therefore *shrinks* the store; that is why the operator-facing
    tools/export_artifacts.sh backup exists and why the migration procedure
    tells you to take one first.
    """
    if not isinstance(snapshot, dict) or snapshot.get("kind") != SNAPSHOT_KIND:
        raise ValueError("not a knowledgeos artifacts snapshot")
    version = snapshot.get("version")
    if version != SNAPSHOT_VERSION:
        raise ValueError(f"unsupported snapshot version {version!r}")

    notes = snapshot.get("notes") or []
    folders = snapshot.get("folders") or []
    cards = snapshot.get("cards") or []
    chat = snapshot.get("chat") or []

    conn = connect()
    try:
        with conn:  # one transaction: either the whole library lands, or none of it
            for table in TABLES:
                conn.execute(f"DELETE FROM {table}")

            for f in folders:
                conn.execute(
                    "INSERT INTO folders (id, name, created_at, raw_json) VALUES (?,?,?,?)",
                    (f["id"], f.get("name", ""), _i(f.get("createdAt")) or 0, json.dumps(f)),
                )

            n_blocks = 0
            for n in notes:
                blocks = n.get("blocks") or []
                # The note's own raw_json deliberately excludes `blocks`:
                # blocks are normalized into their own rows (SPEC 6.6 requires
                # per-block merge keys to be queryable) and are reassembled by
                # position on export. Keeping a second copy here would let the
                # two diverge.
                note_only = {k: v for k, v in n.items() if k != "blocks"}
                conn.execute(
                    """INSERT INTO notes
                       (id, title, source_kind, source_id, folder_id,
                        created_at, updated_at, last_opened_at, source_stamp,
                        source_stamp_parts, raw_json)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        n["id"],
                        n.get("title", ""),
                        n.get("sourceKind", ""),
                        n.get("sourceId"),
                        n.get("folderId"),
                        _i(n.get("createdAt")) or 0,
                        _i(n.get("updatedAt")) or 0,
                        _i(n.get("lastOpenedAt")) or 0,
                        n.get("sourceStamp"),
                        # P3-2b: stored as JSON text rather than four more
                        # columns. The parts are read as a unit (compare stamp
                        # to current, classify which member moved) and never
                        # queried individually, so columns would buy nothing
                        # and would have to be migrated again if I-NC20's
                        # inputs change -- which they already did once, under
                        # F-18. NULL, not "{}", when absent: an unstamped note
                        # is a real state (every note generated before P3-2b).
                        _j(n.get("sourceStampParts")),
                        json.dumps(note_only),
                    ),
                )
                for pos, b in enumerate(blocks):
                    conn.execute(
                        """INSERT INTO blocks
                           (id, note_id, position, type, source_id, content_type,
                            chunk_index, verbatim, gen_hash, stable_key, raw_json)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            b["id"],
                            n["id"],
                            pos,
                            b.get("type", ""),
                            b.get("sourceId"),
                            b.get("contentType"),
                            _i(b.get("chunkIndex")),
                            _b(b.get("verbatim")),
                            # NULL here is the user-authored signal (I-NC18) and
                            # must be preserved as absent, never defaulted.
                            b.get("genHash"),
                            b.get("stableKey"),
                            json.dumps(b),
                        ),
                    )
                    n_blocks += 1

            for c in cards:
                conn.execute(
                    """INSERT INTO cards
                       (id, note_id, due, stability, difficulty, reps, lapses,
                        last_review, state, source_id, content_type, chunk_index,
                        frame_path, verbatim, stable_key, retired_at, raw_json)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        c["id"],
                        c.get("noteId", ""),
                        _i(c.get("due")) or 0,
                        float(c.get("stability") or 0),
                        float(c.get("difficulty") or 0),
                        _i(c.get("reps")) or 0,
                        _i(c.get("lapses")) or 0,
                        _i(c.get("lastReview")),
                        c.get("state", ""),
                        c.get("sourceId"),
                        c.get("contentType"),
                        _i(c.get("chunkIndex")),
                        c.get("framePath"),
                        _b(c.get("verbatim")),
                        c.get("stableKey"),
                        # P3-2b (I-NC9): retirement is its own nullable column,
                        # NOT a fifth value in `state`. `state` is the FSRS
                        # enum and P3-5's do-not-modify list names the FSRS
                        # algorithm; overloading it would both reach into that
                        # boundary and destroy the scheduling state a retired
                        # card has to keep in order to be un-retired.
                        _i(c.get("retiredAt")),
                        json.dumps(c),
                    ),
                )

            for t in chat:
                conn.execute(
                    "INSERT INTO chat_turns (id, note_id, at, raw_json) VALUES (?,?,?,?)",
                    (t["id"], t.get("noteId", ""), _i(t.get("at")) or 0, json.dumps(t)),
                )

        return {
            "notes": len(notes),
            "blocks": n_blocks,
            "cards": len(cards),
            "chat": len(chat),
            "folders": len(folders),
        }
    finally:
        conn.close()


def export_snapshot():
    """The rollback direction: rebuild a browser-restorable snapshot.

    Reads raw_json, not the projected columns, so any field the schema does not
    model still comes back exactly as it went in (see the schema note above).
    """
    conn = connect()
    try:
        folders = [json.loads(r["raw_json"]) for r in conn.execute(
            "SELECT raw_json FROM folders ORDER BY created_at")]

        blocks_by_note = {}
        for r in conn.execute(
                "SELECT note_id, raw_json FROM blocks ORDER BY note_id, position"):
            blocks_by_note.setdefault(r["note_id"], []).append(json.loads(r["raw_json"]))

        notes = []
        for r in conn.execute("SELECT id, raw_json FROM notes ORDER BY created_at"):
            note = json.loads(r["raw_json"])
            note["blocks"] = blocks_by_note.get(r["id"], [])
            notes.append(note)

        cards = [json.loads(r["raw_json"]) for r in conn.execute(
            "SELECT raw_json FROM cards ORDER BY id")]
        chat = [json.loads(r["raw_json"]) for r in conn.execute(
            "SELECT raw_json FROM chat_turns ORDER BY note_id, at")]

        return {
            "kind": SNAPSHOT_KIND,
            "version": SNAPSHOT_VERSION,
            "notes": notes,
            "folders": folders,
            "cards": cards,
            "chat": chat,
        }
    finally:
        conn.close()


def stats():
    """Row counts per table -- the cheap 'did the migration land' check."""
    conn = connect()
    try:
        out = {}
        for table in TABLES:
            out[table] = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
        return out
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# capability_runs (P5-3/P5-4). Deliberately outside the TABLES/snapshot
# family above -- see the module docstring. The executor is the only writer;
# these are its whole interface to the store, so it never touches sqlite3
# directly and every run record goes through the same shape.

def create_run(run_id, manifest_name, manifest_version, source_id, now):
    conn = connect()
    try:
        with conn:
            conn.execute(
                """INSERT INTO capability_runs
                   (id, manifest_name, manifest_version, source_id, state,
                    stages, output_json, error, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (run_id, manifest_name, manifest_version, source_id, "queued",
                 json.dumps([]), None, None, now, now),
            )
    finally:
        conn.close()


def update_run(run_id, now, **fields):
    """Partial update -- `state`, `stages` (a list, JSON-encoded here),
    `output_json` (a dict, JSON-encoded here) and/or `error`."""
    if not fields:
        return
    cols, vals = [], []
    for k, v in fields.items():
        if k == "stages":
            v = json.dumps(v)
        elif k == "output_json" and v is not None:
            v = json.dumps(v)
        cols.append(f"{k}=?")
        vals.append(v)
    cols.append("updated_at=?")
    vals.append(now)
    vals.append(run_id)
    conn = connect()
    try:
        with conn:
            conn.execute(f"UPDATE capability_runs SET {', '.join(cols)} WHERE id=?", vals)
    finally:
        conn.close()


def _row_to_run(r):
    return {
        "run_id": r["id"],
        "manifest_name": r["manifest_name"],
        "manifest_version": r["manifest_version"],
        "source_id": r["source_id"],
        "state": r["state"],
        "stages": json.loads(r["stages"]),
        "output": json.loads(r["output_json"]) if r["output_json"] else None,
        "error": r["error"],
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    }


def get_run(run_id):
    conn = connect()
    try:
        r = conn.execute("SELECT * FROM capability_runs WHERE id=?", (run_id,)).fetchone()
        return _row_to_run(r) if r else None
    finally:
        conn.close()


def list_runs(manifest_name=None, limit=50):
    conn = connect()
    try:
        if manifest_name:
            rows = conn.execute(
                "SELECT * FROM capability_runs WHERE manifest_name=? "
                "ORDER BY created_at DESC LIMIT ?", (manifest_name, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM capability_runs ORDER BY created_at DESC LIMIT ?",
                (limit,)).fetchall()
        return [_row_to_run(r) for r in rows]
    finally:
        conn.close()
