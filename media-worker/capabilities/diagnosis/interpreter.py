"""POST /diagnosis/interpreter -- interpreter A (LAB-GAP-PROGRAM.md 11.2) as a goclaw
context provider for the learner agent.

On a turn where the learner pasted something (output, a file, an error), runs the
`interpret_paste` capability: Gemma reads ONLY the learner's message and the last 4
messages -- never course passages -- three times, votes the verdict, and drops any quote
that is not verbatim in the paste. The result becomes a facts block appended to the user
message (goclaw joins provider blocks in config order), described as the learner's
environment, outranking the passages.

Everything that decides behaviour is the tested replay setup (eval/replay/interpret.py,
run.py facts_block): the user message layout, the history window, the block wording.

Topic-free: the paste trigger is the diagnosis parser's own shape signals plus one
shell-level pattern (an exit/status code line), nothing about any tool or topic.

Gated by DIAGNOSIS_INTERPRETER (default off) AND by the capability being promoted: with
either off, every turn gets an empty block in microseconds.
"""
import re
import time

from . import fixes, flags
from .parse import parse

CAPABILITY = "interpret_paste"
HISTORY_MESSAGES = 4
HISTORY_MAX_CHARS = 1500
QUOTE_MAX_CHARS = 200

# A line reporting how a command ended -- shell-level, every CLI tool has it. It catches the
# prompt-less "command, then output" pastes the parser does not see as state (measured: the
# Day 26 exit-23 paste parses as no state, no artifact, no error).
EXIT_STATUS_RE = re.compile(
    r"\b(?:exit(?:ed)?(?: with)? (?:code|status)|returned non-zero(?: exit status)?)\s*:?\s*\d+", re.I)


def is_paste_turn(question):
    """True when the learner's latest message carries something they observed or wrote.
    Replay suites (day26, day32, day33, holdout; 40 turns): fires on all 18 turns the
    interpreter was tested on, plus 2 more real pastes, and on none of the 20 typed turns."""
    if not question or not question.strip():
        return False
    p = parse(question)
    return bool(p.has_state or p.has_artifact or p.errors or p.tracebacks
                or fixes.loose_error_lines(question) or EXIT_STATUS_RE.search(question))


def recent_history(grounding, user_text):
    """The last 4 messages, each capped at 1500 chars. From the app's 'Recent conversation:'
    prefix (library/folder/note-passages chat), exactly as the replay read it; from
    grounding.history when the app sends it instead (whole-source turns)."""
    hist = grounding.get("history")
    if isinstance(hist, list) and hist:
        parts = [f"{'User' if t.get('role') == 'user' else 'Assistant'}: {t.get('text') or ''}"
                 for t in hist if isinstance(t, dict)]
    elif user_text.startswith("Recent conversation:"):
        end = user_text.find("\n\n---\n\n")
        block = user_text[len("Recent conversation:\n\n"):end if end >= 0 else len(user_text)]
        parts = re.split(r"\n\n(?=(?:User|Assistant): )", block)
    else:
        return ""
    return "\n\n".join(p[:HISTORY_MAX_CHARS] for p in parts[-HISTORY_MESSAGES:])


def build_input(grounding, user_text):
    question = grounding.get("question") or ""
    hist = recent_history(grounding, user_text)
    message = ((f"Recent conversation (for context only):\n{hist}\n\n---\n\n" if hist else "")
               + f"Learner's latest message:\n{question}")
    return {"question": message, "paste": question}


def facts_block(out):
    """Quotes and the meanings the interpreter marks `proves` carry the learner-evidence precedence.
    Everything that is a judgment -- the verdict and its reason, `suggests` meanings, the checks it
    proposes -- goes under a separate heading without it (eval/runs/sim-day35-etcd, 2026-12-06): the
    voted reason "the pods might be in a different namespace" outranked a correct course diff in
    every sample, the same mechanism as d26 c16/c17 (a guess presented as the learner's facts)."""
    if not isinstance(out, dict) or "verdict" not in out:
        return ""
    obs = out.get("observations") or []
    fields = [f"\"{(o.get('quote') or '').strip()[:QUOTE_MAX_CHARS]}\"" for o in obs]
    proven = [f"{o.get('meaning', '')} (proves)" for o in obs if o.get("certainty") == "proves"]
    guessed = [f"{o.get('meaning', '')} ({o.get('certainty') or 'unsure'})" for o in obs
               if o.get("certainty") != "proves"]
    agreement = (out.get("_vote") or {}).get("agreement", "")
    guessed.append(f"Interpreter verdict: {out['verdict']} (agreement {agreement}). {out.get('reason', '')}".rstrip())
    guessed += [f"To check: {u.get('point', '')} Check with: {u.get('command_to_check', '')}"
                for u in (out.get("uncertain") or []) if isinstance(u, dict)]
    lines = (["Facts extracted from the learner's own output and files:"]
             + [f"- {f}" for f in (fields or ["(no verbatim observations)"])])
    if proven:
        lines += ["What these facts mean:"] + [f"- {m}" for m in proven]
    lines += ["Unverified readings from a small interpreter model (guesses, not facts; they do NOT "
              "outrank the passages -- where the course explains the symptom, prefer the course):"]
    lines += [f"- {g}" for g in guessed]
    return ("These describe the LEARNER'S environment and outrank the passages, which describe the "
            "instructor's.\n" + "\n".join(lines))


def provide(grounding, user_text, run_inline):
    """run_inline(name, input_data) -> (run_id, state, output): the substrate's synchronous
    capability runner, passed in so this vertical never imports the substrate's internals."""
    t0 = time.monotonic()
    result = {"evidence_block": "", "ran": False, "run_id": None, "state": None, "verdict": None}
    grounding = grounding or {}
    if flags.enabled(flags.INTERPRETER) and is_paste_turn(grounding.get("question") or ""):
        run_id, state, out = run_inline(CAPABILITY, build_input(grounding, user_text))
        result.update(ran=state != "not_active", run_id=run_id, state=state,
                      verdict=(out or {}).get("verdict") if isinstance(out, dict) else None,
                      evidence_block=facts_block(out) if state in ("succeeded", "degraded") else "")
    result["latency_ms"] = int((time.monotonic() - t0) * 1000)
    return result
