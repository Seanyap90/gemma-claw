"""TR-5: explain_triage manifest, cache keys, one-run-at-a-time requesting and precompute."""
import json
import os
import tempfile
import threading
import time
import unittest

os.environ["ARTIFACTS_DB"] = os.path.join(tempfile.mkdtemp(), "ex.db")
os.environ.setdefault("MEDIA_WORKER_API_KEY", "test")
import artifacts  # noqa: E402
import server  # noqa: E402
from capabilities.triage import drills, explain, store  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SECOND = json.load(open(os.path.join(HERE, "capabilities", "triage", "packs", "_fixture_second_topic.json")))
P = "netfix"


def load():
    artifacts.ARTIFACTS_DB = os.path.join(tempfile.mkdtemp(), "ex.db")
    artifacts.init_db()
    store.reset_ready()
    store.ensure_tables()
    explain._inflight.clear()
    for r in SECOND["rows"]:
        store.put_row(dict(r, pack=P))


class Manifest(unittest.TestCase):
    def test_validates_and_keeps_the_scope_taxonomy(self):
        m = server.load_manifest("explain_triage")
        server.validate_manifest(m)
        self.assertEqual(m["input"]["scope"], "knowledge")
        self.assertEqual(m["status"], "proposed")

    def test_cites_that_are_not_in_the_question_are_dropped(self):
        ctx = {"input": {"question": "FIRST: proof phrase = Temporary failure"}, "result": {"explanation": "x", "cites": [{"quote": "Temporary failure"}, {"quote": "invented"}]}}
        out = server.verbatim_quotes(ctx, None, {"source": "result", "against": ["input.question"], "lists": ["cites"], "field": "quote"})
        self.assertEqual(out["cites"], [{"quote": "Temporary failure"}])


class Question(unittest.TestCase):
    def test_holds_both_rows_and_the_difference_and_nothing_else(self):
        load()
        a, b = store.get_row(P, "no-connect/dns"), store.get_row(P, "no-connect/refused")
        q = explain.build_question(a, b, "DNS fails first")
        for s in (a["cause"], b["cause"], "Temporary failure in name resolution", "Connection refused", "DNS fails first"):
            self.assertIn(s, q)
        self.assertNotIn("learner answer", q.lower())


class RegexProofs(unittest.TestCase):
    def test_a_regex_proof_is_never_shown_to_the_model(self):
        row = {"cause": "c", "proves_it": [{"kind": "regex", "pattern": "had taint \\\\{(?!x)"}], "next_command": ["cmd"], "fix": "f"}
        line = explain._line("FIRST", row)
        self.assertIn("pattern is not shown", line)
        self.assertNotIn("had taint", line)


class Request(unittest.TestCase):
    def setUp(self):
        load()
        self.started = []
        self.runs = {}

    def start(self, cap, fields, body, post=None):
        self.started.append(body["question"])
        rid = "run%d" % len(self.started)
        self.runs[rid] = {"state": "running"}
        return 202, {"run_id": rid}

    def req(self, a="no-connect/dns", b="no-connect/refused"):
        return explain.request(P, a, b, start=self.start, get_run=lambda rid: self.runs.get(rid))

    def test_miss_starts_one_run_then_pending_then_ready_then_cached(self):
        self.assertEqual(self.req()["state"], "pending")
        self.assertEqual(self.req()["state"], "pending")
        self.assertEqual(len(self.started), 1)                        # the second look did not start another run
        self.runs["run1"] = {"state": "succeeded", "output": {"explanation": "Because the name did not resolve.", "cites": [{"quote": "Temporary failure"}]}}
        r = self.req()
        self.assertEqual((r["state"], r["explanation"]), ("ready", "Because the name did not resolve."))
        self.assertIn("local model", r["label"])
        self.assertEqual(self.req()["state"], "ready")
        self.assertEqual(len(self.started), 1)

    def test_a_version_bump_of_any_key_part_is_a_miss(self):
        self.runs["run1"] = {"state": "succeeded", "output": {"explanation": "e", "cites": []}}
        self.req(); self.req()
        row = store.get_row(P, "no-connect/dns")
        store.put_row(row)                                              # row version 2
        self.assertEqual(self.req()["state"], "pending")                # miss: new run
        key = explain._key(P, store.get_row(P, "no-connect/dns"), store.get_row(P, "no-connect/refused"))
        self.assertIsNone(explain.get_cached(key[:4] + ("99",) + key[5:]))      # other manifest version
        self.assertIsNone(explain.get_cached(key[:5] + ("other-model",)))       # other model id

    def test_busy_failed_and_not_a_pair(self):
        busy = explain.request(P, "no-connect/dns", "no-connect/refused", start=lambda *a, **k: (409, {"error": "a triage run is already in progress"}))
        self.assertEqual(busy["state"], "busy")
        self.assertEqual(explain.request(P, "no-connect/dns", "link/iface-down", start=self.start)["state"], "none")
        self.req(); self.runs["run1"] = {"state": "failed", "error": "boom"}
        self.assertEqual(self.req()["state"], "failed")
        self.assertEqual(len(self.started), 1)

    def test_an_empty_explanation_is_not_cached(self):
        self.req(); self.runs["run1"] = {"state": "succeeded", "output": {"explanation": "  ", "cites": []}}
        self.assertEqual(self.req()["state"], "failed")


