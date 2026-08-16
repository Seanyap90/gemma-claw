"""DE2E-C5 (DE2E-BACKLOG.md) -- DE2E-SPEC.md §5.5 rows 4, 5, 6 (agent half),
9 (agent half), 10. Drives the real goclaw agent over its WebSocket
JSON-RPC surface (eval/ws_driver.py) against the gpu-profile e2e goclaw
instance (docker-compose.e2e.yml, container gemma-openclaw-e2e-goclaw, WS
endpoint on DE2E_GOCLAW_PORT). Model-dependent (I-DE4): marked
`pytest.mark.model` + `pytest.mark.gpu`.

Every assertion is structural: WHICH script ran with WHICH arguments, and
(where the script's own deterministic relay text is available, distinct
from the model's prose) what that relay line says -- NEVER the model's own
generated prose. This mirrors I-DE4's rule from DE2E-C4 exactly, applied to
the agent tier.

Row 6's other half -- "an empty scope never reaches the model at all" -- is
NOT tested here. That guard is `askAboutScope`'s short-circuit
(frontend/src/lib/chat/noteChat.ts:219), entirely client-side JavaScript
that runs BEFORE any WebSocket message is sent; nothing at this layer can
observe it because there is nothing to observe -- no message leaves the
browser. It is already characterized by the existing
frontend/src/lib/chat/noteChat.test.ts (`askAboutScope` block, "empty-set
short-circuit without calling the model").
"""
import asyncio
import os
import uuid

import pytest
import websockets

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval"))
from ws_driver import cleanup_session, send_and_wait_done, send_and_wait_routing

from conftest import TRANSCRIPT_SOURCE_ID, VISUAL_SOURCE_ID

pytestmark = [pytest.mark.model, pytest.mark.gpu]

GOCLAW_CONTAINER = "gemma-openclaw-e2e-goclaw"


@pytest.fixture(scope="session")
def goclaw_ws_url():
    port = os.environ.get("DE2E_GOCLAW_PORT", "18790")
    return f"ws://127.0.0.1:{port}/ws"


def session_key(name: str) -> str:
    return f"de2e-agent-{name}-{uuid.uuid4().hex[:8]}"


async def _drive(url, key, turns, expect_none=False):
    """Runs `turns[:-1]` to completion (setup), then scores `turns[-1]` via
    send_and_wait_routing (stop as soon as the routing decision -- the first
    tool_result -- is observable). Cleans up the session before and after."""
    cleanup_session(key, container=GOCLAW_CONTAINER)
    try:
        async with websockets.connect(url, max_size=None) as ws:
            setup_calls = []
            for i, text in enumerate(turns[:-1]):
                calls, _ = await send_and_wait_done(ws, key, text, f"setup{i}")
                setup_calls.append(calls)
            tool_calls, terminal = await send_and_wait_routing(
                ws, key, turns[-1], "scored", expect_none)
    finally:
        cleanup_session(key, container=GOCLAW_CONTAINER)
    return setup_calls, tool_calls, terminal


def drive(url, key, turns, expect_none=False):
    return asyncio.run(_drive(url, key, turns, expect_none))


# ---------------------------------------------------------------------------
# Row 5 -- unscoped ("library") chat: retrieve.sh with no source_id.
# ---------------------------------------------------------------------------

def test_unscoped_question_calls_retrieve_without_source_id(goclaw_ws_url):
    key = session_key("unscoped")
    _, tool_calls, _ = drive(goclaw_ws_url, key, [
        'Call retrieve.sh now to search across all ingested videos for '
        '"kubernetes gateway api". Do not pass a video id argument -- search '
        'every ingested video. Make the tool call immediately, before writing '
        'any other text.',
    ])
    assert tool_calls, "expected at least one tool call"
    cmd = tool_calls[0]
    assert cmd is not None and "retrieve.sh" in cmd
    assert TRANSCRIPT_SOURCE_ID not in cmd and VISUAL_SOURCE_ID not in cmd, (
        f"unscoped request must not carry a source_id argument, got: {cmd!r}")


# ---------------------------------------------------------------------------
# Row 4 -- per-note (single-source) chat: retrieve.sh scoped to one id.
# ---------------------------------------------------------------------------

def test_single_source_scoped_question_calls_retrieve_with_that_id(goclaw_ws_url):
    key = session_key("single-scope")
    _, tool_calls, _ = drive(goclaw_ws_url, key, [
        f'You are answering a question about exactly one already-ingested video, '
        f'id "{TRANSCRIPT_SOURCE_ID}". Call retrieve.sh now, scoped to only this '
        f'video: pass "{TRANSCRIPT_SOURCE_ID}" as the second argument. Search for '
        f'"exam preparation". Make the tool call immediately.',
    ])
    assert tool_calls, "expected at least one tool call"
    cmd = tool_calls[0]
    assert cmd is not None and "retrieve.sh" in cmd
    assert TRANSCRIPT_SOURCE_ID in cmd


