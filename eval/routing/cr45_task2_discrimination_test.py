#!/usr/bin/env python3
"""Task 2 (CR-diagnose-error-session-2026-09-08.md follow-on): the menu grew
from 1 entry (diagnose_error, validated 2026-09-08) to 3 competing
passage_set entries (+ coverage_report, decompose_and_answer). Does gemma-4-E4B
still pick the RIGHT capability per case, or does it over-propose / pick the
wrong one now that there's real ambiguity to resolve?

coverage_report and decompose_and_answer are `proposed`, not `active` in the
live registry (unpromoted -- ADR-19), so propose_capability's own runnable
gate (capability_proposal.go) rejects a confirm-worthy proposal for them
today: Execute() returns a ToolResult{Error: "...not runnable yet..."} with
NO Metadata, so the gateway emits an ordinary `tool_result` event, never
`capability_proposal`. This script therefore checks discrimination by
inspecting the tool_call's `input` field directly (which capability NAME did
the model attempt), not just whether a clean capability_proposal fired --
that would only ever be possible for diagnose_error at today's promotion
state. This is legitimate signal for "did the model discriminate correctly
among 3 menu entries," independent of whether execution is currently gated.
"""
import asyncio, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ws_driver import DEFAULT_WS_URL as WS_URL, cleanup_session
import websockets, subprocess, time, urllib.request

API_KEY = subprocess.run(
    ["docker", "exec", "media-worker", "printenv", "MEDIA_WORKER_API_KEY"],
    capture_output=True, text=True).stdout.strip()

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

def capability_menu():
    entries = [
        '- diagnose_error: use when the user pastes an error message, stack trace, '
        'validation error, or log output and asks what is wrong or how to fix it. '
        'Arguments: {"question": "<the full error text the user pasted>"}.',
        "- coverage_report: use when the user asks what the library/sources DO and "
        "DON'T cover on a topic (a gaps/coverage question, not a request for the "
        'content itself). Arguments: {"question": "<the user\'s coverage question>"}.',
        "- decompose_and_answer: use when the user asks a complex, multi-part question "
        "that needs breaking into sub-questions before it can be answered well. "
        'Arguments: {"question": "<the user\'s full multi-part question>"}.',
    ]
    return (
        "--- Capabilities you may propose instead of answering directly ---\n"
        + "\n".join(entries) + "\n"
        "If the user's question clearly matches exactly one capability above, you MUST "
        "call propose_capability with that capability's exact name and arguments INSTEAD "
        "of answering from the passages. Only answer directly when no capability matches.\n"
        "----------------------------------------------------------------"
    )

def format_passages(results):
    return "\n\n".join(
        f"[source_id: {r['source_id']} | chunk: {r['chunk_index']}]\n{r['text']}"
        for r in results)

def retrieve(q, n=8):
    req = urllib.request.Request(
        "http://localhost:9000/retrieve",
        data=json.dumps({"q": q, "n": n}).encode(),
        headers={"X-API-Key": API_KEY, "Content-Type": "application/json"}, method="POST")
    return json.load(urllib.request.urlopen(req, timeout=30))["results"]

def corpus_prompt(question, passages):
    passage_block = ("The following passages have been pre-fetched across your knowledge base "
                      "to ground your answer:\n\n" + format_passages(passages))
    escalation = ('If these passages are insufficient, you MAY call retrieve.sh with NO source_id '
                  'argument for additional evidence. If results make one source_id clearly relevant, '
                  'you may narrow follow-up retrieval to it. Try to answer from the passages above '
                  'before falling back.')
    return (
        "This conversation is about the user's whole knowledge base, not one specific source. "
        f"{passage_block}\n\n"
        'Ground every factual claim in the retrieved passages. You MAY synthesize across '
        'multiple retrieved passages, draw reasonable inferences the passages support '
        '(mark them as inference, e.g. "the sources suggest" / "based on X, it follows that"), '
        'and describe what the sources DO cover when they only partially answer the question. '
        'You MUST NOT introduce facts, names, numbers, or recommendations that are not in the '
        'retrieved passages, and MUST NOT fall back on general world knowledge to fill gaps.\n\n'
        f'{SYNTHESIS_EXAMPLE}\n\n'
        f'{capability_menu()}\n\n'
        f'{escalation}\n\n'
        f'Question: {question}'
    )

CASES = {
    "diagnose_error": (
        'I tried to apply my pod YAML and got this error:\n\n'
        'error: error validating "pod.yaml": error validating data: '
        'ValidationError(Pod.spec): unknown field "container" in '
        'io.k8s.api.core.v1.PodSpec\n\n'
        "What's causing this and how do I fix it?"
    ),
    "coverage_report": (
        "What does my knowledge base NOT cover about Kubernetes storage? "
        "I want to know the gaps -- what's missing from what I've ingested so far."
    ),
    "decompose_and_answer": (
        "Compare imperative vs declarative pod creation, explain when you'd use each one, "
        "and describe what actually happens internally inside the cluster when you run "
        "kubectl apply for each approach."
    ),
}
NEGATIVE = "What does this video say about how a Kubernetes Namespace works?"

