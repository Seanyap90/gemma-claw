"""TR-4-1/4-2: draft_triage_rows manifest + the triage_draft_lint stage (no model is called here)."""
import json
import os
import tempfile
import unittest

os.environ["ARTIFACTS_DB"] = os.path.join(tempfile.mkdtemp(), "dr.db")
os.environ.setdefault("MEDIA_WORKER_API_KEY", "test")
import server  # noqa: E402

SOURCE = """=== WINDOW 1/1 ===
[00:10] when the name will not resolve you see this
[00:20] $ ping example.com
[00:21] ping: example.com: Temporary failure in name resolution
[01:05] then check the resolver file and fix the address
[01:30] Routing table:
[01:31]   10.0.0.0/24 dev eth0 proto kernel scope link
"""
EX_DNS = "ping: example.com: Temporary failure in name resolution"


def draft(**kw):
    d = {"family": "no-connect", "layer": "host", "rank": 1, "symptom": "cannot reach a host by name",
         "cause": "name resolution fails", "proves_it": [{"kind": "contains", "text": "Temporary failure in name resolution"}],
         "next_command": ["cat /etc/resolv.conf"], "fix": "fix the resolver address",
         "examples": [{"text": EX_DNS}], "source_quote": EX_DNS}
    d.update(kw)
    return d


def run(rows, text=SOURCE, sid="vid1"):
    ctx = {"windowed": {"text": text}, "input": {"source_id": sid}}
    ctx["drafts"] = {"triage_rows": rows}
    ctx["verified"] = server.verbatim_quotes(ctx, sid, {"source": "drafts", "against": ["windowed.text"], "lists": ["triage_rows"], "field": "source_quote"})
    return server.DETERMINISTIC_FNS["triage_draft_lint"](ctx, sid)


class Manifest(unittest.TestCase):
    def test_manifest_validates_and_scope_taxonomy_is_unchanged(self):  # BC-3
        m = server.load_manifest("draft_triage_rows")
        server.validate_manifest(m)
        self.assertEqual(m["input"]["scope"], "source")
        self.assertEqual(m["input"]["text_input"]["max_chars"], 60000)
        self.assertEqual(set(server.ALLOWED_SCOPES), {"source", "passage_set", "answer", "knowledge"})
        self.assertEqual(m["status"], "proposed")

    def test_stage_fn_registered_and_unregistered_error_when_missing(self):
        self.assertIn("triage_draft_lint", server.DETERMINISTIC_FNS)
        saved = dict(server.DETERMINISTIC_FNS)
        try:
            del server.DETERMINISTIC_FNS["triage_draft_lint"]
            with self.assertRaisesRegex(RuntimeError, "unregistered deterministic fn"):
                server._run_stage_deterministic({"fn": "triage_draft_lint"}, {}, {}, {}, "r")
        finally:
            server.DETERMINISTIC_FNS.update(saved)

    def test_prompt_and_schemas_resolve(self):
        server._load_prompt("prompts/triage_draft.md")
        for s in ("schemas/triage_draft.schema.json", "schemas/triage_rows.schema.json"):
            server._load_schema(s)


class DraftLint(unittest.TestCase):
    def test_good_draft_becomes_a_draft_row_with_anchor_and_clean_lint(self):
        out = run([draft()])
        r = out["triage_rows"][0]
        self.assertEqual((r["status"], r["pack"], r["id"], r["docs"]), ("draft", "draft", "no-connect/name-resolution-fails", "none-known"))
        self.assertEqual(r["sources"], [{"source_id": "vid1", "t_sec": 21, "quote": EX_DNS}])
        self.assertEqual(r["examples"][0]["from"], {"source_id": "vid1", "t_sec": 21})
        self.assertEqual(r["lint_issues"], [])

    def test_unverifiable_text_is_dropped_everywhere(self):
        out = run([
            draft(source_quote="a line the source never says"),                                   # row dropped by verbatim_quotes
            draft(cause="other", proves_it=[{"kind": "contains", "text": "invented output"}]),     # no proof left -> dropped
            draft(cause="third", proves_it=[{"kind": "contains", "text": "Temporary failure in name resolution"},
                                            {"kind": "contains", "text": "made up line"}],
                  examples=[{"text": "made up paste"}, {"text": EX_DNS}]),
        ])
        self.assertEqual([r["cause"] for r in out["triage_rows"]], ["third"])
        r = out["triage_rows"][0]
        self.assertEqual([p["text"] for p in r["proves_it"]], ["Temporary failure in name resolution"])
        self.assertEqual(len(r["examples"]), 1)
        self.assertEqual(out["dropped"], {"quote": 1, "no_proof": 1})

    def test_absent_item_needs_a_verbatim_section_marker(self):
        ok = run([draft(proves_it=[{"kind": "absent", "text": "default via", "within": "Routing table:"}])])
        self.assertEqual(ok["triage_rows"][0]["proves_it"][0]["within"], "Routing table:")
        bad = run([draft(proves_it=[{"kind": "absent", "text": "default via", "within": "Nonexistent:"}])])
        self.assertEqual(bad["triage_rows"], [])

    def test_missing_pieces_show_up_as_lint_issues_not_as_invented_values(self):
        r = run([draft(fix="", next_command=[])])["triage_rows"][0]
        self.assertIn("schema", {i["code"] for i in r["lint_issues"]})
        self.assertEqual((r["fix"], r["next_command"]), ("", []))
        r = run([draft(examples=[])])["triage_rows"][0]
        self.assertIn("no-example", {i["code"] for i in r["lint_issues"]})

    def test_ids_are_deduplicated_and_pasted_text_has_a_source_id(self):
        out = run([draft(), draft()], sid=None)
        self.assertEqual([r["id"] for r in out["triage_rows"]], ["no-connect/name-resolution-fails", "no-connect/name-resolution-fails-2"])
        self.assertEqual(out["triage_rows"][0]["sources"][0]["source_id"], "pasted")

    def test_degrades_to_none_without_model_output(self):
        self.assertIsNone(server.DETERMINISTIC_FNS["triage_draft_lint"]({"windowed": {"text": SOURCE}}, "v"))

    def test_nothing_is_ever_active(self):
        for r in run([draft(), draft(cause="b")])["triage_rows"]:
            self.assertEqual(r["status"], "draft")


if __name__ == "__main__":
    unittest.main()
