#!/usr/bin/env python3
"""Replay frozen learner turns and save the new answers. Measurement only.

Arms
  goclaw  Faithful: each frozen turn goes through the live goclaw /ws exactly
          as the app sends it (same text, same structured grounding), so the
          decide stage, the diagnosis evidence block, the tool loop, the
          system prompt (workspace IDENTITY.md) and the production model all
          run as they do for the learner. Uses whatever model goclaw serves.
  direct  Model comparison: any OpenAI-compatible endpoint. System prompt =
          goclaw/workspace-default/IDENTITY.md, user text = the frozen text +
          the evidence block from media-worker /diagnosis/interpret (as goclaw
          appends it), and a bash tool that serves retrieve.sh from
          media-worker /retrieve. Not byte-identical to goclaw, so compare
          models WITHIN this arm (run the current model through it too).

History is replayed as recorded (each turn sees the live prior answers), so a
turn is measured under the context the learner actually had.

  eval/replay/run_in_docker.sh run.py --suite day26-netpol --suite lab-holdout --arm goclaw --label baseline
  eval/replay/run_in_docker.sh run.py --suite day26-netpol --arm goclaw --variant observe --n 3 --label observe-n3
  eval/replay/run_in_docker.sh run.py --suite day26-netpol --arm direct \
      --endpoint http://localhost:8080/v1 --model local-model --label direct-e4b

Each run writes eval/runs/replay/<label>/{meta.json,answers.jsonl}; score with score.py.
Shares the production GPU: run when nobody is chatting. Never sends chat.abort.
"""
import argparse
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
RUNS = REPO / "eval" / "runs" / "replay"
WS_URL = os.environ.get("GOCLAW_WS_URL", "ws://127.0.0.1:18789/ws")
LLAMA_URL = os.environ.get("LLAMA_URL", "http://localhost:8080")
MW_URL = os.environ.get("MEDIA_WORKER_URL", "http://localhost:9000")
TURN_TIMEOUT_S = 420

TROUBLESHOOTING = [  # mirrors noteChat.ts TROUBLESHOOTING_PATTERNS (card trigger)
    re.compile(r"\b(error|exception|traceback|stack ?trace|validationerror|failed|failing|crash(?:loop)?|backoff|"
               r"oomkilled|refused|forbidden|denied|timed? ?out|not ?found|no endpoints|notready|pending)\b", re.I),
    re.compile(r"\b(how (?:do|can|to|would)|why (?:is|are|does|won'?t|can'?t)|what'?s wrong|troubleshoot|debug|"
               r"diagnose|resolve|fix|stuck|not working|doesn'?t work|won'?t|can'?t|unable to|help me)\b", re.I),
]


# --- small HTTP helpers ------------------------------------------------------

def mw_key():
    env = REPO / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("MEDIA_WORKER_API_KEY="):
                return line.split("=", 1)[1].strip()
    return os.environ.get("MEDIA_WORKER_API_KEY", "")


def http(method, url, body=None, headers=None, timeout=300):
    h = {"Content-Type": "application/json", **(headers or {})}
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def mw(method, path, body=None, timeout=300):
    return http(method, MW_URL + path, body, {"X-API-Key": mw_key()}, timeout)


# --- inputs ------------------------------------------------------------------

def load_fixtures(suites, case_ids, split):
    rows = []
    for s in suites:
        p = HERE / "fixtures" / f"{s}.jsonl"
        if not p.exists():
            sys.exit(f"missing {p}; run build.py --suite {s} first")
        rows += [json.loads(line) for line in open(p)]
    if case_ids:
        rows = [r for r in rows if r["case_id"] in case_ids]
    if split:
        rows = [r for r in rows if r["split"] == split]
    return rows


