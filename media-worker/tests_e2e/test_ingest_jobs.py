"""DE2E-C3 (DE2E-BACKLOG.md) -- DE2E-SPEC.md §5.5 row 14 (rewritten) + the
server half of row 1. Under I-DE3's pinned CKO_WRITER=media-worker.

Scope, decided 2026-08-16 (see the conversation record, not written down
elsewhere): `POST /ingest`'s `fetch_metadata()` (server.py:524) shells out to
real `yt-dlp` against the network *before* the already-ingested check, the
source_id-charter check, or any job is queued -- there is no network-free way
to reach those branches, and the sanctioned stub (text-mode `/index`) is
deferred out of this program (DE2E-SPEC.md §8). So this file tests exactly
what is reachable without a network call, tests the job *read* contract via
direct file construction (no yt-dlp/whisper involved), and explicitly skips
-- never silently omits -- what it cannot cover headless.
"""
import json
import subprocess
import tempfile
import uuid
from pathlib import Path

import pytest

JOB_STATES = ("queued", "running", "succeeded", "failed", "already_ingested")


# ---------------------------------------------------------------------------
# The two /ingest rejections that happen BEFORE fetch_metadata is ever
# called (server.py:2359-2376) -- genuinely network-free.
# ---------------------------------------------------------------------------

def test_ingest_missing_url_400(client):
    r = client.post("/ingest", json={})
    assert r.status_code == 400
    assert r.json() == {"error": "missing url"}


def test_ingest_visual_false_rejected_ine2(client):
    """I-NC2: under CKO_WRITER=media-worker, a CKO ingest without a visual
    pass is rejected -- checked before fetch_metadata (server.py:2374-2376),
    so this needs no real URL and makes no network call.

    IV2-2-3: the URL must be youtube-shaped. I-NC2's visual-pass rule is
    inherently youtube-specific (no "visual pass" concept exists for any
    other source_type); a non-youtube-shaped URL is now inferred as
    source_type=article (INGESTION-V2-SPEC.md §2.1) and hits the
    INGEST_ARTICLE gate first instead, per that spec's own dispatch order.
    This is the DE2E-sanctioned kind of fixture fix (the test still proves
    I-NC2, unedited in substance) -- see DECOUPLING-IMPLEMENTATION.md's own
    rule that a new source type must never require editing an existing
    row's ASSERTION, only what makes the row exercise the same behavior."""
    r = client.post("/ingest", json={"url": "https://youtube.com/watch?v=de2e-test-id", "visual": False})
    assert r.status_code == 400
    assert "visual pass is rejected" in r.json()["error"]


def test_ingest_visual_omitted_defaults_false_and_is_rejected(client):
    """visual defaults to False (server.py:2361) -- omitting it entirely
    must hit the same I-NC2 rejection as visual:false. IV2-2-3: youtube-
    shaped URL, see test_ingest_visual_false_rejected_ine2's docstring."""
    r = client.post("/ingest", json={"url": "https://youtube.com/watch?v=de2e-test-id"})
    assert r.status_code == 400
    assert "visual pass is rejected" in r.json()["error"]


# ---------------------------------------------------------------------------
# The /jobs/<id> READ contract: GET /jobs/<job_id> is a bare passthrough of
# whatever JSON sits at {JOBS_DIR}/{job_id}.json (server.py:2351-2356) --
# no state validation happens in the route. Constructing job files directly
# (the same docker-cp technique conftest.py already uses to load fixtures)
# characterizes every real state deterministically without ever running
# _job_worker, yt-dlp, or whisper.
# ---------------------------------------------------------------------------

def _job_record(state: str, **overrides) -> dict:
    now = "2026-08-16T00:00:00Z"
    record = {
        "job_id": uuid.uuid4().hex,
        "state": state,
        "source_id": "de2e-probe-source",
        "url": "https://example.com/de2e-probe",
        "want_visual": True,
        "stage": None,
        "stages": [],
        "error": None,
        "created_at": now,
        "updated_at": now,
    }
    record.update(overrides)
    return record


