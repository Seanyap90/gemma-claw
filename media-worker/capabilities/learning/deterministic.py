"""The `provenance_for_cards` deterministic stage for the flashcards
capability. Extracted from server.py under FLASHCARDS-BACKEND-SEPARATION.md
Phase 3-A (ADR-28) — the DETERMINISTIC_FNS whitelist is substrate; its
vertical-specific entries live in the vertical.

Registered at import time via `server.register_deterministic_fn`. The
substrate does not name this function; deleting `capabilities/learning/`
removes the entry cleanly (and any manifest still naming
`provenance_for_cards` fails at manifest validation with a clear
"unregistered deterministic fn" error, ADR-27's whitelist contract intact).
"""
import server


def provenance_for_cards(context, source_id):
    """P5-5's deterministic stage: annotate a cards stage's output with
    provenance triples resolved against the digest stage's raw chunks. Back
    checked before front, matching provenance.ts's own ordering rationale
    (an answer is more often a directly quotable phrase than the question).
    """
    digest = context.get("digest") or {}
    chunks = digest.get("chunks") or []
    cards_out = context.get("cards") or {}
    cards = cards_out.get("cards") or []
    annotated = []
    for c in cards:
        prov = server._prov_for(
            source_id, [c.get("back", ""), c.get("front", "")], chunks
        )
        annotated.append({**c, **prov})
    return {"cards": annotated}


server.register_deterministic_fn("provenance_for_cards", provenance_for_cards)
