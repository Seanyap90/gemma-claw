"""DE2E-C2 (DE2E-BACKLOG.md) -- DE2E-SPEC.md §5.5 row 15 (rewritten):
characterizes server.py's `_prov_for`/`_fn_provenance_for_cards` (the
`provenance_for_cards` deterministic stage, server.py:1628-1667) directly,
via real digest chunks. Does NOT attempt "no fabricated citations" -- that
is a quality property of LLM-generated card text, not a behavior contract,
and belongs to the Gemini oracle (DE2E-SPEC.md §5.5 row 15 disposition).

This calls the deterministic function inside the container the same way the
repo's own test_retrieval_units.py does (`docker exec media-worker python3
...`, per its docstring) -- entirely GPU-free, no `llm` stage, no capability
manifest run. server.py is never modified; only imported and called."""
import json
import subprocess
import tempfile
from pathlib import Path

import pytest

from conftest import ARTICLE_SOURCE_ID, PDF_BORN_SOURCE_ID, TRANSCRIPT_SOURCE_ID


def _run_provenance_for_cards(container_name: str, source_id: str, digest_chunks, cards):
    payload = {"digest": {"chunks": digest_chunks}, "cards": {"cards": cards},
               "_source_id": source_id}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(payload, f)
        host_path = f.name
    try:
        container_path = "/tmp/de2e_prov_context.json"
        subprocess.run(["docker", "cp", host_path, f"{container_name}:{container_path}"],
                        check=True, capture_output=True)
        script = (
            "import json, sys; sys.path.insert(0, '/app'); import server; "
            f"ctx = json.load(open('{container_path}')); "
            "sid = ctx.pop('_source_id'); "
            "print(json.dumps(server._fn_provenance_for_cards(ctx, sid)))"
        )
        proc = subprocess.run(
            ["docker", "exec", container_name, "python3", "-c", script],
            check=True, capture_output=True, text=True,
        )
    finally:
        Path(host_path).unlink(missing_ok=True)
    # The container's module-level import prints progress bars to stderr
    # (HF Hub warning, weight loading) -- stdout carries only our one
    # json.dumps line.
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.fixture()
def digest_chunks(client):
    return client.post("/digest", json={"source_id": TRANSCRIPT_SOURCE_ID}).json()["chunks"]


def test_provenance_hit_shape(client, container_name, digest_chunks):
    """A card whose back/front text is a verbatim (normalized) substring of
    a real chunk must be annotated with content_type/chunk_index/frame_path
    and verbatim:true -- the exact fields _prov_for adds on a hit
    (server.py:1628-1636), merged over the original card fields."""
    target = digest_chunks[0]
    card = {"front": "some question", "back": target["text"][:40]}

    result = _run_provenance_for_cards(container_name, TRANSCRIPT_SOURCE_ID, digest_chunks, [card])

    annotated = result["cards"][0]
    assert annotated["front"] == card["front"]
    assert annotated["back"] == card["back"]
    assert annotated["source_id"] == TRANSCRIPT_SOURCE_ID
    assert annotated["content_type"] == target["content_type"]
    assert annotated["chunk_index"] == target["chunk_index"]
    assert annotated["frame_path"] == target["frame_path"]
    assert annotated["verbatim"] is True


def test_provenance_miss_shape_omits_not_nulls(client, container_name, digest_chunks):
    """A card whose text matches no chunk gets only source_id + verbatim:false
    added -- content_type/chunk_index/frame_path must be ABSENT from the
    dict, not present-with-null (server.py:1636-1637's bare `return`, no
    keys included). This is the exact distinction DE2E-SPEC.md §5.4 calls
    out as a golden-master trap."""
    card = {"front": "some question",
            "back": "this text matches absolutely nothing in the corpus xyzzy plugh 12345"}

    result = _run_provenance_for_cards(container_name, TRANSCRIPT_SOURCE_ID, digest_chunks, [card])

    annotated = result["cards"][0]
    assert annotated["source_id"] == TRANSCRIPT_SOURCE_ID
    assert annotated["verbatim"] is False
    assert "content_type" not in annotated
    assert "chunk_index" not in annotated
    assert "frame_path" not in annotated


def test_provenance_checks_back_before_front(client, container_name, digest_chunks):
    """_fn_provenance_for_cards passes [back, front] in that priority order
    (server.py:1657, P2-4's ordering rationale) -- a card whose back matches
    one chunk and whose front matches a DIFFERENT chunk must resolve to the
    back's chunk."""
    back_target = digest_chunks[0]
    front_target = digest_chunks[1] if len(digest_chunks) > 1 else digest_chunks[0]
    card = {"front": front_target["text"][:40], "back": back_target["text"][:40]}

    result = _run_provenance_for_cards(container_name, TRANSCRIPT_SOURCE_ID, digest_chunks, [card])

    annotated = result["cards"][0]
    assert annotated["chunk_index"] == back_target["chunk_index"]
    assert annotated["content_type"] == back_target["content_type"]


def test_provenance_repeatable(client, container_name, digest_chunks):
    target = digest_chunks[0]
    card = {"front": "q", "back": target["text"][:30]}
    r1 = _run_provenance_for_cards(container_name, TRANSCRIPT_SOURCE_ID, digest_chunks, [card])
    r2 = _run_provenance_for_cards(container_name, TRANSCRIPT_SOURCE_ID, digest_chunks, [card])
    assert r1 == r2


# ---------------------------------------------------------------------------
# IV2-X-1 (INGESTION-V2-BACKLOG.md) -- row 15 parametrized rows for the
# article/pdf_born source types (Phase 2/3). _fn_provenance_for_cards is
# source_type-agnostic (it only ever reads digest chunks' text/content_type/
# chunk_index/frame_path, CKO-SPEC.md's locator-not-source-type-specific
# rule), so this exercises the exact same deterministic function as the
# TRANSCRIPT_SOURCE_ID tests above, just against a §section/p<page>¶<para>
# locator source instead of [mm:ss].
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("source_id", [ARTICLE_SOURCE_ID, PDF_BORN_SOURCE_ID])
def test_provenance_hit_shape_new_source_types(client, container_name, source_id):
    digest_chunks = client.post("/digest", json={"source_id": source_id}).json()["chunks"]
    target = digest_chunks[0]
    card = {"front": "some question", "back": target["text"][:40]}

    result = _run_provenance_for_cards(container_name, source_id, digest_chunks, [card])

    annotated = result["cards"][0]
    assert annotated["source_id"] == source_id
    assert annotated["content_type"] == target["content_type"] == "text"
    assert annotated["chunk_index"] == target["chunk_index"]
    assert annotated["verbatim"] is True


@pytest.mark.parametrize("source_id", [ARTICLE_SOURCE_ID, PDF_BORN_SOURCE_ID])
def test_provenance_miss_shape_omits_not_nulls_new_source_types(client, container_name, source_id):
    digest_chunks = client.post("/digest", json={"source_id": source_id}).json()["chunks"]
    card = {"front": "some question",
            "back": "this text matches absolutely nothing in the corpus xyzzy plugh 12345"}

    result = _run_provenance_for_cards(container_name, source_id, digest_chunks, [card])

    annotated = result["cards"][0]
    assert annotated["source_id"] == source_id
    assert annotated["verbatim"] is False
    assert "content_type" not in annotated
    assert "chunk_index" not in annotated
