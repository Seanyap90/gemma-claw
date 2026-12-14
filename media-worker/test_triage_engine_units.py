"""TR-1-1..1-5, 1-9: triage engine tests (schema, store, seed, matcher, lint).
The same engine tests run against two packs: the probe pack (test data) and the
second-topic fixture pack shipped under packs/_fixture_second_topic.json."""
import copy
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["ARTIFACTS_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")
import artifacts  # noqa: E402
artifacts.ARTIFACTS_DB = os.environ["ARTIFACTS_DB"]
from capabilities.triage import lint, match, store  # noqa: E402

PROBE = json.load(open(os.path.join(HERE, "testdata_triage", "probe_pack.json")))
CASES = json.load(open(os.path.join(HERE, "testdata_triage", "probe_cases.json")))
SECOND = json.load(open(os.path.join(HERE, "capabilities", "triage", "packs", "_fixture_second_topic.json")))
PACKS = {"probe": PROBE, "netfix": SECOND}


def fresh_db():
    artifacts.ARTIFACTS_DB = os.path.join(tempfile.mkdtemp(), "t.db")
    artifacts.init_db()
    store.reset_ready()
    store.ensure_tables()


def rows_of(doc):
    return [dict(copy.deepcopy(r), pack=doc["pack"]) for r in doc["rows"]]


class Schema(unittest.TestCase):
    def good(self):
        return copy.deepcopy(PROBE["rows"][0])

    def test_valid_rows_pass_in_both_packs(self):
        for doc in PACKS.values():
            for r in doc["rows"]:
                self.assertEqual(store.validate_row(r), [], r["id"])

    def test_field_level_errors(self):
        r = self.good()
        r["rank"] = 0
        r["status"] = "bogus"
        del r["fix"]
        r["proves_it"] = [{"kind": "contains"}, {"kind": "nope"}, {"kind": "regex", "pattern": "("}]
        r["next_command"] = []
        fields = {e["field"] for e in store.validate_row(r)}
        for f in ("rank", "status", "fix", "proves_it[0].text", "proves_it[1].kind", "proves_it[2].pattern", "next_command"):
            self.assertIn(f, fields)

    def test_docs_none_known_allowed_but_other_strings_not(self):
        r = self.good()
        r["docs"] = "none-known"
        self.assertEqual(store.validate_row(r), [])
        r["docs"] = [{"url": "x"}]
        self.assertTrue(store.validate_row(r))


class Store(unittest.TestCase):
    def setUp(self):
        fresh_db()

    def test_tables_created_idempotently(self):
        store.reset_ready(); store.ensure_tables(); store.reset_ready(); store.ensure_tables()
        conn = artifacts.connect()
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        conn.close()
        self.assertTrue(set(store.TABLES) <= names)

    def test_import_snapshot_neither_clears_nor_reads_triage_tables(self):  # BC-2
        store.put_row(dict(rows_of(SECOND)[0]), status="draft")
        conn = artifacts.connect()
        conn.execute("INSERT INTO triage_progress (pack,row_id,drill_type,family,updated_at) VALUES ('netfix','x','A','f',1)")
        conn.commit(); conn.close()
        artifacts.import_snapshot({"kind": artifacts.SNAPSHOT_KIND, "version": artifacts.SNAPSHOT_VERSION,
                                   "notes": [], "folders": [], "cards": [], "chat": []})
        conn = artifacts.connect()
        n_rows = conn.execute("SELECT COUNT(*) FROM triage_rows").fetchone()[0]
        n_prog = conn.execute("SELECT COUNT(*) FROM triage_progress").fetchone()[0]
        conn.close()
        self.assertEqual((n_rows, n_prog), (1, 1))
        self.assertFalse(set(store.TABLES) & set(artifacts.TABLES))

    def test_seed_edit_survives_reseed_and_new_row_imported_once(self):  # ADR-TR2
        path = os.path.join(tempfile.mkdtemp(), "p.json")
        doc = copy.deepcopy(SECOND)
        json.dump(doc, open(path, "w"))
        store.import_seeds([path])
        first = store.get_row("netfix", "no-connect/dns")
        edited = dict(first, fix="EDITED")
        store.put_row(edited)
        # a newer seed version of that row + one brand-new row
        doc["rows"][0]["version"] = 2
        doc["rows"][0]["fix"] = "SEED-NEW"
        new = copy.deepcopy(doc["rows"][1]); new["id"] = "no-connect/extra"
        doc["rows"].append(new)
        json.dump(doc, open(path, "w"))
        store.import_seeds([path]); store.import_seeds([path])
        row = store.get_row("netfix", "no-connect/dns")
        self.assertEqual(row["fix"], "EDITED")
        self.assertTrue(row["seed_update"])
        self.assertIsNotNone(store.get_row("netfix", "no-connect/extra"))
        self.assertEqual(len([r for r in store.list_rows("netfix") if r["id"] == "no-connect/extra"]), 1)

    def test_put_row_bumps_version_and_clears_flag(self):
        r = rows_of(SECOND)[0]
        a = store.put_row(r); b = store.put_row(r)
        self.assertEqual((a["version"], b["version"]), (1, 2))

    def test_fixture_pack_is_not_seeded_by_default(self):
        self.assertFalse([p for p in store.seed_files() if os.path.basename(p).startswith("_")])


