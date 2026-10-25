"""Diagnosis vertical bootstrap (DD-3, DD-BACKLOG.md). Importing this package
wires the vertical's Flask blueprint (POST /diagnosis/interpret, goclaw's H1
context provider) into the substrate -- the same single-entry-point pattern as
capabilities.learning (ADR-28). The substrate never names anything inside it.
"""
from . import routes  # registers the Flask blueprint

__all__ = ["routes"]