def refresh_passages(fixtures, op):
    """Variant op {"refresh_passages": "<corrections results file>"}: the frozen passages on chunks
    that file corrected are swapped for the text media-worker serves NOW (corrections are a read-time
    overlay, so retrieval ranking is unchanged and only the text differs). Other passages, and
    whole-source bodies, stay frozen. Returns how many passages changed."""
    plan = json.loads((HERE / op["refresh_passages"]).read_text())["results"]
    touched = {(p["source_id"], p["content_type"], p["chunk_index"]) for p in plan}
    served, changed = {}, 0
    for fx in fixtures:
        for p in fx["passages"]:
            first = p["text"].split("\n", 1)[0]
            ct = "visual" if "— visual part" in first else "transcript" if "— transcript part" in first else None
            key = (p["source_id"], ct, p["chunk_index"])
            if key not in touched:
                continue
            if p["source_id"] not in served:
                d = mw("POST", "/digest", {"source_id": p["source_id"]})
                served[p["source_id"]] = {(c["content_type"], c["chunk_index"]): c["text"] for c in d["chunks"]}
            new = served[p["source_id"]].get((ct, p["chunk_index"]))
            if new and new != p["text"] and p["text"] in fx["text"]:
                fx["text"] = fx["text"].replace(p["text"], new)
                p["text"] = new
                changed += 1
    return changed


def facts_block(case_id, op):
    """Hand-written (or, later, parsed) facts for one case, appended the way goclaw appends
    the diagnosis evidence block. Empty when the case has no facts."""
    facts = json.loads((HERE / op["case_facts"]).read_text()).get(case_id)
    if not facts:
        return ""
    lines = []
    if "fields" in op.get("include", ["fields"]):
        lines += ["Facts extracted from the learner's own output and files:"] + [f"- {f}" for f in facts["fields"]]
    if "meanings" in op.get("include", []):
        lines += ["What these facts mean:"] + [f"- {m}" for m in facts["meanings"]]
    return ("These describe the LEARNER'S environment and outrank the passages, which describe the "
            "instructor's.\n" + "\n".join(lines)) if lines else ""


def apply_variant(text, ops, case_id=None):
    for op in ops:
        if "refresh_passages" in op:
            continue  # applied once to the fixtures in main(), before any turn
        if "case_facts" in op:
            block = facts_block(case_id, op)
            if block:
                text = text + "\n\n" + block
            continue
        if "replace_paragraph" in op:
            start = text.find(op["replace_paragraph"])
            if start < 0:
                raise ValueError(f"variant paragraph not found: {op['replace_paragraph']!r}")
            end = text.find("\n\n", start)
            text = text[:start] + op["with"] + (text[end:] if end >= 0 else "")
        elif "replace_text" in op:
            if op["replace_text"] in text:
                text = text.replace(op["replace_text"], op["with"])
        elif "strip_history_answers" in op:
            # Frozen history carries the live answers (often refusals); replace them with a stub so a
            # variant is not anchored on the old policy's wording.
            start = text.rfind("Recent conversation:")  # library chat: at the top; whole-source: before Question
            if start >= 0:
                end = text.find("\n\n---\n\n", start)
                hist = re.sub(r"(Assistant: )(.*?)(?=\n\nUser: |\Z)", r"\1(earlier answer omitted)",
                              text[start:end], flags=re.S)
                text = text[:start] + hist + text[end:]
        elif "system_file" in op:
            continue  # handled by the direct arm (system prompt); the goclaw arm cannot swap it
        elif "insert_before_question" in op:
            i = text.rfind("Question: ")
            text = text[:i] + op["insert_before_question"] + "\n\n" + text[i:]
    return text


def grounding(fx, conversation_key):
    return {"conversationKey": conversation_key, "scope": fx["scope"], "question": fx["question"],
            "passages": fx["passages"]}


def file_sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


# --- goclaw arm --------------------------------------------------------------

async def goclaw_turn(ws, session_key, text, g, msg_id):
    params = {"agentId": "default", "sessionKey": session_key, "text": text, "grounding": g}
    await ws.send(json.dumps({"jsonrpc": "2.0", "method": "chat.send", "params": params, "id": msg_id}))
    buf, tools, decisions = [], [], []
    while True:
        raw = await asyncio.wait_for(ws.recv(), TURN_TIMEOUT_S)
        try:
            resp = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue  # a non-JSON frame (empty/keepalive) is not part of any turn
        if not isinstance(resp, dict) or resp.get("id") != msg_id:
            continue
        if resp.get("error"):
            return "".join(buf), tools, decisions, f"rpc error: {resp['error']}"
        r = resp.get("result") or {}
        t = r.get("type")
        if t == "text_delta":
            buf.append(r.get("text", ""))
        elif t == "tool_result":
            tools.append((r.get("input") or {}).get("command", r.get("tool")))
        elif t == "decision":
            decisions += r.get("decisions") or []
        elif t in ("done", "aborted", "error"):
            return "".join(buf), tools, decisions, (None if t == "done" else t)


