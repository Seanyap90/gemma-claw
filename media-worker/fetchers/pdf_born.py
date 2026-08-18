"""IV2-3-2 (INGESTION-V2-BACKLOG.md, INGESTION-V2-SPEC.md §4.2): document
fetcher for source_type=pdf_born. PDF/DOCX/PPTX all share this ONE fetcher
and this ONE source_type -- the request contract's source_type enum
(INGESTION-V2-SPEC.md §2.1) only ever lists "pdf_born", never a separate
docx/ppt value; extractor SELECTION by file extension happens at the /ingest
wiring layer, not here. This module only obtains raw bytes -- upload
passthrough or a remote-URL GET -- and sniffs them well enough to reject an
HTML error page masquerading as the requested format (spec's "refuse
text/html masquerading as PDF", generalized to the other two formats since
they share this fetcher).

Failure classification (INGESTION-V2-SPEC.md §8.1), matching
fetchers/article.py's taxonomy:
- RetryableError: transient (timeout, connection error, 5xx). Caller
  decides the retry policy -- this module never retries internally.
- FatalPermissionError: not retryable (4xx).
- FatalContentError: not retryable (unsupported extension, empty body,
  signature mismatch).
"""
import requests

USER_AGENT = "Mozilla/5.0 (compatible; KnowledgeOS-Ingest/1.0)"
TIMEOUT_SEC = 30
MAX_REDIRECTS = 5
# Remote-fetch defense-in-depth: server.py's admission check on
# content_b64/multipart size (INGEST_UPLOAD_MAX_MB) is the authoritative
# limit for uploads; this bounds the OTHER path -- a remote URL, which has
# no admission-time size until it's already downloading -- the same way.
MAX_DOWNLOAD_BYTES = 32 * 1024 * 1024

# Signature bytes each extension must start with. DOCX and PPTX are both
# OOXML zips (python-docx/python-pptx each open the zip themselves and
# raise their own ExtractionError on a corrupt-but-real zip); the shared
# "PK\x03\x04" check here only needs to rule out "this obviously isn't a
# zip at all" (an HTML error page, a login wall) -- deeper zip-content
# verification is deferred, not silently dropped, matching this program's
# standing caution against building fallbacks with no real failure evidence
# yet.
_MAGIC_BYTES = {
    ".pdf": (b"%PDF-",),
    ".docx": (b"PK\x03\x04",),
    ".pptx": (b"PK\x03\x04",),
}


class RetryableError(Exception):
    pass


class FatalPermissionError(Exception):
    pass


class FatalContentError(Exception):
    pass


def ext_of(name):
    """Returns the matching extension for a filename or URL, or None if
    unsupported. Public: server.py's /ingest wiring uses the same lookup to
    pick which extractor module handles the fetched bytes."""
    name = (name or "").lower()
    for ext in _MAGIC_BYTES:
        if name.endswith(ext):
            return ext
    return None


def _validate_signature(content, ext):
    magics = _MAGIC_BYTES[ext]
    if not any(content.startswith(m) for m in magics):
        raise FatalContentError(
            f"content does not match the expected signature for {ext} "
            f"(got {content[:8]!r})")


def from_upload(content, filename):
    """Returns {"content": bytes, "ext": str}. Raises FatalContentError if
    the filename's extension is unsupported, the body is empty, or the
    bytes don't match the expected magic signature -- checked via content
    sniffing rather than a client-declared Content-Type, since a multipart
    upload part carries no server-verified one."""
    ext = ext_of(filename)
    if ext is None:
        raise FatalContentError(
            f"unsupported file extension for {filename!r} "
            f"(expected one of {sorted(_MAGIC_BYTES)})")
    if not content:
        raise FatalContentError("empty upload body")
    _validate_signature(content, ext)
    return {"content": content, "ext": ext}


def from_url(url):
    """Returns {"content": bytes, "ext": str}. Raises RetryableError,
    FatalPermissionError, or FatalContentError -- never retries internally
    (matches fetchers/article.py's policy)."""
    ext = ext_of(url)
    if ext is None:
        raise FatalContentError(
            f"unsupported file extension in URL {url!r} "
            f"(expected one of {sorted(_MAGIC_BYTES)})")

    try:
        session = requests.Session()
        session.max_redirects = MAX_REDIRECTS
        r = session.get(url, timeout=TIMEOUT_SEC,
                        headers={"User-Agent": USER_AGENT},
                        allow_redirects=True, stream=True)
    except requests.TooManyRedirects as exc:
        raise FatalContentError(f"too many redirects fetching {url}") from exc
    except requests.Timeout as exc:
        raise RetryableError(f"timeout fetching {url}") from exc
    except requests.ConnectionError as exc:
        raise RetryableError(f"connection error fetching {url}: {exc}") from exc
    except requests.RequestException as exc:
        raise FatalContentError(f"request failed for {url}: {exc}") from exc

    if r.status_code >= 500:
        raise RetryableError(f"server error {r.status_code} fetching {url}")
    if r.status_code >= 400:
        raise FatalPermissionError(f"client error {r.status_code} fetching {url}")

    buf = bytearray()
    for chunk in r.iter_content(chunk_size=65536):
        buf.extend(chunk)
        if len(buf) > MAX_DOWNLOAD_BYTES:
            raise FatalContentError(
                f"download exceeded {MAX_DOWNLOAD_BYTES} bytes fetching {url}")
    content = bytes(buf)

    if not content:
        raise FatalContentError(f"empty response body for {url}")
    _validate_signature(content, ext)
    return {"content": content, "ext": ext}
