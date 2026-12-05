"""VT-X1 fixes (2026-11-22): claim_verify v2 (no answer echo; deterministic attach_answer_text)
and general_reference v2 (larger token/time budget)."""
import json, os, unittest
os.environ.setdefault("ARTIFACTS_DB", "/tmp/vtx1-test-artifacts.db")
import server


class AttachAnswerText(unittest.TestCase):
    def test_attaches_input_answer_first(self):
        ctx = {"input": {"answer_text": "The answer."}, "claims": {"claims": [{"text": "x", "classification": "grounded", "evidence": "e"}], "warnings": []}}
        out = server.attach_answer_text(ctx, None)
        self.assertEqual(list(out)[0], "answer")
        self.assertEqual(out["answer"], "The answer.")
        self.assertEqual(out["claims"][0]["text"], "x")
        self.assertEqual(out["warnings"], [])

    def test_degraded_claims_stage_passes_none_through(self):
        self.assertIsNone(server.attach_answer_text({"input": {"answer_text": "a"}, "claims": None}, None))
        self.assertIsNone(server.attach_answer_text({"input": {"answer_text": "a"}}, None))

    def test_registered(self):
        self.assertIs(server.DETERMINISTIC_FNS["attach_answer_text"], server.attach_answer_text)


class Manifests(unittest.TestCase):
    def test_claim_verify_v2(self):
        m = server.load_manifest("claim_verify")
        self.assertEqual(m["version"], 2)
        kinds = [s["kind"] for s in m["stages"]]
        self.assertEqual(kinds, ["render", "llm", "deterministic"])
        llm = m["stages"][1]
        schema = server._load_schema(llm["schema_ref"])
        self.assertNotIn("answer", schema["properties"])
        self.assertEqual(set(schema["required"]), {"claims", "warnings"})
        final = server._load_schema(m["output"]["schema"])
        self.assertIn("answer", final["required"])          # learner-facing shape unchanged
        system, _user = server._load_prompt(llm["prompt_ref"])
        self.assertNotIn('unchanged in "answer"', system)

    def test_general_reference_v2_budget_fits_two_attempts(self):
        m = server.load_manifest("general_reference")
        self.assertEqual(m["version"], 2)
        st = m["stages"][0]
        self.assertEqual(st["max_tokens"], 2500)
        self.assertGreaterEqual(st["timeout_sec"], 150)
        self.assertGreaterEqual(m["wall_clock_sec"], st["timeout_sec"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
