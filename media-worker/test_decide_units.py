#!/usr/bin/env python3
"""Unit tests for media-worker/decide.py (DD-1-1..DD-1-4, DD-BACKLOG.md).

decide.py is stdlib-only, so this runs on the host as well as in the container:
    python3 media-worker/test_decide_units.py
    docker exec media-worker python3 /app/test_decide_units.py

llama-server is stubbed. The stub reads the option lines ("A) ...") back out of
the rendered prompt and answers by option TEXT, so a test can tell whether
decide() mapped labels back to keys correctly after reversing the order.
"""
import json
import math
import re
import sqlite3
import tempfile
import unittest

import decide


class StubLlama:
    """`dist` maps option text -> probability. `space_split` puts half of each
    label's mass on the leading-space token variant (" A"). `junk` is extra
    mass on a non-label token."""

    def __init__(self, dist, space_split=False, junk=0.0, fail=False, model_path="/models/m.gguf"):
        self.dist, self.space_split, self.junk, self.fail = dist, space_split, junk, fail
        self.model_path = model_path
        self.calls = []

    def post(self, url, body, timeout):
        self.calls.append((url.rsplit("/", 1)[-1], body, timeout))
        if self.fail:
            raise OSError("connection refused")
        if url.endswith("/apply-template"):
            return {"prompt": body["messages"][-1]["content"]}
        if url.endswith("/completion"):
            opts = re.findall(r"^([A-T])\) (.*)$", body["prompt"], re.M)
            top = []
            for label, text in opts:
                p = self.dist.get(text, 0.0) * (1 - self.junk)
                if p <= 0:
                    continue
                if self.space_split:
                    top += [{"token": label, "logprob": math.log(p / 2)},
                            {"token": " " + label, "logprob": math.log(p / 2)}]
                else:
                    top.append({"token": label, "logprob": math.log(p)})
            if self.junk:
                top.append({"token": "The", "logprob": math.log(self.junk)})
            return {"completion_probabilities": [{"top_logprobs": top}]}
        raise AssertionError(url)

    busy_slots = ()

    def get(self, url, timeout):
        if self.fail:
            raise OSError("connection refused")
        if url.endswith("/slots"):
            return [{"id": i, "is_processing": i in self.busy_slots} for i in range(4)]
        return {"model_path": self.model_path}


def run(stub, questions, **kw):
    decide._model_cache.update(id=None, at=0.0)
    return decide.decide("Learner message:\nhello", questions, post=stub.post, get=stub.get, **kw)


CHOICE = {"id": "intent", "kind": "choice", "text": "What is the learner doing?",
          "options": [{"key": "concept", "text": "asking what something means"},
                      {"key": "diagnose", "text": "reporting a failure"},
                      {"key": "other", "text": "something else"}]}


