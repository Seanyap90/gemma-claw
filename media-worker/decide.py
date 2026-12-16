"""DD-1 (DD-BACKLOG.md, DD-SPEC ADR-DD1/DD2/DD7): the `decide` core -- a
substrate primitive that answers typed questions about a `state` with
probabilities, not prose.

Primitives (contract modelled on Jev's `/v1/systemone`; the exact Jev wire
schema is UNVERIFIED, so this is a documented subset, not a claim of
compatibility):

  choice -- pick one of <= MAX_OPTIONS described options.
  noul   -- P(statement is true).
  score  -- position on an ordered, described scale; answer = expected value.

Backends, in preference order:
  logprob_readout  -- llama-server /apply-template (thinking off) + /completion
                      with n_probs; probability mass read off the option-label
                      tokens. State first, question last, cache_prompt on, a
                      pinned slot (prefix discipline, measured in DD-0).
  constrained_enum -- strict json_schema enum generation (call_text_llm's
                      request shape); probabilities = None, calibrated = False.

Substrate (I-DD6 / ADR-28): question ids and option keys are opaque strings.
Nothing here names a topic or any vertical (test_substrate_boundary_units.py).

Stdlib only (urllib, sqlite3), so the unit tests run on the host as well as in
the container -- the same rule test_artifacts_units.py follows. server.py
serves it as POST /v1/systemone and logs every question to decision_log
(DD-1-5/DD-1-6).
"""
import hashlib
import json
import math
import os
import socket
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from typing import Callable, Optional

LLAMA_URL = os.environ.get("LLAMA_URL", "http://llama-server:8080")
LLAMA_MODEL_NAME = os.environ.get("LLAMA_MODEL_NAME", "local-model")
# Slot for decisions. Default -1 = unpinned (llama-server picks an idle slot,
# preferring the one whose cached prompt matches, so follow-up questions over
# the same state still reuse the prefix). DD-1-6 load check 2026-10-16: a
# request PINNED to a slot that is generating a chat cut that chat short
# (4/6 chats ended at 10-190 of 300 tokens with finish_reason=stop; 0/6
# alone, 0/6 with unpinned decisions). Pinning (ADR-DD2's original prefix
# discipline) stays available by setting DECIDE_SLOT >= 0; pick_slot() then
# skips the pin while that slot is busy, but a chat can still take the slot
# between two calls of one request.
DECIDE_SLOT = int(os.environ.get("DECIDE_SLOT", "-1"))
BUDGET_S = float(os.environ.get("DECIDE_BUDGET_S", "5"))  # I-DD2 hard budget per request

LABELS = "ABCDEFGHIJKLMNOPQRST"
MAX_OPTIONS = len(LABELS)  # v1 cap (ADR-DD1); Jev allows 255
MIN_OPTION_MASS = 0.9      # fail closed below this (DD-1-2)
CALIBRATED_MAX_ECE = 0.10  # AC-DD3
MODEL_ID_TTL_S = 60.0

BACKEND_READOUT = "logprob_readout"
BACKEND_ENUM = "constrained_enum"

NOUL_OPTIONS = (("true", "true"), ("false", "false"))


# --- DD-1-1: contract ------------------------------------------------------

@dataclass
class Question:
    """One typed question.

    id       -- caller's opaque question id; also the calibration key
                (`question_type` in decision_calibrations).
    kind     -- "choice" | "noul" | "score".
    text     -- the question (choice, score) or the statement (noul).
    options  -- choice: [(key, description)], 2..MAX_OPTIONS.
                score:  [(value, description)] in ascending order.
                noul:   ignored (true/false is implied).
    """
    id: str
    kind: str
    text: str
    options: list = field(default_factory=list)


