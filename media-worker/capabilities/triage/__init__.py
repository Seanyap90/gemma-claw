"""Triage vertical bootstrap (TR-1, TRIAGE-SPEC.md ADR-TR1). Importing this
package wires the vertical's Flask blueprint (/triage/*) into the substrate --
the same single-entry-point pattern as capabilities.learning and
capabilities.diagnosis (ADR-28). The substrate never names anything inside it.
"""
from . import routes  # registers the Flask blueprint
from . import deterministic  # registers the triage_draft_lint stage fn when the app is loaded

deterministic.register()

__all__ = ["routes", "deterministic"]
