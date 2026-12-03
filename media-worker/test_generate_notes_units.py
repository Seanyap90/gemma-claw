"""generate_notes v3 (2026-11-23): whole-video notes, repeatable, no call re-emits the note.
Run in the media-worker image (needs MEDIA_WORKER_API_KEY set for server import paths that check it)."""
import glob, json, os, unittest
os.environ.setdefault("ARTIFACTS_DB", "/tmp/gn-test-artifacts.db")
import server

HERE = os.path.dirname(os.path.abspath(__file__))


def windowed(n_windows, lines_per_window=8, words=60):
    """A digest shaped like render/window output: 180 s windows, [mm:ss] lines."""
    out = [f"=== WHOLE-VIDEO DIGEST — x chunks, span [00:00]–[{n_windows * 3:02d}:00], {n_windows} window(s) of 180s ==="]
    for w in range(n_windows):
        lo = w * 180
        out.append(f"=== WINDOW {w + 1}/{n_windows} — [{lo // 60:02d}:{lo % 60:02d}]–[{(lo + 180) // 60:02d}:{(lo + 180) % 60:02d}] ===")
        for k in range(lines_per_window):
            s = lo + k * 20
            out.append(f"[{s // 60:02d}:{s % 60:02d}] " + ("word " * words).strip())
        out.append("")
    return "\n".join(out)


class ChunkParity(unittest.TestCase):
    def test_matches_frontend_chunkByTokens_on_real_digests(self):
        files = glob.glob(os.path.join(HERE, "testdata_chunk", "*.json"))
        self.assertGreaterEqual(len(files), 3)
        for f in files:
            d = json.load(open(f))
            self.assertEqual(server.chunk_by_tokens(d["text"], 6000, 150), d["chunks"], os.path.basename(f))

    def test_edges(self):
        self.assertEqual(server.chunk_by_tokens("", 6000), [])
        self.assertEqual(server.chunk_by_tokens("short", 6000), ["short"])
        self.assertEqual(server.estimate_tokens("abcde"), 2)


class Coverage(unittest.TestCase):
    def test_required_windows_and_uncovered(self):
        text = windowed(3)
        need = server._required_windows(text, 3)
        self.assertEqual(need, [(0, 180), (180, 360), (360, 540)])
        self.assertEqual(server._uncovered(need, "- a [00:20]\n- b [06:40]"), [(180, 360)])
        self.assertEqual(server._uncovered(need, ""), need)

    def test_sparse_and_empty_windows_not_required(self):
        text = ("=== WINDOW 1/2 — [00:00]–[03:00] ===\n(no indexed content in this window — say so)\n"
                "=== WINDOW 2/2 — [03:00]–[06:00] ===\n[03:01] a\n[03:05] b\n")
        self.assertEqual(server._required_windows(text, 3), [])
        self.assertEqual(server._required_windows(text, 2), [(180, 360)])

    def test_minutes_past_59(self):
        self.assertEqual(server._note_ts_secs("[75:02] x [00:01]"), {4502, 1})

    def test_anchor_lists_count_each_member_and_bare_times_do_not(self):
        self.assertEqual(server._note_ts_secs("a [10:31, 10:40,10:46] b"), {631, 640, 646})
        self.assertEqual(server._note_ts_secs("runs at 10:31 daily, see [x]"), set())

    def test_takeaway_with_one_invented_anchor_in_a_list_is_dropped(self):
        _, take = server._parse_frame("Ov.\n## Key Takeaways\n- ok [01:00, 02:00]\n- bad [01:00, 09:59]", {60, 120})
        self.assertEqual(take, ["- ok [01:00, 02:00]"])


class Frame(unittest.TestCase):
    def test_parse_drops_headings_and_ungrounded_takeaways(self):
        frame = ("# Title\nThis covers A then B.\n\n## Key Takeaways\n- real one [01:00]\n"
                 "- invented anchor [09:59]\n- no anchor\nnot a bullet")
        ov, take = server._parse_frame(frame, {60})
        self.assertEqual(ov, "This covers A then B.")
        self.assertEqual(take, ["- real one [01:00]", "- no anchor"])

    def test_parse_empty(self):
        self.assertEqual(server._parse_frame(None, set()), ("", []))
        self.assertEqual(server._parse_frame("just a paragraph", set()), ("just a paragraph", []))


