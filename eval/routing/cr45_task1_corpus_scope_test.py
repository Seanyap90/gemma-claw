#!/usr/bin/env python3
"""Task 1 (CR-diagnose-error-session-2026-09-08.md follow-on): does the §4.5
capability menu, now spliced into r1GroundedCorpusQuestion and
r1GroundedScopeQuestion (noteChat.ts), still make gemma-4-E4B propose
diagnose_error on a pasted error -- in corpus-wide and folder-scope chat, not
just note chat -- and still answer ordinary questions directly?

Faithful because these prompt strings are copied byte-for-byte from the
current noteChat.ts (r1GroundedCorpusQuestion / r1GroundedScopeQuestion /
capabilityMenu()), same posture as cr45_capmenu_test.py for note chat.
Corpus arm passes NO source_id in the menu's argument hint (there is no
single source in corpus/passage_set scope); scope arm likewise -- the
folder's source_id SET is not something the model is trusted to emit
(Task 3 fixes retrieval-side scoping separately).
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

SID_A = "_f9ql2Y5Xcc"   # Day 7 - Pod In Kubernetes Explained
SID_B = "RORhczcOrWs"   # Day 6 - Kubernetes Multi Node Cluster Setup

ERROR_QUESTION = (
    'I tried to apply my pod YAML and got this error:\n\n'
    'error: error validating "pod.yaml": error validating data: '
    'ValidationError(Pod.spec): unknown field "container" in '
    'io.k8s.api.core.v1.PodSpec\n\n'
    "What's causing this and how do I fix it?"
)
ORDINARY_QUESTION = (
    "What is the difference between the imperative and declarative "
    "way of creating a pod, according to these videos?"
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

def capability_menu():
    args = '{"question": "<the full error text the user pasted>"}'
    return (
        "--- Capabilities you may propose instead of answering directly ---\n"
        "- diagnose_error: use when the user pastes an error message, stack trace, "
        "validation error, or log output and asks what is wrong or how to fix it. "
        f"Arguments: {args}.\n"
        "If the user's question clearly matches a capability above, you MUST call "
        "propose_capability with that capability's exact name and arguments INSTEAD of "
        "answering from the passages. Only answer directly when no capability matches.\n"
        "----------------------------------------------------------------"
    )

def format_passages(results):
    return "\n\n".join(
        f"[source_id: {r['source_id']} | chunk: {r['chunk_index']}]\n{r['text']}"
        for r in results)

def retrieve(q, source_ids=None, n=8):
    payload = {"q": q, "n": n}
    if source_ids:
        payload["source_ids"] = source_ids
    req = urllib.request.Request(
        "http://localhost:9000/retrieve",
        data=json.dumps(payload).encode(),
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

def scope_prompt(source_ids, question, passages):
    id_list = ", ".join(source_ids)
    passage_block = ("The following passages have been pre-fetched from the scoped sources "
                      "to ground your answer:\n\n" + format_passages(passages))
    escalation = (f'If these passages are insufficient, you MAY call retrieve.sh, digest.sh, or '
                  f'reinspect.sh scoped to this set of source_ids ({id_list}) for additional '
                  f'evidence. retrieve.sh takes the set as a comma-separated second argument '
                  f'(e.g. "id1,id2,id3"); digest.sh and reinspect.sh take one id at a time, so '
                  f'scope any call to one of them to an id from this set only. Never retrieve or '
                  f'ground on a source outside this set. Try to answer from the passages above '
                  f'before falling back.')
    return (
        f"This conversation is scoped to a specific set of ingested sources "
        f"(source_ids: {id_list}). {passage_block}\n\n"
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

async def run_one(label, text, timeout=120, _retry=True):
    session_key = f"cr45t1-{label}"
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
            # Deliberately NEVER send chat.abort here. Observed live this
            # session: sending chat.abort right after a capability_proposal
            # (or near any in-flight event) races handleChatSend's own
            # goroutine mid-WriteJSON and panics goclaw with "concurrent
            # write to websocket connection" -- crashed the live container
            # twice, once requiring a full docker compose recreate to
            # recover (a stale WSL2 bind-mount, unrelated but compounding).
            # Just closing the connection (the `async with` block exiting)
            # is safe -- the server's own connLost bookkeeping absorbs a
            # dropped reader without a second writer ever entering the race.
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
    return {"label": label, "proposal": proposal, "tool_calls": tool_calls,
            "terminal": terminal, "answer": answer.strip()}

async def run_suite(name, positive_text, negative_text, n=3):
    print(f"\n=== {name} ===")
    results = {"positive": [], "negative": []}
    for i in range(1, n+1):
        label = f"{name}-pos-{i}"
        print(f"[{label}] sending ...", flush=True)
        r = await run_one(label, positive_text)
        prop = r["proposal"]
        pname = (prop.get("name") or prop.get("result",{}).get("name")) if prop else None
        print(f"  -> {'PROPOSED '+str(pname) if prop else 'no proposal'} | terminal={r['terminal']}")
        print(f"     answer[:160]={r['answer'][:160]!r}")
        results["positive"].append(r)
    for i in range(1, n+1):
        label = f"{name}-neg-{i}"
        print(f"[{label}] sending ...", flush=True)
        r = await run_one(label, negative_text)
        prop = r["proposal"]
        pname = (prop.get("name") or prop.get("result",{}).get("name")) if prop else None
        print(f"  -> {'PROPOSED '+str(pname) if prop else 'no proposal'} | terminal={r['terminal']}")
        print(f"     answer[:160]={r['answer'][:160]!r}")
        results["negative"].append(r)
    n_pos = sum(1 for r in results["positive"] if r["proposal"])
    n_neg = sum(1 for r in results["negative"] if r["proposal"])
    print(f"=== {name} SUMMARY: positive proposed {n_pos}/{n}; negative spurious {n_neg}/{n} ===")
    return results

async def main():
    all_results = {}

    corpus_passages_pos = retrieve("kubernetes pod manifest yaml spec container fields kubectl apply")
    corpus_passages_neg = retrieve("imperative declarative pod creation kubectl yaml difference")
    corpus_pos = corpus_prompt(ERROR_QUESTION, corpus_passages_pos)
    corpus_neg = corpus_prompt(ORDINARY_QUESTION, corpus_passages_neg)
    all_results["corpus"] = await run_suite("corpus", corpus_pos, corpus_neg)

    scope_ids = [SID_A, SID_B]
    scope_passages_pos = retrieve("kubernetes pod manifest yaml spec container fields kubectl apply", scope_ids)
    scope_passages_neg = retrieve("imperative declarative pod creation kubectl yaml difference", scope_ids)
    scope_pos = scope_prompt(scope_ids, ERROR_QUESTION, scope_passages_pos)
    scope_neg = scope_prompt(scope_ids, ORDINARY_QUESTION, scope_passages_neg)
    all_results["scope"] = await run_suite("scope", scope_pos, scope_neg)

    Path(__file__).with_name("cr45_task1_result.json").write_text(
        json.dumps(all_results, indent=2, default=str))
    print("\n=== ALL DONE, wrote cr45_task1_result.json ===")

asyncio.run(main())
