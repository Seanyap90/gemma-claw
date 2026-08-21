"""DE2E-C4 (DE2E-BACKLOG.md) -- DE2E-SPEC.md §5.5 rows 3, 7, 11: the
capability lifecycle. Model-dependent (I-DE4): needs the gpu compose profile
(`tools/e2e_stack.sh up-gpu`), marked `pytest.mark.model` + `pytest.mark.gpu`
so the deterministic core stays runnable without it.

I-DE4's hard rule: NEVER assert on LLM-generated text. Every assertion here
is structural -- schema-shaped output, run-record state machine, promotion
bookkeeping. What the model actually wrote is out of scope (that is the
Gemini oracle's job, not this suite's).

I-DE6: capability runs share `/spool/ingest.lock` with real ingest jobs
(server.py:1745-1763) -- this file never runs concurrently with anything
that touches /ingest.
"""
import time

import pytest

from conftest import TRANSCRIPT_SOURCE_ID

pytestmark = [pytest.mark.model, pytest.mark.gpu]

MANIFEST = "generate_flashcards"


def _run_capability(client, name: str, source_id: str, trial: bool = True, timeout: float = 180.0):
    r = client.post(f"/capabilities/{name}/run", json={"source_id": source_id, "trial": trial})
    started = r.json()
    run_id = started.get("run_id")
    if run_id is None:
        return r, None  # e.g. a 409 not_runnable -- caller inspects `r` directly

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rec = client.get(f"/capabilities/runs/{run_id}").json()
        if rec["state"] not in ("queued", "running"):
            return r, rec
        time.sleep(2)
    pytest.fail(f"run {run_id} did not reach a terminal state within {timeout}s")


@pytest.fixture()
def demoted(client):
    """Ensures generate_flashcards is NOT active before and after each test
    that uses it -- promotion is durable state in artifacts.db's
    capability_promotions table, which /artifacts/import never resets
    (DE2E-C1's row-17 asymmetry finding), so this file must clean up after
    itself rather than relying on the artifacts-reset fixture."""
    client.post(f"/capabilities/{MANIFEST}/demote")
    yield
    client.post(f"/capabilities/{MANIFEST}/demote")


# ---------------------------------------------------------------------------
# Row 3/7 -- a trial run reaches a terminal state with schema-shaped output.
# ---------------------------------------------------------------------------

def test_trial_run_succeeds_with_structural_shape(client):
    submit_resp, rec = _run_capability(client, MANIFEST, TRANSCRIPT_SOURCE_ID, trial=True)
    assert submit_resp.status_code == 202
    assert submit_resp.json()["state"] == "queued"

    assert rec["state"] == "succeeded"
    assert rec["error"] is None
    assert rec["manifest_name"] == MANIFEST
    assert rec["source_id"] == TRANSCRIPT_SOURCE_ID

    kinds = [s["kind"] for s in rec["stages"]]
    assert kinds == ["retrieve", "render", "llm", "llm", "deterministic"]
    assert all(s["state"] == "succeeded" for s in rec["stages"])

    cards = rec["output"]["cards"]
    assert isinstance(cards, list) and len(cards) >= 1
    for card in cards:
        # schemas/flashcards_output.schema.json's required fields, PLUS the
        # provenance_for_cards deterministic stage's added fields
        # (server.py:1642-1658) -- never the field *values*.
        assert set(card.keys()) >= {"front", "back", "topic", "source_id", "verbatim"}
        assert isinstance(card["front"], str) and card["front"]
        assert isinstance(card["back"], str) and card["back"]
        assert isinstance(card["topic"], str) and card["topic"]
        assert card["source_id"] == TRANSCRIPT_SOURCE_ID
        assert isinstance(card["verbatim"], bool)


def test_run_appears_in_run_list(client):
    _, rec = _run_capability(client, MANIFEST, TRANSCRIPT_SOURCE_ID, trial=True)
    listed = client.get(f"/capabilities/{MANIFEST}/runs").json()["runs"]
    assert any(r["run_id"] == rec["run_id"] for r in listed)


def test_run_with_no_matching_chunks_fails_fast_at_retrieve_stage(client):
    """The cheap, deterministic failure path: a nonexistent source_id fails
    the `retrieve` stage in milliseconds, no `llm` stage ever starts."""
    _, rec = _run_capability(client, MANIFEST, "de2e-empty-nonexistent-source",
                              trial=True, timeout=30.0)
    assert rec["state"] == "failed"
    assert rec["error"] == "empty_result"
    assert len(rec["stages"]) == 1
    assert rec["stages"][0]["kind"] == "retrieve"
    assert rec["stages"][0]["state"] == "failed"


# ---------------------------------------------------------------------------
# Row 11 -- capability lifecycle: not-runnable -> trial evidence -> promote
# -> runnable -> real run (no longer 409) -> demote -> not-runnable again.
# ---------------------------------------------------------------------------

def test_not_active_run_returns_409(client, demoted):
    r = client.post(f"/capabilities/{MANIFEST}/run", json={"source_id": TRANSCRIPT_SOURCE_ID})
    assert r.status_code == 409
    assert r.json() == {"error": "not_runnable", "reason": "manifest is proposed, not active"}


