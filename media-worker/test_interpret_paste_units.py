"""interpret_paste (interpreter A, LAB-GAP-PROGRAM.md 11.2): the generic executor additions
(seeded samples + vote, sampler overrides, deterministic args, verbatim_quotes, inline runs)
and the /diagnosis/interpreter context provider."""
import json
import os
import unittest
from unittest import mock

os.environ.setdefault("ARTIFACTS_DB", "/tmp/interpret-paste-test-artifacts.db")
import server  # noqa: E402
from capabilities.diagnosis import interpreter  # noqa: E402

EXIT23 = ("kubectl exec -it backend -- curl -m 3 telnet://db:3306\n"
          "Warning: Binary output can mess up your terminal. Use \"--output -\" to tell curl to output it "
          "to your terminal anyway, or consider \"--output <FILE>\" to save to a file.\n"
          "command terminated with exit code 23")


class Manifest(unittest.TestCase):
    def test_interpret_paste_validates_and_matches_the_replay(self):
        m = server.load_manifest("interpret_paste")
        self.assertEqual((m["input"]["scope"], m["status"]), ("knowledge", "proposed"))
        llm, det = m["stages"]
        # the replay's interpreter settings (eval/replay/interpret.py)
        self.assertEqual((llm["samples"], llm["seed"], llm["temperature"], llm["max_tokens"]), (3, 11, 0.7, 3000))
        self.assertEqual((llm["dry_multiplier"], llm["repeat_penalty"]), (0.0, 1.0))
        self.assertEqual((llm["vote_on"], llm["vote_min"], llm["vote_fallback"]), ("verdict", 2, "unknown"))
        self.assertEqual(det["fn"], "verbatim_quotes")
        self.assertLessEqual(llm["timeout_sec"], m["wall_clock_sec"])
        system, user = server._load_prompt(llm["prompt_ref"])
        self.assertIn("You are not given course material, on purpose.", system)
        self.assertEqual(user, "{{input.question}}")
        schema = server._load_schema(llm["schema_ref"])
        self.assertEqual(schema["properties"]["verdict"]["enum"], ["works", "fails", "partly", "unknown"])
        # reasoning fields before the verdict (answer-before-reason hurts, 9.3)
        keys = list(schema["properties"])
        self.assertLess(keys.index("furthest_point"), keys.index("verdict"))

    def _doc(self, **llm):
        return {"name": "t", "version": 1, "status": "proposed",
                "input": {"type": "knowledge", "scope": "knowledge"},
                "output": {"type": "x", "schema": "schemas/interpret_paste.schema.json"},
                "worker_context": ["gemma"],
                "stages": [dict({"kind": "llm", "prompt_ref": "prompts/interpret_paste.md",
                                 "failure_policy": {"retry": 0, "on_exhaustion": "degrade"}}, **llm)]}

    def test_samples_need_vote_on(self):
        with self.assertRaises(server.ManifestError) as e:
            server.validate_manifest(self._doc(samples=3))
        self.assertEqual(e.exception.reason, "missing_vote_on")
        server.validate_manifest(self._doc(samples=3, vote_on="verdict"))
        server.validate_manifest(self._doc(samples=1))

    def test_bad_values_rejected(self):
        for bad, reason in (({"samples": 0, "vote_on": "v"}, "invalid_samples"),
                            ({"seed": -1}, "invalid_seed"),
                            ({"dry_multiplier": "0"}, "invalid_dry_multiplier"),
                            ({"vote_fallback": 3}, "invalid_vote_fallback")):
            with self.assertRaises(server.ManifestError) as e:
                server.validate_manifest(self._doc(**bad))
            self.assertEqual(e.exception.reason, reason)

    def test_deterministic_args_must_be_an_object(self):
        doc = self._doc()
        doc["stages"].append({"kind": "deterministic", "fn": "verbatim_quotes", "args": ["x"],
                              "failure_policy": {"retry": 0, "on_exhaustion": "degrade"}})
        with self.assertRaises(server.ManifestError) as e:
            server.validate_manifest(doc)
        self.assertEqual(e.exception.reason, "invalid_deterministic_args")