class Precompute(unittest.TestCase):
    def setUp(self):
        load()
        explain._progress.update(queued=0, done=0, failed=0)

    def test_pairs_for_covers_both_directions_of_active_rows_only(self):
        self.assertEqual(sorted(explain.pairs_for(P, "no-connect/dns")), [("no-connect/dns", "no-connect/refused"), ("no-connect/refused", "no-connect/dns")])
        store.set_status(P, "no-connect/refused", "quarantined")
        self.assertEqual(explain.pairs_for(P, "no-connect/dns"), [])

    def test_schedule_is_a_noop_until_the_capability_is_promoted(self):
        orig = explain.is_active
        explain.is_active = lambda: False
        try:
            self.assertEqual(explain.schedule(P, "no-connect/dns"), 0)
        finally:
            explain.is_active = orig

    def test_worker_handles_one_pair_at_a_time(self):
        live, peak, seen = [0], [0], []
        done = threading.Event()

        def fake(pack, a, b, **kw):
            live[0] += 1; peak[0] = max(peak[0], live[0]); seen.append((a, b))
            time.sleep(0.05); live[0] -= 1
            if len(seen) >= 2: done.set()
            return {"state": "ready"}
        orig_req, orig_act = explain.request, explain.is_active
        explain.request, explain.is_active = fake, lambda: True
        try:
            self.assertEqual(explain.schedule(P, "no-connect/dns"), 2)
            self.assertTrue(done.wait(5))
            time.sleep(0.2)
        finally:
            explain.request, explain.is_active = orig_req, orig_act
        self.assertEqual(peak[0], 1)
        self.assertEqual(explain.progress(P)["done"], 2)


class Wiring(unittest.TestCase):
    def setUp(self):
        load()
        self.c, self.h = server.app.test_client(), {"X-API-Key": server.API_KEY}

    def test_a_wrong_cause_in_an_A_drill_points_at_the_pair_to_explain(self):
        r = drills.grade(P, "A|no-connect/dns|0|1", {"row": "no-connect/refused", "quote": "Temporary failure in name resolution"})
        self.assertFalse(r["correct"])
        self.assertEqual(r["explanation_ref"], {"row": "no-connect/dns", "other": "no-connect/refused"})
        self.assertIsNone(drills.grade(P, "A|no-connect/dns|0|1", {"row": "no-connect/dns", "quote": "Temporary failure in name resolution"})["explanation_ref"])

    def test_routes_validate_and_need_the_key(self):
        self.assertEqual(self.c.get("/triage/explain?pack=x").status_code, 401)
        self.assertEqual(self.c.get("/triage/explain?pack=x", headers=self.h).status_code, 400)
        self.assertEqual(self.c.get(f"/triage/explain?pack={P}&row=no-connect/dns&other=link/iface-down", headers=self.h).get_json()["state"], "none")
        p = self.c.get(f"/triage/explain/progress?pack={P}", headers=self.h).get_json()
        self.assertEqual(p["total"], 2)

    def test_accepting_a_row_never_breaks_when_scheduling_fails(self):
        orig = explain.schedule
        explain.schedule = lambda *a: 1 / 0
        try:
            r = self.c.post("/triage/rows/no-connect/dns/status", headers=self.h, json={"pack": P, "status": "active"})
            self.assertEqual(r.status_code, 200)
        finally:
            explain.schedule = orig


if __name__ == "__main__":
    unittest.main()
