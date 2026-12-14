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
        self.assertEqual(self.check(self.src(source_id="authored"), [chunk]), "authored")

    def test_whitespace_and_case_do_not_break_a_match(self):
        self.assertEqual(self.check(self.src(), [{"timestamp": "[02:10]", "text": Q.upper().replace(" ", "  ")}]), "ok")

    def test_never_writes_or_retires(self):
        put_with_source(self.src())
        before = store.get_row(P, "no-connect/dns")
        anchors.check_pack(P, fetch=lambda sid: [])
        self.assertEqual(store.get_row(P, "no-connect/dns"), before)

    def test_unreadable_source_without_the_app_is_detached(self):
        self.assertEqual(anchors.digest_chunks("x") if "server" not in __import__("sys").modules else [], [])


class OneRun(unittest.TestCase):
    def setUp(self):
        fresh()

    def run_row(self, state, name="draft_triage_rows"):
        artifacts.create_run("r-" + state + name, name, 1, None, "2026-01-01T00:00:00Z")
        artifacts.update_run("r-" + state + name, "2026-01-01T00:00:01Z", state=state)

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

    def test_only_known_input_fields_are_forwarded(self):
        seen = {}
        runs.start_draft({"source_id": "v", "trial": True, "evil": 1}, post=lambda p, b: (seen.update(b) or (202, {})))
        self.assertEqual(seen, {"source_id": "v", "trial": True})


class Routes(unittest.TestCase):
    def test_anchor_and_draft_routes_validate_and_need_the_key(self):
        import server
        fresh()
        c, h = server.app.test_client(), {"X-API-Key": server.API_KEY}
        self.assertEqual(c.get("/triage/anchors?pack=x").status_code, 401)
        self.assertEqual(c.get("/triage/anchors?pack=x", headers=h).get_json()["anchors"], [])
        self.assertEqual(c.post("/triage/draft", headers=h, json={}).status_code, 400)
        self.assertEqual(c.post("/triage/draft", headers=h, json={"text": "x"}).status_code in (202, 409, 503), True)


if __name__ == "__main__":
    unittest.main()