class Vote(unittest.TestCase):
    def s(self, v, tag):
        return {"verdict": v, "reason": tag, "observations": []}

    def test_majority_wins_and_output_comes_from_its_first_sample(self):
        out = server.vote_samples([self.s("fails", "a"), self.s("works", "b"), self.s("works", "c")],
                                  "verdict", 2, "unknown")
        self.assertEqual((out["verdict"], out["reason"]), ("works", "b"))
        self.assertEqual(out["_vote"]["agreement"], "2/3")
        self.assertEqual(len(out["_samples"]), 3)

    def test_no_majority_falls_back(self):
        out = server.vote_samples([self.s("fails", "a"), self.s("works", "b"), self.s("partly", "c")],
                                  "verdict", 2, "unknown")
        self.assertEqual((out["verdict"], out["reason"], out["_vote"]["agreed"]), ("unknown", "a", False))

    def test_too_few_samples_keep_the_top_value(self):
        out = server.vote_samples([self.s("fails", "a"), self.s("works", "b")], "verdict", 2, "unknown")
        self.assertEqual(out["verdict"], "fails")


class VerbatimQuotes(unittest.TestCase):
    def test_drops_quotes_not_in_the_paste(self):
        ctx = {"input": {"paste": "100    73    0    73\nCommand  Terminated with exit code 28"},
               "interp": {"verdict": "works", "observations": [
                   {"quote": "100 73 0 73", "meaning": "m1", "certainty": "proves"},          # whitespace differs
                   {"quote": "command terminated with exit code 28", "meaning": "m2", "certainty": "proves"},
                   {"quote": "Connection refused", "meaning": "invented", "certainty": "proves"},
                   {"quote": "  ", "meaning": "empty", "certainty": "suggests"}]}}
        out = server.verbatim_quotes(ctx, None, {"source": "interp", "against": ["input.paste"],
                                                 "lists": ["observations"], "field": "quote"})
        self.assertEqual([o["meaning"] for o in out["observations"]], ["m1", "m2"])
        self.assertEqual(out["_quotes_dropped"], 2)
        self.assertEqual(out["verdict"], "works")
        self.assertEqual(len(ctx["interp"]["observations"]), 4)  # never mutates its input

    def test_against_falls_back_to_the_next_ref(self):
        ctx = {"input": {"question": "abc def"}, "i": {"observations": [{"quote": "abc"}]}}
        out = server.verbatim_quotes(ctx, None, {"source": "i", "against": ["input.paste", "input.question"],
                                                 "lists": ["observations"]})
        self.assertEqual(len(out["observations"]), 1)

    def test_degraded_source_passes_none(self):
        self.assertIsNone(server.verbatim_quotes({"i": None}, None, {"source": "i", "lists": []}))

    def test_registered(self):
        self.assertIs(server.DETERMINISTIC_FNS["verbatim_quotes"], server.verbatim_quotes)