@dataclass
class Decision:
    """The answer to one Question.

    answer        -- choice: the option key; noul: bool; score: expected value
                     (float). None when abstained.
    probabilities -- {option key: p} after calibration (noul: {"true", "false"};
                     score: {str(value): p}). None for constrained_enum.
    confidence    -- the probability of `answer` (choice/noul) or of the most
                     likely scale point (score). None when unknown.
    calibrated    -- a fitted temperature exists for (id, backend, model_id)
                     with ECE <= 0.10. Uncalibrated decisions may only widen a
                     caller's rule, never narrow it (ADR-DD7 / I-DD3).
    abstained     -- True when no answer should be acted on; `reason` says why:
                     "off_option_mass" | "unavailable" | "budget" | "invalid".
    flip          -- readout only: the argmax differed between forward and
                     reversed option order (choice/noul).
    mass          -- readout only: the smallest share of next-token probability
                     that landed on option labels across the orders.
    """
    id: str
    kind: str
    answer: object = None
    probabilities: Optional[dict] = None
    confidence: Optional[float] = None
    calibrated: bool = False
    abstained: bool = False
    reason: Optional[str] = None
    backend: str = BACKEND_READOUT
    model_id: str = "unknown"
    latency_ms: int = 0
    flip: Optional[bool] = None
    mass: Optional[float] = None
    # Declared-decision policy (decision_policies): "act" | "gather" | "skip", set ONLY for a calibrated decision
    # whose imported policy matches this model and this exact question text. None = no policy applies, and the
    # caller must not act on the decision beyond widening (ADR-DD7).
    zone: Optional[str] = None

    def to_dict(self):
        return asdict(self)


def validate_question(q):
    """Returns an error string, or None when the question is well-formed."""
    if q.kind not in ("choice", "noul", "score"):
        return f"unknown kind {q.kind!r}"
    if not q.id or not q.text:
        return "id and text are required"
    if q.kind == "noul":
        return None
    n = len(q.options)
    if n < 2 or n > MAX_OPTIONS:
        return f"{q.kind} needs 2..{MAX_OPTIONS} options, got {n}"
    keys = [k for k, _ in q.options]
    if len(set(map(str, keys))) != n:
        return "option keys must be unique"
    if q.kind == "score":
        try:
            vals = [float(k) for k in keys]
        except (TypeError, ValueError):
            return "score option keys must be numbers"
        if vals != sorted(vals):
            return "score options must be in ascending order"
    return None


def question_from_dict(d):
    opts = d.get("options") or []
    return Question(id=str(d.get("id", "")), kind=str(d.get("kind", "")),
                    text=str(d.get("text", "")),
                    options=[(o["key"], o["text"]) if isinstance(o, dict) else tuple(o)
                             for o in opts])


def render_state(state):
    return state if isinstance(state, str) else json.dumps(state, ensure_ascii=False, sort_keys=True)


def _choice_options(q):
    if q.kind == "noul":
        return list(NOUL_OPTIONS)
    return [(str(k), t) for k, t in q.options]


def prompt_body(state_text, q, options):
    """State first, question and options last (prefix discipline): every
    question over the same state shares one cached prefill."""
    head = f"Statement: {q.text}\nIs the statement true?" if q.kind == "noul" else f"Question: {q.text}"
    opts = "\n".join(f"{LABELS[i]}) {text}" for i, (_k, text) in enumerate(options))
    return f"{state_text}\n\n{head}\n{opts}\nReply with the single letter only."


# --- HTTP + model identity -------------------------------------------------

class BudgetExceeded(Exception):
    """The request's I-DD2 budget ran out before a call could start."""


class Deadline:
    """One budget shared by every HTTP call in a decide() request, so a
    question with several calls can't run to a multiple of the budget."""

    def __init__(self, budget_s, now=time.monotonic):
        self._now, self._end = now, now() + budget_s

    def timeout(self):
        left = self._end - self._now()
        if left <= 0:
            raise BudgetExceeded()
        return left

def _is_timeout(exc):
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return True
    return isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, (TimeoutError, socket.timeout))


def _http_post(url, body, timeout):
    """A timeout here means the shared deadline expired mid-call (the timeout
    passed in is the time left), so it surfaces as BudgetExceeded."""
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except Exception as exc:  # noqa: BLE001 - re-raised, classified
        if _is_timeout(exc):
            raise BudgetExceeded() from exc
        raise


def _http_get(url, timeout):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.load(r)


_model_cache = {"id": None, "at": 0.0}