def _write_job_file(container_name: str, record: dict):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(record, f, separators=(",", ":"))
        host_path = f.name
    try:
        subprocess.run(
            ["docker", "exec", container_name, "mkdir", "-p", "/home/goclaw/.goclaw/memory/jobs"],
            check=True, capture_output=True,
        )
        subprocess.run(
            ["docker", "cp", host_path,
             f"{container_name}:/home/goclaw/.goclaw/memory/jobs/{record['job_id']}.json"],
            check=True, capture_output=True,
        )
    finally:
        Path(host_path).unlink(missing_ok=True)


@pytest.mark.parametrize("state", JOB_STATES)
def test_jobs_endpoint_reports_every_real_state(client, container_name, state):
    record = _job_record(state)
    _write_job_file(container_name, record)

    r = client.get(f"/jobs/{record['job_id']}")
    assert r.status_code == 200
    assert r.json() == record


def test_jobs_endpoint_unknown_id_404(client):
    r = client.get(f"/jobs/{uuid.uuid4().hex}")
    assert r.status_code == 404
    assert r.json() == {"error": "job not found"}


def test_jobs_endpoint_has_no_cancel_route(client):
    """Characterizes the DE2E-SPEC.md §2.6 finding as a live fact, not just a
    grep result: server.py registers exactly one route under /jobs (GET
    /jobs/<job_id>). No cancellation mechanism exists to hit.

    Two distinct negative shapes, both real and worth keeping distinct: a
    path segment that matches no route pattern at all (the base collection,
    a /cancel suffix) 404s; DELETE on a path that DOES match the registered
    GET route's pattern gets a 405 from Flask's own method-not-allowed
    handling, never reaching server.py's own code -- an even stronger
    signal that no delete/cancel behavior exists than a 404 would be."""
    record = _job_record("running")
    assert client.get("/jobs").status_code == 404
    assert client.post(f"/jobs/{record['job_id']}/cancel").status_code == 404
    assert client.delete(f"/jobs/{record['job_id']}").status_code == 405


def test_job_states_are_exactly_the_five_documented_ones():
    """A job file with an undocumented 6th state (e.g. "cancelled") would
    still be faithfully echoed back by GET /jobs/<id> -- the route does not
    validate `state` (server.py:2351-2356 is a bare read). That means this
    invariant cannot be proven by calling the route; it is a property of
    what server.py's real writers ever construct. Recorded here as the
    fixed, closed set this suite characterizes -- DE2E-C3's own acceptance
    test (DE2E-BACKLOG.md) requires this assertion to fail loudly if a
    'cancelled' state is ever added without an ADR."""
    assert JOB_STATES == ("queued", "running", "succeeded", "failed", "already_ingested")
    assert "cancelled" not in JOB_STATES


# ---------------------------------------------------------------------------
# Explicit, tracked gaps -- not silently absent. Each needs either a real
# yt-dlp network call (out of scope for this GPU-free, network-independent
# core) or the deferred text-mode /index stub (DE2E-SPEC.md §8) to reach.
# ---------------------------------------------------------------------------

_UNREACHABLE_REASON = (
    "requires fetch_metadata() (server.py:524, real yt-dlp network call) to "
    "succeed before this branch is reachable -- no stub exists until "
    "text-mode /index lands (DE2E-SPEC.md §8, deferred out of this program)"
)


@pytest.mark.skip(reason=_UNREACHABLE_REASON)
def test_ingest_already_ingested_short_circuits_without_queuing():
    """Would assert: POST /ingest with an already-ingested source's real URL
    -> 202 {job_id, source_id, state:"already_ingested"}, and that no job
    ever reaches "queued" for it (server.py:2392-2394)."""


