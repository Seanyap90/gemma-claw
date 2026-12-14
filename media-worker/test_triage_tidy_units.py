"""Neat lines for run-together terminal text: whitespace-only change, idempotent, used by drafts, drills and the route."""
import json
import os
import tempfile
import unittest

os.environ["ARTIFACTS_DB"] = os.path.join(tempfile.mkdtemp(), "td.db")
os.environ.setdefault("MEDIA_WORKER_API_KEY", "test")
import artifacts  # noqa: E402
from capabilities.triage import drills, store, tidy  # noqa: E402

ONE = ('controlplane:~$ k create ns argocd namespace/argocd created controlplane:~$ helm add repo argo '
       'https://argoproj.github.io/argo-helm Error: unknown command "add" for "helm"')


class Tidy(unittest.TestCase):
    def test_prompts_and_errors_start_lines(self):
        self.assertEqual(tidy.tidy(ONE).split("\n"), [
            "controlplane:~$ k create ns argocd namespace/argocd created",
            "controlplane:~$ helm add repo argo https://argoproj.github.io/argo-helm",
            'Error: unknown command "add" for "helm"'])

    def test_only_whitespace_changes_and_it_is_idempotent(self):
        for s in (ONE, "Master-->k get nodes NAME STATUS ROLES AGE VERSION master Ready Master-->ssh x",
                  "2026-12-14T10:01:02Z INFO a 2026-12-14T10:01:03Z FATAL b", "$ ping x\nping: x: failed", "", "plain words only"):
            t = tidy.tidy(s)
            self.assertEqual(" ".join(t.split()), " ".join(s.split()))
            self.assertEqual(tidy.tidy(t), t)

    def test_a_table_header_splits_once_where_it_begins(self):
        t = tidy.tidy("Master-->k get nodes NAME STATUS ROLES AGE VERSION master Ready control-plane 8d")
        self.assertEqual(t.split("\n"), ["Master-->k get nodes", "NAME STATUS ROLES AGE VERSION master Ready control-plane 8d"])

    def test_a_timestamp_then_a_level_word_is_one_line(self):
        t = tidy.tidy("2026-12-14T10:01:02Z FATAL open /x: no such file or directory")
        self.assertEqual(t.count("\n"), 0)


class Used(unittest.TestCase):
    def test_a_drill_shows_neat_lines_and_still_grades_the_clicked_line(self):
        artifacts.ARTIFACTS_DB = os.path.join(tempfile.mkdtemp(), "td2.db")
        artifacts.init_db(); store.reset_ready(); store.ensure_tables()
        here = os.path.dirname(os.path.abspath(__file__))
        row = json.load(open(os.path.join(here, "capabilities", "triage", "packs", "_fixture_second_topic.json")))["rows"][0]
        row = dict(row, pack="netfix", examples=[{"text": "$ ping example.com ping: example.com: Temporary failure in name resolution controlplane:~$ done", "from": "authored"}])
        store.put_row(row)
        d = next(x for x in drills.generate("netfix", seed="t", n=20, types=("A",))["drills"] if x["id"].startswith("A|no-connect/dns"))
        self.assertGreater(d["paste"].count("\n"), 0)
        line = next(l for l in d["paste"].split("\n") if "Temporary failure" in l)
        r = drills.grade("netfix", d["id"], {"row": "no-connect/dns", "quote": line})
        self.assertTrue(r["correct"], line)

    def test_route(self):
        import server
        c, h = server.app.test_client(), {"X-API-Key": server.API_KEY}
        self.assertEqual(c.post("/triage/tidy", headers=h, json={"text": ONE}).get_json()["text"].count("\n"), 2)
        self.assertEqual(c.post("/triage/tidy", headers=h, json={}).status_code, 400)
        self.assertEqual(c.post("/triage/tidy", json={"text": "x"}).status_code, 401)


if __name__ == "__main__":
    unittest.main()
