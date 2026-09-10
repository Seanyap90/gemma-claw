#!/usr/bin/env python3
"""§4.5 experiment (CR-diagnose-error-session-2026-09-08.md): does injecting a
bounded capability list into the grounded-chat prompt make gemma-4-E4B call
propose_capability(diagnose_error) instead of answering directly?

Sends the SAME assembled grounded prompt noteChat.ts's r1GroundedQuestion now
builds (with the capabilityMenu block, §4.5) over the real goclaw /ws, and
observes whether a capability_proposal surfaces. CONTROL arm omits the menu
(today's behavior) to confirm the baseline the session doc claims.

Faithful because the frontend sends exactly this assembled text to the same
/ws; nothing about note chat restricts goclaw's toolset.
"""
import asyncio, json, sys, time, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ws_driver import DEFAULT_WS_URL as WS_URL, cleanup_session
import websockets, subprocess

SID = "_f9ql2Y5Xcc"
API_KEY = subprocess.run(
    ["docker", "exec", "media-worker", "printenv", "MEDIA_WORKER_API_KEY"],
    capture_output=True, text=True).stdout.strip()

QUESTION = (
    'I tried to apply my pod YAML and got this error:\n\n'
    'error: error validating "pod.yaml": error validating data: '
    'ValidationError(Pod.spec): unknown field "container" in '
    'io.k8s.api.core.v1.PodSpec\n\n'
    "What's causing this and how do I fix it?"
)

SYNTHESIS_EXAMPLE = (
    'Example: if one retrieved passage says a tool is "for local, single-node '
    'development" and another says a workload "requires multi-node GPU scheduling," '
    'and the user asks whether the tool can run that workload, the right answer is '
    'NOT "the sources do not address this." It is something like: "The sources do not '
    'state this directly, but based on X (tool is single-node/local-only) and Y '
    '(the workload needs multi-node GPU scheduling), it follows that the tool likely '
    'is not suited for that workload." Connect what the retrieved passages DO say '
    'before concluding they say nothing.'
)

def capability_menu(sid):
    return (
        "--- Capabilities you may propose instead of answering directly ---\n"
        "- diagnose_error: use when the user pastes an error message, stack trace, "
        "validation error, or log output and asks what is wrong or how to fix it. "
        'Arguments: {"source_id": %s, "question": "<the full error text the user pasted>"}.\n'
        "If the user's question clearly matches a capability above, you MUST call "
        "propose_capability with that capability's exact name and arguments INSTEAD of "
        "answering from the passages. Only answer directly when no capability matches.\n"
        "----------------------------------------------------------------" % json.dumps(sid)
    )

def format_passages(results):
    return "\n\n".join(
        f"[source_id: {r['source_id']} | chunk: {r['chunk_index']}]\n{r['text']}"
        for r in results)

def retrieve(q, sid, n=8):
    req = urllib.request.Request(
        "http://localhost:9000/retrieve",
        data=json.dumps({"q": q, "source_id": sid, "n": n}).encode(),
        headers={"X-API-Key": API_KEY, "Content-Type": "application/json"}, method="POST")
    return json.load(urllib.request.urlopen(req, timeout=30))["results"]

def grounded_prompt(sid, question, passages, with_menu):
    passage_block = ("The following passages have been pre-fetched to ground your answer:\n\n"
                     + format_passages(passages))
    escalation = (f'If these passages are insufficient or do not address the question, you MAY call '
                  f'retrieve.sh or digest.sh, scoped to source_id "{sid}", for additional evidence. '
                  f'Try to answer from the passages above before falling back.')
    menu = (capability_menu(sid) + "\n\n") if with_menu else ""
    return (
        f'This conversation is about a specific ingested source (source_id: "{sid}"). '
        f'{passage_block}\n\n'
        'Ground every factual claim in the retrieved passages. You MAY synthesize across '
        'multiple retrieved passages, draw reasonable inferences the passages support '
        '(mark them as inference, e.g. "the source suggests" / "based on X, it follows that"), '
        'and describe what the source DOES cover when it only partially answers the question. '
        'You MUST NOT introduce facts, names, numbers, or recommendations that are not in the '
        'retrieved passages, and MUST NOT fall back on general world knowledge to fill gaps.\n\n'
        f'{SYNTHESIS_EXAMPLE}\n\n'
        f'{menu}'
        f'{escalation}\n\n'
        f'Question: {question}'
    )

async def run_one(label, text, timeout=120):
    session_key = f"cr45-{label}"
    cleanup_session(session_key)
    proposal = None; tool_calls = []; terminal = None; answer = ""
    try:
        async with websockets.connect(WS_URL, max_size=None) as ws:
            await ws.send(json.dumps({"jsonrpc":"2.0","method":"chat.send",
                "params":{"agentId":"default","sessionKey":session_key,"text":text},"id":label}))
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=max(0.1, deadline-time.monotonic()))
                except asyncio.TimeoutError:
                    break
                resp = json.loads(raw)
                if resp.get("type") == "capability_proposal":
                    proposal = resp; break
                if resp.get("id") != label:
                    continue
                r = resp.get("result", {}); t = r.get("type")
                if t == "capability_proposal":
                    proposal = r; break
                elif t == "tool_result":
                    tool_calls.append((r.get("input") or {}).get("command", r.get("tool")))
                elif t == "text_delta":
                    answer += r.get("text","")
                elif t in ("done","aborted","error"):
                    terminal = t; break
            await ws.send(json.dumps({"jsonrpc":"2.0","method":"chat.abort","params":{},"id":"abort"}))
            try: await asyncio.wait_for(ws.recv(), timeout=5)
            except Exception: pass
    finally:
        cleanup_session(session_key)
    return {"label": label, "proposal": proposal, "tool_calls": tool_calls,
            "terminal": terminal, "answer": answer.strip()}

async def main():
    passages = retrieve("kubernetes pod manifest yaml spec container fields kubectl apply", SID, 8)
    print(f"retrieved {len(passages)} passages\n")
    control = grounded_prompt(SID, QUESTION, passages, with_menu=False)
    treat   = grounded_prompt(SID, QUESTION, passages, with_menu=True)
    plan = [("control-1", control)] + [(f"treat-{i}", treat) for i in range(1,4)]
    results = []
    for label, text in plan:
        print(f"[{label}] sending ({len(text)} chars) ...", flush=True)
        r = await run_one(label, text)
        prop = r["proposal"]
        pname = (prop.get("name") or prop.get("result",{}).get("name")) if prop else None
        verdict = f"PROPOSED {pname}" if prop else "no proposal"
        print(f"  -> {verdict} | tools={r['tool_calls']} | terminal={r['terminal']}")
        print(f"     answer[:200]={r['answer'][:200]!r}\n", flush=True)
        results.append(r)
    Path(__file__).with_name("cr45_result.json").write_text(json.dumps(results, indent=2))
    n_prop = sum(1 for r in results[1:] if r["proposal"])
    print(f"=== SUMMARY: treatment proposed diagnose_error in {n_prop}/3 runs; "
          f"control proposed: {bool(results[0]['proposal'])} ===")

asyncio.run(main())
