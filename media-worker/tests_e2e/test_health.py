"""DE2E-B3 acceptance smoke test -- proves the harness skeleton itself works
(readiness gate, config assertion, fixture load, client fixture) before any
DE2E-C* row is written against it."""


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["smolvlm"] is False, "DE2E-B1's stack must boot GPU-free (AC-2)"


def test_fixture_sources_present(client):
    r = client.get("/sources")
    assert r.status_code == 200
    ids = {s["source_id"] for s in r.json()["sources"]}
    assert {"l9_UDSaiFj4", "srINQe3iB14"} <= ids