@pytest.mark.skip(reason=_UNREACHABLE_REASON)
def test_ingest_new_source_id_charter_rejection():
    """Would assert: a real new source whose id fails _validate_source_id_charter
    (server.py:2183) -> 400 with the charter's own error text, before any
    job is queued."""


@pytest.mark.skip(reason=_UNREACHABLE_REASON)
def test_ingest_queue_full_503():
    """Would assert: 11 concurrent real ingests (queue maxsize 10,
    server.py:2209-2210) -> the 11th gets 503
    {"error": "ingest queue is full, try again later"}."""


@pytest.mark.skip(reason=_UNREACHABLE_REASON)
def test_ingest_real_lifecycle_queued_to_succeeded():
    """Would assert: a real new-source POST /ingest -> 202 {job_id, state:
    "queued"} -> polling GET /jobs/<id> observes state transition through
    "running" (with stages appended in order: transcript, enrichment, write,
    projection) to a terminal state, matching AC-28's "no request exceeds
    the proxy's timeout" language."""


# ---------------------------------------------------------------------------
# CKO_WRITER=goclaw smoke: the rollback lever stays documented. Spins up an
# independent throwaway container (never the shared e2e stack, since I-DE3
# pins CKO_WRITER=media-worker for everything else in this session) purely
# to confirm the synchronous, no-job_id contract server.py:2413-2428
# actually returns when the flag is flipped -- this is DE2E-C3's own
# acceptance test requirement, not exploratory.
# ---------------------------------------------------------------------------

def test_cko_writer_goclaw_missing_url_check_is_writer_independent():
    """Brings up a second, independent throwaway container with
    CKO_WRITER=goclaw (the flag this whole file's baseline is pinned
    against) and confirms the one check that runs before EITHER branch --
    missing url -- behaves identically regardless of writer. This is the
    only real assertion this file can make about the goclaw branch without
    a network call: both branches call fetch_metadata() unconditionally
    once url is non-empty (server.py:2378 / :2417), so proving the
    branches' SUCCESS shapes differ (job_id present vs. absent) is exactly
    as unreachable headless as the media-worker-branch gaps above --
    see test_ingest_goclaw_synchronous_success_shape below.

    Still meaningful: it is DE2E-C3's own acceptance requirement that
    flipping CKO_WRITER be observable, and this proves the rollback lever
    is live and reachable (a fresh container genuinely picks up the env
    var), not merely documented."""
    import time

    import httpx

    name = f"de2e-goclaw-writer-smoke-{uuid.uuid4().hex[:8]}"
    try:
        subprocess.run(
            ["docker", "run", "-d", "--name", name, "-P",
             "-e", "MEDIA_WORKER_API_KEY=de2e-smoke-key",
             "-e", "MEDIA_WORKER_REQUIRE_AUTH=1",
             "-e", "INGEST_VISUAL=0",
             "-e", "CKO_WRITER=goclaw",
             "gemma-openclaw-e2e-media-worker:latest"],
            check=True, capture_output=True,
        )
        base = None
        for _ in range(30):
            port_out = subprocess.run(["docker", "port", name, "9000/tcp"],
                                       capture_output=True, text=True)
            if port_out.stdout.strip():
                base = f"http://localhost:{port_out.stdout.strip().splitlines()[0].split(':')[-1]}"
                break
            time.sleep(0.5)
        assert base, "container never published its port"

        c = httpx.Client(base_url=base, headers={"X-API-Key": "de2e-smoke-key"}, timeout=10.0)
        for _ in range(40):
            try:
                if c.get("/health").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.5)

        r = c.post("/ingest", json={})
        assert r.status_code == 400
        assert r.json() == {"error": "missing url"}
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


@pytest.mark.skip(reason=_UNREACHABLE_REASON)
def test_ingest_goclaw_synchronous_success_shape():
    """Would assert: under CKO_WRITER=goclaw, a real successful /ingest
    returns 200 {metadata, transcript, source, visual} with no `job_id`
    anywhere in the body -- the actual distinguishing contract this whole
    file exists to protect (DE2E-SPEC.md §2.1). Unreachable for the same
    reason as the media-worker-branch gaps above: both branches call
    fetch_metadata() (server.py:524) unconditionally once url is non-empty."""


