"""RS-0: synthetic retrieval questions, one per chunk, written by the resident model.

Runs inside media-worker (needs retrieval.db + llama-server):
  docker cp eval/retrieval/gen_questions.py media-worker:/tmp/ && \
  docker exec media-worker python3 /tmp/gen_questions.py SID [SID ...] > questions.jsonl

Each line: {source_id, chunk_index, content_type, question, answer, skip}.
The question is phrased the way a learner would ask it WITHOUT having seen the
chunk (no copying of rare words), so lexical overlap does not inflate recall.
"""
import json, os, sqlite3, sys, time, urllib.request

LLAMA = os.environ.get("LLAMA_URL", "http://llama-server:8080")
DB = "/home/goclaw/.goclaw/memory/retrieval.db"
SCHEMA = {"type": "object", "properties": {
    "skip": {"type": "boolean"},
    "question": {"type": "string"},
    "answer": {"type": "string"}},
    "required": ["skip", "question", "answer"]}
PROMPT = (
    "Below is one passage from a course (a lecture transcript, an on-screen description, or a document). "
    "Transcripts are auto-captions with mis-heard words.\n\n"
    "Write ONE question a learner might type into a study assistant whose answer is in this passage. "
    "Rules: write it as someone who has NOT read the passage — use everyday wording, do not copy unusual "
    "phrases from it, fix mis-heard words to their real names; prefer a practical 'how do I…' or 'what "
    "happens when…' question if the passage shows a procedure; 6–20 words. Then give the answer in at most "
    "25 words, taken from the passage. If the passage has nothing a learner would ask about (greetings, "
    "channel promotion, filler, an unreadable word list), set skip=true and leave the strings empty.\n\n"
    "PASSAGE:\n")

def ask(text):
    body = {"model": "local-model", # A system message is required: without one the Gemma-4 template still
            # emits a thinking block despite enable_thinking=false (seen 2026-10-27).
            "messages": [{"role": "system", "content": "You write study questions. Reply with JSON only."},
                         {"role": "user", "content": PROMPT + text[:4000]}],
            "max_tokens": 160, "temperature": 0.3, "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {"type": "json_schema", "json_schema": {"name": "q", "schema": SCHEMA, "strict": True}}}
    req = urllib.request.Request(f"{LLAMA}/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(json.load(urllib.request.urlopen(req, timeout=120))["choices"][0]["message"]["content"])

db = sqlite3.connect(DB)
for sid in sys.argv[1:]:
    for ci, ct, text in db.execute("SELECT chunk_index, content_type, text FROM chunks WHERE source_id=? "
                                   "ORDER BY chunk_index, content_type", (sid,)):
        t = time.time()
        try:
            q = ask(text)
        except Exception as e:  # noqa: BLE001 -- a failed row is recorded, not fatal
            q = {"skip": True, "question": "", "answer": "", "error": str(e)[:120]}
        q.update(source_id=sid, chunk_index=ci, content_type=ct, gen_s=round(time.time() - t, 2))
        print(json.dumps(q), flush=True)
