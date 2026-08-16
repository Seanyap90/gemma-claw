"""DE2E-B3 (DE2E-BACKLOG.md) -- Layer A harness skeleton.

Assumes a stack is already up (docker-compose.e2e.yml via tools/e2e_stack.sh)
and reachable at DE2E_BASE_URL. This file does not manage docker up/down --
that is e2e_stack.sh's job -- it only verifies the stack is the one I-DE3
pins, loads the fixed fixture corpus into it if not already present, and
hands tests an authenticated client.

I-DE6: capability and ingest tests must never run under pytest-xdist (or any
other parallel runner) against each other -- they contend on the same
substrate ingest lock (DE2E-SPEC.md §2.4), and running them concurrently
would produce `ingest_lock_wait_exhausted`, which is real contention DE2E-C4
tests deliberately, not flakiness to paper over with retries. This repo adds
no xdist dependency (requirements-test.txt), so serial execution is the
default; do not add `-n auto` to any DE2E-C3/C4 invocation.
"""
import json
import os
import subprocess
import time
from pathlib import Path

import httpx
import pytest

from _golden import canonical_hash

FIXTURES_DIR = Path(__file__).parent / "fixtures"
VISUAL_SOURCE_ID = "l9_UDSaiFj4"
TRANSCRIPT_SOURCE_ID = "srINQe3iB14"
CORRECTION_QUERY = "passed this exam"
CORRECTION_CHUNK_INDEX = 2

# I-DE3 (DE2E-SPEC.md §3) -- the pinned configuration. Only the flags that
# change response *shape* (§5.4) and are structurally verifiable are checked
# here; CKO_WRITER's contract is exercised directly by DE2E-C3's own test
# bodies rather than generically here, since verifying it would require a
# real /ingest call on every session start.
EXPECT_DIGEST_WINDOWED = True
EXPECT_CKO_LEVEL1A_OR_1B = False   # both pinned 0 -> "facts" key must be absent
EXPECT_CKO_CORRECTIONS = True


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "model: needs llama-server (model-dependent tier, I-DE4) -- never hashed")
    config.addinivalue_line(
        "markers", "gpu: needs a GPU-capable stack, not the plain docker-compose.e2e.yml one")


@pytest.fixture(scope="session")
def base_url() -> str:
    return os.environ.get("DE2E_BASE_URL", "http://localhost:19000")


@pytest.fixture(scope="session")
def api_key() -> str:
    return os.environ.get("DE2E_API_KEY", "de2e-test-key")


@pytest.fixture(scope="session")
def container_name() -> str:
    return os.environ.get("DE2E_CONTAINER", "gemma-openclaw-e2e-media-worker")


def _wait_for_health(base_url: str, timeout: float = 60.0):
    deadline = time.monotonic() + timeout
    last_exc = None
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"{base_url}/health", timeout=5.0)
            if r.status_code == 200:
                return r.json()
        except httpx.HTTPError as exc:
            last_exc = exc
        time.sleep(1.0)
    pytest.exit(
        f"DE2E: stack at {base_url} never became healthy within {timeout}s "
        f"(bring it up with tools/e2e_stack.sh up first). Last error: {last_exc}",
        returncode=1,
    )


def _verify_flags_structural(client: httpx.Client):
    """Probe DIGEST_WINDOWED and CKO_LEVEL1A/1B via response-shape, using a
    source_id/query that does not exist in the corpus. Both /digest and
    /retrieve only short-circuit their windowed/facts-bearing branch when the
    field is EMPTY, not when it matches no rows (server.py:2913-2924,
    :2552-2557) -- so this is safe to run before any fixture is loaded."""
    reasons = []

    d = client.post("/digest", json={"source_id": "de2e-config-probe-nonexistent"}).json()
    has_windowed = "windowed" in d
    if has_windowed != EXPECT_DIGEST_WINDOWED:
        reasons.append(
            f"DIGEST_WINDOWED: expected windowed-key-present={EXPECT_DIGEST_WINDOWED}, "
            f"got {has_windowed}")

    r = client.post("/retrieve", json={"q": "de2e config probe nonexistent",
                                        "source_id": "de2e-config-probe-nonexistent"}).json()
    has_facts = "facts" in r
    if has_facts != EXPECT_CKO_LEVEL1A_OR_1B:
        reasons.append(
            f"CKO_LEVEL1A/CKO_LEVEL1B: expected facts-key-present={EXPECT_CKO_LEVEL1A_OR_1B}, "
            f"got {has_facts}")

    if reasons:
        pytest.exit(
            "DE2E: refusing to run -- stack configuration does not match the I-DE3 "
            "pinned baseline (DE2E-SPEC.md §3):\n  " + "\n  ".join(reasons),
            returncode=1,
        )


def _sources_present(client: httpx.Client) -> bool:
    r = client.get("/sources")
    if r.status_code != 200:
        return False
    ids = {s["source_id"] for s in r.json().get("sources", [])}
    return {VISUAL_SOURCE_ID, TRANSCRIPT_SOURCE_ID} <= ids