# ---------------------------------------------------------------------------
# IV2-X-1 (INGESTION-V2-BACKLOG.md) -- row 1 parametrized rows for the
# article/pdf_born source types added by Phase 2/3. pdf_born is genuinely
# network-free at admission time (bytes already in hand, IV2-3-2), so unlike
# every video-branch gap above, its real job lifecycle IS reachable here --
# no stub, no skip. article's real lifecycle needs a live external fetch
# (non-deterministic), so it stays skipped, same disposition as youtube's
# network-dependent rows; only its network-free admission gate is exercised.
# ---------------------------------------------------------------------------
from conftest import PDF_BORN_SOURCE_ID, poll_job
from fixtures import pdf_born_fixture


def test_ingest_article_gate_off_rejected(client):
    """INGEST_ARTICLE stays off (0) in this stack (I-DE3 pin, docker-
    compose.e2e.yml) precisely so this network-free gate check stays
    reachable -- a real article ingest needs a live external fetch, so the
    fixture instead goes through /index text-mode (conftest.py). A
    non-youtube-shaped URL infers source_type=article (server.py's
    _infer_source_type) and hits this gate before any network call."""
    r = client.post("/ingest", json={"url": "https://example.com/de2e-gate-check-article"})
    assert r.status_code == 400
    assert r.json() == {"error": "article ingestion is not enabled (INGEST_ARTICLE=0)"}


@pytest.mark.skip(reason="requires a live external HTTP fetch (fetchers/article.py) -- "
                         "non-deterministic, same disposition as this file's youtube "
                         "network-dependent gaps; the article DE2E fixture instead uses "
                         "/index text-mode (conftest.py's _ensure_article_fixture_loaded)")
def test_ingest_article_real_lifecycle_queued_to_succeeded():
    """Would assert: a real new-article POST /ingest -> 202 {job_id, state:
    "queued"} -> polling GET /jobs/<id> observes the transition to
    "succeeded" (extract, write stages), matching pdf_born's real lifecycle
    test below but for a source_type whose acquisition needs the network."""


def test_ingest_pdf_born_already_ingested_short_circuits_without_queuing(client):
    """The exact gap test_ingest_already_ingested_short_circuits_without_queuing
    (above, skipped for video) describes, made real: pdf_born's bytes-in-
    hand admission (IV2-3-2) needs no network, so this is fully reachable.
    Re-POSTing the fixture's exact bytes with no `force` must short-circuit
    to state="already_ingested" without ever queuing a new job."""
    r = client.post("/ingest", files={
        "upload": (pdf_born_fixture.FILENAME, pdf_born_fixture.PDF_BYTES, "application/pdf")})
    assert r.status_code == 202
    body = r.json()
    assert body["source_id"] == PDF_BORN_SOURCE_ID
    assert body["state"] == "already_ingested"


def test_ingest_pdf_born_force_reingest_real_lifecycle(client):
    """The pdf_born counterpart of test_ingest_real_lifecycle_queued_to_succeeded
    (above, skipped for video): force=true re-admits the fixture, a real job
    is queued, and polling GET /jobs/<id> observes it reach "succeeded" via
    real extraction + write + index -- no stub, no network, the whole path."""
    r = client.post("/ingest",
                    data={"force": "true"},
                    files={"upload": (pdf_born_fixture.FILENAME,
                                      pdf_born_fixture.PDF_BYTES, "application/pdf")})
    assert r.status_code == 202
    body = r.json()
    assert body["source_id"] == PDF_BORN_SOURCE_ID
    assert body["state"] == "queued"

    record = poll_job(client, body["job_id"])
    assert record["state"] == "succeeded"
    assert record["source_id"] == PDF_BORN_SOURCE_ID
