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
[01:06] $ cat /etc/resolv.conf
[01:30] Routing table:
[01:31]   10.0.0.0/24 dev eth0 proto kernel scope link
"""
EX_DNS = "ping: example.com: Temporary failure in name resolution"


def draft(**kw):
    d = {"family": "no-connect", "layer": "host", "rank": 1, "symptom": "cannot reach a host by name",
         "cause": "name resolution fails", "proves_it": [{"kind": "contains", "text": "Temporary failure in name resolution"}],
         "next_command": ["cat /etc/resolv.conf"], "fix": "fix the resolver address",
         "examples": [{"text": EX_DNS}]}
    d.update(kw)
    return d


def run(rows, text=SOURCE, sid="vid1"):
    ctx = {"windowed": {"text": text}, "input": {"source_id": sid}}
    ctx["drafts"] = {"triage_rows": rows}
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
        self.assertEqual(r["sources"], [{"source_id": "vid1", "t_sec": 21, "quote": "Temporary failure in name resolution"}])
        self.assertEqual(r["examples"][0]["from"], {"source_id": "vid1", "t_sec": 21})
        self.assertEqual(r["lint_issues"], [])

    def test_unverifiable_text_is_dropped_everywhere(self):
        out = run([
            draft(cause="other", proves_it=[{"kind": "contains", "text": "invented output"}]),     # no proof left -> dropped
            draft(cause="third", proves_it=[{"kind": "contains", "text": "Temporary failure in name resolution"},
                                            {"kind": "contains", "text": "made up line"}],
                  examples=[{"text": "made up paste"}, {"text": EX_DNS}]),
        ])
        self.assertEqual([r["cause"] for r in out["triage_rows"]], ["third"])
        r = out["triage_rows"][0]
        self.assertEqual([p["text"] for p in r["proves_it"]], ["Temporary failure in name resolution"])
        self.assertEqual(len(r["examples"]), 1)
        self.assertEqual(out["dropped"], {"no_proof": 1, "commands": 0})

    def test_absent_item_needs_a_verbatim_section_marker(self):
        ok = run([draft(proves_it=[{"kind": "absent", "text": "default via", "within": "Routing table:"}])])
        self.assertEqual(ok["triage_rows"][0]["proves_it"][0]["within"], "Routing table:")
        bad = run([draft(proves_it=[{"kind": "absent", "text": "default via", "within": "Nonexistent:"}])])
        self.assertEqual(bad["triage_rows"], [])

    def test_stored_text_is_the_sources_own_wording_not_the_models(self):
        r = run([draft(proves_it=[{"kind": "contains", "text": "temporary FAILURE in   name resolution"}])])["triage_rows"][0]
        self.assertEqual(r["proves_it"][0]["text"], "Temporary failure in name resolution")
        self.assertEqual(r["sources"][0]["quote"], "Temporary failure in name resolution")  # the anchor is the proof itself

    def test_a_pipeline_is_cut_at_the_pipe_and_stays_verbatim(self):
        src = SOURCE + "[02:00] $ cat /etc/resolv.conf | grep nameserver\n"
        r = run([draft(next_command=["cat /etc/resolv.conf | grep nameserver"])], text=src)["triage_rows"][0]
        self.assertEqual(r["next_command"], ["cat /etc/resolv.conf"])

    def test_siblings_are_linked_with_a_difference_built_from_their_own_proofs(self):
        src = SOURCE + "[02:00] $ ping 10.0.0.9\n[02:01] Connection refused\n"
        out = run([draft(), draft(cause="port closed", proves_it=[{"kind": "contains", "text": "Connection refused"}], examples=[])], text=src)["triage_rows"]
        a, b = out
        self.assertEqual([c["row"] for c in a["confused_with"]], [b["id"]])
        self.assertIn("Temporary failure in name resolution", a["confused_with"][0]["differs"])
        self.assertIn("Connection refused", a["confused_with"][0]["differs"])
        self.assertEqual(run([draft()])["triage_rows"][0]["confused_with"], [])

    def test_a_trailing_example_specific_name_is_dropped_from_commands(self):
        src = SOURCE + "[02:00] $ kubectl describe pod web-7d9\n"
        r = run([draft(next_command=["kubectl describe pod web-7d9", "ping -c1 example.com"])], text=src)["triage_rows"][0]
        self.assertEqual(r["next_command"], ["kubectl describe pod"])  # the second command is not in the source: dropped

    def test_rank_one_row_of_each_family_gets_a_first_command_default(self):
        out = run([draft(rank=2, cause="second one", next_command=["cat /etc/resolv.conf"]), draft(rank=1, cause="first one")])["triage_rows"]
        by = {r["cause"]: r for r in out}
        self.assertEqual(by["first one"]["family_meta"], {"first_command": ["cat /etc/resolv.conf"]})
        self.assertNotIn("family_meta", by["second one"])

    def test_edge_noise_is_trimmed_but_the_text_stays_verbatim(self):
        src = SOURCE + "[02:00] 0/3 nodes are available: 3 Insufficient cpu. preemption: none\n"
        r = run([draft(proves_it=[{"kind": "contains", "text": "3 Insufficient cpu."}])], text=src)["triage_rows"][0]
        self.assertEqual(r["proves_it"][0]["text"], "Insufficient cpu")
        self.assertIn(r["proves_it"][0]["text"], src)

    def test_commands_must_be_in_the_source_and_short_proofs_are_dropped(self):
        r = run([draft(next_command=["cat /etc/resolv.conf", "rm -rf /"])])["triage_rows"][0]
        self.assertEqual(r["next_command"], ["cat /etc/resolv.conf"])
        out = run([draft(proves_it=[{"kind": "contains", "text": "ping"}])])
        self.assertEqual(out["triage_rows"], [])

    def test_renderer_scaffolding_is_not_source_text(self):
        src = SOURCE + "(no indexed content in this window)\n=== WINDOW 9/9 ===\n"
        out = run([draft(proves_it=[{"kind": "absent", "text": "default via", "within": "=== WINDOW 1/1 ==="}])], text=src)
        self.assertEqual(out["triage_rows"], [])
        out = run([draft(proves_it=[{"kind": "contains", "text": "=== WINDOW 1/1 ==="}])], text=src)
        self.assertEqual(out["triage_rows"], [])

    def test_an_absence_sign_that_is_present_in_the_section_is_dropped(self):
        src = SOURCE + "[02:00] Routes:\n[02:01]   default via 10.0.0.1 dev eth0\n"
        out = run([draft(proves_it=[{"kind": "absent", "text": "default via", "within": "Routes:"}])], text=src)
        self.assertEqual(out["triage_rows"], [])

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
