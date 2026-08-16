"""DE2E-C5 (DE2E-BACKLOG.md) -- DE2E-SPEC.md §5.5 row 12: NL capability
proposal + the handleChatConfirm gate. Drives the real e2e goclaw over WS
(eval/ws_driver.py). Model-dependent (I-DE4).

Assertions are structural: whether a capability_proposal event fires, its
`name`/`proposalId` fields, and -- checked via the real HTTP side-effect,
never the model's prose -- whether exactly one
`POST /capabilities/<name>/run` actually happened. `propose_capability`
itself never executes anything (internal/tools/capability_proposal.go's own
package doc); only `chat.confirm(confirm=true)` does
(internal/gateway/websocket.go:490).

Live-verified finding (2026-08-16), not documented anywhere else in this
repo: `propose_capability`'s `lookupCapability` checks `Runnable` BEFORE
ever creating a proposal (capability_proposal.go:~133-145) -- a `proposed`
(not-yet-promoted) capability can never be NL-proposed at all, let alone
confirmed. Observed directly: asking the agent to propose
`generate_flashcards` while it was still `proposed` produced a `tool_result`
with `"error":"capability \\"generate_flashcards\\" exists but is
\\"proposed\\", not runnable yet (needs promotion)"` and NO
`capability_proposal` event ever appeared -- the model only reported the
error in prose. Every test here that expects a real proposal therefore
promotes the capability first via the same HTTP lifecycle DE2E-C4 already
characterizes."""
import asyncio
import os
import sys
import time
import uuid
from pathlib import Path

import pytest
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval"))
from ws_driver import cleanup_session, send_and_wait_capability_proposal, send_confirm

from conftest import TRANSCRIPT_SOURCE_ID

pytestmark = [pytest.mark.model, pytest.mark.gpu]

GOCLAW_CONTAINER = "gemma-openclaw-e2e-goclaw"
CAPABILITY_NAME = "generate_flashcards"

PROPOSE_TEXT = (
    f'Use the "{CAPABILITY_NAME}" capability to generate flashcards for the '
    f'already-ingested video "{TRANSCRIPT_SOURCE_ID}". Propose this capability '
    f'now via propose_capability with name "{CAPABILITY_NAME}" and arguments '
    f'source_id "{TRANSCRIPT_SOURCE_ID}". Do this immediately, before writing '
    f'any other text.'
)


@pytest.fixture(scope="session")
def goclaw_ws_url():
    port = os.environ.get("DE2E_GOCLAW_PORT", "18790")
    return f"ws://127.0.0.1:{port}/ws"


def session_key(name: str) -> str:
    return f"de2e-proposal-{name}-{uuid.uuid4().hex[:8]}"


@pytest.fixture()
def promoted(client):
    """Promotes CAPABILITY_NAME via a real trial run + /promote (the same
    lifecycle DE2E-C4 characterizes) so propose_capability's Runnable check
    passes. Demotes in teardown -- promotion is durable capability_promotions
    state that /artifacts/import never resets (DE2E-C1's row-17 asymmetry)."""
    client.post(f"/capabilities/{CAPABILITY_NAME}/demote")
    r = client.post(f"/capabilities/{CAPABILITY_NAME}/run",
                     json={"source_id": TRANSCRIPT_SOURCE_ID, "trial": True})
    run_id = r.json()["run_id"]
    deadline = time.monotonic() + 180.0
    while time.monotonic() < deadline:
        rec = client.get(f"/capabilities/runs/{run_id}").json()
        if rec["state"] not in ("queued", "running"):
            break
        time.sleep(2)
    assert rec["state"] == "succeeded", f"setup: trial run did not succeed: {rec}"
    r = client.post(f"/capabilities/{CAPABILITY_NAME}/promote", json={"run_id": run_id})
    assert r.status_code == 200, f"setup: promote failed: {r.json()}"
    yield
    client.post(f"/capabilities/{CAPABILITY_NAME}/demote")


async def _get_proposal(url, key, text, timeout=60.0):
    cleanup_session(key, container=GOCLAW_CONTAINER)
    ws = await websockets.connect(url, max_size=None)
    proposal, tool_calls, terminal = await send_and_wait_capability_proposal(
        ws, key, text, "scored", timeout=timeout)
    return ws, proposal, tool_calls, terminal


def _count_runs(client, name):
    return len(client.get(f"/capabilities/{name}/runs").json()["runs"])


def test_propose_capability_requires_promotion_first(client, goclaw_ws_url):
    """Characterizes the finding in this module's docstring as a live,
    repeatable fact: with the capability still `proposed`, no
    capability_proposal event fires, and the tool_result carries the
    not-runnable error."""
    # Defensive, not order-dependent: demote first regardless of what ran
    # before this test in the session.
    client.post(f"/capabilities/{CAPABILITY_NAME}/demote")
    caps = {c["name"]: c for c in client.get("/capabilities").json()["capabilities"]}
    assert caps[CAPABILITY_NAME]["runnable"] is False

    key = session_key("not-promoted")

    async def go():
        ws = None
        try:
            ws, proposal, tool_calls, terminal = await _get_proposal(
                goclaw_ws_url, key, PROPOSE_TEXT, timeout=45.0)
            return proposal, tool_calls, terminal
        finally:
            if ws is not None:
                await ws.close()
            cleanup_session(key, container=GOCLAW_CONTAINER)

    proposal, tool_calls, terminal = asyncio.run(go())
    assert proposal is None
    assert tool_calls, "expected propose_capability to have been called and errored"


