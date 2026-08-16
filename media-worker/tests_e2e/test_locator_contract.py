"""DE2E-E1 (DE2E-BACKLOG.md) / ADR-26 (NITRO-CKO-SPEC.md §5.6) -- additive
coverage for CKO_LOCATOR=1's behavior. Every existing assertion elsewhere in
this directory runs with CKO_LOCATOR unset (off, today's behavior); this file
is the ONLY place that exercises the flag turned on, so it needs a second
stack instance with the same I-DE3 pinned flag matrix PLUS CKO_LOCATOR=1.

This module does not spin that stack up itself (tools/e2e_stack.sh only
knows the single default profile) -- bring it up separately, e.g.:

    docker compose -f docker-compose.e2e.yml -p gemma-openclaw-e2e \\
        run --rm -d --name gemma-openclaw-e2e-mw-locator \\
        -e CKO_LOCATOR=1 -p 19001:9000 media-worker

reusing the same volumes (and therefore the same already-loaded DE2E-B2
fixture corpus) as the default stack. If that second instance is not
reachable at DE2E_LOCATOR_BASE_URL (default http://localhost:19001), every
test in this file is skipped rather than failed -- this file is deliberately
NOT part of tools/run_e2e.sh's default invocation.

Does not touch the committed fixture corpus (media-worker/tests_e2e/fixtures)
-- the index-time-rejection test injects and removes its own throwaway entry
via `docker cp`/`docker exec`, the same mechanism test_provenance.py already
uses for out-of-band container access.
"""
import os
import subprocess
import tempfile
from pathlib import Path

import httpx
import pytest

from conftest import TRANSCRIPT_SOURCE_ID

LOCATOR_BASE_URL = os.environ.get("DE2E_LOCATOR_BASE_URL", "http://localhost:19001")
LOCATOR_CONTAINER = os.environ.get("DE2E_LOCATOR_CONTAINER", "gemma-openclaw-e2e-mw-locator")
LOCATOR_API_KEY = os.environ.get("DE2E_API_KEY", "de2e-test-key")


@pytest.fixture(scope="module")
def locator_client():
    client = httpx.Client(base_url=LOCATOR_BASE_URL,
                           headers={"X-API-Key": LOCATOR_API_KEY}, timeout=30.0)
    try:
        r = client.get("/health")
        if r.status_code != 200:
            pytest.skip(f"CKO_LOCATOR=1 stack not healthy at {LOCATOR_BASE_URL}")
    except httpx.HTTPError:
        pytest.skip(f"CKO_LOCATOR=1 stack not reachable at {LOCATOR_BASE_URL} "
                     "-- see this file's module docstring to bring one up")
    yield client
    client.close()


def test_retrieve_gains_locator_and_drops_md_path(locator_client):
    """ADR-26: /retrieve results gain `locator` (equal to `timestamp`, per
    CKO-SPEC.md §4.4 -- youtube_video's locator form IS [mm:ss]) and lose
    `md_path` entirely when CKO_LOCATOR=1. Off-path is covered untouched by
    test_read_seam.py against the default (flag-off) stack."""
    body = locator_client.post(
        "/retrieve", json={"q": "kubernetes", "n": 5}).json()
    assert body["results"], "expected at least one hit"
    for r in body["results"]:
        assert "locator" in r
        assert r["locator"] == r["timestamp"]
        assert "md_path" not in r


def test_digest_gains_locator(locator_client):
    """ADR-26: /digest chunks gain `locator` == `timestamp` when
    CKO_LOCATOR=1. /digest never carried md_path, so nothing to remove."""
    body = locator_client.post(
        "/digest", json={"source_id": TRANSCRIPT_SOURCE_ID}).json()
    assert body["chunks"], "expected at least one chunk"
    for c in body["chunks"]:
        assert "locator" in c
        assert c["locator"] == c["timestamp"]


def test_missing_source_type_fails_indexing_visibly(locator_client):
    """ADR-26 / CKO-SPEC.md §5 ('an indexing failure must be surfaced to the
    user rather than swallowed'): an entry with no declared source_type in
    its frontmatter must fail /index with a real error, not a silent
    youtube_video default and a 200. Uses a throwaway source id injected via
    docker cp -- never touches the committed fixture corpus.

    An uncaught exception from index_source leaves the sqlite connection
    unclosed (index_endpoint's except clause only catches
    sqlite3.OperationalError, server.py:2453), which holds the WAL write
    lock until the container restarts -- observed manually during DE2E-E1
    development, pre-existing in index_endpoint/reindex_all_endpoint's error
    handling and out of this task's authorized scope (a surrounding-
    behavior question, not this flag's own contract) to fix here. This test
    restarts the container afterward so it does not leave the stack
    unusable for any test that runs after it.
    """
    sid = "de2e-throwaway-locator-missing-type"
    entry = (
        "---\n"
        "type: video_transcript\n"
        f"source_id: {sid}\n"
        f"video_id: {sid}\n"
        "chunk: 1\n"
        'title: "DE2E-E1 throwaway (no source_type)"\n'
        'channel: "test"\n'
        "url: https://example.com\n"
        'upload_date: "20260101"\n'
        "ingested: 2026-08-16\n"
        "source: captions\n"
        "tags: []\n"
        'summary: ""\n'
        "---\n\n"
        "# throwaway — transcript part 1\n\n"
        "[00:00] this entry deliberately has no source_type key\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
        f.write(entry)
        host_path = f.name
    try:
        container_path = f"/home/goclaw/.goclaw/memory/entries/{sid}-001.md"
        subprocess.run(
            ["docker", "cp", host_path, f"{LOCATOR_CONTAINER}:{container_path}"],
            check=True, capture_output=True)
        r = locator_client.post("/index", json={"source_id": sid})
        assert r.status_code >= 500, (
            f"expected a visible failure indexing an entry with no "
            f"source_type under CKO_LOCATOR=1, got {r.status_code}: {r.text}")
    finally:
        Path(host_path).unlink(missing_ok=True)
        subprocess.run(
            ["docker", "exec", LOCATOR_CONTAINER, "rm", "-f", container_path],
            capture_output=True)
        # Recover the leaked write lock (see docstring) so later tests/runs
        # against this instance are not left permanently broken.
        subprocess.run(["docker", "restart", LOCATOR_CONTAINER], capture_output=True)
        for _ in range(30):
            try:
                if locator_client.get("/health").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            import time
            time.sleep(2)
