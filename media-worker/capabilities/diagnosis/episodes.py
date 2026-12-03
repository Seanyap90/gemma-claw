"""DD-3-3 (DD-BACKLOG.md): diagnosis episodes -- what the learner tried and
observed across the turns of one conversation, keyed by the frontend's stable
`grounding.conversationKey` (goclaw's own session keys are per turn).

Stored in artifacts.db (`diagnosis_episodes`, see EPISODES_DDL), outside the
browser snapshot family (Q-4). The table is created only when the vertical is
wired in (DD-3-3 is a BC-7 stop-and-report); until then the store is used
with an in-memory database in tests, and /diagnosis/interpret works without
it from the recent-turns window alone.
"""
import json
import time

from .parse import KV

EPISODES_DDL = """
CREATE TABLE IF NOT EXISTS diagnosis_episodes (
  id TEXT PRIMARY KEY,
  conversation_key TEXT NOT NULL UNIQUE,
  note_id TEXT,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  raw_json TEXT NOT NULL
)
"""
MAX_TURNS = 12
# An episode older than this is a different attempt: it is not merged into a
# new turn, so an unrelated question later never inherits stale evidence.
EPISODE_TTL_S = 2 * 3600


def note_conversation_key(note_id):
    """The conversationKey a note's chat sends: noteChat.ts sessionKeyForNote
    (noteChatContract.test.ts pins the two together)."""
    return f"note-{note_id}"


def delete_note_episode(conn, note_id):
    """artifacts.register_chat_clear_hook callback: forgets a note's episode so
    a cleared chat can't feed old files or output into later evidence blocks.
    Exact key, never a prefix: note ids can extend one another. A database
    without the table has nothing to forget (see routes._store_if_ready)."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='diagnosis_episodes'").fetchone():
        conn.execute("DELETE FROM diagnosis_episodes WHERE conversation_key=?", (note_conversation_key(note_id),))


class Episode:
    def __init__(self, data):
        self.data = data

    def _kv(self, field):
        out = []
        for t in self.data.get("turns", []):
            out += [KV(**kv) for kv in t.get(field, [])]
        return out

    def _from(self, latest_only):
        """Turns to search for a file, newest first. latest_only: just the most recent recorded
        turn -- once the learner pastes something new, a file from an older paste turn is no
        longer the one they are working on (kind upgrade lab: a YAML pasted at turn 9 kept
        producing a 'computed fix' at turn 11)."""
        turns = list(reversed(self.data.get("turns", [])))
        return turns[:1] if latest_only else turns

    def artifact_kv(self, latest_only=False):
        for t in self._from(latest_only):
            if t.get("artifact_kv"):
                return [KV(**kv) for kv in t["artifact_kv"]]
        return []

    def observed_kv(self):
        return self._kv("observed_kv")

    def observed_text(self):
        return "\n".join(t.get("observed_text", "") for t in self.data.get("turns", []))

    def artifact_texts(self, latest_only=False):
        """The most recent turn's file texts (recorded only when computed
        fixes are on): [{kind, lang, text}]."""
        for t in self._from(latest_only):
            if t.get("artifact_texts"):
                return t["artifact_texts"]
        return []

    def findings(self):
        return [f for t in self.data.get("turns", []) for f in t.get("findings", [])]

    def findings_of_last(self, n):
        """Findings of the n most recent recorded turns, oldest first."""
        return [f for t in self.data.get("turns", [])[-n:] for f in t.get("findings", [])]

    def last_findings(self, within):
        """The findings of the most recent turn that had any, looking back `within` turns."""
        for t in reversed(self.data.get("turns", [])[-within:]):
            if t.get("findings"):
                return list(t["findings"])
        return []


class EpisodeStore:
    """`connect` returns a sqlite3 connection (artifacts.connect in the
    server; a shared in-memory connection in tests)."""

    def __init__(self, connect):
        self._connect = connect

    def ensure_table(self):
        conn = self._connect()
        try:
            conn.execute(EPISODES_DDL)
            conn.commit()
        finally:
            self._close(conn)

    def _close(self, conn):
        if getattr(self, "_keep_open", False):
            return
        conn.close()

    def load(self, key, now=None):
        conn = self._connect()
        try:
            row = conn.execute("SELECT raw_json, updated_at FROM diagnosis_episodes WHERE conversation_key=?",
                               (key,)).fetchone()
        finally:
            self._close(conn)
        if not row:
            return None
        ts = now if now is not None else time.time()
        if ts * 1000 - row[1] > EPISODE_TTL_S * 1000:
            return None
        return Episode(json.loads(row[0]))

    def record(self, key, parsed, findings, now=None, keep_artifact_text=False):
        ts = int((now if now is not None else time.time()) * 1000)
        turn = {
            "at": ts,
            "artifact_kv": [kv.__dict__ for kv in parsed.artifact_kv()],
            "observed_kv": [kv.__dict__ for kv in parsed.observed_kv()],
            "observed_text": parsed.observed_text()[:4000],
            "findings": [f["text"] for f in findings],
        }
        if keep_artifact_text and parsed.artifacts:  # DD-6-1: fixes need the file text, not just kv
            turn["artifact_texts"] = [{"kind": a.kind, "lang": a.lang, "text": a.text[:4000]}
                                      for a in parsed.artifacts]
        conn = self._connect()
        try:
            row = conn.execute("SELECT raw_json FROM diagnosis_episodes WHERE conversation_key=?",
                               (key,)).fetchone()
            if row:
                data = json.loads(row[0])
                data["turns"] = (data.get("turns", []) + [turn])[-MAX_TURNS:]
                conn.execute("UPDATE diagnosis_episodes SET raw_json=?, updated_at=? WHERE conversation_key=?",
                             (json.dumps(data), ts, key))
            else:
                conn.execute("INSERT INTO diagnosis_episodes (id, conversation_key, note_id, created_at, "
                             "updated_at, raw_json) VALUES (?,?,?,?,?,?)",
                             (f"ep-{key}"[:120], key, None, ts, ts, json.dumps({"turns": [turn]})))
            conn.commit()
        finally:
            self._close(conn)
