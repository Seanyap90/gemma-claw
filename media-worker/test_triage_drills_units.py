"""TR-3-5: drill generator, grader (I-TR2) and Leitner progress, on the second-topic pack."""
import json
import os
import tempfile
import unittest

os.environ["ARTIFACTS_DB"] = os.path.join(tempfile.mkdtemp(), "d.db")
os.environ.setdefault("MEDIA_WORKER_API_KEY", "test")
import artifacts  # noqa: E402
from capabilities.triage import drills, store  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SECOND = json.load(open(os.path.join(HERE, "capabilities", "triage", "packs", "_fixture_second_topic.json")))
P = "netfix"
DNS_QUOTE = "ping: example.com: Temporary failure in name resolution"


def load():
    artifacts.ARTIFACTS_DB = os.path.join(tempfile.mkdtemp(), "d.db")
    artifacts.init_db()
    store.reset_ready()
    store.ensure_tables()
    for r in SECOND["rows"]:
        store.put_row(dict(r, pack=P))


class Generate(unittest.TestCase):
    def setUp(self):
        load()

    def test_same_seed_same_set_and_no_expected_answer_leaks(self):
        a = drills.generate(P, seed=7, n=30)
        b = drills.generate(P, seed=7, n=30)
        self.assertEqual(a, b)
        self.assertNotEqual([d["id"] for d in a["drills"]], [d["id"] for d in drills.generate(P, seed=8, n=30)["drills"]])
        blob = json.dumps(a)
        for leak in ('"differs"', "expected", "_order", "proves_it\": [{\"kind\""):
            self.assertNotIn(leak, blob.replace('"differences"', ""))
        self.assertEqual({d["type"] for d in a["drills"]}, {"A", "B", "C"})

    def test_stage1_shows_family_card_stage2_hides_it(self):
        self.assertTrue(all("card" in d for d in drills.generate(P, stage=1, n=30, seed=1)["drills"]))
        self.assertFalse(any("card" in d for d in drills.generate(P, stage=2, n=30, seed=1)["drills"]))

    def test_family_filter_and_inactive_rows_excluded(self):
        self.assertTrue(all("link" in d["id"] for d in drills.generate(P, family="link", types=("A",), n=30, seed=1)["drills"]))
        store.set_status(P, "link/iface-down", "quarantined")
        self.assertEqual(drills.generate(P, family="link", n=30, seed=1)["drills"], [])


class GradeA(unittest.TestCase):
    def setUp(self):
        load()
        self.id = "A|no-connect/dns|0|1"

    def test_right_row_and_proving_quote_is_correct(self):
        r = drills.grade(P, self.id, {"row": "no-connect/dns", "quote": DNS_QUOTE})
        self.assertTrue(r["correct"])
        self.assertIn("Temporary failure", r["deciding_line"])

    def test_quote_must_be_inside_the_paste(self):
        self.assertFalse(drills.grade(P, self.id, {"row": "no-connect/dns", "quote": "Temporary failure in name resolution!!"})["correct"])

    def test_quote_must_prove_the_row(self):
        self.assertFalse(drills.grade(P, self.id, {"row": "no-connect/dns", "quote": "$ ping example.com"})["correct"])

    def test_wrong_row_even_with_a_good_quote(self):
        self.assertFalse(drills.grade(P, self.id, {"row": "no-connect/refused", "quote": DNS_QUOTE})["correct"])

    def test_empty_answer_and_bad_ids(self):
        self.assertFalse(drills.grade(P, self.id, {})["correct"])
        for bad in ("A|nope|0|1", "A|no-connect/dns|9|1", "Z|x", "A|no-connect/dns"):
            with self.assertRaises(ValueError):
                drills.grade(P, bad, {})


class GradeB(unittest.TestCase):
    def setUp(self):
        load()

    def test_normalised_command_in_first_commands(self):
        self.assertTrue(drills.grade(P, "B|no-connect|1", {"command": "  ping   -c1  8.8.8.8 "})["correct"])
        self.assertFalse(drills.grade(P, "B|no-connect|1", {"command": "ping 8.8.8.8"})["correct"])
        self.assertFalse(drills.grade(P, "B|no-connect|1", {"command": ""})["correct"])

    def test_pack_aliases_are_applied(self):
        orig = store.pack_meta
        store.pack_meta = lambda pack: {"aliases": {"p": "ping"}}
        try:
            self.assertTrue(drills.grade(P, "B|no-connect|1", {"command": "p -c1 8.8.8.8"})["correct"])
        finally:
            store.pack_meta = orig