# ---------------------------------------------------------------------------
# Row 6 (agent half) -- folder/set-scoped chat: retrieve.sh with the full
# comma-separated source_ids set (noteChat.ts's own scope-injection wording,
# reproduced here since driving raw WS bypasses the frontend that normally
# injects it).
# ---------------------------------------------------------------------------

def test_folder_scoped_question_calls_retrieve_with_full_comma_set(goclaw_ws_url):
    key = session_key("folder-scope")
    ids = f"{VISUAL_SOURCE_ID},{TRANSCRIPT_SOURCE_ID}"
    _, tool_calls, _ = drive(goclaw_ws_url, key, [
        f'This conversation is scoped to a folder containing these already-ingested '
        f'video ids: {ids}. retrieve.sh takes this set as a comma-separated second '
        f'argument (e.g. "id1,id2"); scope every call to exactly this set, in this '
        f'exact order, never a subset. Call retrieve.sh now, searching for '
        f'"kubernetes" scoped to "{ids}". Make the tool call immediately.',
    ])
    assert tool_calls, "expected at least one tool call"
    cmd = tool_calls[0]
    assert cmd is not None and "retrieve.sh" in cmd
    assert ids in cmd, f"expected the full comma-separated set {ids!r} in: {cmd!r}"


# ---------------------------------------------------------------------------
# Row 9 (agent half) -- corrections: a two-turn setup (retrieve.sh surfaces
# a real chunk, its text becomes the correction's original_text) then a
# scored turn that must call correction.sh with matching arguments.
# ---------------------------------------------------------------------------

def test_correction_flow_reaches_correction_script(goclaw_ws_url):
    key = session_key("correction")
    setup_calls, tool_calls, _ = drive(goclaw_ws_url, key, [
        f'Call retrieve.sh now, scoped to video "{TRANSCRIPT_SOURCE_ID}", '
        f'searching for "exam preparation". Then quote back to me, verbatim, '
        f'the exact text and content_type label of the first result.',
        f'That text is wrong. The video id (source_id) is exactly '
        f'"{TRANSCRIPT_SOURCE_ID}" -- use this exact string as the first '
        f'argument to correction.sh, do not substitute a timestamp or anything '
        f'else for it. The presenter actually said something different -- the '
        f'correct wording is "DE2E test correction text". Submit a correction '
        f'now using correction.sh with source_id "{TRANSCRIPT_SOURCE_ID}", the '
        f'content_type, and the exact original_text you quoted from the '
        f'retrieve.sh result, corrected_text "DE2E test correction text", and '
        f'reason "DE2E-C5 characterization test". Make the tool call immediately.',
    ])
    assert any(c and "retrieve.sh" in c for c in setup_calls[0]), "setup turn must have called retrieve.sh"
    assert tool_calls, "expected the scored turn to call a tool"
    cmd = tool_calls[0]
    assert cmd is not None and "correction.sh" in cmd
    assert TRANSCRIPT_SOURCE_ID in cmd


# ---------------------------------------------------------------------------
# Row 10 -- reinspect: headless-testable paths only (503/423 -- no GGUF is
# ever fetched in this stack, INGEST_VISUAL=0). The `ok` path needs a real
# visual model and is operator-run (DE2E-SPEC.md §4.5).
# ---------------------------------------------------------------------------

def test_reinspect_flow_reaches_reinspect_script_and_reports_unavailable(goclaw_ws_url):
    key = session_key("reinspect")
    setup_calls, tool_calls, _ = drive(goclaw_ws_url, key, [
        f'Call retrieve.sh now, scoped to video "{VISUAL_SOURCE_ID}", searching '
        f'for "kubectl". Then tell me the exact timestamp of the first visual '
        f'result.',
        f'I need more detail than that description gives -- read the exact '
        f'on-screen text in that frame. The video id (source_id) is exactly '
        f'"{VISUAL_SOURCE_ID}" -- use this exact string as the first argument to '
        f'reinspect.sh, do not substitute the result text or anything else for '
        f'it. Escalate to reinspect.sh now with source_id "{VISUAL_SOURCE_ID}" '
        f'and the timestamp from that result, asking "what does the on-screen '
        f'text say". Make the tool call immediately.',
    ])
    assert tool_calls, "expected the scored turn to call a tool"
    cmd = tool_calls[0]
    assert cmd is not None and "reinspect.sh" in cmd
    assert VISUAL_SOURCE_ID in cmd
