"""DE2E-C2 (DE2E-BACKLOG.md) -- DE2E-SPEC.md §5.5 row 13 (server half):
projection_generation bump -> etag_parts.generation change -> /source/<sid>
ETag change, and nothing else in the response moves. Characterizes
server.py:481-483 (the per-source counter) and :1955-1993 (etag_parts /
etag composition)."""
from conftest import TRANSCRIPT_SOURCE_ID, VISUAL_SOURCE_ID


def test_reindex_bumps_generation_and_etag_only(client):
    for sid in (VISUAL_SOURCE_ID, TRANSCRIPT_SOURCE_ID):
        before = client.get(f"/source/{sid}").json()

        r = client.post("/reindex_all")
        assert r.status_code == 200

        after = client.get(f"/source/{sid}").json()

        assert after["etag_parts"]["generation"] == before["etag_parts"]["generation"] + 1
        assert after["etag"] != before["etag"], "generation moved, so the composed etag must too"

        # Nothing else in etag_parts moves: content didn't change, only the
        # counter that exists precisely because frame_path is re-derived
        # from disk at index time (DE2E-SPEC.md §2.2) and could silently
        # drift without this signal.
        assert after["etag_parts"]["manifest_digest"] == before["etag_parts"]["manifest_digest"]
        assert after["etag_parts"]["corrections_digest"] == before["etag_parts"]["corrections_digest"]
        assert after["etag_parts"]["sidecar_digest"] == before["etag_parts"]["sidecar_digest"]

        # And nothing else in the response body moves either.
        assert after["manifest"] == before["manifest"]
        assert after["corrections"] == before["corrections"]
        assert after["visual_status"] == before["visual_status"]


def test_reindex_generation_is_per_source_not_global(client):
    """index_source() only ever reindexes the sid it's called for; /reindex_all
    bumps every known source's counter by exactly one per call -- confirms
    both fixture sources move together, not one skipped or double-bumped."""
    before = {sid: client.get(f"/source/{sid}").json()["etag_parts"]["generation"]
              for sid in (VISUAL_SOURCE_ID, TRANSCRIPT_SOURCE_ID)}
    client.post("/reindex_all").raise_for_status()
    after = {sid: client.get(f"/source/{sid}").json()["etag_parts"]["generation"]
             for sid in (VISUAL_SOURCE_ID, TRANSCRIPT_SOURCE_ID)}
    for sid in before:
        assert after[sid] == before[sid] + 1, sid