def test_full_promotion_lifecycle(client, demoted):
    caps = {c["name"]: c for c in client.get("/capabilities").json()["capabilities"]}
    assert caps[MANIFEST]["runnable"] is False
    assert caps[MANIFEST]["status"] == "proposed"

    _, evidence = _run_capability(client, MANIFEST, TRANSCRIPT_SOURCE_ID, trial=True)
    assert evidence["state"] == "succeeded"

    r = client.post(f"/capabilities/{MANIFEST}/promote", json={"run_id": evidence["run_id"]})
    assert r.status_code == 200
    promoted = r.json()
    assert promoted["status"] == "promoted"
    # DE2E-C1-family asymmetry, specific to THIS route: "promoted" uses
    # name/version, "already_promoted" uses manifest_name/manifest_version.
    assert promoted["name"] == MANIFEST
    assert promoted["version"] == evidence["manifest_version"]
    assert promoted["evidence_run_id"] == evidence["run_id"]

    caps = {c["name"]: c for c in client.get("/capabilities").json()["capabilities"]}
    assert caps[MANIFEST]["runnable"] is True
    assert caps[MANIFEST]["status"] == "active"

    # The 409 from test_not_active_run_returns_409 is now gone: a real
    # (non-trial) run is accepted.
    _, real_run = _run_capability(client, MANIFEST, TRANSCRIPT_SOURCE_ID, trial=False)
    assert real_run["state"] == "succeeded"

    r = client.post(f"/capabilities/{MANIFEST}/promote", json={"run_id": evidence["run_id"]})
    assert r.status_code == 200
    assert r.json()["status"] == "already_promoted"
    assert r.json()["manifest_name"] == MANIFEST
    assert r.json()["manifest_version"] == evidence["manifest_version"]

    r = client.post(f"/capabilities/{MANIFEST}/demote")
    assert r.status_code == 200
    assert r.json() == {"status": "demoted", "name": MANIFEST, "version": evidence["manifest_version"]}

    caps = {c["name"]: c for c in client.get("/capabilities").json()["capabilities"]}
    assert caps[MANIFEST]["runnable"] is False

    r = client.post(f"/capabilities/{MANIFEST}/run", json={"source_id": TRANSCRIPT_SOURCE_ID})
    assert r.status_code == 409


def test_demote_when_already_proposed_is_idempotent(client, demoted):
    r = client.post(f"/capabilities/{MANIFEST}/demote")
    assert r.status_code == 200
    assert r.json()["status"] == "already_proposed"


def test_promote_evidence_mismatch_wrong_manifest(client, demoted):
    """Cites a real succeeded run, but for the WRONG manifest name."""
    _, evidence = _run_capability(client, MANIFEST, TRANSCRIPT_SOURCE_ID, trial=True)
    assert evidence["state"] == "succeeded"

    r = client.post("/capabilities/generate_notes/promote", json={"run_id": evidence["run_id"]})
    assert r.status_code == 400
    assert r.json()["error"] == "evidence_mismatch"


def test_promote_evidence_not_succeeded(client, demoted):
    _, failed_run = _run_capability(client, MANIFEST, "de2e-empty-nonexistent-source",
                                     trial=True, timeout=30.0)
    assert failed_run["state"] == "failed"

    r = client.post(f"/capabilities/{MANIFEST}/promote", json={"run_id": failed_run["run_id"]})
    assert r.status_code == 400
    assert r.json()["error"] == "evidence_not_succeeded"


def test_promote_missing_run_id_400(client, demoted):
    r = client.post(f"/capabilities/{MANIFEST}/promote", json={})
    assert r.status_code == 400
    assert r.json() == {"error": "missing run_id"}


def test_promote_unknown_run_id_404(client, demoted):
    r = client.post(f"/capabilities/{MANIFEST}/promote", json={"run_id": "de2e-nonexistent-run-id"})
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# I-DE6 -- two capability runs submitted back-to-back must both reach a
# terminal state without interfering; a real ingest job would contend for
# the same lock (DE2E-SPEC.md §2.4), which this suite cannot exercise
# headless (DE2E-C3's scope decision), but same-lock contention between two
# capability runs is directly observable and must never fail arbitrarily.
# ---------------------------------------------------------------------------

def test_concurrent_capability_runs_serialize_without_arbitrary_failure(client):
    r1 = client.post(f"/capabilities/{MANIFEST}/run",
                      json={"source_id": TRANSCRIPT_SOURCE_ID, "trial": True})
    r2 = client.post(f"/capabilities/{MANIFEST}/run",
                      json={"source_id": TRANSCRIPT_SOURCE_ID, "trial": True})
    assert r1.status_code == 202
    assert r2.status_code == 202
    run_id_1, run_id_2 = r1.json()["run_id"], r2.json()["run_id"]

    def wait(run_id, timeout=180.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            rec = client.get(f"/capabilities/runs/{run_id}").json()
            if rec["state"] not in ("queued", "running"):
                return rec
            time.sleep(2)
        pytest.fail(f"run {run_id} did not reach a terminal state within {timeout}s")

    rec1, rec2 = wait(run_id_1), wait(run_id_2)
    assert rec1["state"] == "succeeded"
    assert rec2["state"] == "succeeded"
    # The single-worker capability queue (server.py:1834-1852) serializes
    # execution start-to-start; confirm the two runs' llm-stage windows did
    # not overlap (the observable proof of serialization, not an assumption).
    def llm_window(rec):
        llm_stages = [s for s in rec["stages"] if s["kind"] == "llm"]
        return (min(s["started_at"] for s in llm_stages), max(s["ended_at"] for s in llm_stages))

    (s1, e1), (s2, e2) = llm_window(rec1), llm_window(rec2)
    assert e1 <= s2 or e2 <= s1, (
        f"expected non-overlapping execution windows, got run1=({s1},{e1}) run2=({s2},{e2})")
