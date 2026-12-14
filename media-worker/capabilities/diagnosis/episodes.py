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

from . import flags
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
# With the case file on, an episode lives as long as its conversation: a note's
# chat until "Clear chat" deletes it (delete_note_episode), a library chat's key
# is new for every conversation. Folder/scope keys are reused for ever and have
# no clear, so they keep the TTL.
CONVERSATION_KEY_PREFIXES = ("note-", "corpus-")
# The case file is not part of the MAX_TURNS window (a fact from turn 1 must
# still be there at turn 13); it is bounded by facts, oldest turn dropped first.
MAX_CASE_FACTS = 1500
MAX_CASE_VALUE = 400
MAX_CASE_HISTORY = 3


def ttl_for(key):
    if flags.case_file() and key.startswith(CONVERSATION_KEY_PREFIXES):
        return None
    return EPISODE_TTL_S


def merge_case(case, facts, turn):
    """Latest value wins per (object, key, source); earlier values are kept in
    `history`. Returns the new case dict: {"turns": n, "facts": [...]}."""
    by_id = {tuple(f["id"]): f for f in case.get("facts", [])}
    for f in facts:
        value = f.value[:MAX_CASE_VALUE]
        # nothing says a later unnamed document is the same file, so it replaces nothing
        ident = f.ident() + ((turn,) if f.shape == "unnamed" else ())
        old = by_id.get(ident)
        history = old["history"] if old else []
        if old and old["value"] != value:
            history = (history + [{"value": old["value"], "turn": old["turn"]}])[-MAX_CASE_HISTORY:]
        by_id[ident] = {"id": list(ident), "kind": f.kind, "object": f.name, "key": f.key,
                            "value": value, "turn": turn, "source": f.source,
                            "line": f.line[:MAX_CASE_VALUE], "history": history,
                            "table": f.shape.startswith("table ")}
    kept = sorted(by_id.values(), key=lambda x: x["turn"])[-MAX_CASE_FACTS:]
    return {"turns": turn, "facts": kept}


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

    def case_facts(self):
        """The case file: one entry per (object, key, source), with its turn."""
        return self.data.get("case", {}).get("facts", [])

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
        ttl = ttl_for(key)
        if ttl is not None and ts * 1000 - row[1] > ttl * 1000:
            return None
        return Episode(json.loads(row[0]))

    def record(self, key, parsed, findings, now=None, keep_artifact_text=False, case_facts=None):
        """case_facts (case file on): this turn's facts, merged into the case. An
        empty list still counts the turn, so turn numbers match the chat's."""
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
                if case_facts is not None:
                    case = data.get("case", {})
                    data["case"] = merge_case(case, case_facts, case.get("turns", 0) + 1)
                conn.execute("UPDATE diagnosis_episodes SET raw_json=?, updated_at=? WHERE conversation_key=?",
                             (json.dumps(data), ts, key))
            else:
                data = {"turns": [turn]}
                if case_facts is not None:
                    data["case"] = merge_case({}, case_facts, 1)
                conn.execute("INSERT INTO diagnosis_episodes (id, conversation_key, note_id, created_at, "
                             "updated_at, raw_json) VALUES (?,?,?,?,?,?)",
                             (f"ep-{key}"[:120], key, None, ts, ts, json.dumps(data)))
            conn.commit()
        finally:
            self._close(conn)
