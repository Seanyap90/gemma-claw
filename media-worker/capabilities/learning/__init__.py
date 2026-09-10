"""Learning vertical bootstrap. Importing this package wires the vertical's
Flask blueprint and its DETERMINISTIC_FNS entry into the substrate — nothing
else in the vertical has module-scope side effects; without this bootstrap,
neither the substrate app nor the executor knows the vertical exists.

FLASHCARDS-BACKEND-SEPARATION.md Phase 3-A (ADR-28): a single entry point
the substrate imports once at startup. Deleting `capabilities/learning/`
produces an ImportError at that call site and nowhere deeper — the
extraction-readiness test spec §5 requires.
"""
from . import routes  # registers the Flask blueprint
from . import deterministic  # registers the provenance_for_cards fn

__all__ = ["routes", "deterministic"]