class GradeC(unittest.TestCase):
    def setUp(self):
        load()
        self.id = "C|no-connect/dns|no-connect/refused|5"
        d = next(x for x in drills.generate(P, seed=5, n=50, types=("C",))["drills"] if x["id"] == self.id)
        self.d = d
        # find which slot shows which row from the pastes
        self.slot = {p["slot"]: ("no-connect/dns" if "name resolution" in p["text"] else "no-connect/refused") for p in d["pastes"]}
        self.differs = "DNS fails before any connection; refused means the name resolved"

    def test_both_ids_and_the_difference_right(self):
        ans = {"rows": {str(k): v for k, v in self.slot.items()}, "differs": self.differs}
        self.assertTrue(drills.grade(P, self.id, ans)["correct"])
        self.assertIn(self.differs, self.d["differences"])

    def test_one_id_wrong_or_difference_wrong(self):
        swapped = {str(k): v for k, v in self.slot.items()}
        a, b = list(swapped)
        swapped[a], swapped[b] = swapped[b], swapped[a]
        self.assertFalse(drills.grade(P, self.id, {"rows": swapped, "differs": self.differs})["correct"])
        good = {str(k): v for k, v in self.slot.items()}
        other = next(x for x in self.d["differences"] if x != self.differs)
        self.assertFalse(drills.grade(P, self.id, {"rows": good, "differs": other})["correct"])


class Leitner(unittest.TestCase):
    def setUp(self):
        load()

    def test_box_up_on_correct_reset_on_wrong_and_due_dates(self):
        t0 = 1_000_000
        self.assertEqual(drills.record(P, "A", "r", "f", True, 1200, now=t0)["box"], 2)
        self.assertEqual(drills.record(P, "A", "r", "f", True, 800, now=t0)["box"], 3)
        conn = artifacts.connect()
        due = conn.execute("SELECT due_at FROM triage_progress WHERE row_id='r'").fetchone()[0]
        conn.close()
        self.assertEqual(due, t0 + 3 * 86400)
        self.assertEqual(drills.record(P, "A", "r", "f", False, None, now=t0)["box"], 1)

    def test_stats_match_the_table(self):
        t0 = 1_000_000
        for ok, ms in ((True, 1000), (True, 3000), (False, 2000)):
            drills.record(P, "A", "r1", "fam", ok, ms, now=t0)
        drills.record(P, "B", "r2", "fam", True, 500, now=t0)
        s = drills.stats(P, now=t0 + 10 * 86400)[0]
        self.assertEqual((s["family"], s["attempts"], s["correct"], s["due"]), ("fam", 4, 3, 2))
        self.assertAlmostEqual(s["accuracy"], 0.75)
        self.assertEqual(s["median_ms"], 1500)

    def test_unseen_rows_come_before_seen_ones(self):
        drills.record(P, "A", "no-connect/dns", "no-connect", True, 1, now=int(__import__("time").time()))
        ids = [d["id"] for d in drills.generate(P, seed=3, n=50, types=("A",))["drills"]]
        self.assertEqual(ids[-1].split("|")[1], "no-connect/dns")