def _ensure_fixture_loaded(client: httpx.Client, container_name: str):
    if _sources_present(client):
        return

    if os.environ.get("DE2E_SKIP_FIXTURE_LOAD"):
        pytest.exit(
            "DE2E: fixture corpus not present and DE2E_SKIP_FIXTURE_LOAD is set -- "
            "load it out-of-band first (see tools/make_e2e_fixture.sh's committed "
            "output under media-worker/tests_e2e/fixtures/).",
            returncode=1,
        )

    entries_dir = FIXTURES_DIR / "entries"
    frames_dir = FIXTURES_DIR / "frames" / VISUAL_SOURCE_ID
    snapshot_path = FIXTURES_DIR / "artifacts_snapshot.json"
    if not entries_dir.is_dir() or not snapshot_path.is_file():
        pytest.exit(
            f"DE2E: fixture files missing under {FIXTURES_DIR} -- run "
            f"tools/make_e2e_fixture.sh against a live corpus first.",
            returncode=1,
        )

    try:
        subprocess.run(
            ["docker", "exec", container_name, "mkdir", "-p",
             "/home/goclaw/.goclaw/memory/entries",
             f"/home/goclaw/.goclaw/memory/frames/{VISUAL_SOURCE_ID}"],
            check=True, capture_output=True,
        )
        for f in sorted(entries_dir.iterdir()):
            subprocess.run(
                ["docker", "cp", str(f), f"{container_name}:/home/goclaw/.goclaw/memory/entries/"],
                check=True, capture_output=True,
            )
        if frames_dir.is_dir():
            for f in sorted(frames_dir.iterdir()):
                subprocess.run(
                    ["docker", "cp", str(f),
                     f"{container_name}:/home/goclaw/.goclaw/memory/frames/{VISUAL_SOURCE_ID}/"],
                    check=True, capture_output=True,
                )
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        pytest.exit(
            f"DE2E: could not load fixture entries into container {container_name!r} "
            f"via `docker cp` ({exc}). If the target stack is remote/CI without a "
            f"docker socket here, pre-load the fixture out-of-band and set "
            f"DE2E_SKIP_FIXTURE_LOAD=1.",
            returncode=1,
        )

    r = client.post("/reindex_all")
    r.raise_for_status()

    snapshot = json.loads(snapshot_path.read_text())
    r = client.post("/artifacts/import", json=snapshot)
    r.raise_for_status()

    if not _sources_present(client):
        pytest.exit("DE2E: fixture load completed but sources are still missing "
                     "-- inspect the container's entries directory.", returncode=1)


def _verify_corrections_flag(client: httpx.Client):
    """CKO_CORRECTIONS cannot be distinguished structurally without a real
    correction in the data (server.py's corrected/corrections keys only
    appear when one actually applied) -- that is exactly what
    tests_e2e/fixtures/entries/srINQe3iB14-corrections.json exists for
    (DE2E-B2). Runs after fixture load."""
    r = client.post("/retrieve", json={"q": CORRECTION_QUERY,
                                        "source_id": TRANSCRIPT_SOURCE_ID, "n": 5})
    results = r.json().get("results", [])
    hit = next((res for res in results if res.get("chunk_index") == CORRECTION_CHUNK_INDEX), None)
    has_correction = bool(hit and hit.get("corrected") is True)
    if has_correction != EXPECT_CKO_CORRECTIONS:
        pytest.exit(
            f"DE2E: refusing to run -- CKO_CORRECTIONS does not match the I-DE3 "
            f"pinned baseline: expected the seeded fixture correction on "
            f"{TRANSCRIPT_SOURCE_ID} chunk {CORRECTION_CHUNK_INDEX} to be visible="
            f"{EXPECT_CKO_CORRECTIONS}, got {has_correction}.",
            returncode=1,
        )


@pytest.fixture(scope="session")
def client(base_url, api_key) -> httpx.Client:
    return httpx.Client(base_url=base_url, headers={"X-API-Key": api_key}, timeout=30.0)


@pytest.fixture(scope="session", autouse=True)
def _stack_ready(base_url, api_key, container_name, client):
    """The single entry point every test implicitly depends on (autouse):
    health -> structural config check -> fixture load (idempotent) ->
    data-dependent config check. Runs once per pytest session."""
    _wait_for_health(base_url)
    _verify_flags_structural(client)
    _ensure_fixture_loaded(client, container_name)
    _verify_corrections_flag(client)


@pytest.fixture()
def reset_artifacts(client):
    """Function-scoped: restores artifacts.db to the committed fixture
    snapshot before the test body runs. import_snapshot() is a full
    DELETE-then-insert over TABLES = (folders, notes, blocks, cards,
    chat_turns) in one transaction (artifacts.py:351-378), so re-POSTing the
    same snapshot is an exact reset, not an accumulation.

    Does NOT reset capability_runs/capability_promotions/capability_gaps --
    those tables are deliberately excluded from TABLES (artifacts.py:217,
    the DE2E-SPEC.md §2.7/row-17 asymmetry), so DE2E-C4's tests need their
    own promotion-state teardown.
    """
    snapshot = json.loads((FIXTURES_DIR / "artifacts_snapshot.json").read_text())
    r = client.post("/artifacts/import", json=snapshot)
    r.raise_for_status()
    yield
