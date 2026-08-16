"""DE2E-C1 (DE2E-BACKLOG.md) -- Layer A-core deterministic backbone.
DE2E-SPEC.md §5.5 rows 2 (CKO formation), 6 (set-scoped retrieve, server
half), 8 (digest), 9 (corrections overlay). Every assertion is against a
GPU-free, byte-deterministic read seam (DE2E-SPEC.md §2.7); nothing here
calls an `llm` stage or touches goclaw."""
from _golden import assert_repeatable
from conftest import CORRECTION_CHUNK_INDEX, CORRECTION_QUERY, TRANSCRIPT_SOURCE_ID, VISUAL_SOURCE_ID


# ---------------------------------------------------------------------------
# Row 2 -- CKO formation: GET /source/<sid>, GET /sources, ETag/If-None-Match
# ---------------------------------------------------------------------------

def test_source_shape_repeatable(client):
    for sid in (VISUAL_SOURCE_ID, TRANSCRIPT_SOURCE_ID):
        body = assert_repeatable(lambda sid=sid: client.get(f"/source/{sid}").json())
        assert body["source_id"] == sid
        assert set(body.keys()) >= {
            "source_id", "manifest", "corrections", "visual_status", "etag", "etag_parts"}
        assert set(body["etag_parts"].keys()) == {
            "manifest_digest", "corrections_digest", "sidecar_digest", "generation"}


def test_source_if_none_match_304(client):
    r1 = client.get(f"/source/{VISUAL_SOURCE_ID}")
    assert r1.status_code == 200
    etag = r1.headers["ETag"]

    r2 = client.get(f"/source/{VISUAL_SOURCE_ID}", headers={"If-None-Match": etag})
    assert r2.status_code == 304
    assert r2.content == b""
    assert r2.headers["ETag"] == etag


def test_source_unknown_404(client):
    r = client.get("/source/de2e-nonexistent-source-xyz")
    assert r.status_code == 404
    assert r.json() == {"error": "source not found"}


def test_sources_list_repeatable(client):
    body = assert_repeatable(lambda: client.get("/sources").json())
    ids = {s["source_id"] for s in body["sources"]}
    assert {VISUAL_SOURCE_ID, TRANSCRIPT_SOURCE_ID} <= ids
    for s in body["sources"]:
        assert set(s.keys()) >= {
            "source_id", "etag", "etag_parts", "visual_status", "chunk_counts", "ingest_timestamp"}


# ---------------------------------------------------------------------------
# Row 6 (server half) -- /retrieve unscoped, scalar source_id, source_ids set,
# and the ADR-21 F1-corollary empty-set guard.
# ---------------------------------------------------------------------------

def test_retrieve_unscoped_repeatable(client):
    body = assert_repeatable(
        lambda: client.post("/retrieve", json={"q": "kubernetes", "n": 5}).json())
    assert body["query"] == "kubernetes"
    assert len(body["results"]) > 0


def test_retrieve_scalar_source_id_scopes(client):
    body = assert_repeatable(
        lambda: client.post("/retrieve", json={
            "q": "kubernetes", "source_id": TRANSCRIPT_SOURCE_ID, "n": 5}).json())
    assert body["results"], "expected at least one hit"
    assert {r["source_id"] for r in body["results"]} == {TRANSCRIPT_SOURCE_ID}


def test_retrieve_source_ids_set_scopes(client):
    body = assert_repeatable(
        lambda: client.post("/retrieve", json={
            "q": "kubernetes", "source_ids": [VISUAL_SOURCE_ID, TRANSCRIPT_SOURCE_ID],
            "n": 10}).json())
    assert body["results"]
    assert {r["source_id"] for r in body["results"]} <= {VISUAL_SOURCE_ID, TRANSCRIPT_SOURCE_ID}


def test_retrieve_empty_source_ids_set_is_empty_never_corpus(client):
    """ADR-21's F1-corollary guard: source_ids: [] must short-circuit to zero
    results, never fall through to unscoped/corpus-wide (DE2E-SPEC.md §2.7)."""
    body = assert_repeatable(
        lambda: client.post("/retrieve", json={
            "q": "kubernetes", "source_ids": []}).json())
    assert body == {"query": "kubernetes", "results": []}


def test_retrieve_empty_query_short_circuits(client):
    body = assert_repeatable(lambda: client.post("/retrieve", json={"q": ""}).json())
    assert body == {"query": "", "results": []}


# ---------------------------------------------------------------------------
# Row 8 -- /digest, including the empty-source_id shape that omits n_chunks
# (DE2E-SPEC.md §5.5's amendment: this row was never asserted before).
# ---------------------------------------------------------------------------

def test_digest_shape_repeatable(client):
    body = assert_repeatable(
        lambda: client.post("/digest", json={"source_id": TRANSCRIPT_SOURCE_ID}).json())
    assert body["source_id"] == TRANSCRIPT_SOURCE_ID
    assert body["n_chunks"] == len(body["chunks"])
    assert "windowed" in body, "DIGEST_WINDOWED=1 is I-DE3's pinned baseline"
    assert isinstance(body["windowed"], str)


def test_digest_empty_source_id_omits_n_chunks(client):
    body = assert_repeatable(lambda: client.post("/digest", json={"source_id": ""}).json())
    assert body == {"source_id": "", "chunks": []}
    assert "n_chunks" not in body
    assert "windowed" not in body


# ---------------------------------------------------------------------------
# Row 9 -- corrections overlay (CKO_CORRECTIONS=1), exercised via the seeded
# DE2E-B2 fixture correction. Also proves the un-corrected chunks in the
# same response are NOT annotated (the overlay is per-chunk, not per-source).
# ---------------------------------------------------------------------------

def test_corrections_overlay_applied(client):
    body = assert_repeatable(
        lambda: client.post("/retrieve", json={
            "q": CORRECTION_QUERY, "source_id": TRANSCRIPT_SOURCE_ID, "n": 5}).json())
    by_idx = {r["chunk_index"]: r for r in body["results"]}
    corrected = by_idx[CORRECTION_CHUNK_INDEX]
    assert corrected["corrected"] is True
    assert corrected["corrections"] == [{
        "original_text": "[01:12] passed this exam back in 2021 and 2024.",
        "corrected_text": "[01:12] passed this exam back in 2021 and 2024 (DE2E fixture correction).",
        "reason": "DE2E-B2 seeded fixture correction for row 9 characterization",
    }]
    for idx, r in by_idx.items():
        if idx != CORRECTION_CHUNK_INDEX:
            assert "corrected" not in r
            assert "corrections" not in r


def test_correct_get_records(client):
    body = assert_repeatable(lambda: client.get(f"/correct/{TRANSCRIPT_SOURCE_ID}").json())
    assert body["source_id"] == TRANSCRIPT_SOURCE_ID
    assert len(body["records"]) == 1
    assert body["records"][0]["chunk_index"] == CORRECTION_CHUNK_INDEX


def test_correct_get_records_absent_source_returns_empty(client):
    body = assert_repeatable(lambda: client.get(f"/correct/{VISUAL_SOURCE_ID}").json())
    assert body == {"source_id": VISUAL_SOURCE_ID, "records": []}