async def run_goclaw_conversation(fixtures, variant_ops, conv_key, ids):
    import websockets
    out = []
    async with websockets.connect(WS_URL, max_size=None) as ws:
        for i, fx in enumerate(fixtures):
            text = apply_variant(fx["text"], variant_ops, fx["case_id"])
            t0 = time.monotonic()
            try:
                ans, tools, decisions, err = await goclaw_turn(ws, f"{conv_key}-{i}", text,
                                                               grounding(fx, conv_key), next(ids))
            except asyncio.TimeoutError:
                ans, tools, decisions, err = "", [], [], "timeout"
            except Exception as e:  # noqa: BLE001 - connection dropped: record, keep the run alive
                out.append({"answer": "", "tools": [], "decisions": [], "error": f"{type(e).__name__}: {e}",
                            "latency_s": round(time.monotonic() - t0, 1)})
                break
            out.append({"answer": ans, "tools": tools, "decisions": decisions, "error": err,
                        "latency_s": round(time.monotonic() - t0, 1)})
    return out


# --- direct arm --------------------------------------------------------------

BASH_TOOL = {"type": "function", "function": {
    "name": "bash", "description": "Run one shell command (only retrieve.sh is available in replay).",
    "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}}}


def render_retrieve(results):
    lines = []
    for r in results:
        s = f"[{r.get('timestamp') or '--:--'}] ({r.get('content_type')}) {r.get('text')}"
        if r.get("frame_path"):
            s += "\nframe: /" + r["frame_path"].lstrip("/")
        lines.append(s + "\n---")
    return "\n".join(lines)


def exec_tool(command):
    m = re.match(r'\s*retrieve\.sh\s+"((?:[^"\\]|\\.)*)"(?:\s+"([^"]*)")?', command or "")
    if not m:
        return "(only retrieve.sh is available in replay)"
    body = {"q": m.group(1).replace('\\"', '"')}
    if m.group(2):
        ids = m.group(2).split(",")
        body.update({"source_ids": ids} if len(ids) > 1 else {"source_id": ids[0]})
    try:
        return render_retrieve(mw("POST", "/retrieve", body).get("results", []))
    except Exception as e:  # noqa: BLE001
        return f"(retrieval unavailable: {e})"


def direct_turn(args, system, text, evidence):
    user = text + ("\n\n" + evidence if evidence else "")
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    tools, headers = [], {}
    if args.api_key_env:
        headers["Authorization"] = "Bearer " + os.environ.get(args.api_key_env, "")
    for _ in range(6):  # goclaw default agent maxTurns
        body = {"model": args.model, "messages": msgs, "tools": [BASH_TOOL], **args.extra_body}
        r = http("POST", args.endpoint.rstrip("/") + "/chat/completions", body, headers, TURN_TIMEOUT_S)
        m = r["choices"][0]["message"]
        calls = m.get("tool_calls") or []
        if not calls:
            return m.get("content") or "", tools, None
        msgs.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
        for c in calls:
            try:
                cmd = json.loads(c["function"].get("arguments") or "{}").get("command", "")
            except json.JSONDecodeError:
                cmd = ""
            tools.append(cmd)
            msgs.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": exec_tool(cmd)})
    return "", tools, "max tool turns reached"


def run_direct_conversation(args, fixtures, variant_ops, conv_key, system):
    sys_ops = [op for op in variant_ops if "system_file" in op]
    if sys_ops:
        system = (HERE / sys_ops[-1]["system_file"]).read_text()
    out = []
    for fx in fixtures:
        text = apply_variant(fx["text"], variant_ops, fx["case_id"])
        g = grounding(fx, conv_key)
        try:
            evidence = mw("POST", "/diagnosis/interpret", {"grounding": g, "user_text": text},
                          timeout=30).get("evidence_block", "")
        except Exception:  # noqa: BLE001 - goclaw drops a failed provider too
            evidence = ""
        t0 = time.monotonic()
        try:
            ans, tools, err = direct_turn(args, system, text, evidence)
        except Exception as e:  # noqa: BLE001
            ans, tools, err = "", [], f"{type(e).__name__}: {e}"
        out.append({"answer": ans, "tools": tools, "decisions": [], "evidence_block": evidence, "error": err,
                    "latency_s": round(time.monotonic() - t0, 1)})
    return out


# --- the knowledge-blend card (what the app shows under the answer) ----------

def wants_card(question, decisions):
    if any(d.get("id") == "computed_fix" and d.get("answer") is True for d in decisions):
        return False  # the app drops the card when a computed fix answers the turn
    intent = next((d.get("answer") for d in decisions if d.get("id") == "intent"), None)
    return intent == "diagnose" or any(p.search(question) for p in TROUBLESHOOTING)


def synthesize_card(fx):
    run = mw("POST", "/capabilities/synthesize_with_knowledge/run",
             {"passages": fx["passages"], "question": fx["question"], "trial": False})
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        r = mw("GET", f"/capabilities/runs/{run['run_id']}")
        if r.get("state") not in ("queued", "running"):
            return (r.get("output") or {}) if r.get("state") in ("succeeded", "degraded") else None
        time.sleep(3)
    return None


# --- main --------------------------------------------------------------------

def git_commit():
    """HEAD commit, without needing git inside the container."""
    try:
        return subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True,
                              text=True, check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        pass
    try:
        head = (REPO / ".git" / "HEAD").read_text().strip()
        if head.startswith("ref: "):
            ref = head[5:]
            p = REPO / ".git" / ref
            if p.exists():
                return p.read_text().strip()
            for line in (REPO / ".git" / "packed-refs").read_text().splitlines():
                if line.endswith(" " + ref):
                    return line.split()[0]
        return head
    except Exception:  # noqa: BLE001
        return None


def next_label():
    RUNS.mkdir(parents=True, exist_ok=True)
    n = 1 + max([int(m.group(1)) for d in RUNS.iterdir() if (m := re.fullmatch(r"run-(\d+)", d.name))] or [0])
    return f"run-{n:03d}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", action="append", required=True)
    ap.add_argument("--arm", choices=["goclaw", "direct"], default="goclaw")
    ap.add_argument("--variant", default="baseline")
    ap.add_argument("--n", type=int, default=1, help="samples per case (sampling is not deterministic)")
    ap.add_argument("--label")
    ap.add_argument("--case", action="append", help="only these case ids (prior turns' episode state is then missing)")
    ap.add_argument("--split", choices=["dev", "holdout"])
    ap.add_argument("--cards", action="store_true", help="also run the synthesize_with_knowledge card where the app would")
    ap.add_argument("--endpoint", default=LLAMA_URL + "/v1", help="direct arm: OpenAI-compatible base URL")
    ap.add_argument("--model", default="local-model", help="direct arm: model name")
    ap.add_argument("--api-key-env", help="direct arm: env var holding a bearer token")
    ap.add_argument("--resume", action="store_true",
                    help="continue an interrupted run: keep its finished conversations, redo a partial one")
    ap.add_argument("--extra-body", default=None,
                    help='direct arm: JSON merged into each request (default mirrors goclaw llama_grounded: '
                         '{"dry_multiplier": 0.0, "repeat_penalty": 1.0}; pass {} for other servers)')
    args = ap.parse_args()
    args.extra_body = json.loads(args.extra_body) if args.extra_body else {"dry_multiplier": 0.0, "repeat_penalty": 1.0}

    variants = json.loads((HERE / "variants.json").read_text())
    if args.variant not in variants:
        sys.exit(f"unknown variant {args.variant}; have {[k for k in variants if not k.startswith('_')]}")
    ops = variants[args.variant]
    if args.arm == "goclaw" and any("system_file" in op for op in ops):
        print("note: system_file ops are ignored on the goclaw arm (production system prompt); use --arm direct",
              file=sys.stderr)
    fixtures = load_fixtures(args.suite, set(args.case or []), args.split)
    refreshed = None
    for op in ops:
        if "refresh_passages" in op:
            refreshed = refresh_passages(fixtures, op)
            print(f"refresh_passages: {refreshed} passages now carry the corrected text", file=sys.stderr)
    label = args.label or next_label()
    out_dir = RUNS / label
    kept, done = [], set()
    if (out_dir / "answers.jsonl").exists():
        if not args.resume:
            sys.exit(f"{out_dir} already has answers; pick another --label or pass --resume")
        prev = [json.loads(line) for line in open(out_dir / "answers.jsonl")]
        conv_of = {f["case_id"]: f["conversation"] for f in fixtures}
        size = {}
        for f in fixtures:
            size[(f["suite"], f["conversation"])] = size.get((f["suite"], f["conversation"]), 0) + 1
        got = {}
        for r in prev:
            k = (r["sample"], r["suite"], conv_of[r["case_id"]])
            got.setdefault(k, []).append(r)
        for k, rs in got.items():
            if len(rs) == size[(k[1], k[2])]:
                done.add(k)
                kept += rs
    out_dir.mkdir(parents=True, exist_ok=True)

    try:
        model_served = os.path.basename(http("GET", LLAMA_URL + "/props", timeout=10).get("model_path", ""))
    except Exception:  # noqa: BLE001
        model_served = None
    commit = git_commit()
    meta = {"label": label, "arm": args.arm, "variant": args.variant, "variant_ops": ops, "n": args.n,
            "suites": {s: {"suite_sha256": file_sha(HERE / "suites" / f"{s}.json"),
                           "fixtures_sha256": file_sha(HERE / "fixtures" / f"{s}.jsonl")} for s in args.suite},
            "cases": [f["case_id"] for f in fixtures], "cards": args.cards, "git_commit": commit,
            "passages_refreshed": refreshed,
            "llama_server_model": model_served,
            "direct": ({"endpoint": args.endpoint, "model": args.model, "extra_body": args.extra_body}
                       if args.arm == "direct" else None)}
    if not (args.resume and (out_dir / "meta.json").exists()):
        (out_dir / "meta.json").write_text(json.dumps(meta, indent=2))

    system = (REPO / "goclaw" / "workspace-default" / "IDENTITY.md").read_text()
    convs = {}
    for fx in fixtures:
        convs.setdefault((fx["suite"], fx["conversation"]), []).append(fx)
    ids = iter(range(1, 10 ** 9))
    nonce = hashlib.sha256(os.urandom(8)).hexdigest()[:6]
    with open(out_dir / "answers.jsonl", "w") as fh:
        for r in kept:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        for sample in range(args.n):
            for (suite, conv), fxs in convs.items():
                if (sample, suite, conv) in done:
                    continue
                fxs = sorted(fxs, key=lambda f: f["order"])
                key = f"evalreplay-{nonce}-{conv.split('-')[0]}-{conv.split('-')[1][:8]}-s{sample}"
                if args.arm == "goclaw":
                    results = asyncio.run(run_goclaw_conversation(fxs, ops, key, ids))
                else:
                    results = run_direct_conversation(args, fxs, ops, key, system)
                for fx, res in zip(fxs, results):
                    row = {"case_id": fx["case_id"], "suite": suite, "split": fx["split"], "sample": sample, **res}
                    if args.cards and res["answer"] and wants_card(fx["question"], res["decisions"]):
                        try:
                            row["card"] = synthesize_card(fx)
                        except Exception as e:  # noqa: BLE001
                            row["card_error"] = str(e)
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                    fh.flush()
                    print(f"[{label} s{sample}] {fx['case_id']}: {len(res['answer'])} chars"
                          f"{' ERROR ' + res['error'] if res['error'] else ''} ({res['latency_s']}s)", flush=True)
    print(f"wrote {out_dir.relative_to(REPO)}  ->  python3 eval/replay/score.py --run {label}")


if __name__ == "__main__":
    main()