class ReadoutTests(unittest.TestCase):
    def test_choice_maps_labels_back_to_keys_in_both_orders(self):
        stub = StubLlama({"asking what something means": 0.1, "reporting a failure": 0.85,
                          "something else": 0.05})
        [d] = run(stub, [CHOICE])
        self.assertEqual(d.answer, "diagnose")
        self.assertAlmostEqual(d.probabilities["diagnose"], 0.85, places=6)
        self.assertFalse(d.abstained)
        self.assertFalse(d.flip)
        self.assertEqual(d.model_id, "m.gguf")
        # forward + reversed: 2 x (apply-template, completion)
        self.assertEqual([c[0] for c in stub.calls],
                         ["apply-template", "completion", "apply-template", "completion"])
        p1, p2 = stub.calls[1][1]["prompt"], stub.calls[3][1]["prompt"]
        self.assertIn("A) asking what something means", p1)
        self.assertIn("A) something else", p2)

    def test_completion_request_is_unpinned_cached_one_token_by_default(self):
        stub = StubLlama({"asking what something means": 1.0})
        self.assertEqual(decide.DECIDE_SLOT, -1)
        run(stub, [CHOICE])
        body = stub.calls[1][1]
        self.assertEqual((body["n_predict"], body["n_probs"], body["temperature"]), (1, 20, 0))
        self.assertTrue(body["cache_prompt"])
        self.assertNotIn("id_slot", body)

    def test_pinned_slot_when_configured(self):
        stub = StubLlama({"asking what something means": 1.0})
        decide.DECIDE_SLOT = 3
        try:
            run(stub, [CHOICE])
        finally:
            decide.DECIDE_SLOT = -1
        self.assertEqual({c[1]["id_slot"] for c in stub.calls if c[0] == "completion"}, {3})
        tmpl = stub.calls[0][1]
        self.assertEqual(tmpl["chat_template_kwargs"], {"enable_thinking": False})

    def test_busy_pinned_slot_falls_back_to_any_slot(self):
        stub = StubLlama({"asking what something means": 1.0})
        stub.busy_slots = (3,)
        decide.DECIDE_SLOT = 3
        try:
            run(stub, [CHOICE])
        finally:
            decide.DECIDE_SLOT = -1
        self.assertTrue(all("id_slot" not in c[1] for c in stub.calls if c[0] == "completion"))

    def test_unreadable_slots_keeps_the_pin(self):
        decide.DECIDE_SLOT = 3
        try:
            self.assertEqual(decide.pick_slot(get=lambda u, t: (_ for _ in ()).throw(OSError())), 3)
        finally:
            decide.DECIDE_SLOT = -1

    def test_unpinned_never_reads_slots(self):
        def get(url, timeout):
            raise AssertionError("must not call " + url)
        self.assertEqual(decide.pick_slot(get=get), -1)

    def test_readout_sends_a_system_message(self):
        stub = StubLlama({"asking what something means": 1.0})
        run(stub, [CHOICE])
        msgs = stub.calls[0][1]["messages"]
        self.assertEqual([m["role"] for m in msgs], ["system", "user"])
        self.assertEqual(msgs[0]["content"], decide.READOUT_SYSTEM)

    def test_state_comes_before_question(self):
        stub = StubLlama({"asking what something means": 1.0})
        run(stub, [CHOICE])
        prompt = stub.calls[1][1]["prompt"]
        self.assertLess(prompt.index("hello"), prompt.index("Question:"))

    def test_leading_space_variants_are_summed(self):
        stub = StubLlama({"asking what something means": 0.2, "reporting a failure": 0.8},
                         space_split=True)
        [d] = run(stub, [CHOICE])
        self.assertAlmostEqual(d.mass, 1.0, places=6)
        self.assertAlmostEqual(d.probabilities["diagnose"], 0.8, places=6)

    def test_low_option_mass_fails_closed(self):
        stub = StubLlama({"reporting a failure": 1.0}, junk=0.3)
        [d] = run(stub, [CHOICE])
        self.assertTrue(d.abstained)
        self.assertEqual(d.reason, "off_option_mass")
        self.assertIsNone(d.answer)
        self.assertLess(d.mass, decide.MIN_OPTION_MASS)

    def test_position_bias_is_averaged_and_flip_reported(self):
        # A stub that always prefers label "A", whatever the option text.
        stub = StubLlama({})
        orig = stub.post

        def biased(url, body, timeout):
            if url.endswith("/completion"):
                stub.calls.append(("completion", body, timeout))
                return {"completion_probabilities": [{"top_logprobs": [
                    {"token": "A", "logprob": math.log(0.7)}, {"token": "B", "logprob": math.log(0.2)},
                    {"token": "C", "logprob": math.log(0.1)}]}]}
            return orig(url, body, timeout)
        decide._model_cache.update(id=None, at=0.0)
        [d] = decide.decide("s", [CHOICE], post=biased, get=stub.get)
        self.assertTrue(d.flip)
        self.assertAlmostEqual(d.probabilities["concept"], 0.4, places=6)  # (0.7 + 0.1) / 2
        self.assertAlmostEqual(d.probabilities["other"], 0.4, places=6)
        self.assertAlmostEqual(d.probabilities["diagnose"], 0.2, places=6)

    def test_noul(self):
        stub = StubLlama({"true": 0.9, "false": 0.1})
        [d] = run(stub, [{"id": "sufficient", "kind": "noul", "text": "The passages answer the question."}])
        self.assertIs(d.answer, True)
        self.assertAlmostEqual(d.probabilities["true"], 0.9, places=6)
        self.assertIn("Statement: The passages answer the question.", stub.calls[1][1]["prompt"])

    def test_score_is_expected_value_without_reversal(self):
        stub = StubLlama({"wrong": 0.1, "partly right": 0.3, "right": 0.6})
        [d] = run(stub, [{"id": "grade", "kind": "score", "text": "How correct is the answer?",
                          "options": [[1, "wrong"], [2, "partly right"], [3, "right"]]}])
        self.assertAlmostEqual(d.answer, 0.1 * 1 + 0.3 * 2 + 0.6 * 3, places=6)
        self.assertAlmostEqual(d.confidence, 0.6, places=6)
        self.assertIsNone(d.flip)
        self.assertEqual(len(stub.calls), 2)  # one order only

    def test_questions_share_state_prefix_sequentially(self):
        stub = StubLlama({"asking what something means": 1.0, "true": 1.0})
        run(stub, [CHOICE, {"id": "n", "kind": "noul", "text": "x"}])
        prompts = [c[1]["prompt"] for c in stub.calls if c[0] == "completion"]
        self.assertEqual(len(prompts), 4)
        self.assertTrue(all(p.startswith("Learner message:\nhello\n\n") for p in prompts))


