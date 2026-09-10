#!/usr/bin/env python3
"""§2 fix (CR-diagnose-error-session-2026-09-08.md): effective_status()
previously resolved "active" from any un-revoked capability_promotions row
matching bare (name, version) -- so a capability re-authored under the same
name+version (its manifest/prompt/schema files rewritten, exactly what
happened to diagnose_error this session) silently reactivated off a STALE
promotion, with no new evidence and no operator sign-off (ADR-19's whole
point). This is the regression test for the fix: promotion is now also
checked against a content hash of the manifest+prompt+schema, computed at
promotion time and re-verified at lookup time. Old promotions (manifest_hash
IS NULL, written before this column existed) stay grandfathered active --
this fix must never silently change a capability that was already promoted,
only close the hole for capabilities promoted after it ships.

Run directly: python3 /app/test_capability_promotion_stale_units.py
(same posture as test_manifest_validation_units.py: server.py pulls the full
dependency set at import time, so this runs inside the media-worker image,
not standalone.)
"""
import json
import os
import shutil
import tempfile
import unittest
import uuid

# Both CAPABILITY_REGISTRY_ROOT and ARTIFACTS_DB are read from the
# environment at import time (server.py / artifacts.py module scope) -- set
# them to a throwaway tempdir BEFORE importing either module, so this test
# never touches the real registry or the real artifacts.db even when run
# inside a container that also has them mounted.
_TMP = tempfile.mkdtemp(prefix="cap_promo_test_")
os.environ["CAPABILITY_REGISTRY_ROOT"] = os.path.join(_TMP, "registry")
os.environ["ARTIFACTS_DB"] = os.path.join(_TMP, "artifacts.db")
os.environ["MEDIA_WORKER_REQUIRE_AUTH"] = "0"

import artifacts  # noqa: E402
import server  # noqa: E402


def _write_capability(name, version=1, prompt_text="You are a test capability.\n"):
    """Writes a minimal but valid passage_set manifest + prompt + schema
    into the test registry root, mirroring what the author route actually
    produces on disk (CR-diagnose-error-session-2026-09-08.md §1.2)."""
    root = server.CAPABILITY_REGISTRY_ROOT
    for sub in ("manifests", "prompts", "schemas"):
        os.makedirs(os.path.join(root, sub), exist_ok=True)

    schema_path = os.path.join(root, "schemas", f"{name}.schema.json")
    with open(schema_path, "w", encoding="utf-8") as fh:
        json.dump({"type": "object", "properties": {"answer": {"type": "string"}}}, fh)

    prompt_path = os.path.join(root, "prompts", f"{name}.md")
    with open(prompt_path, "w", encoding="utf-8") as fh:
        fh.write(prompt_text)

    manifest = {
        "name": name,
        "version": version,
        "status": "proposed",
        "input": {"type": "x", "scope": "passage_set"},
        "output": {"type": "annotated_answer", "schema": f"schemas/{name}.schema.json"},
        "worker_context": ["gemma"],
        "stages": [{
            "kind": "llm",
            "prompt_ref": f"prompts/{name}.md",
            "output_as": "result",
            "failure_policy": {"retry": 0, "on_exhaustion": "fail"},
        }],
    }
    manifest_path = os.path.join(root, "manifests", f"{name}.json")
    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh)
    return manifest


def _succeeded_run(manifest):
    run_id = uuid.uuid4().hex
    artifacts.create_run(run_id, manifest["name"], manifest["version"], None, "2026-01-01T00:00:00Z")
    artifacts.update_run(run_id, "2026-01-01T00:00:01Z", state="succeeded",
                          stages=[], output_json={"answer": "ok"})
    return run_id


