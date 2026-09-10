"""Card CRUD routes for the learning vertical, extracted from server.py under
FLASHCARDS-BACKEND-SEPARATION.md Phase 3-A (ADR-28).

The `cards` SQLite table itself stays in artifacts.py (ADR-28: colocation is
accepted; the artifacts store is the shared substrate database). What moves
is the HTTP surface — the four routes below — into a Flask blueprint the
substrate imports at startup but does not import *by name* from any of its
own modules. The Phase 0 substrate boundary test enforces the one-directional
dependency.
"""
from flask import Blueprint, jsonify, request

import artifacts

bp = Blueprint("learning_cards", __name__)


@bp.get("/artifacts/notes/<note_id>/cards")
def artifacts_cards_for_note(note_id):
    return jsonify(cards=artifacts.cards_for_note(note_id))


@bp.get("/artifacts/cards/<card_id>")
def artifacts_get_card(card_id):
    card = artifacts.get_card(card_id)
    if card is None:
        return jsonify(error="card not found"), 404
    return jsonify(card)


@bp.put("/artifacts/cards/<card_id>")
def artifacts_put_card(card_id):
    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify(error="expected a JSON card body"), 400
    if payload.get("id") != card_id:
        return jsonify(error="body id must match the URL"), 400
    return jsonify(artifacts.put_card(payload))


@bp.delete("/artifacts/cards/<card_id>")
def artifacts_delete_card(card_id):
    artifacts.delete_card(card_id)
    return jsonify(status="ok")
