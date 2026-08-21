"""Reusable goclaw WebSocket JSON-RPC driver.

DE2E-C5 (DE2E-BACKLOG.md) extracted this from `eval/routing/run_baseline.py`
so DE2E's Layer B agent tests and the P7-1 routing baseline share one
implementation instead of two copies that would drift apart. Behavior is
byte-for-byte what run_baseline.py already had -- the only change is that
the hardcoded WS_URL and container name became parameters with those exact
values as defaults, so `from ws_driver import send_and_wait_done` with no
extra arguments reproduces run_baseline.py's prior behavior exactly.

Talks to the same goclaw /ws surface eval/oracle/compare_answer.py's arms
use (frontend/docs/chat-ws-contract.md): JSON-RPC 2.0 over
`ws://<host>:<port>/ws`, methods `chat.send` / `chat.abort` / `chat.confirm`.
"""
import asyncio
import json
import subprocess
import time

DEFAULT_WS_URL = "ws://127.0.0.1:18789/ws"
DEFAULT_CONTAINER = "goclaw"
DEFAULT_NEGATIVE_GRACE_SEC = 12


def cleanup_session(session_key: str, container: str = DEFAULT_CONTAINER):
    """Deletes a session's JSONL file directly inside the container -- the
    only way to guarantee a clean start, since goclaw has no
    session-delete RPC (frontend/docs/chat-ws-contract.md)."""
    subprocess.run(
        ["docker", "exec", container, "sh", "-c",
         f"rm -f /home/goclaw/.goclaw/sessions/default/{session_key}.jsonl"],
        capture_output=True,
    )


async def send_and_wait_done(ws, session_key, text, msg_id):
    """Send one chat turn and block until it reaches a terminal event
    (`done`/`aborted`/`error`). Returns (tool_calls, terminal_result) where
    each tool_call is the bash command string a tool_result carried (or the
    bare tool name if the tool wasn't `bash`)."""
    await ws.send(json.dumps({
        "jsonrpc": "2.0", "method": "chat.send",
        "params": {"agentId": "default", "sessionKey": session_key, "text": text},
        "id": msg_id}))
    tool_calls = []
    while True:
        resp = json.loads(await ws.recv())
        if resp.get("id") != msg_id:
            continue
        r = resp.get("result", {})
        t = r.get("type")
        if t == "tool_result":
            tool_calls.append((r.get("input") or {}).get("command", r.get("tool")))
        elif t in ("done", "aborted", "error"):
            return tool_calls, r


async def send_and_wait_routing(ws, session_key, text, msg_id, expect_none,
                                 grace_sec: float = DEFAULT_NEGATIVE_GRACE_SEC):
    """For a turn you only need the ROUTING decision from: return as soon as
    the first tool_result is observed (`tool_call_start`'s own `input` is
    always null on this deployment -- the real command only appears once the
    call finishes), then abort rather than waiting out a full generation. If
    `expect_none`, there is nothing to detect "early" when the correct
    answer is "no tool call" -- waits out `grace_sec` of silence instead."""
    await ws.send(json.dumps({
        "jsonrpc": "2.0", "method": "chat.send",
        "params": {"agentId": "default", "sessionKey": session_key, "text": text},
        "id": msg_id}))

    # 150s, not 60s: a live check (2026-08-13 debug run) showed
    # transcribe_and_store.sh's OWN idempotent-ingest short-circuit for an
    # already-ingested video legitimately took 105s end to end under
    # concurrent load on the shared model/GPU slot (P5-1's single-slot
    # assumption) -- that is real routing latency to wait out, not a sign
    # the router failed to route.
    deadline = time.monotonic() + (grace_sec if expect_none else 150)
    tool_calls = []
    terminal = None
    while time.monotonic() < deadline:
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=max(0.1, deadline - time.monotonic()))
        except asyncio.TimeoutError:
            break
        resp = json.loads(raw)
        if resp.get("id") != msg_id:
            continue
        r = resp.get("result", {})
        t = r.get("type")
        if t == "tool_result":
            tool_calls.append((r.get("input") or {}).get("command", r.get("tool")))
            if not expect_none:
                break
        elif t in ("done", "aborted", "error"):
            terminal = t
            break

    await ws.send(json.dumps({"jsonrpc": "2.0", "method": "chat.abort", "params": {}, "id": "abort"}))
    await ws.recv()
    return tool_calls, terminal


async def send_and_wait_capability_proposal(ws, session_key, text, msg_id, timeout: float = 60.0):
    """DE2E-C5's addition (not in run_baseline.py, which never exercises
    propose_capability): block until either an `EventCapabilityProposal`
    surfaces (`type: "capability_proposal"`, internal/gateway/websocket.go
    :412-416) or a terminal event arrives with none. Returns
    (proposal | None, tool_calls, terminal)."""
    await ws.send(json.dumps({
        "jsonrpc": "2.0", "method": "chat.send",
        "params": {"agentId": "default", "sessionKey": session_key, "text": text},
        "id": msg_id}))
    deadline = time.monotonic() + timeout
    tool_calls = []
    proposal = None
    terminal = None
    while time.monotonic() < deadline:
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=max(0.1, deadline - time.monotonic()))
        except asyncio.TimeoutError:
            break
        resp = json.loads(raw)
        if resp.get("type") == "capability_proposal":
            proposal = resp
            break
        if resp.get("id") != msg_id:
            continue
        r = resp.get("result", {})
        t = r.get("type")
        if t == "tool_result":
            tool_calls.append((r.get("input") or {}).get("command", r.get("tool")))
        elif t == "capability_proposal":
            proposal = r
            break
        elif t in ("done", "aborted", "error"):
            terminal = t
            break
    return proposal, tool_calls, terminal


async def send_confirm(ws, proposal_id, confirm, msg_id="confirm"):
    """chat.confirm -- the ONLY path that executes a proposed capability
    (internal/gateway/websocket.go:490, single-use: a replayed proposalId
    returns a JSON-RPC error). Returns the raw JSON-RPC response dict."""
    await ws.send(json.dumps({
        "jsonrpc": "2.0", "method": "chat.confirm",
        "params": {"proposalId": proposal_id, "confirm": confirm}, "id": msg_id}))
    while True:
        resp = json.loads(await ws.recv())
        if resp.get("id") == msg_id:
            return resp