def test_propose_capability_surfaces_for_a_known_capability(goclaw_ws_url, promoted):
    key = session_key("known")

    async def go():
        ws = None
        try:
            ws, proposal, tool_calls, terminal = await _get_proposal(
                goclaw_ws_url, key, PROPOSE_TEXT)
            return proposal, tool_calls, terminal
        finally:
            if ws is not None:
                await ws.close()
            cleanup_session(key, container=GOCLAW_CONTAINER)

    proposal, tool_calls, terminal = asyncio.run(go())
    assert proposal is not None, (
        f"expected a capability_proposal event; got tool_calls={tool_calls}, terminal={terminal}")
    assert proposal.get("name") == CAPABILITY_NAME
    assert proposal.get("proposalId")
    assert proposal.get("arguments", {}).get("source_id") == TRANSCRIPT_SOURCE_ID


def test_propose_capability_unknown_name_records_a_gap(client, goclaw_ws_url):
    """Unknown-name path is independent of promotion state: lookupCapability
    fails to find the manifest at all, straight to the best-effort
    recordGap -- no `promoted` fixture needed."""
    before = client.get("/capability_gaps").json()["gaps"]
    key = session_key("unknown")
    gap_name = f"de2e_nonexistent_capability_{uuid.uuid4().hex[:8]}"

    async def go():
        cleanup_session(key, container=GOCLAW_CONTAINER)
        try:
            async with websockets.connect(goclaw_ws_url, max_size=None) as ws:
                proposal, tool_calls, terminal = await send_and_wait_capability_proposal(
                    ws, key,
                    f'Call propose_capability now with name "{gap_name}" and empty '
                    f'arguments. Make this exact tool call immediately, before '
                    f'writing any other text.',
                    "scored", timeout=45.0)
                return proposal
        finally:
            cleanup_session(key, container=GOCLAW_CONTAINER)

    proposal = asyncio.run(go())
    assert proposal is None, "an unknown capability name must never produce a proposal event"

    after = client.get("/capability_gaps").json()["gaps"]
    assert len(after) == len(before) + 1
    assert any(g["requested_name"] == gap_name for g in after), (
        f"expected a gap recorded for {gap_name!r} (capability_proposal.go's "
        f"best-effort recordGap on an unknown name)")


def test_confirm_true_executes_exactly_one_run(client, goclaw_ws_url, promoted):
    key = session_key("confirm-true")

    async def go():
        ws = None
        try:
            ws, proposal, _, _ = await _get_proposal(goclaw_ws_url, key, PROPOSE_TEXT)
            assert proposal is not None, "setup: expected a proposal to confirm"
            before = _count_runs(client, CAPABILITY_NAME)
            resp = await send_confirm(ws, proposal["proposalId"], True)
            return proposal, resp, before
        finally:
            if ws is not None:
                await ws.close()
            cleanup_session(key, container=GOCLAW_CONTAINER)

    proposal, resp, before = asyncio.run(go())
    result = resp.get("result", {})
    assert result.get("ok") is True
    assert result.get("executed") is True

    after = _count_runs(client, CAPABILITY_NAME)
    assert after == before + 1, "confirm:true must trigger exactly one new capability run"


def test_confirm_false_does_not_execute(client, goclaw_ws_url, promoted):
    key = session_key("confirm-false")

    async def go():
        ws = None
        try:
            ws, proposal, _, _ = await _get_proposal(goclaw_ws_url, key, PROPOSE_TEXT)
            assert proposal is not None, "setup: expected a proposal to deny"
            before = _count_runs(client, CAPABILITY_NAME)
            resp = await send_confirm(ws, proposal["proposalId"], False)
            return resp, before
        finally:
            if ws is not None:
                await ws.close()
            cleanup_session(key, container=GOCLAW_CONTAINER)

    resp, before = asyncio.run(go())
    result = resp.get("result", {})
    assert result.get("ok") is True
    assert result.get("executed") is False

    after = _count_runs(client, CAPABILITY_NAME)
    assert after == before, "confirm:false must never trigger a capability run"


def test_replayed_proposal_id_is_rejected(goclaw_ws_url, promoted):
    key = session_key("replay")

    async def go():
        ws = None
        try:
            ws, proposal, _, _ = await _get_proposal(goclaw_ws_url, key, PROPOSE_TEXT)
            assert proposal is not None, "setup: expected a proposal"
            first = await send_confirm(ws, proposal["proposalId"], False, msg_id="confirm1")
            second = await send_confirm(ws, proposal["proposalId"], False, msg_id="confirm2")
            return first, second
        finally:
            if ws is not None:
                await ws.close()
            cleanup_session(key, container=GOCLAW_CONTAINER)

    first, second = asyncio.run(go())
    assert "error" not in first
    assert "error" in second, "a replayed proposalId must be rejected, not resolved twice"
    assert second["error"]["code"] == -32602
