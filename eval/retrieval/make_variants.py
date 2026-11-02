"""E-2: paraphrase and pasted-output variants of a 20% slice of the synthetic set.

Runs inside media-worker (reaches llama-server); `run.sh variants` does the copy:
  python3 make_variants.py paraphrase synthetic_questions.jsonl > synthetic_paraphrase.jsonl
  python3 make_variants.py pasted     synthetic_questions.jsonl > synthetic_pasted.jsonl

Slice: every 5th usable synthetic row in (source_id, content_type, chunk_index) order (the
same rule as `build_fixtures.py select 5`), so the base, paraphrase and pasted rows are paired
by parent_qid. Gold is inherited from the parent row (same chunk).

- paraphrase: the resident model rewrites the question vaguer / in other words, without the
  passage (it never sees the chunk, so it cannot copy rare words back in). Risk addressed:
  synthetic questions are easier than real ones (RETRIEVAL-SPEC §3.1, §10).
- pasted: the learner's question plus a block of pasted material (terminal output, an error,
  a config or a log excerpt) that a learner might plausibly paste with it, written by the
  model WITHOUT the answer. Measures how pasted text dilutes the query (RS-6, ADR-RS5).
  The block goes after the prose on even rows and before it on odd rows (both shapes occur
  in real note chat).

Every call sends a system message (RS-14 / I-RS7), runs strictly serially, with short
prompts and small max_tokens: the KV pool is shared with live users.
Prompts are topic-agnostic: no subject vocabulary.
"""
import json, os, sys, time, urllib.request

LLAMA = os.environ.get("LLAMA_URL", "http://llama-server:8080")
SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
SYSTEM = "You rewrite study-assistant test data. Reply with JSON only."
PROMPTS = {
    "paraphrase": (
        "A learner asked a study assistant this question:\n\n{q}\n\n"
        "Rewrite it as a different learner would ask for the SAME thing: vaguer or more casual, in "
        "everyday words, the way someone who half-remembers the topic types. Do not reuse the "
        "distinctive terms of the original where a plain description works; do not add details or "
        "answer it. 4 to 18 words. Return {{\"text\": <the rewritten question>}}.", 60),
    "pasted": (
        "A learner is about to ask a study assistant this question:\n\n{q}\n\n"
        "Write the block of text they might paste together with it: output from a terminal, an "
        "error message, a configuration file or a log excerpt from their own attempt. 4 to 12 "
        "lines, realistic formatting, no explanation, and do NOT include the answer to the "
        "question. Return {{\"text\": <the pasted block>}}.", 260),
}


def ask(mode, q):
    tmpl, max_tokens = PROMPTS[mode]
    body = {"model": "local-model",
            "messages": [{"role": "system", "content": SYSTEM},  # RS-14: always a system message
                         {"role": "user", "content": tmpl.format(q=q)}],
            "max_tokens": max_tokens, "temperature": 0.4, "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {"type": "json_schema", "json_schema": {"name": "v", "schema": SCHEMA, "strict": True}}}
    req = urllib.request.Request(f"{LLAMA}/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(json.load(urllib.request.urlopen(req, timeout=120))["choices"][0]["message"]["content"])["text"].strip()


def select(rows, every=5):
    rows = [x for x in rows if not x.get("skip") and x.get("question")]
    rows.sort(key=lambda x: (x["source_id"], x["content_type"], x["chunk_index"]))
    return [x for i, x in enumerate(rows) if i % every == 0]


def main(mode, path):
    rows = [json.loads(l) for l in open(path) if l.strip()]
    for i, x in enumerate(select(rows)):
        t = time.time()
        try:
            text = ask(mode, x["question"])
            err = None
        except Exception as e:  # noqa: BLE001 -- a failed row is recorded as skip, not fatal
            text, err = "", str(e)[:120]
        if mode == "paraphrase":
            q = text
        else:
            q = f'{x["question"]}\n{text}' if i % 2 == 0 else f'{text}\n\n{x["question"]}'
        y = {"qid": f'{x["qid"]}-{mode[:4]}', "parent_qid": x["qid"], "origin": "synthetic", "variant": mode,
             "source_id": x["source_id"], "chunk_index": x["chunk_index"], "content_type": x["content_type"],
             "question": q if text else "", "answer": x.get("answer", ""), "skip": not text,
             "gen_s": round(time.time() - t, 2)}
        if err:
            y["error"] = err
        print(json.dumps(y, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