def model_id(get=_http_get, now=time.monotonic):
    """The loaded model's file name from llama-server /props (ADR-DD6), cached
    for MODEL_ID_TTL_S. "unknown" when llama-server can't be reached."""
    t = now()
    if _model_cache["id"] and t - _model_cache["at"] < MODEL_ID_TTL_S:
        return _model_cache["id"]
    try:
        mid = os.path.basename(get(f"{LLAMA_URL}/props", 2).get("model_path") or "") or "unknown"
    except Exception:  # noqa: BLE001 - identity is best-effort, never a failure
        # Cache the miss too, so a down llama-server costs one probe per TTL.
        mid = _model_cache["id"] or "unknown"
    _model_cache.update(id=mid, at=t)
    return mid


# --- DD-1-2: logprob_readout ----------------------------------------------

def read_label_probs(top_logprobs, n_labels):
    """Sum the probability over the bare and leading-space variants of each
    option label. Returns ({label: p normalised over labels}, mass on labels)."""
    labels = LABELS[:n_labels]
    raw = {}
    for x in top_logprobs:
        tok = x.get("token", "").strip()
        if tok in labels:
            raw[tok] = raw.get(tok, 0.0) + math.exp(x["logprob"])
    mass = sum(raw.values())
    probs = {lab: (raw.get(lab, 0.0) / mass if mass else 0.0) for lab in labels}
    return probs, mass


def pick_slot(get=_http_get):
    """DECIDE_SLOT, unless llama-server reports it busy -- then -1 (any idle
    slot) for this request. llama-server has no slot reservation, and it puts
    an unpinned chat on the slot whose cached prompt is most similar, which
    for DD-2's async sufficiency decision is the decide slot (same passages).
    Measured 2026-10-16: a decision queued behind a 300-token chat on its
    pinned slot waits ~8 s, so it would always miss the 5 s budget. Any error
    reading /slots keeps the pin."""
    if DECIDE_SLOT < 0:
        return -1
    try:
        for s in get(f"{LLAMA_URL}/slots", 0.5):
            if s.get("id") == DECIDE_SLOT:
                return -1 if s.get("is_processing") else DECIDE_SLOT
    except Exception:  # noqa: BLE001 - best effort; the pin is the default
        pass
    return DECIDE_SLOT


# RS-14 / I-RS7: every model call sends a system message. Same text as
# eval/diagnosis/common.py READOUT_SYSTEM, so eval measures this prompt.
READOUT_SYSTEM = "Answer the question about the state."


def _readout_once(state_text, q, options, deadline, post, slot=None):
    msgs = [{"role": "system", "content": READOUT_SYSTEM},
            {"role": "user", "content": prompt_body(state_text, q, options)}]
    prompt = post(f"{LLAMA_URL}/apply-template",
                  {"messages": msgs, "chat_template_kwargs": {"enable_thinking": False}},
                  deadline.timeout())["prompt"]
    body = {"prompt": prompt, "n_predict": 1, "n_probs": 20, "temperature": 0, "cache_prompt": True}
    slot = DECIDE_SLOT if slot is None else slot
    if slot >= 0:
        body["id_slot"] = slot
    r = post(f"{LLAMA_URL}/completion", body, deadline.timeout())
    by_label, mass = read_label_probs(r["completion_probabilities"][0]["top_logprobs"], len(options))
    return {key: by_label[LABELS[i]] for i, (key, _t) in enumerate(options)}, mass


def readout(state_text, q, deadline, post=_http_post, slot=None):
    """Raw (uncalibrated) readout for one question. Choice and noul average
    the forward and reversed option orders (permutation averaging); score
    keeps the ordinal order. Returns (probs by key, min mass, flip|None)."""
    options = _choice_options(q)
    fwd, m1 = _readout_once(state_text, q, options, deadline, post, slot)
    if q.kind == "score":
        return fwd, m1, None
    rev, m2 = _readout_once(state_text, q, list(reversed(options)), deadline, post, slot)
    avg = {k: (fwd[k] + rev[k]) / 2 for k, _ in options}
    arg = lambda p: max(p, key=p.get)
    return avg, min(m1, m2), arg(fwd) != arg(rev)


# --- DD-1-3: constrained_enum ---------------------------------------------