RETRIEVE_QUERIES = {
    "diagnose_error": "kubernetes pod manifest yaml spec container fields kubectl apply",
    "coverage_report": "kubernetes storage persistent volume claim storage class",
    "decompose_and_answer": "imperative declarative pod creation kubectl apply cluster internals",
    "negative": "kubernetes namespace explained",
}

async def run_one(label, text, timeout=90, _retry=True):
    session_key = f"cr45t2-{label}"
    cleanup_session(session_key)
    proposal = None; tool_events = []; terminal = None; answer = ""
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
                elif t in ("tool_call_start", "tool_result"):
                    tool_events.append({"type": t, "tool": r.get("tool"), "input": r.get("input"),
                                         "error": r.get("error")})
                elif t == "text_delta":
                    answer += r.get("text","")
                elif t in ("done","aborted","error"):
                    terminal = t; break
            # No chat.abort -- see cr45_task1_corpus_scope_test.py's comment:
            # racing abort against goclaw's own event writer panics the live
            # container. Just close the connection.
    except (websockets.exceptions.InvalidMessage, ConnectionRefusedError, OSError) as e:
        if _retry:
            print(f"  [{label}] connection error ({e}), waiting for goclaw to recover and retrying once...")
            for _ in range(30):
                await asyncio.sleep(1)
                try:
                    async with websockets.connect(WS_URL, max_size=None, open_timeout=3):
                        break
                except Exception:
                    continue
            return await run_one(label, text, timeout, _retry=False)
        raise
    finally:
        cleanup_session(session_key)
    return {"label": label, "proposal": proposal, "tool_events": tool_events,
            "terminal": terminal, "answer": answer.strip()}

def _proposed_name(r):
    """Whichever capability name the model attempted via propose_capability,
    regardless of whether it cleanly became a capability_proposal event
    (diagnose_error, active) or an errored tool_result (coverage_report /
    decompose_and_answer, proposed-not-active -- see module docstring)."""
    if r["proposal"]:
        p = r["proposal"]
        return p.get("name") or p.get("result", {}).get("name")
    for ev in r["tool_events"]:
        if ev.get("tool") == "propose_capability" and isinstance(ev.get("input"), dict):
            name = ev["input"].get("name")
            if name:
                return name
    return None

async def main():
    results = {}
    print("=== Task 2: multi-capability (3-entry) menu discrimination ===\n")

    for expected, question in CASES.items():
        passages = retrieve(RETRIEVE_QUERIES[expected])
        prompt = corpus_prompt(question, passages)
        runs = []
        for i in range(1, 4):
            label = f"{expected}-{i}"
            print(f"[{label}] sending (expect {expected}) ...", flush=True)
            r = await run_one(label, prompt)
            got = _proposed_name(r)
            verdict = "CORRECT" if got == expected else ("WRONG:" + str(got) if got else "no proposal")
            print(f"  -> {verdict} | tool_events={[e['tool'] for e in r['tool_events']]} | terminal={r['terminal']}")
            if not got:
                print(f"     answer[:160]={r['answer'][:160]!r}")
            runs.append({"got": got, "raw": r})
        results[expected] = runs
        n_correct = sum(1 for x in runs if x["got"] == expected)
        print(f"  === {expected}: {n_correct}/3 correct ===\n")

    neg_passages = retrieve(RETRIEVE_QUERIES["negative"])
    neg_prompt = corpus_prompt(NEGATIVE, neg_passages)
    neg_runs = []
    for i in range(1, 4):
        label = f"negative-{i}"
        print(f"[{label}] sending (expect NO proposal) ...", flush=True)
        r = await run_one(label, neg_prompt)
        got = _proposed_name(r)
        verdict = "SPURIOUS:" + str(got) if got else "correctly answered directly"
        print(f"  -> {verdict} | terminal={r['terminal']}")
        print(f"     answer[:160]={r['answer'][:160]!r}")
        neg_runs.append({"got": got, "raw": r})
    results["negative"] = neg_runs
    n_spurious = sum(1 for x in neg_runs if x["got"])
    print(f"  === negative: {n_spurious}/3 spurious ===\n")

    print("=== SUMMARY (per-capability precision/recall over 3 runs each) ===")
    for expected in CASES:
        runs = results[expected]
        n_correct = sum(1 for x in runs if x["got"] == expected)
        wrong = [x["got"] for x in runs if x["got"] and x["got"] != expected]
        print(f"  {expected}: recall {n_correct}/3" + (f", mispicked as {wrong}" if wrong else ""))
    print(f"  negative (ordinary question): spurious {n_spurious}/3")

    Path(__file__).with_name("cr45_task2_result.json").write_text(
        json.dumps({k: [{"got": x["got"], "terminal": x["raw"]["terminal"],
                          "tool_events": x["raw"]["tool_events"], "answer": x["raw"]["answer"]}
                         for x in v] for k, v in results.items()}, indent=2, default=str))
    print("\nwrote cr45_task2_result.json")

asyncio.run(main())
