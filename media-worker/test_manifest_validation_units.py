#!/usr/bin/env python3
"""C-1 (CR-BACKLOG.md; I-CR5, CR-SPEC §5.1): validate_manifest() unit tests
for the scope taxonomy and the render/retrieve ops C-3/C-6 add. Structural
only, no network/model inference -- but validate_manifest lives in server.py,
which (unlike test_registry_units.py's extractors/fetchers) does pull in the
full dependency set at import time, so this runs where server.py already
does (inside the media-worker image), not standalone.

Run directly: python3 /app/test_manifest_validation_units.py
"""
import unittest

import server


def _base_manifest(**overrides):
    doc = {
        "name": "test_capability",
        "version": 1,
        "status": "proposed",
        "input": {"type": "cko_source", "scope": "source"},
        "output": {"type": "note_markdown", "schema": "schemas/note_output.schema.json"},
        "worker_context": ["gemma"],
        "stages": [
            {
                "kind": "retrieve",
                "op": "digest",
                "output_as": "digest",
                "failure_policy": {"retry": 1, "on_exhaustion": "fail"},
            }
        ],
    }
    doc.update(overrides)
    return doc


class ScopeTaxonomyTests(unittest.TestCase):
    """I-CR5: the scope allowlist is fixed in code, not manifest-extensible."""

    def test_passage_set_scope_passes(self):
        doc = _base_manifest(input={"type": "x", "scope": "passage_set"})
        server.validate_manifest(doc)  # does not raise

    def test_answer_scope_passes(self):
        doc = _base_manifest(input={"type": "x", "scope": "answer"})
        server.validate_manifest(doc)  # does not raise

    def test_source_scope_still_passes(self):
        doc = _base_manifest(input={"type": "x", "scope": "source"})
        server.validate_manifest(doc)  # does not raise

    def test_corpus_scope_still_prohibited_with_own_reason(self):
        doc = _base_manifest(input={"type": "x", "scope": "corpus"})
        with self.assertRaises(server.ManifestError) as ctx:
            server.validate_manifest(doc)
        self.assertEqual(ctx.exception.reason, "scope_corpus_prohibited")

    def test_unknown_scope_rejected(self):
        doc = _base_manifest(input={"type": "x", "scope": "chat_turn"})
        with self.assertRaises(server.ManifestError) as ctx:
            server.validate_manifest(doc)
        self.assertEqual(ctx.exception.reason, "invalid_scope")


class RetrieveEachOpTests(unittest.TestCase):
    """C-6: the retrieve_each op's structural requirements."""

    def test_retrieve_each_requires_source(self):
        doc = _base_manifest(stages=[{
            "kind": "retrieve", "op": "retrieve_each",
            "failure_policy": {"retry": 0, "on_exhaustion": "degrade"},
        }])
        with self.assertRaises(server.ManifestError) as ctx:
            server.validate_manifest(doc)
        self.assertEqual(ctx.exception.reason, "missing_retrieve_source")

    def test_retrieve_each_with_source_passes(self):
        doc = _base_manifest(stages=[{
            "kind": "retrieve", "op": "retrieve_each", "source": "decomposed",
            "output_as": "sub_retrieved",
            "failure_policy": {"retry": 0, "on_exhaustion": "degrade"},
        }])
        server.validate_manifest(doc)  # does not raise


class RenderOpTests(unittest.TestCase):
    """C-3/C-6: format_passages and format_sub_retrieval join the render
    kind's fixed op vocabulary (RENDER_OPS)."""

    def test_format_passages_op_passes(self):
        doc = _base_manifest(stages=[{
            "kind": "render", "op": "format_passages", "source": "input",
            "output_as": "formatted",
            "failure_policy": {"retry": 0, "on_exhaustion": "fail"},
        }])
        server.validate_manifest(doc)  # does not raise

    def test_format_sub_retrieval_op_passes(self):
        doc = _base_manifest(stages=[{
            "kind": "render", "op": "format_sub_retrieval", "source": "sub_retrieved",
            "output_as": "formatted",
            "failure_policy": {"retry": 0, "on_exhaustion": "fail"},
        }])
        server.validate_manifest(doc)  # does not raise

    def test_unknown_render_op_rejected(self):
        doc = _base_manifest(stages=[{
            "kind": "render", "op": "not_a_real_op", "source": "input",
            "failure_policy": {"retry": 0, "on_exhaustion": "fail"},
        }])
        with self.assertRaises(server.ManifestError) as ctx:
            server.validate_manifest(doc)
        self.assertEqual(ctx.exception.reason, "invalid_render_op")


class SourceIdsOfTests(unittest.TestCase):
    """C-2: source_id derivation for non-source scopes."""

    def test_source_scope_returns_single_id(self):
        self.assertEqual(server._source_ids_of({"source_id": "abc"}), ["abc"])

    def test_passage_set_dedupes_preserving_order(self):
        input_data = {"passages": [
            {"source_id": "b", "text": "x"},
            {"source_id": "a", "text": "y"},
            {"source_id": "b", "text": "z"},
        ]}
        self.assertEqual(server._source_ids_of(input_data), ["b", "a"])

    def test_answer_scope_with_no_passages_returns_empty(self):
        self.assertEqual(server._source_ids_of({"answer_text": "x", "passages": []}), [])


if __name__ == "__main__":
    unittest.main()