class Matcher(unittest.TestCase):
    def ids(self, doc, text, **kw):
        res = match.match(rows_of(doc), text, **kw)
        return sorted(m["row"] for m in res["matches"]), sorted(u["row"] for u in res["unknown"]), res

    def test_probe_eleven_cases(self):
        gold = {"pend-cpu": "pending/insufficient-resources", "pend-sel": "pending/selector",
                "pend-sched": "pending/no-scheduler", "crash-oom": "crash/oom", "crash-probe": "crash/liveness",
                "pend-taint": "pending/taint", "pend-pvc": "pending/pvc", "crash-127": "crash/bad-command",
                "crash-app": "crash/app-error", "node-kubelet": None, "api-down": None}
        self.assertEqual(set(gold), set(CASES))
        for case, want in gold.items():
            m, u, _ = self.ids(PROBE, CASES[case])
            self.assertEqual(m, [want] if want else [], (case, m, u))
            self.assertEqual(u, [], case)

    def test_control_plane_taint_alone_is_not_the_cause(self):
        m, _, _ = self.ids(PROBE, CASES["pend-cpu"])
        self.assertNotIn("pending/taint", m)

    def test_absent_unknown_when_section_missing(self):
        text = "pod nginx is Pending\nno describe output here"
        m, u, _ = self.ids(PROBE, text)
        self.assertEqual(m, [])
        self.assertEqual(u, ["pending/no-scheduler"])

    def test_absent_unknown_on_collapse_and_cap_markers(self):
        for marker in ("[KnowledgeOS: 12 more lines like this one, differing only in numbers/ids, collapsed]",
                       "[... KnowledgeOS omitted 40 lines here to fit the model's context; ]"):
            text = CASES["pend-sched"] + "\n" + marker
            m, u, res = self.ids(PROBE, text)
            self.assertEqual(m, [])
            self.assertEqual(u, ["pending/no-scheduler"])
            self.assertTrue(res["truncated"])

    def test_absent_unknown_when_caller_says_truncated_or_text_over_cap(self):
        m, u, _ = self.ids(PROBE, CASES["pend-sched"], truncated=True)
        self.assertEqual((m, u), ([], ["pending/no-scheduler"]))
        m, u, res = self.ids(PROBE, CASES["pend-sched"] + "\n" + "x" * (match.MAX_TEXT_CHARS + 1))
        self.assertEqual((m, u, res["truncated"]), ([], ["pending/no-scheduler"], True))

    def test_non_absent_rows_still_match_when_truncated(self):
        m, _, _ = self.ids(PROBE, CASES["crash-oom"], truncated=True)
        self.assertEqual(m, ["crash/oom"])

    def test_absent_is_scoped_to_its_section(self):
        # the word appears OUTSIDE the Events section: still absent inside it
        text = "Pending\nNote: FailedScheduling was seen earlier\nEvents:  <none>"
        m, _, _ = self.ids(PROBE, text)
        self.assertEqual(m, ["pending/no-scheduler"])

    def test_non_active_rows_never_match(self):
        rows = rows_of(SECOND)
        rows[0]["status"] = "draft"
        res = match.match(rows, SECOND["rows"][0]["examples"][0]["text"])
        self.assertEqual(res["matches"], [])

    def test_second_topic_each_example_matches_only_its_row(self):
        for r in SECOND["rows"]:
            for ex in r["examples"]:
                m, u, _ = self.ids(SECOND, ex["text"])
                self.assertEqual(m, [r["id"]], r["id"])
                # an absent-only row reports `unknown` for any paste without its marker (I-TR5), nothing else does
                self.assertLessEqual(set(u), {"no-connect/no-default-route"}, r["id"])

    def test_second_topic_field_and_absent(self):
        m, _, _ = self.ids(SECOND, "Interface: eth0\nState: UP")
        self.assertEqual(m, [])
        m, _, _ = self.ids(SECOND, "Routing table:\n  default via 10.0.0.1 dev eth0")
        self.assertEqual(m, [])

    def test_quotes_are_lines_of_the_paste(self):
        res = match.match(rows_of(PROBE), CASES["crash-oom"])
        self.assertTrue(res["matches"][0]["quotes"])
        for q in res["matches"][0]["quotes"]:
            self.assertIn(q, CASES["crash-oom"])

    def test_no_model_is_imported(self):
        src = open(os.path.join(HERE, "capabilities", "triage", "match.py")).read()
        for word in ("llm", "openai", "call_text_llm"):
            self.assertNotIn(word, src.lower())


