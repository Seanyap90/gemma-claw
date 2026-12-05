#!/usr/bin/env python3
"""Freeze replay fixtures from stored goclaw chat sessions.

Reads goclaw session files (one JSONL per chat turn; the first line is the
exact text the app sent, history and passages included) and writes, for each
case a suite selects, the frozen prompt plus the answer the learner got live:

  eval/replay/fixtures/<suite>.jsonl

Sessions come from a directory, or straight from the docker volume (read-only):

  python3 eval/replay/build.py --suite day26-netpol --from-volume gemma-openclaw_goclaw-sessions
  python3 eval/replay/build.py --suite lab-holdout  --sessions-dir /path/to/default

Standard library only. Session file names carry an epoch-ms suffix; it is used
to order turns inside a conversation and is NOT copied into the fixture
(provenance is the file's sha256).
"""
import argparse
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PASSAGE_HEAD = re.compile(r"\[source_id: ([^ |\]]+) \| chunk: (\d+)\]\n")
# Where the passage block ends in every grounded template (noteChat.ts).
PASSAGE_END = ["\n\nGround every factual claim", "\n\nIf these passages", "\n\nIf retrieval fails"]


def load_suite(name):
    return json.loads((HERE / "suites" / f"{name}.json").read_text())


def copy_from_volume(volume):
    tmp = tempfile.mkdtemp(prefix="replay-sessions-")
    subprocess.run(
        ["docker", "run", "--rm", "-v", f"{volume}:/s:ro", "-v", f"{tmp}:/o", "alpine", "sh", "-c",
         f"cp /s/default/*.jsonl /o/ 2>/dev/null; chown -R {os.getuid()}:{os.getgid()} /o"],
        check=True)
    return tmp


def conversation_turns(sessions_dir, conversation):
    """All turn files of one conversation, oldest first."""
    files = []
    for f in glob.glob(os.path.join(sessions_dir, f"{conversation}-*.jsonl")):
        m = re.fullmatch(re.escape(conversation) + r"-(\d+)\.jsonl", os.path.basename(f))
        if m:
            files.append((int(m.group(1)), f))
    return [f for _, f in sorted(files)]


def parse_turn(path):
    events = [json.loads(line) for line in open(path) if line.strip()]
    user = next(e for e in events if e.get("type") == "message" and e.get("role") == "user")
    text = user["data"]["text"]
    answer = ""
    tools = []
    for e in events:
        if e.get("type") == "message" and e.get("role") == "assistant":
            answer = e["data"].get("text", "")  # the last assistant message is what was shown
        elif e.get("type") == "tool_call":
            tools.append((e.get("data") or {}).get("input", {}).get("command"))
    return text, answer, tools, hashlib.sha256(open(path, "rb").read()).hexdigest()


def question_of(text):
    i = text.rfind("Question: ")
    return text[i + len("Question: "):] if i >= 0 else text


def passages_of(text):
    heads = list(PASSAGE_HEAD.finditer(text))
    out = []
    for i, h in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        body = text[h.end():end]
        if i + 1 == len(heads):
            cut = [body.find(m) for m in PASSAGE_END if body.find(m) >= 0]
            if cut:
                body = body[:min(cut)]
        out.append({"source_id": h.group(1), "chunk_index": int(h.group(2)), "text": body.strip()})
    return out


TURN_WINDOW = 6          # noteChat.ts: messages of history the app sends
RETRIEVE_N = 12          # noteChat.ts NOTE_CHAT_PASSAGES


def mw_key():
    env = HERE.parents[1] / ".env"
    for line in (env.read_text().splitlines() if env.exists() else []):
        if line.startswith("MEDIA_WORKER_API_KEY="):
            return line.split("=", 1)[1].strip()
    return os.environ.get("MEDIA_WORKER_API_KEY", "")


def retrieve(q):
    import urllib.request
    req = urllib.request.Request(os.environ.get("MEDIA_WORKER_URL", "http://localhost:9000") + "/retrieve",
                                 json.dumps({"q": q, "n": RETRIEVE_N, "frames": False}).encode(),
                                 {"Content-Type": "application/json", "X-API-Key": mw_key()})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r).get("results", [])


