#!/usr/bin/env python3
"""ADR-28 substrate boundary guard: substrate code has zero references to the
learning vertical (card / flashcard / fsrs). Encodes decoupling invariant #1
(`DECOUPLING-IMPLEMENTATION.md`) extended to the flashcards vertical, so a
regression is caught by CI rather than review
(`FLASHCARDS-BACKEND-SEPARATION.md` Phase 0-1).

Scope of "substrate" for this guard:
- `locator.py` (whole file: a genuine substrate module, no vertical work).
- `server.py :: index_source` (indexing / retrieval bootstrap).
- `server.py :: ingest` (the `POST /ingest` handler).
- `server.py :: retrieve_endpoint` (the `POST /retrieve` handler).
- `server.py :: digest_endpoint` (the `POST /digest` handler).
- `server.py :: _execute_capability` (the capability executor).
- `server.py :: _run_stage_deterministic` (the DETERMINISTIC_FNS invoker;
   post-Phase-3-A it no longer names the vertical).
- `server.py :: register_deterministic_fn` (substrate registration API for
   deterministic stages).

The card CRUD routes formerly at `server.py:4649-4675` moved to
`capabilities/learning/routes.py` in Phase 3-A; a separate check below
asserts they cannot regress back into server.py.

Explicitly out of scope, and why:
- `artifacts.py`: colocation is explicit per ADR-28. The `cards` table is a
  per-vertical table in the shared store; substrate *logic* never reads it.
- `capabilities/**`: vertical territory by construction.
- `server.py :: DETERMINISTIC_FNS` dict itself: post-Phase-3-A it is populated
  by `register_deterministic_fn` calls that happen in the vertical's
  bootstrap; substrate ships an empty dict.

Run directly: `python3 /app/test_substrate_boundary_units.py`.
"""
import ast
import re
import unittest
from pathlib import Path

REPO = Path(__file__).parent
FORBIDDEN = re.compile(r"\b(cards?|flashcards?|fsrs)\b", re.IGNORECASE)

SUBSTRATE_FUNCTIONS_IN_SERVER_PY = frozenset({
    "index_source",
    "ingest",
    "retrieve_endpoint",
    "digest_endpoint",
    "_execute_capability",
    "_run_stage_deterministic",
    "register_deterministic_fn",
})

# Card CRUD routes moved to capabilities/learning/routes.py in Phase 3-A;
# any regression that puts them back in server.py is caught here.
FORBIDDEN_ROUTE_DEFS_IN_SERVER_PY = (
    "/artifacts/notes/<note_id>/cards",
    "/artifacts/cards/<card_id>",
)


def _substrate_function_bodies(path: Path, names: frozenset) -> dict:
    source = path.read_text()
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    bodies = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names:
            bodies[node.name] = "".join(lines[node.lineno - 1: node.end_lineno])
    return bodies


class SubstrateBoundaryTests(unittest.TestCase):

    def test_locator_has_no_vertical_reference(self):
        hits = [
            line
            for line in (REPO / "locator.py").read_text().splitlines()
            if FORBIDDEN.search(line)
        ]
        self.assertFalse(hits, f"locator.py names the learning vertical: {hits!r}")

    def test_substrate_functions_in_server_have_no_vertical_reference(self):
        bodies = _substrate_function_bodies(
            REPO / "server.py", SUBSTRATE_FUNCTIONS_IN_SERVER_PY
        )
        missing = SUBSTRATE_FUNCTIONS_IN_SERVER_PY - bodies.keys()
        self.assertFalse(missing, f"expected substrate functions not found: {missing}")
        for name, body in bodies.items():
            hits = [line for line in body.splitlines() if FORBIDDEN.search(line)]
            self.assertFalse(
                hits,
                f"server.py::{name} names the learning vertical: {hits!r}",
            )

    def test_card_routes_no_longer_defined_in_server(self):
        text = (REPO / "server.py").read_text()
        offenders = [route for route in FORBIDDEN_ROUTE_DEFS_IN_SERVER_PY if route in text]
        # Phase 3-A moved these routes to capabilities/learning/routes.py; if
        # they reappear in server.py, the vertical/substrate seam has
        # regressed. Comment strings mentioning the moved routes are also
        # captured -- deliberate: substrate code should not name them at all.
        self.assertFalse(
            offenders,
            f"card CRUD routes reappeared in server.py: {offenders!r}",
        )


if __name__ == "__main__":
    unittest.main()
