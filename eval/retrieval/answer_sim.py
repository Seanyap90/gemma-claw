"""RETRIEVAL-SPEC simulation, answer level: the same question through goclaw /ws
with three contexts, everything else held identical (the R1 note envelope,
eval/diagnosis/r1.py, which mirrors noteChat.ts):

  A0  passages from live /retrieve (today's ranking)
  A1  passages from the fixed ranking (variants.py "+noquota")
  B   every chunk of the source in timeline order (/digest chunks), one
      timestamp per chunk -- the budgeted-context arm, sent whatever its size
      so the budget can be tuned (Bfull: per-line timestamps kept)

No `grounding` is sent, so goclaw's decide stage stays out (I-DD5): this
isolates context. Sessions are fresh per turn (like note chat) and deleted
afterwards. Never sends chat.abort (WS harness rule).

  eval/retrieval/run_in_docker.sh answer_sim.py IN.jsonl OUT.jsonl [arms]
"""
import asyncio, json, os, re, sys, time, urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "diagnosis"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import r1  # noqa: E402
from ws_driver import DEFAULT_WS_URL  # noqa: E402

MW = os.environ.get("MEDIA_WORKER_URL", "http://127.0.0.1:9000")
LLAMA = os.environ.get("LLAMA_URL", "http://127.0.0.1:8080")
KEY = os.environ.get("MEDIA_WORKER_API_KEY", "")
_digest = {}


def post(url, body, headers=None):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **(headers or {})})
    return json.load(urllib.request.urlopen(req, timeout=120))


def whole_source(sid):
    if sid not in _digest:
        d = post(f"{MW}/digest", {"source_id": sid}, {"X-API-Key": KEY})
        _digest[sid] = [{"source_id": sid, "chunk_index": c["chunk_index"], "content_type": c.get("content_type"),
                         "text": c["text"]} for c in d["chunks"]]
    return _digest[sid]


def compact(text):
    """One [mm:ss] per chunk instead of per caption line (~40% fewer tokens;
    citations become chunk-granular, ~1 min)."""
    out, first = [], True
    for line in text.split("\n"):
        m = re.match(r"\[(\d+:\d+)\]\s*(.*)", line)
        if m:
            out.append((f"[{m.group(1)}] " if first else "") + m.group(2))
            first = False
        elif line:
            out.append(line)
    return " ".join(out)


def no_escalation(text, complete):
    """Arms *x: the same envelope without the 'you MAY call retrieve.sh or
    digest.sh' escalation (E4B mistypes the source id in that tool call, gets
    an empty result and answers 'no information' -- seen on A0 and B). For a
    whole-source context the passage intro also says it is complete."""
    i = text.index("If these passages are insufficient")
    j = text.index("Question: ")
    text = text[:i] + text[j:]
    if complete:
        text = text.replace("The following passages have been pre-fetched to ground your answer:",
                            "The COMPLETE source is included below -- every passage, in timeline order. "
                            "There is nothing further to retrieve; answer from it.")
    return text


def n_tokens(text):
    return len(post(f"{LLAMA}/tokenize", {"content": text})["tokens"])


async def turn(ws, key, text, msg_id):
    await ws.send(json.dumps({"jsonrpc": "2.0", "method": "chat.send",
                              "params": {"agentId": "default", "sessionKey": key, "text": text}, "id": msg_id}))
    t0, first, buf, tools = time.time(), None, [], []
    while True:
        resp = json.loads(await ws.recv())
        if resp.get("id") != msg_id:
            continue
        if resp.get("error"):
            return {"answer": "", "terminal": "rpc_error", "error": str(resp["error"])[:300], "wall_s": time.time() - t0}
        r = resp.get("result") or {}
        t = r.get("type")
        if t == "text_delta":
            first = first or time.time()
            buf.append(r.get("text", ""))
        elif t == "tool_result":
            tools.append((r.get("input") or {}).get("command", r.get("tool")))
        elif t in ("done", "aborted", "error"):
            return {"answer": "".join(buf), "terminal": t, "tools": tools,
                    "first_token_s": round(first - t0, 2) if first else None, "wall_s": round(time.time() - t0, 2),
                    **({"error": str(r)[:300]} if t == "error" else {})}


async def main(inp, out, arms, reps=1):
    import subprocess
    import websockets
    rows = [json.loads(l) for l in open(inp) if l.strip()]
    with open(out, "a") as f:
        async with websockets.connect(DEFAULT_WS_URL, max_size=None) as ws:
            for i, x in enumerate(rows):
                for arm in [a for a in arms for _ in range(reps)]:
                    base = arm.rstrip("x")
                    if base == "B":  # budgeted whole-source context, compacted
                        passages = [{**p, "text": compact(p["text"])} for p in whole_source(x["source_id"])]
                    elif base == "Bfull":  # same, per-line timestamps kept
                        passages = whole_source(x["source_id"])
                    else:
                        passages = x["passages"][base]
                    text = r1.grounded_question(x["source_id"], x["question"], passages)
                    if arm.endswith("x"):
                        text = no_escalation(text, complete=base.startswith("B"))
                    key = f"rs-sim-{arm}-{i}-{int(time.time() * 1000)}"
                    res = await turn(ws, key, text, 9000 + i)
                    subprocess.run(["docker", "exec", "goclaw", "sh", "-c",
                                    f"rm -f /home/goclaw/.goclaw/sessions/default/{key}.jsonl"], capture_output=True)
                    rec = {"qid": x.get("qid", i), "source_id": x["source_id"], "chunk_index": x["chunk_index"],
                           "content_type": x["content_type"], "question": x["question"],
                           "reference": x.get("answer", ""), "arm": arm, "envelope_tokens": n_tokens(text),
                           "n_passages": len(passages), **res}
                    f.write(json.dumps(rec) + "\n")
                    f.flush()
                    print(f"{i:3} {arm:2} tok={rec['envelope_tokens']:6} ftt={res.get('first_token_s')} "
                          f"wall={res.get('wall_s')} {res['terminal']} tools={len(res.get('tools') or [])}", flush=True)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2], (sys.argv[3] if len(sys.argv) > 3 else "A0,A1,B").split(","),
                     int(sys.argv[4]) if len(sys.argv) > 4 else 1))
