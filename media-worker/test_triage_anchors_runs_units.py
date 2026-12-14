"""TR-4-7 anchors check (I-TR7) and TR-4-8 one-run-in-flight guard (I-TR10)."""
import json
import os
import tempfile
import unittest

os.environ["ARTIFACTS_DB"] = os.path.join(tempfile.mkdtemp(), "ar.db")
os.environ.setdefault("MEDIA_WORKER_API_KEY", "test")
import artifacts  # noqa: E402
from capabilities.triage import anchors, runs, store  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SECOND = json.load(open(os.path.join(HERE, "capabilities", "triage", "packs", "_fixture_second_topic.json")))
P = "netfix"
Q = "ping: example.com: Temporary failure in name resolution"


def fresh():
    artifacts.ARTIFACTS_DB = os.path.join(tempfile.mkdtemp(), "ar.db")
    artifacts.init_db()
    store.reset_ready()
    store.ensure_tables()


def put_with_source(source):
    r = json.loads(json.dumps(SECOND["rows"][0]))
    r["pack"] = P
    r["sources"] = [source]
    store.put_row(r)


class Anchors(unittest.TestCase):
    def setUp(self):
        fresh()

    def check(self, source, chunks):
        put_with_source(source)
        return anchors.check_pack(P, fetch=lambda sid: chunks)[0]["state"]

    def src(self, **kw):
        return dict({"source_id": "vid1", "t_sec": 125, "quote": Q}, **kw)

    def test_ok_moved_changed_detached_authored(self):
        chunk = {"timestamp": "[02:05]", "text": "he types " + Q + " here"}
        self.assertEqual(self.check(self.src(), [chunk]), "ok")
        self.assertEqual(self.check(self.src(), [dict(chunk, timestamp="[09:00]")]), "moved")
        self.assertEqual(self.check(self.src(), [dict(chunk, text="the corrected line is different")]), "changed")
        self.assertEqual(self.check(self.src(), []), "detached")
        self.assertEqual(self.check(self.src(), None), "unreadable")
        self.assertEqual(self.check(self.src(source_id="authored"), [chunk]), "authored")

    def test_whitespace_and_case_do_not_break_a_match(self):
        self.assertEqual(self.check(self.src(), [{"timestamp": "[02:10]", "text": Q.upper().replace(" ", "  ")}]), "ok")

    def test_a_repeated_quote_is_ok_if_any_occurrence_is_where_it_was_recorded(self):
        chunks = [{"timestamp": "[02:00]", "text": Q}, {"timestamp": "[20:00]", "text": Q}]
        self.assertEqual(self.check(self.src(t_sec=1200), chunks), "ok")

    def test_a_bad_recorded_time_does_not_crash_the_pack_check(self):
        put_with_source(self.src())
        conn = artifacts.connect()
        raw = json.loads(conn.execute("SELECT raw_json FROM triage_rows").fetchone()[0])
        conn.close()
        self.assertEqual(anchors.resolve(dict(raw["sources"][0], t_sec="soon"), [{"timestamp": "[00:05]", "text": Q}])[0], "ok")

    def test_never_writes_or_retires(self):
        put_with_source(self.src())
        before = store.get_row(P, "no-connect/dns")
        anchors.check_pack(P, fetch=lambda sid: [])
        self.assertEqual(store.get_row(P, "no-connect/dns"), before)

    def test_unreadable_source_is_not_a_verdict(self):
        import sys
        if "server" not in sys.modules:
            self.assertIsNone(anchors.digest_chunks("x"))


class OneRun(unittest.TestCase):
    def setUp(self):
        fresh()

    def run_row(self, state, name="draft_triage_rows"):
        now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
        artifacts.create_run("r-" + state + name, name, 1, None, now)
        artifacts.update_run("r-" + state + name, now, state=state)

    def test_second_start_is_refused_while_one_is_queued_or_running(self):
        calls = []
        post = lambda path, payload: (calls.append(path) or (202, {"run_id": "new", "state": "queued"}))
        s, d = runs.start_draft({"source_id": "v"}, post=post)
        self.assertEqual((s, d["state"]), (202, "queued"))
        self.assertIn("slower", d["notice"])
        self.run_row("queued")
        s, d = runs.start_draft({"source_id": "v"}, post=post)
        self.assertEqual(s, 409)
        self.assertEqual(len(calls), 1)

    def test_finished_runs_do_not_block_and_other_capabilities_do_not_count(self):
        self.run_row("succeeded")
        self.run_row("running", name="generate_notes")
        self.assertEqual(runs.in_flight(), [])
        self.assertEqual(runs.start_draft({"text": "t"}, post=lambda p, b: (202, {"state": "queued"}))[0], 202)

    def test_only_known_input_fields_are_forwarded_and_trial_is_not(self):
        seen = {}
        runs.start_draft({"source_id": "v", "trial": True, "evil": 1}, post=lambda p, b: (seen.update(b) or (202, {})))
        self.assertEqual(seen, {"source_id": "v"})

    def test_a_run_left_running_by_a_restart_does_not_block_for_ever(self):
        self.run_row("running")
        self.assertEqual(len(runs.in_flight()), 1)
        saved = runs.STALE_AFTER_S
        runs.STALE_AFTER_S = -1
        try:
            self.assertEqual(runs.in_flight(), [])
        finally:
            runs.STALE_AFTER_S = saved

    def test_two_simultaneous_starts_enqueue_once(self):
        import threading, time
        n = []

        def post(path, payload):
            time.sleep(0.05)
            artifacts.create_run("r-%d" % len(n), "draft_triage_rows", 1, None, __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat())
            n.append(1)
            return 202, {"state": "queued"}
        res = []
        ts = [threading.Thread(target=lambda: res.append(runs.start_draft({"text": "x"}, post=post)[0])) for _ in range(2)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(sorted(res), [202, 409])
        self.assertEqual(len(n), 1)


class Routes(unittest.TestCase):
    def test_anchor_and_draft_routes_validate_and_need_the_key(self):
        import server
        fresh()
        c, h = server.app.test_client(), {"X-API-Key": server.API_KEY}
        self.assertEqual(c.get("/triage/anchors?pack=x").status_code, 401)
        self.assertEqual(c.get("/triage/anchors?pack=x", headers=h).get_json()["anchors"], [])
        self.assertEqual(c.post("/triage/draft", headers=h, json={}).status_code, 400)
        self.assertEqual(c.post("/triage/draft", headers=h, json={"text": "x"}).status_code, 409)  # manifest not promoted in a fresh DB


if __name__ == "__main__":
    unittest.main()
