"""TR-1-6/1-7: /triage/* routes through the real app (auth, validation, lint gate, match)."""
import copy
import json
import os
import tempfile
import unittest

os.environ["ARTIFACTS_DB"] = os.path.join(tempfile.mkdtemp(), "routes.db")
os.environ.setdefault("MEDIA_WORKER_API_KEY", "test")
import server  # noqa: E402
from capabilities.triage import store  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SECOND = json.load(open(os.path.join(HERE, "capabilities", "triage", "packs", "_fixture_second_topic.json")))


class Routes(unittest.TestCase):
    def setUp(self):
        import artifacts
        artifacts.ARTIFACTS_DB = os.path.join(tempfile.mkdtemp(), "r.db")
        artifacts.init_db()
        store.reset_ready()
        self.c = server.app.test_client()
        self.h = {"X-API-Key": server.API_KEY}

    def put_all(self):
        for r in SECOND["rows"]:
            resp = self.c.put(f"/triage/rows/{r['id']}", headers=self.h, json=dict(r, pack="netfix"))
            self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
            self.assertFalse(resp.get_json()["demoted"], resp.get_json()["lint"])

    def test_401_without_key_on_every_route(self):
        for method, url in (("get", "/triage/packs"), ("get", "/triage/families?pack=x"), ("get", "/triage/rows?pack=x"),
                            ("put", "/triage/rows/a/b"), ("post", "/triage/rows/a/b/status"),
                            ("post", "/triage/match"), ("post", "/triage/lint?pack=x")):
            self.assertEqual(getattr(self.c, method)(url).status_code, 401, url)

    def test_put_get_list_families_and_packs(self):
        self.put_all()
        self.assertEqual(self.c.get("/triage/packs", headers=self.h).get_json()["packs"][0]["counts"], {"active": 5})
        rows = self.c.get("/triage/rows?pack=netfix&status=active", headers=self.h).get_json()["rows"]
        self.assertEqual(len(rows), 5)
        one = self.c.get("/triage/rows/no-connect/dns?pack=netfix", headers=self.h)
        self.assertEqual(one.status_code, 200)
        fams = self.c.get("/triage/families?pack=netfix", headers=self.h).get_json()
        self.assertEqual(sorted(f["family"] for f in fams["families"]), ["link", "no-connect"])
        nc = next(f for f in fams["families"] if f["family"] == "no-connect")
        self.assertEqual([r["rank"] for r in nc["rows"]], [1, 2, 3, 4])
        self.assertEqual(nc["first_command"], ["ping -c1 8.8.8.8"])

    def test_invalid_row_gets_field_errors(self):
        bad = dict(SECOND["rows"][0], pack="netfix"); del bad["fix"]
        r = self.c.put("/triage/rows/no-connect/dns", headers=self.h, json=bad)
        self.assertEqual(r.status_code, 422)
        self.assertIn("fix", [e["field"] for e in r.get_json()["fields"]])

    def test_active_put_is_demoted_when_lint_fails_and_status_409(self):
        self.put_all()
        clash = copy.deepcopy(SECOND["rows"][1]); clash["pack"] = "netfix"; clash["id"] = "no-connect/clash"
        clash["proves_it"] = [{"kind": "contains", "text": "Temporary failure in name resolution"}]
        r = self.c.put("/triage/rows/no-connect/clash", headers=self.h, json=clash).get_json()
        self.assertTrue(r["demoted"])
        self.assertEqual(r["row"]["status"], "draft")
        self.assertIn("collision", {i["code"] for i in r["lint"]})
        s = self.c.post("/triage/rows/no-connect/clash/status", headers=self.h, json={"pack": "netfix", "status": "active"})
        self.assertEqual(s.status_code, 409)
        s = self.c.post("/triage/rows/no-connect/clash/status", headers=self.h, json={"pack": "netfix", "status": "quarantined"})
        self.assertEqual(s.get_json()["row"]["status"], "quarantined")

    def test_match_and_lint_routes(self):
        self.put_all()
        m = self.c.post("/triage/match", headers=self.h,
                        json={"pack": "netfix", "text": "ping: x: Temporary failure in name resolution"}).get_json()
        self.assertEqual([x["row"] for x in m["matches"]], ["no-connect/dns"])
        self.assertEqual(self.c.post("/triage/match", headers=self.h, json={"pack": "netfix"}).status_code, 400)
        rep = self.c.post("/triage/lint?pack=netfix", headers=self.h).get_json()
        self.assertTrue(rep["ok"], rep["issues"])

    def test_row_ids_with_slash_do_not_shadow_status_route(self):
        self.put_all()
        r = self.c.post("/triage/rows/link/iface-down/status", headers=self.h, json={"pack": "netfix", "status": "retired"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["row"]["status"], "retired")

    def test_put_without_status_keeps_existing_status(self):
        self.put_all()
        r = dict(SECOND["rows"][0], pack="netfix"); r.pop("status")
        out = self.c.put("/triage/rows/no-connect/dns", headers=self.h, json=r).get_json()
        self.assertEqual(out["row"]["status"], "active")

    def test_truncated_must_be_boolean_true(self):
        self.put_all()
        t = "Routing table:\n  10.0.0.0/24 dev eth0"
        m = self.c.post("/triage/match", headers=self.h, json={"pack": "netfix", "text": t, "truncated": "false"}).get_json()
        self.assertEqual([x["row"] for x in m["matches"]], ["no-connect/no-default-route"])

    def test_create_only_refuses_to_overwrite_an_existing_row(self):
        self.put_all()
        r = dict(SECOND["rows"][0], pack="netfix", fix="MODEL TEXT", create_only=True)
        out = self.c.put("/triage/rows/no-connect/dns", headers=self.h, json=r)
        self.assertEqual(out.status_code, 409)
        self.assertIn("already exists", out.get_json()["error"])
        self.assertNotEqual(self.c.get("/triage/rows/no-connect/dns?pack=netfix", headers=self.h).get_json()["fix"], "MODEL TEXT")
        fresh = dict(r, id="no-connect/new-one", create_only=True)
        self.assertEqual(self.c.put("/triage/rows/no-connect/new-one", headers=self.h, json=fresh).status_code, 200)

    def test_error_messages_carry_the_details(self):
        bad = dict(SECOND["rows"][0], pack="netfix"); del bad["fix"]
        self.assertIn("fix", self.c.put("/triage/rows/no-connect/dns", headers=self.h, json=bad).get_json()["error"])

    def test_server_py_registration_is_two_code_lines(self):
        src = open(os.path.join(HERE, "server.py")).read()
        code = [l for l in src.splitlines() if "triage" in l and not l.lstrip().startswith("#")]
        self.assertEqual(len(code), 2, code)


if __name__ == "__main__":
    unittest.main()