class Generate(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.orig = server.call_text_llm_plain
        def fake(system, user, max_tokens, temperature, timeout=240, seed=None):
            self.calls.append({"system": system, "user": user, "max_tokens": max_tokens, "seed": seed})
            if self.fail_on and self.fail_on(system, seed):
                return None
            return self.reply(system, user, seed)
        server.call_text_llm_plain = fake
        self.fail_on = None
        self.reply = self.cover_all
        self.stage = server.load_manifest("generate_notes")["stages"][2]
        self.mr = self.stage["map_reduce"]

    def tearDown(self):
        server.call_text_llm_plain = self.orig

    @staticmethod
    def cover_all(system, user, seed):
        """Section notes citing the first anchor of every window in the chunk; a frame answer."""
        if "Do NOT rewrite" in system:
            return "Overview sentence.\n\n## Key Takeaways\n- takeaway [00:00]"
        heads = server._NOTE_WINDOW_RE.findall(user)
        return "\n".join(f"## Topic {m}:{s}\n- point [{m}:{s}]" for m, s, _, _ in heads) or "## T\n- p [00:00]"

    def ctx(self, text):
        return {"windowed": {"text": text}}

    def test_single_chunk_one_pass_seeded(self):
        out = server._run_llm_map_reduce(self.stage, self.ctx(windowed(1)))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0]["max_tokens"], 16000)
        self.assertEqual(self.calls[0]["seed"], self.mr["seed"])
        self.assertIn("## Topic 00:00", out["markdown"])

    def test_sections_verbatim_framed_no_rewrite(self):
        text = windowed(30)
        n = len(server.chunk_by_tokens(text, 6000, 150))
        self.assertGreater(n, 1)
        out = server._run_llm_map_reduce(self.stage, self.ctx(text))["markdown"]
        self.assertEqual(len(self.calls), n + 1)                       # n sections + 1 frame, no reduce
        for k, c in enumerate(self.calls[:n]):
            self.assertIn(f"section {k + 1} of {n}", c["system"])
            self.assertNotIn("{{", c["system"] + c["user"])
            self.assertEqual(c["seed"], self.mr["seed"] + k)
        self.assertEqual(self.calls[-1]["max_tokens"], self.mr["frame_max_tokens"])
        for c in self.calls[:n]:                                       # every section survives verbatim
            self.assertIn(self.cover_all(c["system"], c["user"], None), out)
        self.assertTrue(out.startswith("Overview sentence."))
        self.assertTrue(out.endswith("## Key Takeaways\n- takeaway [00:00]"))
        self.assertEqual(len(server._uncovered(server._required_windows(text, 3), out)), 0)

    def test_coverage_retry_with_fixed_second_seed(self):
        text = windowed(30)
        base = self.mr["seed"]
        def reply(system, user, seed):
            if "Do NOT rewrite" in system or seed != base:            # chunk 1's first try skips windows
                return self.cover_all(system, user, seed)
            return "## Only intro\n- point [00:00]"
        self.reply = reply
        out = server._run_llm_map_reduce(self.stage, self.ctx(text))["markdown"]
        seeds = [c["seed"] for c in self.calls]
        self.assertEqual(seeds[:2], [base, base + self.mr["retry_seed_offset"]])
        self.assertNotIn("## Only intro", out)

    def test_retry_that_is_not_better_keeps_first(self):
        text = windowed(30)
        self.reply = lambda system, user, seed: ("Ov.\n## Key Takeaways\n- t" if "Do NOT rewrite" in system
                                                 else f"## Sec {seed}\n- nothing cited")
        out = server._run_llm_map_reduce(self.stage, self.ctx(text))["markdown"]
        self.assertIn(f"## Sec {self.mr['seed']}\n", out)
        self.assertNotIn(f"## Sec {self.mr['seed'] + self.mr['retry_seed_offset']}\n", out)

    def test_repeatable(self):
        text = windowed(30)
        a = server._run_llm_map_reduce(self.stage, self.ctx(text))
        seeds_a = [c["seed"] for c in self.calls]
        self.calls.clear()
        b = server._run_llm_map_reduce(self.stage, self.ctx(text))
        self.assertEqual(a, b)
        self.assertEqual(seeds_a, [c["seed"] for c in self.calls])

    def test_failed_frame_degrades_to_sections_failed_section_fails_note(self):
        text = windowed(30)
        self.fail_on = lambda system, seed: "Do NOT rewrite" in system
        out = server._run_llm_map_reduce(self.stage, self.ctx(text))["markdown"]
        self.assertTrue(out.startswith("## Topic 00:00"))
        self.assertNotIn("Key Takeaways", out)
        self.calls.clear()
        self.fail_on = lambda system, seed: "section 2 of" in system
        self.assertIsNone(server._run_llm_map_reduce(self.stage, self.ctx(text)))

    def test_fence_stripped_and_empty_source(self):
        self.reply = lambda system, user, seed: "```markdown\n# Notes [00:00]\n```"
        self.assertEqual(server._run_llm_map_reduce(self.stage, self.ctx(windowed(1))),
                         {"markdown": "# Notes [00:00]"})
        self.assertIsNone(server._run_llm_map_reduce(self.stage, self.ctx("   ")))


class Plain(unittest.TestCase):
    def test_seed_disables_prompt_cache_and_no_seed_is_unchanged(self):
        sent = []
        class R:
            def raise_for_status(self): pass
            def json(self): return {"choices": [{"message": {"content": "ok"}}]}
        orig = server.requests.post
        server.requests.post = lambda url, json=None, timeout=None: (sent.append(json), R())[1]
        try:
            server.call_text_llm_plain("s", "u", 10, 0.2, seed=7)
            server.call_text_llm_plain("s", "u", 10, 0.2)
        finally:
            server.requests.post = orig
        self.assertEqual((sent[0]["seed"], sent[0]["cache_prompt"]), (7, False))
        self.assertNotIn("seed", sent[1])
        self.assertNotIn("cache_prompt", sent[1])


