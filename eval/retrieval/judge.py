"""RETRIEVAL-SPEC simulation: grade answer_sim answers against the reference
answer written from the gold chunk. The resident model is the judge, so the
grades are audited by hand on a sample (see the run report); treat them as a
screen, not ground truth.

  python3 eval/retrieval/judge.py ANSWERS.jsonl > GRADED.jsonl
"""
import json, os, sys, urllib.request

LLAMA = os.environ.get("LLAMA_URL", "http://127.0.0.1:8080")
SCHEMA = {"type": "object", "properties": {
    "verdict": {"type": "string", "enum": ["correct", "partial", "wrong", "says_not_covered"]},
    "why": {"type": "string"}}, "required": ["verdict", "why"]}
PROMPT = """Grade a study assistant's answer.

QUESTION: {q}

REFERENCE (what the course material says; the key fact): {ref}

ASSISTANT ANSWER:
{ans}

Verdicts:
- correct: the answer states the reference's key fact (wording may differ; extra correct detail is fine)
- partial: it is on topic and states part of the key fact, or buries it under hedging
- wrong: it states something that contradicts the reference, or answers a different question
- says_not_covered: it says the material does not cover this / cannot answer, without giving the key fact
Reply with JSON: verdict, and a why of at most 20 words."""


def grade(q, ref, ans):
    body = {"model": "local-model", "temperature": 0, "max_tokens": 120,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "system", "content": "You are a strict grader. Reply with JSON only."},
                         {"role": "user", "content": PROMPT.format(q=q, ref=ref, ans=ans[:6000])}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "g", "schema": SCHEMA, "strict": True}}}
    req = urllib.request.Request(f"{LLAMA}/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(json.load(urllib.request.urlopen(req, timeout=120))["choices"][0]["message"]["content"])


for line in open(sys.argv[1]):
    x = json.loads(line)
    x["grade"] = grade(x["question"], x["reference"], x["answer"]) if x.get("answer") else \
        {"verdict": "no_answer", "why": x.get("terminal", "")}
    print(json.dumps(x), flush=True)
