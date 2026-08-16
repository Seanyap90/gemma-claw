"""DE2E-C1 (DE2E-BACKLOG.md) -- DE2E-SPEC.md §5.5 row 16: frame embedding &
serving, including the extension guard and the path-escape containment
check (server.py:586-610)."""
from conftest import VISUAL_SOURCE_ID

REAL_FRAME = f"{VISUAL_SOURCE_ID}/{VISUAL_SOURCE_ID}-visual-001.jpg"


def test_frame_serves_jpeg(client):
    r = client.get(f"/frames/{REAL_FRAME}")
    assert r.status_code == 200
    assert r.headers["Content-Type"] == "image/jpeg"
    assert r.content[:2] == b"\xff\xd8"  # JPEG magic bytes
    assert "immutable" in r.headers.get("Cache-Control", "")


def test_frame_serves_identically_twice(client):
    r1 = client.get(f"/frames/{REAL_FRAME}")
    r2 = client.get(f"/frames/{REAL_FRAME}")
    assert r1.content == r2.content


def test_frame_nonexistent_file_404(client):
    r = client.get(f"/frames/{VISUAL_SOURCE_ID}/{VISUAL_SOURCE_ID}-visual-999.jpg")
    assert r.status_code == 404


def test_frame_non_jpg_extension_404(client):
    """server.py:592-593 rejects on extension before any filesystem access."""
    for rel in ("etc/passwd", f"{VISUAL_SOURCE_ID}/manifest.json", "frames.py"):
        r = client.get(f"/frames/{rel}")
        assert r.status_code == 404, rel


def test_frame_path_escape_client_normalized_never_reaches_the_route(client):
    """Plain `../` dot-segments never reach server.py's containment guard at
    all: httpx (like any RFC-3986-compliant client, browsers included)
    collapses them client-side before the request leaves, so
    `/frames/../../../../etc/passwd.jpg` is sent as `/etc/passwd.jpg` --
    outside `/frames/*` entirely, landing on Flask's generic 404 (an HTML
    body), never on the `/frames/<path:rel>` route. Verified live
    (`r.url` shows the collapsed path). This is a property of the transport,
    not of server.py, and is characterized here so a future change to the
    guard doesn't get credited for something the client already prevented."""
    for rel in ("../../../../etc/passwd.jpg", f"{VISUAL_SOURCE_ID}/../../../etc/passwd.jpg"):
        r = client.get(f"/frames/{rel}")
        assert r.status_code == 404, rel
        assert "/frames/" not in str(r.url), (
            f"expected client-side normalization to route this outside /frames/: {r.url}")


def test_frame_path_escape_encoded_404_from_the_route_itself(client):
    """server.py:598-604 roots the path via os.path.normpath("/" + rel)
    before joining to FRAMES_ROOT and checking abspath containment. A
    percent-encoded dot-segment survives client-side normalization (the
    client only collapses literal `../`, not `%2e%2e/`) and does reach the
    route -- this is what actually exercises the server's own guard, and it
    returns the route's own bare `("", 404)`, not Flask's generic 404 page."""
    r = client.get("/frames/..%2f..%2f..%2fetc%2fpasswd.jpg")
    assert "/frames/" in str(r.url), "expected this payload to reach the route unmodified"
    assert r.status_code == 404
    assert r.content == b""