class FailureTests(unittest.TestCase):
    def test_unavailable_never_raises(self):
        stub = StubLlama({}, fail=True)
        [d] = run(stub, [CHOICE])
        self.assertTrue(d.abstained)
        self.assertEqual(d.reason, "unavailable")
        self.assertEqual(d.model_id, "unknown")

    def test_invalid_questions_abstain(self):
        stub = StubLlama({"asking what something means": 1.0})
        bad = [{"id": "x", "kind": "choice", "text": "q", "options": [{"key": "a", "text": "only one"}]},
               {"id": "y", "kind": "rank", "text": "q"},
               {"id": "z", "kind": "choice", "text": "q",
                "options": [{"key": str(i), "text": str(i)} for i in range(21)]},
               {"id": "s", "kind": "score", "text": "q", "options": [[3, "a"], [1, "b"]]}]
        ds = run(stub, bad)
        self.assertEqual([d.reason for d in ds], ["invalid"] * 4)
        self.assertEqual(stub.calls, [])

    def test_budget_is_shared_across_the_request(self):
        clock = {"t": 0.0}

        def now():
            return clock["t"]
        stub = StubLlama({"asking what something means": 1.0})
        orig = stub.post

        def slow(url, body, timeout):
            clock["t"] += 1.0  # every call costs 1 s
            return orig(url, body, timeout)
        decide._model_cache.update(id=None, at=0.0)
        ds = decide.decide("s", [CHOICE, CHOICE, CHOICE], post=slow, get=stub.get,
                           budget_s=5, now=now)
        # 4 calls per choice: the 1st finishes at t=4, the 2nd runs out at its 2nd call.
        self.assertFalse(ds[0].abstained)
        self.assertEqual(ds[1].reason, "budget")
        self.assertEqual(ds[2].reason, "budget")
        self.assertTrue(all(t <= 5 for _u, _b, t in stub.calls))

    def test_http_timeout_is_budget_not_unavailable(self):
        import socket
        import urllib.error
        for exc in (socket.timeout("timed out"), urllib.error.URLError(TimeoutError("timed out"))):
            orig = decide.urllib.request.urlopen

            def boom(*_a, **_k):
                raise exc
            decide.urllib.request.urlopen = boom
            try:
                with self.assertRaises(decide.BudgetExceeded):
                    decide._http_post("http://x/completion", {}, 1)
            finally:
                decide.urllib.request.urlopen = orig

    def test_slot_gate_not_acquired_abstains_without_calling_llama(self):
        import threading
        gate = threading.Lock()
        gate.acquire()  # someone else holds the slot
        stub = StubLlama({"reporting a failure": 1.0})
        rows = []
        ds = run(stub, [CHOICE, CHOICE], budget_s=0.05, slot_gate=gate, log=rows.append)
        self.assertEqual([d.reason for d in ds], ["budget", "budget"])
        self.assertEqual(stub.calls, [])
        self.assertEqual(len(rows), 2)
        gate.release()

    def test_slot_gate_is_released(self):
        import threading
        gate = threading.Lock()
        stub = StubLlama({"reporting a failure": 1.0})
        [d] = run(stub, [CHOICE], slot_gate=gate)
        self.assertEqual(d.answer, "diagnose")
        self.assertTrue(gate.acquire(blocking=False))
        gate.release()
        boom = StubLlama({}, fail=True)
        run(boom, [CHOICE], slot_gate=gate)
        self.assertTrue(gate.acquire(blocking=False))

    def test_log_gets_a_row_per_question_including_failures(self):
        rows = []
        stub = StubLlama({}, fail=True)
        run(stub, [CHOICE, {"id": "bad", "kind": "?", "text": "q"}], log=rows.append)
        self.assertEqual([r["question_id"] for r in rows], ["intent", "bad"])
        self.assertEqual([r["reason"] for r in rows], ["unavailable", "invalid"])
        self.assertTrue(all(len(r["state_hash"]) == 16 for r in rows))

    def test_a_failing_log_does_not_break_the_decision(self):
        def boom(_row):
            raise RuntimeError("disk full")
        stub = StubLlama({"reporting a failure": 1.0})
        [d] = run(stub, [CHOICE], log=boom)
        self.assertEqual(d.answer, "diagnose")