class ReviewFixes(unittest.TestCase):
    def setUp(self):
        fresh_db()

    def test_flush_left_events_section_is_unknown_not_absent(self):
        text = "Pending\nEvents:\nWarning FailedScheduling 12s default-scheduler 0/3 nodes"
        res = match.match(rows_of(PROBE), text)
        self.assertEqual([m["row"] for m in res["matches"]], [])
        self.assertIn("pending/no-scheduler", [u["row"] for u in res["unknown"]])

    def test_every_section_is_checked_and_prose_is_not_a_header(self):
        two = "Pending\nEvents:  <none>\nEvents:\n  Warning FailedScheduling 1s x"
        self.assertEqual(match.match(rows_of(PROBE), two)["matches"], [])
        prose = "Pending\nsee Events: below\nnothing else"
        self.assertEqual([u["row"] for u in match.match(rows_of(PROBE), prose)["unknown"]], ["pending/no-scheduler"])

    def test_item_values_must_be_non_empty_strings_and_patterns_bounded(self):
        for bad in ({"kind": "contains", "text": 123}, {"kind": "contains", "text": ""},
                    {"kind": "regex", "pattern": ""}, {"kind": "regex", "pattern": 5},
                    {"kind": "regex", "pattern": "a" * 301}, {"kind": "absent", "text": "", "within": "x"}):
            r = copy.deepcopy(rows_of(PROBE)[0]); r["proves_it"] = [bad]
            self.assertTrue(store.validate_row(r), bad)

    def test_docs_empty_list_rejected(self):
        r = rows_of(PROBE)[0]; r["docs"] = []
        self.assertTrue(store.validate_row(r))

    def test_accepted_seed_update_is_not_offered_again(self):
        path = os.path.join(tempfile.mkdtemp(), "p.json")
        doc = copy.deepcopy(SECOND); json.dump(doc, open(path, "w")); store.import_seeds([path])
        doc["rows"][0]["version"] = 2; json.dump(doc, open(path, "w")); store.import_seeds([path])
        row = store.get_row("netfix", "no-connect/dns"); self.assertTrue(row["seed_update"])
        store.put_row(row)
        store.import_seeds([path])
        self.assertFalse(store.get_row("netfix", "no-connect/dns")["seed_update"])

    def test_bad_seed_pack_does_not_block_others_and_failing_active_seed_lands_as_draft(self):
        d = tempfile.mkdtemp()
        bad = os.path.join(d, "bad.json"); json.dump({"pack": "bad", "rows": [{"id": "x"}]}, open(bad, "w"))
        good = copy.deepcopy(SECOND); good["rows"][0]["examples"] = [{"text": "nope", "from": "authored"}]
        gp = os.path.join(d, "good.json"); json.dump(good, open(gp, "w"))
        store.import_seeds([bad, gp])
        self.assertEqual(store.get_row("netfix", "no-connect/dns")["status"], "draft")
        self.assertEqual(store.get_row("netfix", "no-connect/refused")["status"], "active")


class Lint(unittest.TestCase):
    def test_clean_packs_pass(self):
        for name, doc in PACKS.items():
            rep = lint.lint_pack(rows_of(doc))
            self.assertTrue(rep["ok"], (name, rep["issues"]))

    def test_probe_collision_is_detected(self):
        """The probe's own failure: app-error and bad-command both claim 'no such file or directory'."""
        rows = rows_of(PROBE)
        for r in rows:
            if r["id"] == "crash/bad-command":
                r["proves_it"] = [{"kind": "contains", "text": "no such file or directory"}]
                r["examples"] = [{"text": CASES["crash-app"], "from": "authored"}]
            if r["id"] == "crash/app-error":
                r["proves_it"] = [{"kind": "contains", "text": "no such file or directory"}]
        rep = lint.lint_pack(rows)
        self.assertFalse(rep["ok"])
        codes = {(i["row"], i["code"]) for i in rep["issues"]}
        self.assertIn(("crash/app-error", "collision"), codes)
        self.assertIn(("crash/bad-command", "collision"), codes)

    def test_example_must_match_its_own_row(self):
        rows = rows_of(SECOND)
        rows[0]["examples"] = [{"text": "nothing relevant", "from": "authored"}]
        self.assertIn("example-no-match", {i["code"] for i in lint.lint_pack(rows)["issues"]})

    def test_absent_only_row_needs_marker_in_every_example(self):
        rows = rows_of(SECOND)
        r = next(x for x in rows if x["id"] == "no-connect/no-default-route")
        r["examples"].append({"text": "10.0.0.0/24 dev eth0", "from": "authored"})
        codes = {i["code"] for i in lint.lint_pack(rows)["issues"]}
        self.assertIn("absent-no-marker", codes)

    def test_completeness_itr6(self):
        rows = rows_of(SECOND)
        rows[0]["sources"] = []
        rows[1]["examples"] = []
        codes = {i["code"] for i in lint.lint_pack(rows)["issues"]}
        self.assertTrue({"no-source", "no-example"} <= codes, codes)

    def test_dangling_confused_with_and_family_first_command(self):
        rows = rows_of(SECOND)
        rows[0]["confused_with"] = [{"row": "nope/x", "differs": "d"}]
        del rows[0]["family_meta"]
        codes = {i["code"] for i in lint.lint_pack(rows)["issues"]}
        self.assertTrue({"dangling-confused-with", "family-first-command"} <= codes, codes)


if __name__ == "__main__":
    unittest.main()