class LlmStage(unittest.TestCase):
    def test_request_unchanged_without_seed_or_sampler(self):
        resp = mock.Mock()
        resp.json.return_value = {"choices": [{"message": {"content": "{}"}}]}
        with mock.patch.object(server.requests, "post", return_value=resp) as post:
            server.call_text_llm("s", "u", "n", {"type": "object"})
        body = post.call_args.kwargs["json"]
        self.assertNotIn("seed", body)
        self.assertNotIn("dry_multiplier", body)

    def test_seed_and_sampler_reach_the_request(self):
        resp = mock.Mock()
        resp.json.return_value = {"choices": [{"message": {"content": "{}"}}]}
        with mock.patch.object(server.requests, "post", return_value=resp) as post:
            server.call_text_llm("s", "u", "n", {"type": "object"}, seed=12,
                                 sampler={"dry_multiplier": 0.0, "repeat_penalty": 1.0})
        body = post.call_args.kwargs["json"]
        self.assertEqual((body["seed"], body["dry_multiplier"], body["repeat_penalty"]), (12, 0.0, 1.0))

    def test_samples_use_consecutive_seeds_and_vote(self):
        m = server.load_manifest("interpret_paste")
        verdicts = iter(["fails", "works", "works"])
        calls = []

        def fake(**kw):
            calls.append(kw)
            return {"verdict": next(verdicts), "observations": [], "reason": "r", "uncertain": []}

        with mock.patch.object(server, "call_text_llm", side_effect=fake):
            out = server._run_stage_llm(m["stages"][0], {"input": {"question": "q"}}, m, {"question": "q"}, "r")
        self.assertEqual([c["seed"] for c in calls], [11, 12, 13])
        self.assertEqual(calls[0]["sampler"], {"dry_multiplier": 0.0, "repeat_penalty": 1.0})
        self.assertEqual((calls[0]["temperature"], calls[0]["max_tokens"], calls[0]["timeout"]), (0.7, 3000, 60))
        self.assertEqual(calls[0]["user"], "q")
        self.assertEqual(out["verdict"], "works")

    def test_failed_samples_are_skipped_all_failed_is_none(self):
        m = server.load_manifest("interpret_paste")
        with mock.patch.object(server, "call_text_llm", return_value=None):
            self.assertIsNone(server._run_stage_llm(m["stages"][0], {"input": {"question": "q"}}, m, {}, "r"))


class InlineRun(unittest.TestCase):
    def test_not_active_does_not_run(self):
        with mock.patch.object(server, "effective_status", return_value="proposed"), \
                mock.patch.object(server, "_execute_capability") as ex:
            self.assertEqual(server.run_capability_inline("interpret_paste", {"question": "q"}),
                             (None, "not_active", None))
        ex.assert_not_called()

    def test_unknown_capability_does_not_run(self):
        self.assertEqual(server.run_capability_inline("no_such_cap", {})[1], "not_active")

    def test_inline_run_skips_the_ingest_lock(self):
        out = {"verdict": "works", "observations": [], "reason": "r", "uncertain": []}
        with mock.patch.object(server, "effective_status", return_value="active"), \
                mock.patch.object(server, "_acquire_ingest_lock_bounded", side_effect=AssertionError("lock")), \
                mock.patch.object(server, "call_text_llm", return_value=out):
            run_id, state, output = server.run_capability_inline(
                "interpret_paste", {"question": "q", "paste": "q"})
        self.assertEqual(state, "succeeded")
        self.assertEqual(output["verdict"], "works")
        self.assertEqual(server.artifacts.get_run(run_id)["state"], "succeeded")