class EnumBackendTests(unittest.TestCase):
    def test_enum_answer_has_no_probabilities(self):
        def post(url, body, timeout):
            self.assertTrue(url.endswith("/v1/chat/completions"))
            self.assertTrue(body["response_format"]["json_schema"]["strict"])
            return {"choices": [{"message": {"content": json.dumps({"answer": "B"})}}]}
        decide._model_cache.update(id=None, at=0.0)
        [d] = decide.decide("s", [CHOICE], backend=decide.BACKEND_ENUM, post=post,
                            get=lambda u, t: {"model_path": "m.gguf"})
        self.assertEqual(d.answer, "diagnose")
        self.assertIsNone(d.probabilities)
        self.assertFalse(d.calibrated)

    def test_enum_retries_once_then_abstains(self):
        calls = []

        def post(url, body, timeout):
            calls.append(1)
            return {"choices": [{"message": {"content": "not json"}}]}
        decide._model_cache.update(id=None, at=0.0)
        [d] = decide.decide("s", [CHOICE], backend=decide.BACKEND_ENUM, post=post,
                            get=lambda u, t: {"model_path": "m.gguf"})
        self.assertEqual(len(calls), 2)
        self.assertEqual(d.reason, "unavailable")


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        decide.ensure_calibration_table(self.conn)

    def _put(self, qtype, T, ece, mid="m.gguf"):
        self.conn.execute("INSERT INTO decision_calibrations VALUES (?,?,?,?,?,?,?)",
                          (qtype, decide.BACKEND_READOUT, mid, T, ece, 50, "2026-10-16T00:00:00Z"))

    def test_uncalibrated_without_a_row(self):
        stub = StubLlama({"reporting a failure": 0.9, "something else": 0.1})
        [d] = run(stub, [CHOICE], conn=self.conn)
        self.assertFalse(d.calibrated)
        self.assertAlmostEqual(d.probabilities["diagnose"], 0.9, places=6)

    def test_temperature_applies_and_ece_gates_calibrated(self):
        self._put("intent", 2.0, 0.08)
        stub = StubLlama({"reporting a failure": 0.9, "something else": 0.1})
        [d] = run(stub, [CHOICE], conn=self.conn)
        self.assertTrue(d.calibrated)
        self.assertLess(d.probabilities["diagnose"], 0.9)  # T > 1 softens
        self.assertEqual(d.answer, "diagnose")

    def test_high_ece_is_applied_but_not_calibrated(self):
        self._put("intent", 2.0, 0.2)
        stub = StubLlama({"reporting a failure": 0.9, "something else": 0.1})
        [d] = run(stub, [CHOICE], conn=self.conn)
        self.assertFalse(d.calibrated)

    def test_calibration_is_per_model(self):
        self._put("intent", 2.0, 0.05, mid="other-model.gguf")
        stub = StubLlama({"reporting a failure": 0.9, "something else": 0.1})
        [d] = run(stub, [CHOICE], conn=self.conn)
        self.assertFalse(d.calibrated)

    def test_import_calibration_json_uses_cv_ece(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump({"intent|logprob_readout|m.gguf": {"temperature": 1.5, "ece_raw": 0.02,
                                                          "ece_cv": 0.098, "n": 76}}, fh)
        self.assertEqual(decide.import_calibration_json(self.conn, fh.name), 1)
        self.assertEqual(decide.load_calibration(self.conn, "intent", decide.BACKEND_READOUT, "m.gguf"),
                         {"temperature": 1.5, "ece": 0.098})


    def test_import_with_report_uses_worst_split(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as cal, \
                tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as rep:
            json.dump({"intent|logprob_readout|m.gguf": {"temperature": 2.0, "ece_cv": 0.1, "n": 94}}, cal)
            json.dump({"model_id": "m.gguf", "report": {"intent": {
                "all": {"ro_ece_cv": 0.1}, "real": {"ro_ece_cv": 0.129}, "synthetic": {"ro_ece_cv": 0.088}}}}, rep)
        decide.import_calibration_json(self.conn, cal.name, report_path=rep.name)
        self.assertEqual(decide.load_calibration(self.conn, "intent", decide.BACKEND_READOUT, "m.gguf")["ece"], 0.129)
        stub = StubLlama({"reporting a failure": 0.9, "something else": 0.1})
        [d] = run(stub, [CHOICE], conn=self.conn)
        self.assertFalse(d.calibrated)

    def test_ddl_matches_artifacts_schema(self):
        import artifacts
        conn = sqlite3.connect(":memory:")
        conn.executescript(artifacts.SCHEMA)
        a = conn.execute("PRAGMA table_info(decision_calibrations)").fetchall()
        self.assertEqual(a, self.conn.execute("PRAGMA table_info(decision_calibrations)").fetchall())


class ModelIdTests(unittest.TestCase):
    def test_a_miss_is_cached_too(self):
        seen = []

        def get(url, timeout):
            seen.append(url)
            raise OSError("down")
        decide._model_cache.update(id=None, at=0.0)
        now = lambda: 500.0
        self.assertEqual(decide.model_id(get=get, now=now), "unknown")
        self.assertEqual(decide.model_id(get=get, now=now), "unknown")
        self.assertEqual(len(seen), 1)

    def test_cached_for_ttl(self):
        clock = {"t": 100.0}
        seen = []

        def get(url, timeout):
            seen.append(url)
            return {"model_path": "/m/a.gguf"}
        decide._model_cache.update(id=None, at=0.0)
        now = lambda: clock["t"]
        self.assertEqual(decide.model_id(get=get, now=now), "a.gguf")
        clock["t"] += 30
        decide.model_id(get=get, now=now)
        self.assertEqual(len(seen), 1)
        clock["t"] += 31
        decide.model_id(get=get, now=now)
        self.assertEqual(len(seen), 2)


class BoundaryTests(unittest.TestCase):
    def test_substrate_names_no_vertical(self):
        with open(decide.__file__, encoding="utf-8") as fh:
            src = fh.read().lower()
        for word in ("kubernetes", "k8s", "kubectl", "flashcard", "diagnosis_", "capabilities."):
            self.assertNotIn(word, src)



SAME = {"id": "same_tech", "kind": "choice", "text": "Which describes the retrieved passages?",
        "options": [{"key": "same", "text": "same technology"}, {"key": "different", "text": "different technology"}]}


def policy_for(q, act_enabled, **over):
    p = {"question_type": q["id"], "backend": decide.BACKEND_READOUT, "model_id": "m.gguf",
         "question_hash": decide.inputs_hash("", decide.question_from_dict(q))[1],
         "temperature": 1.0, "ece_cv": 0.05, "n_fit": 59, "act_when": "different",
         "cutoffs_on_p_act_when": {"act_at_or_above": 0.95, "skip_at_or_below": 0.4},
         "act_enabled": act_enabled, "fitted_at": "2026-12-17T00:00:00Z"}
    p.update(over)
    return p


class PolicyTests(unittest.TestCase):
    """Declared-decision policies: zones come only from an imported, calibrated, matching policy."""

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")

    def zone(self, p_different):
        stub = StubLlama({"same technology": 1 - p_different, "different technology": p_different})
        [d] = run(stub, [SAME], conn=self.conn)
        return d

    def test_no_policy_no_zone(self):
        self.assertIsNone(self.zone(0.99).zone)

    def test_three_zones_from_the_stored_cutoffs(self):
        decide.import_policy(self.conn, policy_for(SAME, act_enabled=True), SAME)
        self.assertEqual(self.zone(0.98).zone, "act")
        self.assertEqual(self.zone(0.7).zone, "gather")
        self.assertEqual(self.zone(0.1).zone, "skip")

    def test_act_disabled_degrades_to_gather(self):
        decide.import_policy(self.conn, policy_for(SAME, act_enabled=False), SAME)
        self.assertEqual(self.zone(0.99).zone, "gather")
        self.assertEqual(self.zone(0.1).zone, "skip")

    def test_uncalibrated_policy_gives_no_zone(self):
        decide.import_policy(self.conn, policy_for(SAME, act_enabled=True, ece_cv=0.3), SAME)
        d = self.zone(0.99)
        self.assertFalse(d.calibrated)
        self.assertIsNone(d.zone)

    def test_reworded_question_gives_no_zone(self):
        decide.import_policy(self.conn, policy_for(SAME, act_enabled=True), SAME)
        reworded = dict(SAME, text="Are the passages about the same tool?")
        stub = StubLlama({"same technology": 0.01, "different technology": 0.99})
        [d] = run(stub, [reworded], conn=self.conn)
        self.assertIsNone(d.zone)

    def test_import_refuses_a_policy_fitted_for_other_text(self):
        with self.assertRaises(ValueError):
            decide.import_policy(self.conn, policy_for(SAME, act_enabled=True, question_hash="x"), SAME)

    def test_policy_is_per_model(self):
        decide.import_policy(self.conn, policy_for(SAME, act_enabled=True, model_id="other.gguf"), SAME)
        self.assertIsNone(self.zone(0.99).zone)


if __name__ == "__main__":
    unittest.main()
