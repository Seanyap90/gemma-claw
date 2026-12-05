#!/usr/bin/env python3
"""The second-pass visual prompt: re-read only the frames the production
prompt abstained on.

These exercise run_visual_pass's dispatch, not the model: _describe_frame is
replaced by a stub that decides per (frame, prompt) what the model would have
returned, so every rule below is about WHICH frames get re-read and what is
reported, which is the part that was wrong before.
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import server  # noqa: E402


class StubModel:
    """Returns a caption for (frame, prompt) pairs listed in `reads`, None
    (the NO_CONTENT sentinel's effect) for anything else, and raises for
    frames listed in `fails`."""

    def __init__(self, reads, fails=(), fail_on_fallback=()):
        self.reads = reads
        self.fails = set(fails)
        self.fail_on_fallback = set(fail_on_fallback)
        self.calls = []

    def __call__(self, port, fp, ts, ctx_slice="", prompt_base=None):
        arm = "B" if prompt_base is server.VISUAL_PROMPT_FALLBACK else "A"
        self.calls.append((fp, arm))
        if fp in self.fails:
            raise RuntimeError("transport blew up")
        if arm == "B" and fp in self.fail_on_fallback:
            raise RuntimeError("transport blew up on retry")
        text = self.reads.get((fp, arm))
        return f"{ts} {text}" if text else None


def run(stub, n_frames=4):
    frames = [(f"/f/frame_{i:04d}.jpg", f"[0{i}:00]") for i in range(n_frames)]
    with mock.patch.object(server, "smolvlm_server") as srv, \
         mock.patch.object(server, "_extract_frames", return_value=frames), \
         mock.patch.object(server, "_describe_frame", side_effect=stub), \
         mock.patch.object(server, "smolvlm_model_name", return_value="test-model"), \
         mock.patch.object(server, "CKO_LEVEL1A", False):
        srv.return_value.__enter__.return_value = 9999
        return server.run_visual_pass("/v.mp4", "/tmp", source_id=None, transcript=None)


class VisualFallbackTests(unittest.TestCase):

    def test_abstained_frames_are_re_read_and_recovered(self):
        stub = StubModel({("/f/frame_0001.jpg", "B"): "kubectl get pods",
                          ("/f/frame_0002.jpg", "B"): "kind: ConfigMap"})
        out = run(stub)
        self.assertEqual(out["frames_with_content"], 2)
        self.assertEqual(out["frames_recovered_by_fallback"], 2)
        self.assertEqual(out["frames_no_content"], 2)
        self.assertIn("kubectl get pods", out["descriptions"])

    def test_a_frame_pass_one_read_is_never_re_read(self):
        """The whole safety property: the fallback can add content, never
        overwrite a reading the production prompt already made."""
        stub = StubModel({("/f/frame_0000.jpg", "A"): "slide: Introduction",
                          ("/f/frame_0000.jpg", "B"): "SHOULD NEVER BE USED"})
        out = run(stub)
        self.assertNotIn("SHOULD NEVER BE USED", out["descriptions"])
        self.assertIn("slide: Introduction", out["descriptions"])
        self.assertNotIn(("/f/frame_0000.jpg", "B"), stub.calls)

    def test_frames_all_read_by_pass_one_means_no_second_pass(self):
        stub = StubModel({(f"/f/frame_000{i}.jpg", "A"): f"text {i}" for i in range(4)})
        out = run(stub)
        self.assertEqual(out["frames_recovered_by_fallback"], 0)
        self.assertEqual([c for c in stub.calls if c[1] == "B"], [])

    def test_genuinely_empty_frames_stay_abstained(self):
        """Abstention survives the second pass -- a frame neither prompt reads
        is still NO_CONTENT, and recovered stays 0 so a thin visual layer is
        attributable to the frames rather than to the prompt."""
        out = run(StubModel({}))
        self.assertEqual(out["frames_with_content"], 0)
        self.assertEqual(out["frames_no_content"], 4)
        self.assertEqual(out["frames_recovered_by_fallback"], 0)

    def test_ordering_is_by_frame_index_not_completion(self):
        stub = StubModel({("/f/frame_0000.jpg", "A"): "first",
                          ("/f/frame_0001.jpg", "B"): "second",
                          ("/f/frame_0002.jpg", "A"): "third",
                          ("/f/frame_0003.jpg", "B"): "fourth"})
        out = run(stub)
        self.assertEqual([f["text"] for f in out["frames"]],
                         ["first", "second", "third", "fourth"])
        self.assertEqual([f["seq"] for f in out["frames"]], [1, 2, 3, 4])

    def test_pass_one_transport_failure_is_not_retried(self):
        """An error is a transport failure, not a reading decision; retrying
        it would quietly change what frames_errored counts."""
        stub = StubModel({}, fails={"/f/frame_0001.jpg"})
        out = run(stub)
        self.assertEqual(out["frames_errored"], 1)
        self.assertNotIn(("/f/frame_0001.jpg", "B"), stub.calls)
        self.assertEqual(out["frames_no_content"], 3)

    def test_fallback_transport_failure_counts_as_errored_not_abstained(self):
        stub = StubModel({}, fail_on_fallback={"/f/frame_0002.jpg"})
        out = run(stub)
        self.assertEqual(out["frames_errored"], 1)
        self.assertEqual(out["frames_no_content"], 3)

    def test_fallback_prompt_keeps_the_sentinel_contract(self):
        """The abstention regex must still match the fallback's sentinel, or
        a declining second pass would be stored as a caption."""
        self.assertIn("NO_CONTENT", server.VISUAL_PROMPT_FALLBACK)
        self.assertTrue(server.NO_CONTENT_RE.match("NO_CONTENT"))
        self.assertNotEqual(server.VISUAL_PROMPT_FALLBACK, server.VISUAL_PROMPT)

    def test_context_block_applies_to_either_prompt(self):
        base = server._build_visual_prompt("", server.VISUAL_PROMPT_FALLBACK)
        self.assertEqual(base, server.VISUAL_PROMPT_FALLBACK)
        withctx = server._build_visual_prompt("he runs kubectl apply",
                                              server.VISUAL_PROMPT_FALLBACK)
        self.assertTrue(withctx.startswith(server.VISUAL_PROMPT_FALLBACK))
        self.assertIn("kubectl apply", withctx)

    def test_default_prompt_is_unchanged(self):
        """Pass 1 must stay byte-identical to the behaviour before this change."""
        self.assertEqual(server._build_visual_prompt(""), server.VISUAL_PROMPT)
        self.assertEqual(server._build_visual_prompt("", None), server.VISUAL_PROMPT)


if __name__ == "__main__":
    unittest.main()