def enum_answer(state_text, q, deadline, post=_http_post):
    """Strict enum generation over the option labels, with call_text_llm's
    request shape (thinking off, json_schema strict, one blind retry).
    Returns the option key or None."""
    options = _choice_options(q)
    labels = list(LABELS[:len(options)])
    schema = {"type": "object", "additionalProperties": False,
              "properties": {"answer": {"type": "string", "enum": labels}},
              "required": ["answer"]}
    req = {"model": LLAMA_MODEL_NAME, "temperature": 0.3, "max_tokens": 2000,
           "chat_template_kwargs": {"enable_thinking": False},
           "messages": [{"role": "system", "content": "Answer the question about the state. Respond with JSON only."},
                        {"role": "user", "content": prompt_body(state_text, q, options)}],
           "response_format": {"type": "json_schema",
                               "json_schema": {"name": "decision", "strict": True, "schema": schema}}}
    for _ in range(2):
        try:
            r = post(f"{LLAMA_URL}/v1/chat/completions", req, deadline.timeout())
            label = json.loads(r["choices"][0]["message"]["content"])["answer"]
            return options[labels.index(label)][0]
        except BudgetExceeded:
            raise
        except Exception:  # noqa: BLE001 - one blind retry, then no answer
            continue
    return None


# --- DD-1-4: calibration store ---------------------------------------------

CALIBRATION_DDL = """
CREATE TABLE IF NOT EXISTS decision_calibrations (
    question_type TEXT NOT NULL,
    backend       TEXT NOT NULL,
    model_id      TEXT NOT NULL,
    temperature   REAL NOT NULL,
    ece           REAL,
    n             INTEGER,
    fitted_at     TEXT NOT NULL,
    PRIMARY KEY (question_type, backend, model_id)
)
"""


def ensure_calibration_table(conn):
    conn.execute(CALIBRATION_DDL)


def load_calibration(conn, question_type, backend, mid):
    """{temperature, ece} or None."""
    if conn is None:
        return None
    row = conn.execute(
        "SELECT temperature, ece FROM decision_calibrations"
        " WHERE question_type=? AND backend=? AND model_id=?",
        (question_type, backend, mid)).fetchone()
    return {"temperature": row[0], "ece": row[1]} if row else None


# --- declared-decision policies ----------------------------------------------
# A policy is DERIVED offline (eval/decisions/fit_policy.py: costs -> three-zone cut-offs on calibrated
# probabilities, act zone checked against a declared error cap) and IMPORTED by the operator. Nothing here
# chooses a threshold; it only applies a stored one.

POLICY_DDL = """
CREATE TABLE IF NOT EXISTS decision_policies (
    question_type TEXT NOT NULL,
    backend       TEXT NOT NULL,
    model_id      TEXT NOT NULL,
    question_hash TEXT NOT NULL,
    act_when      TEXT NOT NULL,
    act_at        REAL,
    skip_at       REAL,
    act_enabled   INTEGER NOT NULL,
    policy_json   TEXT NOT NULL,
    imported_at   TEXT NOT NULL,
    PRIMARY KEY (question_type, backend, model_id)
)
"""


def ensure_policy_table(conn):
    conn.execute(POLICY_DDL)


def load_policy(conn, question_type, backend, mid):
    if conn is None:
        return None
    ensure_policy_table(conn)
    row = conn.execute(
        "SELECT question_hash, act_when, act_at, skip_at, act_enabled FROM decision_policies"
        " WHERE question_type=? AND backend=? AND model_id=?", (question_type, backend, mid)).fetchone()
    if not row:
        return None
    return {"question_hash": row[0], "act_when": row[1], "act_at": row[2], "skip_at": row[3],
            "act_enabled": bool(row[4])}