class StalePromotionBypassTests(unittest.TestCase):
    def setUp(self):
        artifacts.init_db()

    def tearDown(self):
        # Each test uses a distinct capability name (uuid-suffixed), so no
        # cross-test cleanup of rows is needed -- only the registry files.
        pass

    def test_fresh_promotion_stays_active(self):
        """Baseline: promote once, nothing changes -- still active."""
        name = f"cap_{uuid.uuid4().hex[:8]}"
        manifest = _write_capability(name)
        run_id = _succeeded_run(manifest)
        h = server._capability_content_hash(name, manifest)
        artifacts.promote_capability(uuid.uuid4().hex, name, 1, run_id,
                                      "2026-01-01T00:00:02Z", manifest_hash=h)
        self.assertEqual(server.effective_status(manifest), "active")

    def test_reauthored_capability_no_longer_silently_reactivates(self):
        """THE §2 bug, reproduced and closed: promote v1, then rewrite the
        PROMPT (not the manifest -- this is the actual diagnose_error bug
        shape, §1.2) under the same name+version. Before the fix,
        effective_status trusted the stale row unconditionally. After the
        fix, the hash mismatch is detected and the capability falls back to
        its manifest's own (proposed) status -- not runnable."""
        name = f"cap_{uuid.uuid4().hex[:8]}"
        manifest = _write_capability(name, prompt_text="Original prompt v1.\n")
        run_id = _succeeded_run(manifest)
        h = server._capability_content_hash(name, manifest)
        artifacts.promote_capability(uuid.uuid4().hex, name, 1, run_id,
                                      "2026-01-01T00:00:02Z", manifest_hash=h)
        self.assertEqual(server.effective_status(manifest), "active")

        # Re-author: same name, same version, DIFFERENT prompt content --
        # no new promotion, no new evidence, exactly the bypass scenario.
        reauthored = _write_capability(name, version=1, prompt_text="Rewritten prompt v1 (different).\n")
        self.assertEqual(
            server.effective_status(reauthored), "proposed",
            "a re-authored capability under the same (name, version) must NOT "
            "silently inherit the old promotion's active status",
        )

    def test_legacy_null_hash_promotion_grandfathered_active(self):
        """diagnose_error's actual situation: a promotion row written before
        this fix existed (manifest_hash IS NULL). Must stay active/runnable
        -- the fix must not retroactively demote anything already promoted."""
        name = f"cap_{uuid.uuid4().hex[:8]}"
        manifest = _write_capability(name)
        run_id = _succeeded_run(manifest)
        artifacts.promote_capability(uuid.uuid4().hex, name, 1, run_id,
                                      "2026-01-01T00:00:02Z", manifest_hash=None)
        self.assertEqual(server.effective_status(manifest), "active")

        # Even if the files are later rewritten, a NULL-hash (legacy) row
        # stays grandfathered -- this fix only closes the gap prospectively
        # for promotions granted AFTER it ships (documented trade-off, see
        # this file's module docstring and the artifacts.py schema comment).
        reauthored = _write_capability(name, version=1, prompt_text="Rewritten, legacy row still trusts it.\n")
        self.assertEqual(server.effective_status(reauthored), "active")

    def test_content_hash_changes_with_prompt_not_just_manifest(self):
        """The hash must cover the referenced prompt file, not just the
        manifest JSON -- the real diagnose_error bug (§1.2) was a prompt-only
        change (missing {{input.question}}), and a hash of the manifest
        alone would have missed it entirely."""
        name = f"cap_{uuid.uuid4().hex[:8]}"
        m1 = _write_capability(name, prompt_text="Prompt A\n")
        h1 = server._capability_content_hash(name, m1)
        m2 = _write_capability(name, prompt_text="Prompt B (different)\n")
        h2 = server._capability_content_hash(name, m2)
        self.assertNotEqual(h1, h2)

    def test_promote_route_stores_a_hash(self):
        """End-to-end through the actual Flask route, not just the artifacts
        helper -- confirms the route wiring, not only the two halves in
        isolation."""
        name = f"cap_{uuid.uuid4().hex[:8]}"
        manifest = _write_capability(name)
        run_id = _succeeded_run(manifest)
        client = server.app.test_client()
        resp = client.post(f"/capabilities/{name}/promote",
                            json={"run_id": run_id})
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        promo = artifacts.get_active_promotion(name, 1)
        self.assertIsNotNone(promo)
        self.assertIsNotNone(promo["manifest_hash"])
        self.assertEqual(promo["manifest_hash"], server._capability_content_hash(name, manifest))


if __name__ == "__main__":
    try:
        unittest.main()
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)