def synthesize_turn(turns, after_idx, question):
    """A question the learner asked elsewhere (e.g. a frontier chat), posed to KOS as the next turn of a
    stored conversation: recorded history up to `after_idx` (TURN_WINDOW messages, as the app sends it),
    the anchor turn's own instruction template, and FRESH retrieval for the new question."""
    hist = []
    for text, answer, _, _ in turns[:after_idx + 1]:
        hist += [("User", question_of(text)), ("Assistant", answer)]
    hist = hist[-TURN_WINDOW:]
    history = "Recent conversation:\n\n" + "\n\n".join(f"{r}: {c}" for r, c in hist) + "\n\n---\n\n"
    anchor = turns[after_idx][0]
    if "<source>" in anchor:  # whole-source note chat: source -> rules -> history -> question (ADR-RS9 order)
        i = anchor.rfind("Recent conversation:")
        i = i if i >= 0 else anchor.rfind("Question: ")
        return anchor[:i] + history + "Question: " + question, []
    body = anchor[anchor.find("This conversation is about"):]
    header = body[:body.find("\n\n")]                      # scope sentence + passage-block lead-in
    tail = body[body.find("\n\nGround every factual claim"):body.rfind("Question: ")]
    passages = retrieve(question)
    block = "\n\n".join(f"[source_id: {p['source_id']} | chunk: {p['chunk_index']}]\n{p['text']}" for p in passages)
    text = history + header + "\n\n" + block + tail + "Question: " + question
    return text, [{"source_id": p["source_id"], "chunk_index": p["chunk_index"], "text": p["text"]} for p in passages]


def scope_of(conversation, text):
    kind = conversation.split("-", 1)[0]
    m = re.search(r'source_id: "([^"]+)"', text[:600])
    return {"note": "note", "corpus": "corpus", "scope": "scope"}.get(kind, kind), (m.group(1) if m else None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", required=True)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--sessions-dir")
    src.add_argument("--from-volume")
    args = ap.parse_args()

    suite = load_suite(args.suite)
    sessions_dir = args.sessions_dir or copy_from_volume(args.from_volume)
    rows, missing = [], []
    cache = {}
    for case in suite["cases"]:
        sel = case["select"]
        conv = sel["conversation"]
        if conv not in cache:
            cache[conv] = [(f, *parse_turn(f)) for f in conversation_turns(sessions_dir, conv)]
        if "synthetic_question" in sel:
            turns = cache[conv]
            after = [i for i, t in enumerate(turns) if question_of(t[1]).startswith(sel["after_question_startswith"])]
            if not after:
                missing.append(case["id"])
                continue
            text, passages = synthesize_turn([t[1:] for t in turns], after[0], sel["synthetic_question"])
            scope, source_id = scope_of(conv, text)
            rows.append({
                "case_id": case["id"], "suite": args.suite, "split": case["split"], "conversation": conv,
                "order": after[0] + 0.5 + 0.01 * len([r for r in rows if r["conversation"] == conv]),
                "scope": scope, "source_id": source_id, "question": sel["synthetic_question"], "text": text,
                "passages": passages, "recorded_answer": "", "recorded_tools": [],
                "source_sha256": None, "synthetic": True,
            })
            continue
        hits = [t for t in cache[conv] if question_of(t[1]).startswith(sel["question_startswith"])]
        nth = sel.get("occurrence", 0)
        if len(hits) <= nth:
            missing.append(case["id"])
            continue
        path, text, answer, tools, sha = hits[nth]
        order = [t[0] for t in cache[conv]].index(path)
        scope, source_id = scope_of(conv, text)
        rows.append({
            "case_id": case["id"], "suite": args.suite, "split": case["split"],
            "conversation": conv, "order": order, "scope": scope, "source_id": source_id,
            "question": question_of(text), "text": text, "passages": passages_of(text),
            "recorded_answer": answer, "recorded_tools": tools, "source_sha256": sha,
        })
    if missing:
        sys.exit(f"cases not found in sessions: {missing}")
    rows.sort(key=lambda r: (r["conversation"], r["order"]))
    out = HERE / "fixtures" / f"{args.suite}.jsonl"
    out.parent.mkdir(exist_ok=True)
    with open(out, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"wrote {len(rows)} fixtures -> {out.relative_to(HERE.parents[1])}")


if __name__ == "__main__":
    main()