def import_policy(conn, policy, question):
    """Store a fit_policy.py policy (and its temperature as the calibration). Refuses a policy that was fitted
    for different question text. Returns the stored policy row."""
    q = question if isinstance(question, Question) else question_from_dict(question)
    q_hash = inputs_hash("", q)[1]
    if policy.get("question_hash") != q_hash:
        raise ValueError("policy was fitted for a different question text")
    if policy.get("question_type") != q.id:
        raise ValueError("policy is for a different decision")
    cut = policy.get("cutoffs_on_p_act_when") or {}
    at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    ensure_policy_table(conn)
    ensure_calibration_table(conn)
    conn.execute("INSERT OR REPLACE INTO decision_calibrations VALUES (?,?,?,?,?,?,?)",
                 (q.id, policy["backend"], policy["model_id"], float(policy["temperature"]),
                  policy.get("ece_cv"), policy.get("n_fit"), policy.get("fitted_at") or at))
    conn.execute("INSERT OR REPLACE INTO decision_policies VALUES (?,?,?,?,?,?,?,?,?,?)",
                 (q.id, policy["backend"], policy["model_id"], q_hash, policy["act_when"],
                  cut.get("act_at_or_above"), cut.get("skip_at_or_below"),
                  1 if policy.get("act_enabled") else 0, json.dumps(policy), at))
    conn.commit()
    return load_policy(conn, q.id, policy["backend"], policy["model_id"])


def zone_for(policy, probs):
    """Apply a stored policy to calibrated probabilities. act disabled -> those turns gather (add-only)."""
    p = (probs or {}).get(policy["act_when"])
    if p is None:
        return None
    if policy["act_at"] is not None and p >= policy["act_at"]:
        return "act" if policy["act_enabled"] else "gather"
    if policy["skip_at"] is not None and p <= policy["skip_at"]:
        return "skip"
    return "gather"


def import_calibration_json(conn, path, report_path=None, fitted_at=None):
    """Load eval/diagnosis/calibrate.py's calibration.json. Keys are
    "<question_type>|<backend>|<model_id>"; the stored ECE is the 2-fold CV
    estimate (never the in-sample one).

    With `report_path` (the same run's ac_dd1_report.json), the stored ECE is
    the WORST split's CV estimate (all / real / synthetic), so a question
    counts as calibrated only if real learner messages meet the bar too
    (operator decision 2026-10-16). Returns the number of rows written."""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    worst = {}
    if report_path:
        with open(report_path, encoding="utf-8") as fh:
            report = json.load(fh)["report"]
        for qtype, splits in report.items():
            eces = [v["ro_ece_cv"] for v in splits.values() if v.get("ro_ece_cv") is not None]
            if eces:
                worst[qtype] = max(eces)
    at = fitted_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(os.path.getmtime(path)))
    ensure_calibration_table(conn)
    n = 0
    for key, v in data.items():
        qtype, backend, mid = key.split("|", 2)
        ece = worst.get(qtype, v.get("ece_cv"))
        conn.execute("INSERT OR REPLACE INTO decision_calibrations VALUES (?,?,?,?,?,?,?)",
                     (qtype, backend, mid, float(v["temperature"]), ece, v.get("n"), at))
        n += 1
    conn.commit()
    return n


def temper(probs, temperature):
    """Temperature scaling over a {key: p} distribution (calibrate.py's fit)."""
    if temperature == 1.0:
        return dict(probs)
    logs = {k: math.log(max(p, 1e-9)) / temperature for k, p in probs.items()}
    m = max(logs.values())
    ex = {k: math.exp(v - m) for k, v in logs.items()}
    z = sum(ex.values())
    return {k: v / z for k, v in ex.items()}


# --- the entry point ---------------------------------------------------------

def _finish(q, probs, d):
    """Fill answer/confidence from a {key: p} distribution."""
    d.probabilities = probs
    if q.kind == "score":
        top = max(probs, key=probs.get)
        d.answer = sum(float(k) * p for k, p in probs.items())
        d.confidence = probs[top]
    else:
        top = max(probs, key=probs.get)
        d.answer = (top == "true") if q.kind == "noul" else top
        d.confidence = probs[top]


def inputs_hash(state_text, q):
    """Stable hashes for decision_log (I-DD1): what was asked over what."""
    h = lambda s: hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]
    return h(state_text), h(json.dumps([q.kind, q.text, _choice_options(q)], ensure_ascii=False))


