"""DD-3-5 (DD-BACKLOG.md): POST /diagnosis/interpret -- goclaw's H1 context
provider for the learner agent (decide.context_providers in goclaw.json5).

Body: {grounding: {conversationKey, scope, question, passages}, user_text}
Returns: {evidence_block, findings, parsed, has_state, latency_ms}

Never fails a chat turn: malformed input -> 400 (goclaw drops it), any
internal error -> an empty evidence block with 200. The episode store is used
when its table exists (DD-3-3); otherwise interpretation runs from the
recent-turns window alone.
"""
import logging

from flask import Blueprint, jsonify, request

import artifacts

from .episodes import EpisodeStore, delete_note_episode
from .interpret import interpret
from . import casefile, flags, interpreter

bp = Blueprint("diagnosis", __name__)
log = logging.getLogger(__name__)
_store = EpisodeStore(artifacts.connect)
artifacts.register_chat_clear_hook(delete_note_episode)


def _store_if_ready():
    try:
        conn = artifacts.connect()
        try:
            ok = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='diagnosis_episodes'"
                              ).fetchone() is not None
        finally:
            conn.close()
        return _store if ok else None
    except Exception:  # noqa: BLE001
        return None


@bp.post("/diagnosis/interpret")
def diagnosis_interpret():
    body = request.get_json(force=True, silent=True) or {}
    grounding = body.get("grounding")
    if not isinstance(grounding, dict) or not isinstance(grounding.get("question", ""), str):
        return jsonify(error="grounding object with a question is required"), 400
    try:
        return jsonify(interpret(grounding, str(body.get("user_text") or ""), store=_store_if_ready()))
    except Exception:  # noqa: BLE001 - a provider must never break a chat turn
        log.exception("diagnosis/interpret failed; returning no evidence")
        return jsonify(evidence_block="", findings=[], parsed=None, has_state=False, latency_ms=0)


@bp.post("/diagnosis/case/paste")
def diagnosis_case_paste():
    """The app posts the full text of a message it shortened, just before sending the turn (casefile.stage).
    Body: {conversationKey, sent, full}. Does nothing while DIAGNOSIS_CASE_FILE is off."""
    body = request.get_json(force=True, silent=True) or {}
    key, sent, full = (body.get(k) for k in ("conversationKey", "sent", "full"))
    if not all(isinstance(v, str) and v for v in (key, sent, full)):
        return jsonify(error="conversationKey, sent and full are required strings"), 400
    return jsonify(stored=bool(flags.case_file()) and casefile.stage(key, sent, full))


@bp.post("/diagnosis/interpreter")
def diagnosis_interpreter():
    """Interpreter A (LAB-GAP-PROGRAM.md 11.2): goclaw context provider, same body as
    /diagnosis/interpret. Empty block unless DIAGNOSIS_INTERPRETER is on, interpret_paste is
    promoted, and the learner's message carries a paste. Never fails a chat turn."""
    body = request.get_json(force=True, silent=True) or {}
    grounding = body.get("grounding")
    if not isinstance(grounding, dict) or not isinstance(grounding.get("question", ""), str):
        return jsonify(error="grounding object with a question is required"), 400
    try:
        import server  # the substrate's runner; aliased to __main__ under `python server.py`
        return jsonify(interpreter.provide(grounding, str(body.get("user_text") or ""),
                                           server.run_capability_inline))
    except Exception:  # noqa: BLE001 - a provider must never break a chat turn
        log.exception("diagnosis/interpreter failed; returning no evidence")
        return jsonify(evidence_block="", ran=False, latency_ms=0)