class TextInput(unittest.TestCase):
    """v4: documents the CKO does not hold (pasted text, docx, transcribed audio) reach the SAME
    generator by sending their text; the digest stages are skipped."""
    def setUp(self):
        import queue, tempfile
        self.q = queue.Queue()
        self.orig_q, server._capability_run_queue = server._capability_run_queue, self.q
        self.client = server.app.test_client()
        self.h = {"X-API-Key": server.API_KEY}
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        server._capability_run_queue = self.orig_q

    def test_route_accepts_text_and_still_requires_source_id_otherwise(self):
        r = self.client.post("/capabilities/generate_notes/run", headers=self.h,
                             json={"text": "[00:00] some document", "trial": True})
        self.assertEqual(r.status_code, 202, r.get_data(as_text=True))
        _, manifest, input_data = self.q.get_nowait()
        self.assertEqual(input_data, {"text": "[00:00] some document"})
        self.assertEqual(manifest["version"], 4)
        r = self.client.post("/capabilities/generate_notes/run", headers=self.h, json={"trial": True})
        self.assertEqual(r.status_code, 400)
        self.assertIn("missing source_id", r.get_data(as_text=True))

    def test_source_id_wins_when_both_sent(self):
        r = self.client.post("/capabilities/generate_notes/run", headers=self.h,
                             json={"source_id": "abc", "text": "x", "trial": True})
        self.assertEqual(r.status_code, 202)
        self.assertEqual(self.q.get_nowait()[2], {"source_id": "abc"})

    def test_too_long_rejected(self):
        cap = server.load_manifest("generate_notes")["input"]["text_input"]["max_chars"]
        r = self.client.post("/capabilities/generate_notes/run", headers=self.h,
                             json={"text": "x" * (cap + 1), "trial": True})
        self.assertEqual(r.status_code, 400)
        self.assertIn("text_too_long", r.get_data(as_text=True))

    def test_executor_skips_digest_stages_and_generates_from_text(self):
        import uuid
        seen = []
        orig_plain, orig_lock, orig_scratch = (server.call_text_llm_plain,
                                               server._acquire_ingest_lock_bounded, server.SCRATCH_ROOT)
        server.call_text_llm_plain = lambda system, user, *a, **k: (seen.append(user), "## Notes\n- a [00:01]")[1]
        server._acquire_ingest_lock_bounded = lambda t: type("L", (), {"close": lambda self: None})()
        server.SCRATCH_ROOT = self.tmp
        try:
            m = server.load_manifest("generate_notes")
            run_id = uuid.uuid4().hex
            server.artifacts.create_run(run_id, m["name"], m["version"], None, server._now_iso())
            server._execute_capability(run_id, m, {"text": "[00:01] the pasted document"})
            rec = server.artifacts.get_run(run_id)
        finally:
            server.call_text_llm_plain, server._acquire_ingest_lock_bounded, server.SCRATCH_ROOT = \
                orig_plain, orig_lock, orig_scratch
        self.assertEqual(rec["state"], "succeeded", rec.get("error"))
        self.assertEqual([s["state"] for s in rec["stages"]], ["skipped", "skipped", "succeeded"])
        self.assertEqual(rec["output"], {"markdown": "## Notes\n- a [00:01]"})
        self.assertIn("the pasted document", seen[0])

    def test_text_input_validation(self):
        for bad in ({"provides": "nope", "max_chars": 10}, {"provides": "windowed", "max_chars": 0},
                    {"provides": "windowed"}, "x"):
            m = json.loads(json.dumps(server.load_manifest("generate_notes")))
            m["input"]["text_input"] = bad
            with self.assertRaises(server.ManifestError):
                server.validate_manifest(m)
        m = json.loads(json.dumps(server.load_manifest("generate_notes")))
        m["input"]["scope"] = "knowledge"
        with self.assertRaises(server.ManifestError):
            server.validate_manifest(m)


class Manifest(unittest.TestCase):
    def test_v4_valid(self):
        m = server.load_manifest("generate_notes")
        self.assertEqual(m["version"], 4)
        self.assertNotIn("reduce_prompt_ref", m["stages"][2]["map_reduce"])
        self.assertGreaterEqual(m["wall_clock_sec"], m["stages"][2]["timeout_sec"])

    def test_bad_map_reduce_rejected(self):
        for mutate in (lambda mr: mr.update(chunk_tokens=10), lambda mr: mr.pop("frame_prompt_ref"),
                       lambda mr: mr.update(seed=-1), lambda mr: mr.update(coverage_min_ts=0)):
            m = json.loads(json.dumps(server.load_manifest("generate_notes")))
            mutate(m["stages"][2]["map_reduce"])
            with self.assertRaises(server.ManifestError):
                server.validate_manifest(m)


if __name__ == "__main__":
    unittest.main(verbosity=2)
