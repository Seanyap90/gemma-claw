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

import contextlib
import hashlib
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

-- P3-3f (NITRO-CKO-BACKLOG.md): one note per CKO source, enforced
-- structurally rather than by a check-then-act read in application code --
-- two devices backfilling concurrently would otherwise both observe "no
-- note for this source" and both insert. Partial: a non-CKO note's
-- source_id is NULL, and SQLite treats every NULL in a unique index as
-- distinct from every other NULL, so many source_id-less notes still
-- coexist freely. IF NOT EXISTS applies retroactively to an existing
-- database on every boot (init_db runs every boot) -- no ADDED_COLUMNS-style
-- migration machinery needed, unlike an ALTER TABLE ADD COLUMN. Would fail
-- loudly on boot against a database that already held duplicate source_ids;
-- verified against the live artifacts.db before this shipped that it holds
-- none (0 notes at the time).
CREATE UNIQUE INDEX IF NOT EXISTS notes_source_id_unique
  ON notes(source_id) WHERE source_id IS NOT NULL;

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
  updated_at INTEGER NOT NULL,
  model_id TEXT
);

CREATE INDEX IF NOT EXISTS capability_runs_manifest
  ON capability_runs(manifest_name, created_at);

-- ADR-19 (NITRO-CKO-BACKLOG.md, SPEC 6.9 item 2): the durable half of
-- capability promotion. The registry root (media-worker/capabilities/) is
-- baked into the image, not a bind mount, so a manifest's own `status`
-- field cannot be the record of truth -- it does not survive a rebuild.
-- This table is that record instead, on the one volume in this stack that
-- does (the same one capability_runs already lives on). `revoked_at`
-- follows the retiredAt convention P3-5's cards already use elsewhere in
-- this codebase: append a revocation, never delete the promotion, so the
-- evidence of what was promoted and when survives being turned off.
-- manifest_hash (§2 fix, CR-diagnose-error-session-2026-09-08.md): a sha256
-- over the manifest file's own bytes plus every prompt/schema file it
-- references, taken at promotion time. NULL on rows written before this
-- column existed (deliberately left NULL by the migration below, never
-- backfilled) -- effective_status() treats NULL as a legacy promotion it
-- still trusts, so this closes the bypass for capabilities promoted AFTER
-- the fix ships without silently changing any already-promoted capability's
-- current active/runnable state.
CREATE TABLE IF NOT EXISTS capability_promotions (
  id TEXT PRIMARY KEY,
  manifest_name TEXT NOT NULL,
  manifest_version INTEGER NOT NULL,
  evidence_run_id TEXT NOT NULL,
  promoted_at INTEGER NOT NULL,
  revoked_at INTEGER,
  manifest_hash TEXT,
  model_id TEXT
);

CREATE INDEX IF NOT EXISTS capability_promotions_lookup
  ON capability_promotions(manifest_name, manifest_version, revoked_at);