class Provider(unittest.TestCase):
    def test_paste_trigger(self):
        self.assertTrue(interpreter.is_paste_turn(EXIT23))
        self.assertTrue(interpreter.is_paste_turn("NAME   READY   STATUS\nweb-1   0/1     CrashLoopBackOff"))
        self.assertTrue(interpreter.is_paste_turn("the build returned non-zero exit status 2"))
        for typed in ("how do I expose a deployment on a nodeport?", "", "what is the default range, 30000-32767?"):
            self.assertFalse(interpreter.is_paste_turn(typed), typed)

    def test_input_matches_the_replay_layout(self):
        user_text = ("Recent conversation:\n\nUser: first\n\nAssistant: a1\n\nUser: second\n\n"
                     "Assistant: a2\n\nUser: third\n\n---\n\nThe following passages...")
        inp = interpreter.build_input({"question": EXIT23}, user_text)
        self.assertEqual(inp["paste"], EXIT23)
        self.assertEqual(inp["question"],
                         "Recent conversation (for context only):\nAssistant: a1\n\nUser: second\n\n"
                         "Assistant: a2\n\nUser: third\n\n---\n\nLearner's latest message:\n" + EXIT23)
        self.assertEqual(interpreter.build_input({"question": "q"}, "no history")["question"],
                         "Learner's latest message:\nq")

    def test_history_from_grounding_when_sent(self):
        g = {"question": "q", "history": [{"role": "user", "text": "u1"}, {"role": "assistant", "text": "x" * 2000}]}
        hist = interpreter.recent_history(g, "")
        self.assertTrue(hist.startswith("User: u1\n\nAssistant: x"))
        self.assertEqual(len(hist.split("\n\n")[1]), 1500)

    def test_facts_block_wording(self):
        out = {"verdict": "works", "reason": "73 bytes arrived.", "_vote": {"agreement": "3/3"},
               "observations": [{"quote": " 100 73 ", "meaning": "73 bytes received", "certainty": "proves"},
                                {"quote": "timed out", "meaning": "maybe blocked", "certainty": "suggests"}],
               "uncertain": [{"point": "Is the db up?", "command_to_check": "nc -zv db 3306"}]}
        self.assertEqual(interpreter.facts_block(out),
                         "These describe the LEARNER'S environment and outrank the passages, which describe the "
                         "instructor's.\n"
                         "Facts extracted from the learner's own output and files:\n"
                         "- \"100 73\"\n"
                         "- \"timed out\"\n"
                         "What these facts mean:\n"
                         "- 73 bytes received (proves)\n"
                         "Unverified readings from a small interpreter model (guesses, not facts; they do NOT "
                         "outrank the passages -- where the course explains the symptom, prefer the course):\n"
                         "- maybe blocked (suggests)\n"
                         "- Interpreter verdict: works (agreement 3/3). 73 bytes arrived.\n"
                         "- To check: Is the db up? Check with: nc -zv db 3306")
        self.assertIn("- (no verbatim observations)", interpreter.facts_block(dict(out, observations=[])))
        self.assertNotIn("What these facts mean", interpreter.facts_block(dict(out, observations=[])))
        self.assertEqual(interpreter.facts_block(None), "")

    def test_flag_off_never_runs(self):
        run = mock.Mock()
        with mock.patch.dict(os.environ, {"DIAGNOSIS_INTERPRETER": ""}):
            r = interpreter.provide({"question": EXIT23}, "", run)
        run.assert_not_called()
        self.assertEqual((r["evidence_block"], r["ran"]), ("", False))

    def test_flag_on_typed_turn_never_runs(self):
        run = mock.Mock()
        with mock.patch.dict(os.environ, {"DIAGNOSIS_INTERPRETER": "1"}):
            interpreter.provide({"question": "how do I create a service?"}, "", run)
        run.assert_not_called()

    def test_flag_on_paste_turn_runs_and_renders(self):
        out = {"verdict": "fails", "reason": "r", "observations": [], "uncertain": [], "_vote": {"agreement": "2/3"}}
        run = mock.Mock(return_value=("rid", "succeeded", out))
        with mock.patch.dict(os.environ, {"DIAGNOSIS_INTERPRETER": "1"}):
            r = interpreter.provide({"question": EXIT23}, "", run)
        self.assertEqual(run.call_args.args[0], "interpret_paste")
        self.assertEqual(run.call_args.args[1]["paste"], EXIT23)
        self.assertEqual((r["ran"], r["verdict"], r["run_id"]), (True, "fails", "rid"))
        self.assertIn("Interpreter verdict: fails (agreement 2/3).", r["evidence_block"])

    def test_not_promoted_gives_no_block(self):
        run = mock.Mock(return_value=(None, "not_active", None))
        with mock.patch.dict(os.environ, {"DIAGNOSIS_INTERPRETER": "1"}):
            r = interpreter.provide({"question": EXIT23}, "", run)
        self.assertEqual((r["evidence_block"], r["ran"]), ("", False))

    def test_route(self):
        client = server.app.test_client()
        h = {"X-API-Key": server.API_KEY}
        self.assertEqual(client.post("/diagnosis/interpreter", json={}, headers=h).status_code, 400)
        with mock.patch.dict(os.environ, {"DIAGNOSIS_INTERPRETER": ""}):
            r = client.post("/diagnosis/interpreter", json={"grounding": {"question": EXIT23}, "user_text": EXIT23},
                            headers=h)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["evidence_block"], "")


if __name__ == "__main__":
    unittest.main()
