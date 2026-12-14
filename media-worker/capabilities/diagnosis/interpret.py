"""DD-3-5 (DD-BACKLOG.md): the attempt interpreter behind POST
/diagnosis/interpret -- goclaw's H1 context provider for the learner agent.

  interpret(grounding, user_text, store=None) -> {evidence_block, findings, parsed}

Input is what goclaw's decide stage sends: the structured `grounding`
(question = this turn's raw learner message; passages = the retrieved course
passages) and the raw user text, whose "Recent conversation:" prefix carries
the earlier turns. Only LEARNER text is parsed -- never the passages, which
contain the course's own example configs.

Returns an empty evidence block (goclaw then injects nothing, I-DD5) unless
the learner pasted something checkable. Pure CPU, no model, milliseconds.
"""
import re
import time
from types import SimpleNamespace

from . import casefile, checks, cli, fixes, flags
from .episodes import merge_case
from .parse import facts as case_facts, parse, summary

EVIDENCE_HEADER = (
    "Verified evidence from the learner's own attempt (computed by deterministic checks from what the "
    "learner pasted, not retrieved). You may cite and state it, even where the retrieved passages do "
    "not mention it.")
ASK_FOR_STATE = (
    "The learner has not shown any output from their own environment yet. If they say something did "
    "not work, ask them to paste the output of the commands that show the current configuration and "
    "status of the things involved, rather than guessing a cause.")
MAX_BLOCK_CHARS = 6000   # ~1,500 tokens (DD-SPEC: cap the block, budget the prompt)
MAX_LINE_CHARS = 700


def middle_out(text, limit, head=0.6):
    """Keep the head and tail of an over-long string (60/40), marking the cut."""
    if len(text) <= limit:
        return text
    h = int(limit * head)
    t = limit - h - 5
    return text[:h] + " [...] " + text[-t:]


PRECEDENCE_LINE = (
    "For this turn the verified evidence above outranks the retrieved passages. Start your answer with the "
    "computed fix as the cause. Use the passages only to explain the concept behind it. Do not offer other "
    "causes unless the evidence supports them."
)
# Same shape as a /v1/systemone decision, deterministic, so goclaw can pass it
# on without knowing what it means.
FIX_SIGNAL_DECISION = {"id": "computed_fix", "kind": "noul", "answer": True, "probabilities": None,
                       "confidence": None, "calibrated": False, "abstained": False, "reason": None,
                       "backend": "deterministic", "model_id": ""}


def earlier_user_turns(user_text):
    """The learner's previous messages from the R1 'Recent conversation:'
    prefix (noteChat.ts formatRecentHistory), oldest first."""
    if not user_text or not user_text.startswith("Recent conversation:"):
        return []
    body = user_text[len("Recent conversation:"):]
    end = body.find("\n\n---\n\n")
    if end >= 0:
        body = body[:end]
    turns, cur = [], None
    for line in body.split("\n"):
        if line.startswith("User: "):
            cur = [line[len("User: "):]]
            turns.append(cur)
        elif line.startswith("Assistant: "):
            cur = None
        elif cur is not None:
            cur.append(line)
    return ["\n".join(t).strip() for t in turns if "".join(t).strip()]


def _error_lines(parsed_list):
    out = []
    for p in parsed_list:
        out += p.errors
        out += [[ln for ln in tb.splitlines() if ln.strip()][-1].strip() for tb in p.tracebacks if tb.strip()]
    return out


# A name-shaped token in a finding's backticked quote: a path, dotted/hyphenated/underscored name,
# or anything carrying a digit or an inner capital -- not a plain English word.
_NAMEY_RE = re.compile(r"[\w./:-]{4,}")


def _namey(tok):
    return bool(re.search(r"[./_:-]|\d|[a-z][A-Z]", tok))


def _relevant(finding, text):
    """Does an earlier finding name something that appears in this turn's message?"""
    for quote in re.findall(r"`([^`]+)`", finding):
        for tok in _NAMEY_RE.findall(quote):
            tok = tok.strip(".:-")
            if len(tok) >= 4 and _namey(tok) and tok in text:
                return True
    return False


def earlier_findings(episode, now_p, question, now_texts):
    """'Earlier in this conversation' lines, limited to what still bears on this turn.
    No paste this turn (a follow-up question): the most recent paste turn's findings.
    A new paste this turn: earlier findings only when they name something in it -- otherwise
    the learner has moved on, and repeating an old error as 'verified evidence' makes the model
    treat it as a live blocker (kind upgrade lab: 'sed can't read kubernetes.list' was restated
    on every turn for eight turns)."""
    if not episode:
        return []
    if not flags.enabled(flags.EVIDENCE_RECENCY):   # DD-3 behaviour: the last two findings, always
        return [f for f in episode.findings()[-2:] if f not in now_texts]
    if pasted(now_p):
        cands = [f for f in episode.findings_of_last(2) if _relevant(f, question)]
    else:
        cands = episode.last_findings(2)
    return [f for f in cands if f not in now_texts][-2:]


def pasted(p):
    return bool(p.has_artifact or p.has_state or p.errors or p.tracebacks)


def _latest_only(p):
    """With EVIDENCE_RECENCY on, a new paste limits the episode's file to the previous paste turn."""
    return flags.enabled(flags.EVIDENCE_RECENCY) and pasted(p)