def decide(state, questions, backend=BACKEND_READOUT, budget_s=BUDGET_S, conn=None,
           log: Optional[Callable[[dict], None]] = None, post=_http_post, get=_http_get,
           now=time.monotonic, slot_gate=None):
    """Answer `questions` (Question or dict) about `state`, sequentially, on
    the pinned slot, within `budget_s` in total (I-DD2). Never raises: a
    malformed question abstains with "invalid", an error with "unavailable",
    and questions left when the budget runs out with "budget".

    `conn` (sqlite3, optional) supplies calibrations. `log`, if given, receives
    one row per question including failures -- DD-1-5 points it at
    decision_log (I-DD1).

    `slot_gate` (a threading.Semaphore/Lock, optional) admits one request at a
    time to the pinned slot (ADR-DD2's semaphore response; DD-1-6 load check
    2026-10-16: without it, 8 concurrent requests interleave on the one slot,
    ALL miss the budget, and their abandoned calls keep the slot busy). Waiting
    for it counts against the budget; a request that never gets the slot
    abstains with "budget" without sending anything to llama-server."""
    deadline = Deadline(budget_s, now=now)
    state_text = render_state(state)
    mid = model_id(get=get, now=now)
    admitted = True
    if slot_gate is not None:
        try:
            admitted = slot_gate.acquire(timeout=deadline.timeout())
        except BudgetExceeded:
            admitted = False
    try:
        slot = pick_slot(get) if admitted and backend == BACKEND_READOUT else DECIDE_SLOT
        return _decide_admitted(state_text, questions, backend, conn, log, post, now, mid,
                                deadline, admitted, slot)
    finally:
        if slot_gate is not None and admitted:
            slot_gate.release()


def _decide_admitted(state_text, questions, backend, conn, log, post, now, mid, deadline, admitted,
                     slot):
    out = []
    for raw_q in questions:
        q = raw_q if isinstance(raw_q, Question) else question_from_dict(raw_q)
        d = Decision(id=q.id, kind=q.kind, backend=backend, model_id=mid)
        t0 = now()
        if validate_question(q):
            d.abstained, d.reason = True, "invalid"
        elif not admitted:
            d.abstained, d.reason = True, "budget"
        else:
            try:
                if backend == BACKEND_READOUT:
                    probs, d.mass, d.flip = readout(state_text, q, deadline, post=post, slot=slot)
                    if d.mass < MIN_OPTION_MASS:
                        d.abstained, d.reason = True, "off_option_mass"
                        d.probabilities = probs
                    else:
                        cal = load_calibration(conn, q.id, backend, mid)
                        if cal:
                            probs = temper(probs, cal["temperature"])
                            d.calibrated = cal["ece"] is not None and cal["ece"] <= CALIBRATED_MAX_ECE
                        _finish(q, probs, d)
                        if d.calibrated:
                            pol = load_policy(conn, q.id, backend, mid)
                            if pol and pol["question_hash"] == inputs_hash("", q)[1]:
                                d.zone = zone_for(pol, probs)
                elif backend == BACKEND_ENUM:
                    key = enum_answer(state_text, q, deadline, post=post)
                    if key is None:
                        d.abstained, d.reason = True, "unavailable"
                    else:
                        d.answer = (key == "true") if q.kind == "noul" else (
                            float(key) if q.kind == "score" else key)
                else:
                    d.abstained, d.reason = True, "invalid"
            except BudgetExceeded:
                d.abstained, d.reason = True, "budget"
            except Exception:  # noqa: BLE001 - I-DD2: unavailable, never an error
                d.abstained, d.reason = True, "unavailable"
        d.latency_ms = int((now() - t0) * 1000)
        out.append(d)
        if log is not None:
            s_hash, q_hash = inputs_hash(state_text, q)
            try:
                log({"question_id": q.id, "kind": q.kind, "state_hash": s_hash, "question_hash": q_hash,
                     "backend": backend, "model_id": mid, "answer": d.answer,
                     "probabilities": d.probabilities, "calibrated": d.calibrated,
                     "abstained": d.abstained, "reason": d.reason, "latency_ms": d.latency_ms})
            except Exception:  # noqa: BLE001 - logging never breaks a decision
                pass
    return out
