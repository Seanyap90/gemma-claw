"""DE2E-C1 (DE2E-BACKLOG.md) -- DE2E-SPEC.md §5.5 row 17: GET /artifacts/export
-> POST /artifacts/import round-trip, including the asymmetry that
capability_runs/capability_promotions/capability_gaps are excluded from
TABLES (artifacts.py:217) and therefore do NOT round-trip through
export/import -- a real behavior, not a gap in this test."""
import json

from _golden import assert_repeatable
from conftest import FIXTURES_DIR


def test_export_repeatable(client):
    assert_repeatable(lambda: client.get("/artifacts/export").json())


def test_export_import_round_trip_preserves_stats(client, reset_artifacts):
    before = client.get("/artifacts/stats").json()
    exported = client.get("/artifacts/export").json()

    r = client.post("/artifacts/import", json=exported)
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    after = client.get("/artifacts/stats").json()
    assert after == before


def test_import_replaces_not_accumulates(client, reset_artifacts):
    """import_snapshot() is DELETE-then-insert over TABLES in one transaction
    (artifacts.py:351-378) -- importing the same snapshot twice must not
    double the row counts."""
    snapshot = json.loads((FIXTURES_DIR / "artifacts_snapshot.json").read_text())
    r1 = client.post("/artifacts/import", json=snapshot).json()
    r2 = client.post("/artifacts/import", json=snapshot).json()
    assert r1["imported"] == r2["imported"]


def test_clear_note_chat_is_scoped_to_one_note(client, reset_artifacts):
    """DELETE /artifacts/notes/<id>/chat removes one note's turns (and its
    diagnosis episode, proven through the same /diagnosis/interpret the chat
    path uses) and nothing else in the store."""
    def turn(tid, note):
        return {"id": tid, "noteId": note, "role": "user", "content": "x", "at": 1}

    def attempt(note, question):
        grounding = {"conversationKey": f"note-{note}", "scope": "note",
                     "question": question, "passages": []}
        r = client.post("/diagnosis/interpret", json={"grounding": grounding, "user_text": ""})
        r.raise_for_status()
        return r.json()

    pasted = "my service won't start\n$ systemctl status x\n   Active: failed (Result: exit-code)\n"
    for tid, note in (("clear-a", "clear-note-a"), ("clear-b", "clear-note-b")):
        client.put(f"/artifacts/chat/{tid}", json=turn(tid, note)).raise_for_status()
        attempt(note, pasted)
    before = client.get("/artifacts/stats").json()
    assert attempt("clear-note-a", "what next?")["has_state"], "the episode must carry the earlier output"

    r = client.delete("/artifacts/notes/clear-note-a/chat")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "turns_deleted": 1}

    assert client.get("/artifacts/notes/clear-note-a/chat").json() == {"chat": []}
    assert [t["id"] for t in client.get("/artifacts/notes/clear-note-b/chat").json()["chat"]] == ["clear-b"]
    assert not attempt("clear-note-a", "what next?")["has_state"], "a cleared chat must not keep its episode"
    assert attempt("clear-note-b", "what next?")["has_state"], "the other note keeps its episode"

    after = client.get("/artifacts/stats").json()
    assert after == {**before, "chat_turns": before["chat_turns"] - 1}


def test_capability_gaps_survive_an_artifacts_import(client, reset_artifacts):
    """The row-17 asymmetry, proven rather than asserted from documentation:
    record a capability gap, import an artifacts snapshot (which DELETEs
    every TABLES row), and confirm the gap is still there afterward."""
    before_gaps = client.get("/capability_gaps").json()["gaps"]

    r = client.post("/capability_gaps", json={"name": "de2e-roundtrip-probe"})
    assert r.status_code == 201
    gap_id = r.json()["id"]

    snapshot = json.loads((FIXTURES_DIR / "artifacts_snapshot.json").read_text())
    client.post("/artifacts/import", json=snapshot).raise_for_status()

    after_gaps = client.get("/capability_gaps").json()["gaps"]
    assert len(after_gaps) == len(before_gaps) + 1
    assert any(g["id"] == gap_id for g in after_gaps), (
        "capability_gaps must survive /artifacts/import -- it is excluded "
        "from TABLES (artifacts.py:217), so import's DELETE never reaches it")