def _computed_fixes(question, now_p, earlier, episode, artifact_kv, observed_kv, observed_text):
    """DD-6-1 (flag DIAGNOSIS_COMPUTED_FIXES). The learner's files: this turn's,
    else the most recent earlier turn's, else the episode's recorded text
    (an older episode without text falls back to its kv pairs)."""
    artifacts = now_p.artifacts
    if not artifacts:
        for p in reversed(earlier):
            if p.artifacts:
                artifacts = p.artifacts
                break
    if not artifacts and episode:
        artifacts = [SimpleNamespace(**a) for a in episode.artifact_texts(latest_only=_latest_only(now_p))]
    errors = _error_lines([now_p] + list(reversed(earlier)))
    errors += [e for e in fixes.loose_error_lines(question) if e not in errors]
    return fixes.compute(artifacts, artifact_kv, observed_kv, observed_text, errors)


def interpret(grounding, user_text, store=None, now=None):
    t0 = time.monotonic()
    grounding = grounding or {}
    question = grounding.get("question") or ""
    passages = grounding.get("passages") or []
    key = grounding.get("conversationKey") or ""

    now_p = parse(question)
    history = grounding.get("history")
    earlier_texts = ([t.get("text") or "" for t in history if t.get("role") == "user"] if history
                     else earlier_user_turns(user_text))
    earlier = [parse(t) for t in earlier_texts]
    episode = store.load(key, now=now) if (store is not None and key) else None

    # Merged view: this turn's file wins; otherwise the most recent earlier
    # file (in the window, else the episode). Observed output accumulates.
    artifact_kv = now_p.artifact_kv()
    if not artifact_kv:
        for p in reversed(earlier):
            if p.artifact_kv():
                artifact_kv = p.artifact_kv()
                break
    if not artifact_kv and episode:
        artifact_kv = episode.artifact_kv(latest_only=_latest_only(now_p))
    observed_kv = list(now_p.observed_kv())
    observed_text = now_p.observed_text()
    for p in reversed(earlier):
        observed_kv += p.observed_kv()
        observed_text += "\n" + p.observed_text()
    if episode:
        observed_kv += episode.observed_kv()
        observed_text += "\n" + episode.observed_text()
    has_state = bool(observed_kv) or bool(observed_text.strip())

    findings = checks.run_all(now_p, artifact_kv, observed_kv, observed_text, has_state, passages)
    computed = flags.enabled(flags.COMPUTED_FIXES)
    if computed:
        findings += _computed_fixes(question, now_p, earlier, episode, artifact_kv, observed_kv, observed_text)
    if flags.enabled(flags.CLI_CHECKS):
        findings += cli.check(question, passages)

    lines = [f"- {middle_out(f['text'], MAX_LINE_CHARS)}" for f in findings]
    if now_p.has_artifact and not has_state:
        lines.append(f"- {ASK_FOR_STATE}")
    for prior in earlier_findings(episode, now_p, question, {f["text"] for f in findings}):
        lines.append(f"- Earlier in this conversation: {middle_out(prior, MAX_LINE_CHARS)}")

    block = ""
    if lines:
        block = EVIDENCE_HEADER + "\n" + "\n".join(lines)
        if len(block) > MAX_BLOCK_CHARS:
            block = middle_out(block, MAX_BLOCK_CHARS)

    # A "fresh" fix answers what the learner pasted THIS turn: a fix carried
    # over from earlier turns must not steer a later, unrelated question. Only
    # a corroborated fix is elevated; one inferred from the file alone stays a
    # plain evidence line.
    fresh_fix = (now_p.has_artifact or now_p.has_state) and any(fixes.corroborated(f) for f in findings)
    if fresh_fix and flags.enabled(flags.EVIDENCE_PRECEDENCE):  # after the clamp: must survive it
        block += "\n\n" + PRECEDENCE_LINE

    # Case file (flag DIAGNOSIS_CASE_FILE): rewritten whole each turn from every paste so far and put last, so
    # it is what the model reads just before answering. This turn's facts come from the full paste when the app
    # had to shorten the message.
    case = None
    if flags.case_file():
        case = case_facts((casefile.take(key, question, now=now) if key else None) or question)
        prior = episode.data.get("case", {}) if episode else {}
        merged = merge_case(prior, case, prior.get("turns", 0) + 1)["facts"]
        parts = flags.case_file()
        case_block = casefile.render(merged, question, rules="rules" in parts, holds="holds" in parts)
        if case_block:
            block = (block + "\n\n" if block else "") + case_block

    recency = flags.enabled(flags.EVIDENCE_RECENCY)
    if store is not None and key and (now_p.has_artifact or now_p.has_state or recency or case is not None):
        # With EVIDENCE_RECENCY every turn is recorded -- a turn with nothing pasted as an empty
        # marker -- so "the previous turn" is the previous turn, and an unrecorded paste (a success
        # log with no error or table) still separates an old file from the next paste.
        store.record(key, now_p, findings if pasted(now_p) or not recency else [], now=now,
                     keep_artifact_text=computed, case_facts=case)

    result = {
        "evidence_block": block,
        "findings": findings,
        "parsed": summary(now_p),
        "has_state": has_state,
        "latency_ms": int((time.monotonic() - t0) * 1000),
    }
    if fresh_fix and flags.enabled(flags.FIX_SIGNAL):
        result["decisions"] = [dict(FIX_SIGNAL_DECISION, latency_ms=result["latency_ms"])]
    return result