-- P9-1 (NITRO-CKO-BACKLOG.md, ADR-10, SPEC 2.2's dataflow diagram: registry
-- lookup "found" goes to the executor, "gap" goes to "gap recorded; STOP").
-- The only writer is goclaw's capability_proposal.go, over the new
-- POST /capability_gaps route below, the one time it asks the live registry
-- for a capability name that does not exist. Append-only, one row per
-- occurrence (no dedup) -- same posture as capability_runs: this is the
-- raw material a human (or P10's offline generation step) reviews later,
-- not a counter.
CREATE TABLE IF NOT EXISTS capability_gaps (
  id TEXT PRIMARY KEY,
  requested_name TEXT NOT NULL,
  arguments_json TEXT,
  description TEXT,
  desired_input_scope TEXT,
  desired_output_type TEXT,
  example TEXT,
  one_shot_trace TEXT,
  draft_name TEXT,
  draft_manifest TEXT,
  draft_prompt TEXT,
  draft_schema TEXT,
  authored_at INTEGER,
  created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS capability_gaps_created
  ON capability_gaps(created_at);

-- DD-1-5 (DD-BACKLOG.md, DD-SPEC I-DD1): one row per `decide` question,
-- including failures and abstentions. Append-only, kept indefinitely (Q-3):
-- the log is the raw material for future labels and recalibration. Hashes,
-- not text, identify what was asked over what, so the log never duplicates
-- learner content. Outside the snapshot family (Q-4), like capability_runs.
CREATE TABLE IF NOT EXISTS decision_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at INTEGER NOT NULL,
  question_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  state_hash TEXT NOT NULL,
  question_hash TEXT NOT NULL,
  backend TEXT NOT NULL,
  model_id TEXT,
  answer_json TEXT,
  probabilities_json TEXT,
  calibrated INTEGER NOT NULL,
  abstained INTEGER NOT NULL,
  reason TEXT,
  latency_ms INTEGER NOT NULL,
  caller TEXT
);

CREATE INDEX IF NOT EXISTS decision_log_question
  ON decision_log(question_id, at);

-- DD-1-4: fitted temperatures per (question_type, backend, model_id). Same
-- DDL as decide.CALIBRATION_DDL (test_decide_units.py asserts they agree).
CREATE TABLE IF NOT EXISTS decision_calibrations (
    question_type TEXT NOT NULL,
    backend       TEXT NOT NULL,
    model_id      TEXT NOT NULL,
    temperature   REAL NOT NULL,
    ece           REAL,
    n             INTEGER,
    fitted_at     TEXT NOT NULL,
    PRIMARY KEY (question_type, backend, model_id)
);

-- DD-3-3 (DD-BACKLOG.md): diagnosis episodes -- what the learner pasted and
-- observed across one conversation, keyed by the frontend's stable
-- conversation key (goclaw's session keys are per turn). Written only by the
-- diagnosis vertical (capabilities/diagnosis/episodes.py, same DDL -- a unit
-- test asserts they agree). Outside the snapshot family (Q-4).
CREATE TABLE IF NOT EXISTS diagnosis_episodes (
  id TEXT PRIMARY KEY,
  conversation_key TEXT NOT NULL UNIQUE,
  note_id TEXT,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  raw_json TEXT NOT NULL
);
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


@contextlib.contextmanager
def write_transaction():
    """P3-3a (NITRO-CKO-BACKLOG.md): the ONLY safe way to read a row and then
    write it back based on what was read (a note read for regeneration merge,
    a card matched by stableKey, a backfill's "does this source already have
    a note" check). `connect()` above is for callers that only ever run a
    single statement or pure DML (import_snapshot's delete-then-insert) --
    those are already correct under Python's defaults and must not be
    switched to this.

    WHY THIS EXISTS, verified by direct reproduction against this
    container's Python 3.10.12 / SQLite 3.37.2 (full account in
    NITRO-CKO-P3-3-EXPLAINER.md Sec 5.1) -- not the docs-only assumption
    first written down, which was wrong in a way that mattered:

    Python's sqlite3 opens an implicit transaction only before INSERT/
    UPDATE/DELETE/REPLACE, never before SELECT. So `with conn: row =
    conn.execute("SELECT..."); conn.execute("UPDATE...")` runs the SELECT
    OUTSIDE any transaction. The suspected failure mode was
    SQLITE_BUSY_SNAPSHOT (an upgrade-after-read-staleness error). Reproduced
    instead: a completely SILENT LOST UPDATE, zero exceptions raised. A slow
    reader-then-writer (standing in for regeneration's LLM call) reads,
    sleeps, writes; a fast concurrent writer reads-and-commits entirely
    within that sleep; the slow writer's eventual UPDATE opens its OWN fresh
    implicit transaction, sees no active conflict (the fast writer already
    committed and left), and silently overwrites it with a value computed
    from data that was already stale. This is WORSE than an exception: it is
    undetectable by any test that only checks for errors, and it is exactly
    the "regeneration silently destroys a concurrent edit" failure
    NITRO-CKO-P3-3-EXPLAINER.md Sec 4.7 is written to prevent.

    Fix, also verified by reproduction: `BEGIN IMMEDIATE` before the read,
    which requires `isolation_level=None` so Python's own implicit-
    transaction bookkeeping steps fully aside for a literal BEGIN/COMMIT/
    ROLLBACK issued here. A competing writer then blocks for an ordinary
    lock wait (bounded by busy_timeout) instead of racing invisibly to
    SQLite -- confirmed: the second writer re-reads the first writer's
    already-committed value before writing on top of it. Both writes
    survive, in commit order.
    """
    os.makedirs(os.path.dirname(ARTIFACTS_DB), exist_ok=True)
    conn = sqlite3.connect(ARTIFACTS_DB, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


# P3-2b: columns added to tables that already exist in the wild. CREATE TABLE
# IF NOT EXISTS is a no-op against a live artifacts.db, so a column added to
# SCHEMA above reaches a fresh install and NEVER reaches the one database that
# actually holds the operator's library. Every entry here must therefore also
# be present in SCHEMA -- SCHEMA builds new databases, this upgrades old ones,
# and the round-trip test asserts the two agree.
ADDED_COLUMNS = (
    ("notes", "source_stamp_parts", "TEXT"),
    ("cards", "retired_at", "INTEGER"),
    ("capability_gaps", "description", "TEXT"),
    ("capability_gaps", "desired_input_scope", "TEXT"),
    ("capability_gaps", "desired_output_type", "TEXT"),
    ("capability_gaps", "example", "TEXT"),
    ("capability_gaps", "one_shot_trace", "TEXT"),
    ("capability_gaps", "draft_name", "TEXT"),
    ("capability_gaps", "draft_manifest", "TEXT"),
    ("capability_gaps", "draft_prompt", "TEXT"),
    ("capability_gaps", "draft_schema", "TEXT"),
    ("capability_gaps", "authored_at", "INTEGER"),
    ("capability_promotions", "manifest_hash", "TEXT"),
    # DD-1-5 (ADR-DD6): model identity as recorded data. Nullable, never
    # backfilled -- NULL means "recorded before model identity existed".
    ("capability_runs", "model_id", "TEXT"),
    ("capability_promotions", "model_id", "TEXT"),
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


def _note_etag(conn, note_id):
    """Strong ETag over exactly the bytes GET returns for this note: the
    note's own raw_json plus every block's raw_json, in position order.

    Same pattern as server.py's source_etag (P1-6/P4-4) -- a content hash,
    not a stored version column. Deliberately NOT a separate `version`
    schema column: this reuses a pattern already proven for the identical
    problem (detect a concurrent write without adding new state to keep in
    sync), rather than inventing a second mechanism.

    Takes an existing connection rather than opening its own, so PUT can
    call this INSIDE its write_transaction() -- the same reasoning /correct's
    own If-Match check gives (server.py ~3283): the ETag must reflect state
    as of the moment immediately before the write it is guarding, not an
    earlier read, or the precondition check does not close the gap it
    exists to close.

    Returns None if the note does not exist -- the caller's job to 404.
    """
    note_row = conn.execute(
        "SELECT raw_json FROM notes WHERE id=?", (note_id,)).fetchone()
    if note_row is None:
        return None
    block_rows = conn.execute(
        "SELECT raw_json FROM blocks WHERE note_id=? ORDER BY position",
        (note_id,)).fetchall()
    combined = note_row["raw_json"] + "|" + "|".join(r["raw_json"] for r in block_rows)
    return '"' + hashlib.sha256(combined.encode()).hexdigest() + '"'


def note_etag(note_id):
    """Read-only wrapper around _note_etag for GET (no write in flight, so a
    plain connect() is correct here -- see write_transaction()'s own
    docstring for which callers need which)."""
    conn = connect()
    try:
        return _note_etag(conn, note_id)
    finally:
        conn.close()


def get_note(note_id):
    """A single note assembled exactly like export_snapshot assembles every
    note -- same raw_json-plus-ordered-blocks logic, not reinvented, so the
    two can never silently diverge. Returns None if not found."""
    conn = connect()
    try:
        row = conn.execute("SELECT raw_json FROM notes WHERE id=?", (note_id,)).fetchone()
        if row is None:
            return None
        note = json.loads(row["raw_json"])
        note["blocks"] = [
            json.loads(r["raw_json"]) for r in conn.execute(
                "SELECT raw_json FROM blocks WHERE note_id=? ORDER BY position",
                (note_id,))
        ]
        return note
    finally:
        conn.close()


def put_note(note, if_match=None):
    """Upsert one note and replace its blocks. Returns (etag, status) where
    status is "ok" or "precondition_failed" (etag is None in the latter
    case).

    P3-3a: runs inside write_transaction() -- this reads (the If-Match
    check) before it writes, which is exactly the shape P3-3a exists for.
    P3-3b: If-Match checked INSIDE the transaction, immediately before the
    write, against a freshly recomputed ETag -- never a value the caller
    handed back from an earlier read. A caller that sends no If-Match gets
    today's behavior (write unconditionally), the same opt-in posture
    /correct's own If-Match already established. P3-3d: raw_json is written
    in the same INSERT/UPDATE statements as the typed columns, always, for
    both the note row and every block row -- never a separate step that
    could be skipped.

    Blocks are replaced wholesale (delete then reinsert with fresh
    `position`), matching import_snapshot's own approach and
    NITRO-CKO-P3-3-EXPLAINER.md Sec 4.6's documented mechanics -- a partial
    per-block update is not attempted here.

    Deliberately NOT where P3-3f's one-note-per-source race is closed: this
    function upserts by the note's own known `id` (an edit or a
    regeneration always knows which note it is touching), never inserts a
    fresh row for an unknown source -- that blind-insert path is
    backfillCkoNotes, a different caller, and P3-3f's own task.
    """
    note_id = note["id"]
    blocks = note.get("blocks") or []
    note_only = {k: v for k, v in note.items() if k != "blocks"}

    with write_transaction() as conn:
        if if_match is not None:
            current = _note_etag(conn, note_id)
            if current is not None and current != if_match:
                return None, "precondition_failed"

        conn.execute(
            """INSERT INTO notes
               (id, title, source_kind, source_id, folder_id,
                created_at, updated_at, last_opened_at, source_stamp,
                source_stamp_parts, raw_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET
                 title=excluded.title,
                 source_kind=excluded.source_kind,
                 source_id=excluded.source_id,
                 folder_id=excluded.folder_id,
                 created_at=excluded.created_at,
                 updated_at=excluded.updated_at,
                 last_opened_at=excluded.last_opened_at,
                 source_stamp=excluded.source_stamp,
                 source_stamp_parts=excluded.source_stamp_parts,
                 raw_json=excluded.raw_json""",
            (
                note_id,
                note.get("title", ""),
                note.get("sourceKind", ""),
                note.get("sourceId"),
                note.get("folderId"),
                _i(note.get("createdAt")) or 0,
                _i(note.get("updatedAt")) or 0,
                _i(note.get("lastOpenedAt")) or 0,
                note.get("sourceStamp"),
                _j(note.get("sourceStampParts")),
                json.dumps(note_only),
            ),
        )

        conn.execute("DELETE FROM blocks WHERE note_id=?", (note_id,))
        for pos, b in enumerate(blocks):
            conn.execute(
                """INSERT INTO blocks
                   (id, note_id, position, type, source_id, content_type,
                    chunk_index, verbatim, gen_hash, stable_key, raw_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    b["id"],
                    note_id,
                    pos,
                    b.get("type", ""),
                    b.get("sourceId"),
                    b.get("contentType"),
                    _i(b.get("chunkIndex")),
                    _b(b.get("verbatim")),
                    b.get("genHash"),
                    b.get("stableKey"),
                    json.dumps(b),
                ),
            )

        new_etag = _note_etag(conn, note_id)

    return new_etag, "ok"


def create_note_for_source(note):
    """Create-or-get by source_id (P3-3f, NITRO-CKO-BACKLOG.md). Closes the
    race backfillCkoNotes has today: two devices sharing artifacts.db could
    each observe "no note for source X" and both insert, producing two notes
    for one source, silently, with nothing at the storage layer to stop it.

    Closed STRUCTURALLY, not by checking first: the conditional INSERT below
    targets the partial UNIQUE index on notes(source_id) (SCHEMA above) via
    `ON CONFLICT (source_id) WHERE source_id IS NOT NULL DO NOTHING` --
    verified empirically that this targets the partial index correctly (a
    plain `ON CONFLICT(source_id)` does not, silently, if the WHERE clause is
    omitted) and that cursor.rowcount reliably distinguishes "my insert won"
    (1) from "someone already holds this source_id" (0). A check-then-insert
    written in Python would only narrow the race in Sec 3.9 of
    NITRO-CKO-P3-3-EXPLAINER.md, not close it -- the whole point of a unique
    index is that SQLite itself, not application logic, is what a second
    writer collides with.

    Returns (note, created). `created=False` means the caller's own
    candidate -- its own fresh id, its own freshly generated blocks -- is
    discarded entirely; some other writer's note for this source is already
    canonical and that row is returned instead, unmodified. The caller must
    not retry as an edit; a note it does not own must not have its blocks
    silently replaced by a losing candidate.

    Requires note["sourceId"] -- a non-CKO note (blank/text/pdf/docx) has no
    source to collide on and has no business here; it must go through
    put_note (an ordinary upsert by id) directly, never through this
    create-or-get path.
    """
    source_id = note.get("sourceId")
    if not source_id:
        raise ValueError("create_note_for_source requires a sourceId")

    note_id = note["id"]
    blocks = note.get("blocks") or []
    note_only = {k: v for k, v in note.items() if k != "blocks"}

    with write_transaction() as conn:
        cur = conn.execute(
            """INSERT INTO notes
               (id, title, source_kind, source_id, folder_id,
                created_at, updated_at, last_opened_at, source_stamp,
                source_stamp_parts, raw_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT (source_id) WHERE source_id IS NOT NULL DO NOTHING""",
            (
                note_id,
                note.get("title", ""),
                note.get("sourceKind", ""),
                source_id,
                note.get("folderId"),
                _i(note.get("createdAt")) or 0,
                _i(note.get("updatedAt")) or 0,
                _i(note.get("lastOpenedAt")) or 0,
                note.get("sourceStamp"),
                _j(note.get("sourceStampParts")),
                json.dumps(note_only),
            ),
        )
        won = cur.rowcount == 1

        if won:
            for pos, b in enumerate(blocks):
                conn.execute(
                    """INSERT INTO blocks
                       (id, note_id, position, type, source_id, content_type,
                        chunk_index, verbatim, gen_hash, stable_key, raw_json)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        b["id"],
                        note_id,
                        pos,
                        b.get("type", ""),
                        b.get("sourceId"),
                        b.get("contentType"),
                        _i(b.get("chunkIndex")),
                        _b(b.get("verbatim")),
                        b.get("genHash"),
                        b.get("stableKey"),
                        json.dumps(b),
                    ),
                )
            winning_id = note_id
        else:
            existing = conn.execute(
                "SELECT id FROM notes WHERE source_id=?", (source_id,)).fetchone()
            winning_id = existing["id"]

        # Re-read the canonical row INSIDE this same transaction, whichever
        # branch won, so the caller sees a single consistent view rather
        # than a value computed outside the transaction that guaranteed it.
        row = conn.execute(
            "SELECT raw_json FROM notes WHERE id=?", (winning_id,)).fetchone()
        result = json.loads(row["raw_json"])
        result["blocks"] = [
            json.loads(r["raw_json"]) for r in conn.execute(
                "SELECT raw_json FROM blocks WHERE note_id=? ORDER BY position",
                (winning_id,))
        ]

    return result, won


def list_notes():
    """Every note, assembled the same raw_json-plus-ordered-blocks way as
    get_note/export_snapshot -- not reinvented a third time. Backs
    HttpStore.all("notes") (P3-3 store cutover); ordering is left to the
    caller (Repo.listNotes already sorts by lastOpenedAt itself)."""
    conn = connect()
    try:
        blocks_by_note = {}
        for r in conn.execute(
                "SELECT note_id, raw_json FROM blocks ORDER BY note_id, position"):
            blocks_by_note.setdefault(r["note_id"], []).append(json.loads(r["raw_json"]))

        notes = []
        for r in conn.execute("SELECT id, raw_json FROM notes"):
            note = json.loads(r["raw_json"])
            note["blocks"] = blocks_by_note.get(r["id"], [])
            notes.append(note)
        return notes
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Folders, cards, chat_turns -- P3-3 store cutover (NITRO-CKO-BACKLOG.md).
# Unlike notes, these have no atomicity requirement of their own (a folder,
# card or chat turn is one row, not a row-plus-children), so plain single-
# statement DML on connect() is correct here -- see write_transaction()'s own
# docstring for which callers need the BEGIN IMMEDIATE variant and why these
# do not. Cards and chat get their own per-row routes rather than being
# folded into put_note's blocks-replacement: an FSRS review writes one card
# far more often than a note is edited, and folding it into "replace all
# blocks" would both be wasteful and widen every review's blast radius to
# unrelated blocks.

def get_folder(folder_id):
    conn = connect()
    try:
        row = conn.execute(
            "SELECT raw_json FROM folders WHERE id=?", (folder_id,)).fetchone()
        return None if row is None else json.loads(row["raw_json"])
    finally:
        conn.close()


def list_folders():
    conn = connect()
    try:
        return [json.loads(r["raw_json"]) for r in conn.execute(
            "SELECT raw_json FROM folders ORDER BY created_at")]
    finally:
        conn.close()


def put_folder(folder):
    conn = connect()
    try:
        with conn:
            conn.execute(
                """INSERT INTO folders (id, name, created_at, raw_json)
                   VALUES (?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     name=excluded.name,
                     created_at=excluded.created_at,
                     raw_json=excluded.raw_json""",
                (folder["id"], folder.get("name", ""),
                 _i(folder.get("createdAt")) or 0, json.dumps(folder)),
            )
        return folder
    finally:
        conn.close()


def delete_folder(folder_id):
    conn = connect()
    try:
        with conn:
            conn.execute("DELETE FROM folders WHERE id=?", (folder_id,))
    finally:
        conn.close()


def delete_folder_reparent(folder_id):
    """P11-2 (ADR-20): deleting a folder reparents its child notes and
    subfolders to the deleted folder's parent (root if it had none) instead
    of leaving a dangling folderId/parentId (the bare-DELETE gap ADR-20's
    context section names). Runs inside write_transaction() -- reading the
    folder plus every child, then writing all of them plus the delete, must
    land as one unit or a mid-sequence failure leaves a partial reparent.
    Returns the reparented folder ids and note ids for the caller to report.
    """
    with write_transaction() as conn:
        row = conn.execute(
            "SELECT raw_json FROM folders WHERE id=?", (folder_id,)).fetchone()
        if row is None:
            return None
        folder = json.loads(row["raw_json"])
        new_parent_id = folder.get("parentId")

        reparented_folders = []
        for r in conn.execute("SELECT id, raw_json FROM folders").fetchall():
            child = json.loads(r["raw_json"])
            if child.get("id") == folder_id or child.get("parentId") != folder_id:
                continue
            if new_parent_id is None:
                child.pop("parentId", None)
            else:
                child["parentId"] = new_parent_id
            conn.execute(
                "UPDATE folders SET raw_json=? WHERE id=?",
                (json.dumps(child), child["id"]),
            )
            reparented_folders.append(child["id"])

        reparented_notes = []
        for r in conn.execute(
                "SELECT id, raw_json FROM notes WHERE folder_id=?",
                (folder_id,)).fetchall():
            note = json.loads(r["raw_json"])
            if new_parent_id is None:
                note.pop("folderId", None)
            else:
                note["folderId"] = new_parent_id
            conn.execute(
                "UPDATE notes SET folder_id=?, raw_json=? WHERE id=?",
                (new_parent_id, json.dumps(note), note["id"]),
            )
            reparented_notes.append(note["id"])

        conn.execute("DELETE FROM folders WHERE id=?", (folder_id,))
        return {"reparentedFolders": reparented_folders, "reparentedNotes": reparented_notes}


def get_card(card_id):
    conn = connect()
    try:
        row = conn.execute(
            "SELECT raw_json FROM cards WHERE id=?", (card_id,)).fetchone()
        return None if row is None else json.loads(row["raw_json"])
    finally:
        conn.close()


def cards_for_note(note_id):
    conn = connect()
    try:
        return [json.loads(r["raw_json"]) for r in conn.execute(
            "SELECT raw_json FROM cards WHERE note_id=? ORDER BY id", (note_id,))]
    finally:
        conn.close()


def put_card(card):
    conn = connect()
    try:
        with conn:
            conn.execute(
                """INSERT INTO cards
                   (id, note_id, due, stability, difficulty, reps, lapses,
                    last_review, state, source_id, content_type, chunk_index,
                    frame_path, verbatim, stable_key, retired_at, raw_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     note_id=excluded.note_id,
                     due=excluded.due,
                     stability=excluded.stability,
                     difficulty=excluded.difficulty,
                     reps=excluded.reps,
                     lapses=excluded.lapses,
                     last_review=excluded.last_review,
                     state=excluded.state,
                     source_id=excluded.source_id,
                     content_type=excluded.content_type,
                     chunk_index=excluded.chunk_index,
                     frame_path=excluded.frame_path,
                     verbatim=excluded.verbatim,
                     stable_key=excluded.stable_key,
                     retired_at=excluded.retired_at,
                     raw_json=excluded.raw_json""",
                (
                    card["id"],
                    card.get("noteId", ""),
                    _i(card.get("due")) or 0,
                    float(card.get("stability") or 0),
                    float(card.get("difficulty") or 0),
                    _i(card.get("reps")) or 0,
                    _i(card.get("lapses")) or 0,
                    _i(card.get("lastReview")),
                    card.get("state", ""),
                    card.get("sourceId"),
                    card.get("contentType"),
                    _i(card.get("chunkIndex")),
                    card.get("framePath"),
                    _b(card.get("verbatim")),
                    card.get("stableKey"),
                    _i(card.get("retiredAt")),
                    json.dumps(card),
                ),
            )
        return card
    finally:
        conn.close()


def delete_card(card_id):
    conn = connect()
    try:
        with conn:
            conn.execute("DELETE FROM cards WHERE id=?", (card_id,))
    finally:
        conn.close()


def get_chat_turn(turn_id):
    conn = connect()
    try:
        row = conn.execute(
            "SELECT raw_json FROM chat_turns WHERE id=?", (turn_id,)).fetchone()
        return None if row is None else json.loads(row["raw_json"])
    finally:
        conn.close()


def chat_for_note(note_id):
    conn = connect()
    try:
        return [json.loads(r["raw_json"]) for r in conn.execute(
            "SELECT raw_json FROM chat_turns WHERE note_id=? ORDER BY at", (note_id,))]
    finally:
        conn.close()


def put_chat_turn(turn):
    conn = connect()
    try:
        with conn:
            conn.execute(
                """INSERT INTO chat_turns (id, note_id, at, raw_json)
                   VALUES (?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     note_id=excluded.note_id,
                     at=excluded.at,
                     raw_json=excluded.raw_json""",
                (turn["id"], turn.get("noteId", ""), _i(turn.get("at")) or 0,
                 json.dumps(turn)),
            )
        return turn
    finally:
        conn.close()


def delete_chat_turn(turn_id):
    conn = connect()
    try:
        with conn:
            conn.execute("DELETE FROM chat_turns WHERE id=?", (turn_id,))
    finally:
        conn.close()


# What a vertical keeps per note conversation outside chat_turns (registered
# from its bootstrap, like server.py's register_deterministic_fn, so nothing
# here names a vertical). `fn(conn, note_id)` runs inside clear_chat_for_note's
# transaction: it must use `conn` and must not commit.
CHAT_CLEAR_HOOKS = []


def register_chat_clear_hook(fn):
    CHAT_CLEAR_HOOKS.append(fn)


def clear_chat_for_note(note_id):
    """The note chat's "Clear chat": this note's turns plus whatever the hooks
    hold, all or nothing, so a failure can't leave a chat that looks empty but
    still feeds old context into the next turn. Cards are untouched: a card
    captured from chat carries no turn id, only text and a noteId. Idempotent,
    so a client may retry a lost response."""
    conn = connect()
    try:
        with conn:
            cur = conn.execute("DELETE FROM chat_turns WHERE note_id=?", (note_id,))
            for hook in CHAT_CLEAR_HOOKS:
                hook(conn, note_id)
        return {"turns_deleted": cur.rowcount}
    finally:
        conn.close()


def delete_note(note_id):
    """Store.delete("notes", id). Blocks cascade via ON DELETE CASCADE? --
    [V] no FK cascade is declared in SCHEMA, so blocks are deleted explicitly
    here rather than assumed to follow. Cards/chat for the note are NOT
    touched -- Repo.deleteNote (frontend/src/lib/db/index.ts) already does
    that cascade itself, one collection at a time through Store.delete, and
    duplicating it here would race the client's own cascade rather than help
    it."""
    conn = connect()
    try:
        with conn:
            conn.execute("DELETE FROM blocks WHERE note_id=?", (note_id,))
            conn.execute("DELETE FROM notes WHERE id=?", (note_id,))
    finally:
        conn.close()


CLEARABLE = {
    "notes": ("notes", "blocks"),
    "folders": ("folders",),
    "cards": ("cards",),
    "chat": ("chat_turns",),
}


def clear_collection(collection):
    """Store.clear(collection) -- wipes every row in the table(s) backing one
    Store collection. `notes` also wipes `blocks`, its child table, for the
    same reason delete_note above does: nothing else will.

    Raises KeyError for a collection this store doesn't back (`jobs` --
    HttpStore never routes that collection here at all, see the P3-3 design
    proposal; a KeyError here would mean HttpStore's own dispatch is wrong,
    not that the caller did something reasonable)."""
    tables = CLEARABLE[collection]
    conn = connect()
    try:
        with conn:
            for table in tables:
                conn.execute(f"DELETE FROM {table}")
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# capability_runs (P5-3/P5-4). Deliberately outside the TABLES/snapshot
# family above -- see the module docstring. The executor is the only writer;
# these are its whole interface to the store, so it never touches sqlite3
# directly and every run record goes through the same shape.

def create_run(run_id, manifest_name, manifest_version, source_id, now, model_id=None):
    """`model_id` (DD-1-5, ADR-DD6): the model llama-server had loaded when
    the run was created; None when unknown."""
    conn = connect()
    try:
        with conn:
            conn.execute(
                """INSERT INTO capability_runs
                   (id, manifest_name, manifest_version, source_id, state,
                    stages, output_json, error, created_at, updated_at, model_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (run_id, manifest_name, manifest_version, source_id, "queued",
                 json.dumps([]), None, None, now, now, model_id),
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
        "model_id": r["model_id"],
    }


def get_run(run_id):
    conn = connect()
    try:
        r = conn.execute("SELECT * FROM capability_runs WHERE id=?", (run_id,)).fetchone()
        return _row_to_run(r) if r else None
    finally:
        conn.close()


def list_runs(manifest_name=None, source_id=None, limit=50):
    conn = connect()
    try:
        clauses, params = [], []
        if manifest_name:
            clauses.append("manifest_name=?")
            params.append(manifest_name)
        if source_id:
            clauses.append("source_id=?")
            params.append(source_id)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(limit)
        rows = conn.execute(
            f"SELECT * FROM capability_runs {where} "
            "ORDER BY created_at DESC LIMIT ?", params).fetchall()
        return [_row_to_run(r) for r in rows]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# capability_promotions (ADR-19). server.py's promote/demote routes are the
# only writers; effective_status() below is the only reader every other
# capability route (list/run) goes through, so "promoted" has exactly one
# definition in this codebase.

def _row_to_promotion(r):
    return {
        "id": r["id"],
        "manifest_name": r["manifest_name"],
        "manifest_version": r["manifest_version"],
        "evidence_run_id": r["evidence_run_id"],
        "promoted_at": r["promoted_at"],
        "revoked_at": r["revoked_at"],
        "manifest_hash": r["manifest_hash"],
        "model_id": r["model_id"],
    }


def get_active_promotion(manifest_name, manifest_version):
    """The un-revoked promotion record for this exact (name, version), if
    any. Version-scoped deliberately (SPEC 6.9 item 2: "version is part of
    a run's identity") -- editing a manifest bumps its version, and an
    edited manifest is unreviewed until promoted again; promotion never
    carries forward across a version bump."""
    conn = connect()
    try:
        r = conn.execute(
            "SELECT * FROM capability_promotions WHERE manifest_name=? "
            "AND manifest_version=? AND revoked_at IS NULL "
            "ORDER BY promoted_at DESC LIMIT 1",
            (manifest_name, manifest_version)).fetchone()
        return _row_to_promotion(r) if r else None
    finally:
        conn.close()


def promote_capability(promotion_id, manifest_name, manifest_version, evidence_run_id, now,
                        manifest_hash=None, model_id=None):
    """Idempotent: a second promote of an already-(un-revoked)-promoted
    (name, version) is the caller's job to detect first (server.py checks
    get_active_promotion before calling this), matching /correct/promote's
    own "no auto-promotion, only trusts a caller-declared input" posture --
    this function only ever appends.

    manifest_hash (§2 fix): the content hash of what's being promoted RIGHT
    NOW, so a later re-authored manifest under the same (name, version) can
    be told apart from what this promotion actually vouched for. Optional
    (defaults NULL) only so old call sites don't break; server.py's route
    always supplies it.

    model_id (DD-1-5, ADR-DD6): the evidence run's model -- what the
    promotion actually vouched for. Recorded only; effective_status() does
    not read it (warn-only in v1)."""
    conn = connect()
    try:
        with conn:
            conn.execute(
                """INSERT INTO capability_promotions
                   (id, manifest_name, manifest_version, evidence_run_id,
                    promoted_at, revoked_at, manifest_hash, model_id)
                   VALUES (?,?,?,?,?,NULL,?,?)""",
                (promotion_id, manifest_name, manifest_version, evidence_run_id, now, manifest_hash,
                 model_id),
            )
    finally:
        conn.close()


def revoke_promotion(manifest_name, manifest_version, now):
    """Sets revoked_at on the active promotion, if one exists -- an
    additive field on the same evidence row (P3-5's retiredAt convention),
    never a delete, so the record of what was promoted and by which run
    survives being turned off. Returns True iff a row was actually revoked
    (server.py uses this for idempotency: revoking twice is a no-op, not
    an error)."""
    conn = connect()
    try:
        with conn:
            cur = conn.execute(
                """UPDATE capability_promotions SET revoked_at=?
                   WHERE manifest_name=? AND manifest_version=? AND revoked_at IS NULL""",
                (now, manifest_name, manifest_version),
            )
            return cur.rowcount > 0
    finally:
        conn.close()


def list_promotions(manifest_name=None, limit=50):
    conn = connect()
    try:
        if manifest_name:
            rows = conn.execute(
                "SELECT * FROM capability_promotions WHERE manifest_name=? "
                "ORDER BY promoted_at DESC LIMIT ?", (manifest_name, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM capability_promotions ORDER BY promoted_at DESC LIMIT ?",
                (limit,)).fetchall()
        return [_row_to_promotion(r) for r in rows]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# capability_gaps (P9-1). goclaw's capability_proposal.go is the only
# writer; server.py's /capability_gaps routes are its whole interface to
# the store, matching capability_runs' own "never touches sqlite3 directly"
# posture.

def _row_to_gap(r):
    d = {
        "id": r["id"],
        "requested_name": r["requested_name"],
        "arguments": json.loads(r["arguments_json"]) if r["arguments_json"] else None,
        "created_at": r["created_at"],
    }
    for col in ("description", "desired_input_scope", "desired_output_type",
                "example", "one_shot_trace", "draft_name", "draft_manifest",
                "draft_prompt", "draft_schema", "authored_at"):
        val = r[col] if col in r.keys() else None
        d[col] = val
    return d


def record_gap(gap_id, requested_name, arguments, now,
               description=None, desired_input_scope=None,
               desired_output_type=None, example=None,
               one_shot_trace=None, draft_name=None, draft_manifest=None,
               draft_prompt=None, draft_schema=None):
    conn = connect()
    try:
        with conn:
            conn.execute(
                """INSERT INTO capability_gaps
                   (id, requested_name, arguments_json, description,
                    desired_input_scope, desired_output_type, example,
                    one_shot_trace, draft_name, draft_manifest, draft_prompt,
                    draft_schema, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (gap_id, requested_name,
                 json.dumps(arguments) if arguments is not None else None,
                 description, desired_input_scope, desired_output_type,
                 example, one_shot_trace, draft_name, draft_manifest,
                 draft_prompt, draft_schema, now),
            )
    finally:
        conn.close()


def update_gap_trace(gap_id, one_shot_trace):
    conn = connect()
    try:
        with conn:
            conn.execute(
                "UPDATE capability_gaps SET one_shot_trace=? WHERE id=?",
                (one_shot_trace, gap_id),
            )
    finally:
        conn.close()


def update_gap_drafts(gap_id, draft_name=None, draft_manifest=None,
                      draft_prompt=None, draft_schema=None):
    """Ship 2: operator inline-edits a drafted manifest/prompt/schema before
    authoring, or the drafts are (re)computed server-side. Each field is set
    independently -- None means "leave unchanged", matching update_gap_trace's
    own single-field convention, since the caller may only be touching one
    of the three files."""
    sets, values = [], []
    for col, val in (("draft_name", draft_name),
                      ("draft_manifest", draft_manifest),
                      ("draft_prompt", draft_prompt),
                      ("draft_schema", draft_schema)):
        if val is not None:
            sets.append(f"{col}=?")
            values.append(val)
    if not sets:
        return
    values.append(gap_id)
    conn = connect()
    try:
        with conn:
            conn.execute(f"UPDATE capability_gaps SET {', '.join(sets)} WHERE id=?", values)
    finally:
        conn.close()


def clear_gap_drafts(gap_id):
    """Discard: drops the drafted content but keeps the gap row itself (the
    demand signal is still real even if this draft was rejected)."""
    conn = connect()
    try:
        with conn:
            conn.execute(
                """UPDATE capability_gaps
                   SET draft_name=NULL, draft_manifest=NULL, draft_prompt=NULL,
                       draft_schema=NULL
                   WHERE id=?""",
                (gap_id,),
            )
    finally:
        conn.close()


def mark_gap_authored(gap_id, now):
    conn = connect()
    try:
        with conn:
            conn.execute(
                "UPDATE capability_gaps SET authored_at=? WHERE id=?",
                (now, gap_id),
            )
    finally:
        conn.close()


def get_gap(gap_id):
    conn = connect()
    try:
        row = conn.execute(
            "SELECT * FROM capability_gaps WHERE id=?", (gap_id,)).fetchone()
        return _row_to_gap(row) if row is not None else None
    finally:
        conn.close()


def list_gaps(limit=50):
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT * FROM capability_gaps ORDER BY created_at DESC LIMIT ?",
            (limit,)).fetchall()
        return [_row_to_gap(r) for r in rows]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# decision_log (DD-1-5, I-DD1). Like capability_runs: outside the snapshot
# family, append-only, one writer (the /v1/systemone route via decide.py's
# `log` hook).

def append_decision_log(row, now, caller=None):
    """Write one decide() log row (decide.py's `log` hook shape)."""
    conn = connect()
    try:
        with conn:
            conn.execute(
                """INSERT INTO decision_log
                   (at, question_id, kind, state_hash, question_hash, backend, model_id,
                    answer_json, probabilities_json, calibrated, abstained, reason,
                    latency_ms, caller)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (now, row["question_id"], row["kind"], row["state_hash"], row["question_hash"],
                 row["backend"], row.get("model_id"), json.dumps(row.get("answer")),
                 json.dumps(row["probabilities"]) if row.get("probabilities") is not None else None,
                 int(bool(row.get("calibrated"))), int(bool(row.get("abstained"))),
                 row.get("reason"), int(row.get("latency_ms") or 0), caller),
            )
    finally:
        conn.close()