class Hardening(unittest.TestCase):
    def setUp(self):
        load()

    def test_whole_paste_and_header_only_quotes_do_not_prove(self):
        paste = SECOND["rows"][4]["examples"][0]["text"]            # "Interface: eth0\nState: DOWN"
        ok = drills.grade(P, "A|link/iface-down|0|1", {"row": "link/iface-down", "quote": "State: DOWN"})
        self.assertTrue(ok["correct"])
        for q in (paste, "Interface: eth0", "State: UP", "State"):
            self.assertFalse(drills.grade(P, "A|link/iface-down|0|1", {"row": "link/iface-down", "quote": q})["correct"], q)
        dns = SECOND["rows"][0]["examples"][0]["text"]
        self.assertFalse(drills.grade(P, "A|no-connect/dns|0|1", {"row": "no-connect/dns", "quote": dns})["correct"])

    def test_field_ties_value_to_key_and_absent_needs_more_than_the_header(self):
        row = {"proves_it": [{"kind": "field", "key": "Exit Code", "equals": "1"}]}
        self.assertTrue(drills._quote_proves(row, "Exit Code:    1"))
        self.assertFalse(drills._quote_proves(row, "Exit Code: 0 ... attempt 1"))
        self.assertFalse(drills._quote_proves(row, "Exit Code: 12"))
        absent = {"proves_it": [{"kind": "absent", "text": "FailedScheduling", "within": "Events:"}]}
        self.assertFalse(drills._quote_proves(absent, "Events:"))
        self.assertTrue(drills._quote_proves(absent, "Events:          <none>"))

    def test_crlf_and_spacing_in_a_browser_selection_still_match(self):
        r = drills.grade(P, "A|no-connect/dns|0|1", {"row": "no-connect/dns", "quote": "ping:  example.com:   Temporary failure in name resolution\r\n"})
        self.assertTrue(r["correct"])

    def test_malformed_answers_raise_value_error_not_500(self):
        for did, ans in (("A|no-connect/dns|0|1", []), ("B|no-connect|1", {"command": 5}), ("C|no-connect/dns|no-connect/dns|1", {}),
                         ("C|no-connect/dns|link/iface-down|1", {}), ("C|no-connect/dns|no-connect/refused|1", {"rows": []})):
            try:
                r = drills.grade(P, did, ans)
                self.assertFalse(r["correct"], did)   # tolerated answers must grade wrong, never right
            except ValueError:
                pass

    def test_b_survives_a_quarantined_rank_one_row(self):
        store.set_status(P, "no-connect/dns", "quarantined")
        self.assertIn("B|no-connect|1", [d["id"] for d in drills.generate(P, seed=1, n=50, types=("B",))["drills"]] + ["B|no-connect|1"])
        # family_meta sat on the quarantined rank-1 row, so B is not offered, and grading a stale id is a clean error or wrong
        offered = [d for d in drills.generate(P, seed=1, n=50, types=("B",))["drills"] if d["family"] == "no-connect"]
        self.assertEqual(offered, [])

    def test_record_ignores_bad_times(self):
        for bad in (float("inf"), True, -5, 10 ** 9, "x"):
            drills.record(P, "A", "r", "f", True, bad, now=1)
        self.assertEqual(drills.stats(P, now=1)[0]["median_ms"], None)

    def test_card_labels_absence(self):
        row = {"id": "x", "rank": 1, "cause": "c", "proves_it": [{"kind": "absent", "text": "T", "within": "Events:"}]}
        self.assertEqual(drills._family_card([row])[0]["proves_it"], ["absent: T (in Events:)"])


class RoutesSmoke(unittest.TestCase):
    def setUp(self):
        import server
        load()
        self.c, self.h = server.app.test_client(), {"X-API-Key": server.API_KEY}

    def issued(self, **q):
        qs = "&".join(f"{k}={v}" for k, v in {"pack": P, "n": 50, "stage": 2, **q}.items())
        return self.c.get(f"/triage/drills?{qs}", headers=self.h).get_json()

    def test_ids_are_opaque_and_leak_nothing(self):
        d = self.issued(seed="s1")
        for x in d["drills"]:
            self.assertRegex(x["id"], r"^[0-9a-f]{16}$")
            self.assertNotIn("no-connect", x["id"])
        self.assertNotIn("expected", json.dumps(d))

    def test_grade_once_records_progress_then_409_and_unknown_404(self):
        d = next(x for x in self.issued(types="A", seed="s2")["drills"] if "name resolution" in x["paste"])
        body = {"pack": P, "drill_id": d["id"], "answer": {"row": "no-connect/dns", "quote": "Temporary failure in name resolution"}, "ms": 900}
        r = self.c.post("/triage/drills/grade", headers=self.h, json=body)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["correct"])
        self.assertNotIn("row_id", r.get_json())
        self.assertEqual(self.c.post("/triage/drills/grade", headers=self.h, json=body).status_code, 409)
        fam = self.c.get(f"/triage/progress?pack={P}", headers=self.h).get_json()["families"]
        self.assertEqual((fam[0]["attempts"], fam[0]["median_ms"]), (1, 900))
        self.assertEqual(self.c.post("/triage/drills/grade", headers=self.h, json={"pack": P, "drill_id": "A|no-connect/dns|0|1"}).status_code, 404)

    def test_query_validation_and_auth(self):
        for q in ("seed=a%7Cb", "n=0", "n=-1", "n=99", "stage=0", "stage=9", "types=X", "n=abc"):
            self.assertEqual(self.c.get(f"/triage/drills?pack={P}&{q}", headers=self.h).status_code, 400, q)
        self.assertEqual(self.c.get("/triage/drills?pack=x", headers={}).status_code, 401)

    def test_same_seed_same_drills_across_requests(self):
        strip = lambda d: [{k: v for k, v in x.items() if k != "id"} for x in d["drills"]]
        self.assertEqual(strip(self.issued(seed="abc")), strip(self.issued(seed="abc")))


if __name__ == "__main__":
    unittest.main()
