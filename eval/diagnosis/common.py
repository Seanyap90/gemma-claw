"""DD-0-1 (DD-BACKLOG.md): shared helpers for the eval/diagnosis fixtures.

Two backends, both against the live llama-server, chosen to be a FAIR
comparison (DD-SPEC HA-1):

- `generate_choice`: byte-for-byte the request shape of media-worker's
  `call_text_llm` (server.py:1462-1475) -- system+user messages,
  `enable_thinking: false`, strict json_schema -- with the answer constrained
  to an enum of the option LABELS. This is what production generation would
  do today.
- `readout_choice`: the System One logit-readout backend DD-SPEC ADR-DD1
  proposes -- the SAME option text, rendered with thinking off, one token
  generated, probability mass read off the option-label tokens. State first,
  question last, `cache_prompt` on and unpinned by default (ADR-DD2's prefix
  discipline).

Both receive identical option descriptions, so any accuracy difference is the
backend, not the prompt wording.
"""
import json
import math
import os
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

LLAMA_URL = os.environ.get("LLAMA_URL", "http://localhost:8080")
MEDIA_WORKER_URL = os.environ.get("MEDIA_WORKER_URL", "http://localhost:9000")
DECIDE_SLOT = int(os.environ.get("DECIDE_SLOT", "3"))
REPO = Path(__file__).resolve().parents[2]
RUNS_ROOT = REPO / "eval" / "runs" / "diagnosis"
LABELS = "ABCDEFGHIJKLMNOPQRST"


def _post(base, path, body, timeout=300, headers=None):
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(base + path, json.dumps(body).encode(), h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _get(base, path, timeout=30):
    with urllib.request.urlopen(base + path, timeout=timeout) as r:
        return json.load(r)


def model_id():
    """The model llama-server has loaded (DD-SPEC ADR-DD6's identity)."""
    return os.path.basename(_get(LLAMA_URL, "/props").get("model_path", "unknown"))


def media_worker_key():
    env = REPO / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if line.startswith(("MEDIA_WORKER_API_KEY=", "API_KEY=")):
                return line.split("=", 1)[1].strip()
    return os.environ.get("MEDIA_WORKER_API_KEY", "")


def retrieve(q, n=8, source_id=None):
    body = {"q": q, "n": n}
    if source_id:
        body["source_id"] = source_id
    return _post(MEDIA_WORKER_URL, "/retrieve", body,
                 headers={"X-API-Key": media_worker_key()}).get("results", [])


def _options_text(options):
    return "\n".join(f"{LABELS[i]}) {text}" for i, (_key, text) in enumerate(options))


def _prompt_body(state, question, options):
    return (f"{state}\n\nQuestion: {question}\n{_options_text(options)}\n"
            "Reply with the single letter only.")


READOUT_SYSTEM = "Answer the question about the state."


def readout_choice(state, question, options, pin_slot=False):
    """One readout in the given option order. Returns
    {probs: {key: p}, mass, latency_s, prompt_n}. `mass` is the share of the
    next-token distribution (top-20) that landed on option labels; DD-1-2
    fails closed below 0.9."""
    labels = LABELS[:len(options)]
    # RS-14 / I-RS7: every model call sends a system message. Unpinned by
    # default: a pinned id_slot cuts short a chat generating on that slot (DD-1).
    msgs = [{"role": "system", "content": READOUT_SYSTEM},
            {"role": "user", "content": _prompt_body(state, question, options)}]
    prompt = _post(LLAMA_URL, "/apply-template",
                   {"messages": msgs, "chat_template_kwargs": {"enable_thinking": False}})["prompt"]
    body = {"prompt": prompt, "n_predict": 1, "n_probs": 20, "temperature": 0,
            "cache_prompt": True}
    if pin_slot:
        body["id_slot"] = DECIDE_SLOT
    t = time.monotonic()
    r = _post(LLAMA_URL, "/completion", body)
    dt = time.monotonic() - t
    top = r["completion_probabilities"][0]["top_logprobs"]
    raw = {}
    for x in top:
        tok = x["token"].strip()
        if tok in labels:  # sums the bare and leading-space variants of a label
            raw[tok] = raw.get(tok, 0.0) + math.exp(x["logprob"])
    mass = sum(raw.values())
    probs = {key: (raw.get(labels[i], 0.0) / mass if mass else 0.0)
             for i, (key, _t) in enumerate(options)}
    return {"probs": probs, "mass": mass, "latency_s": dt,
            "prompt_n": r.get("timings", {}).get("prompt_n")}


def readout_both_orders(state, question, options):
    """Permutation averaging (DD-SPEC HA-4): forward and reversed option order,
    averaged per option key. `flip` is whether the argmax differs between the
    two orders."""
    fwd = readout_choice(state, question, options)
    rev = readout_choice(state, question, list(reversed(options)))
    keys = [k for k, _ in options]
    avg = {k: (fwd["probs"][k] + rev["probs"][k]) / 2 for k in keys}
    arg = lambda p: max(p, key=p.get)
    return {"probs": avg, "fwd": fwd["probs"], "rev": rev["probs"],
            "flip": arg(fwd["probs"]) != arg(rev["probs"]),
            "mass": min(fwd["mass"], rev["mass"]),
            "latency_s": fwd["latency_s"] + rev["latency_s"]}


def generate_choice(state, question, options, temperature=0.3, max_tokens=2000):
    """Production-shaped generation (call_text_llm's request, verbatim shape):
    the answer is an enum over option labels, so the comparison with readout
    is about the backend only. max_tokens matches call_text_llm's stage default
    (2000): measured 2026-10-14, a {"answer": "B"} reply can spend ~400 hidden
    tokens even with thinking off, so a tight cap truncates it to "" (unfair).
    Returns {key|None, latency_s, completion_tokens}."""
    labels = list(LABELS[:len(options)])
    schema = {"type": "object", "additionalProperties": False,
              "properties": {"answer": {"type": "string", "enum": labels}},
              "required": ["answer"]}
    req = {
        "model": "local-model", "temperature": temperature, "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [
            {"role": "system", "content": "You classify a learner's message. Respond with JSON only."},
            {"role": "user", "content": _prompt_body(state, question, options)},
        ],
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": "choice", "strict": True, "schema": schema}},
    }
    t = time.monotonic()
    r = _post(LLAMA_URL, "/v1/chat/completions", req)
    dt = time.monotonic() - t
    try:
        label = json.loads(r["choices"][0]["message"]["content"])["answer"]
        key = options[labels.index(label)][0]
    except Exception:  # noqa: BLE001 - a malformed answer is a recorded miss, not a crash
        key = None
    return {"key": key, "latency_s": dt,
            "completion_tokens": r.get("usage", {}).get("completion_tokens")}


def new_run_dir(name):
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    d = RUNS_ROOT / f"{ts}-{name}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_json(path, obj):
    Path(path).write_text(json.dumps(obj, indent=2, ensure_ascii=False))


def load_jsonl(path):
    return [json.loads(l) for l in Path(path).read_text().splitlines() if l.strip()]


def pctl(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    i = min(len(xs) - 1, max(0, math.ceil(p / 100 * len(xs)) - 1))
    return xs[i]
