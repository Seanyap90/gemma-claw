"""IV2-2-1 (INGESTION-V2-BACKLOG.md, INGESTION-V2-SPEC.md §4.1): server-side
article fetcher. Server-side has no CORS wall, unlike the browser-only
frontend/src/lib/ingest/url.ts path -- already live-verified 2026-08-15
against real URLs (INGESTION-PDF-WEBPAGE-DOC.md §2): K8s doc 200/11.6KB,
Elastic doc 200 with a comparison table intact, Substack post 200/27.9KB
with no paywall truncation.

Registration with fetchers.py's registry, and wiring into /ingest, are
IV2-2-3 -- not done here. This module only fetches; it is not yet reachable
from any live route.

Failure classification (INGESTION-V2-SPEC.md §8.1):
- RetryableError: transient (timeout, connection error, 5xx). Caller
  decides the retry policy (job worker, not built yet) -- this module never
  retries internally.
- FatalPermissionError: not retryable (4xx, robots.txt disallow).
- FatalContentError: not retryable (wrong content-type, empty body,
  malformed request).
"""
import re
import urllib.parse
import urllib.robotparser

import requests

USER_AGENT = "Mozilla/5.0 (compatible; KnowledgeOS-Ingest/1.0)"
TIMEOUT_SEC = 15
MAX_REDIRECTS = 5

# INGESTION-V2-SPEC.md §4.1: a rough, pre-extraction signal that a page is
# JS-hydrated (some Elastic docs, Substack feeds) -- the real extractor
# (IV2-2-2, not built yet) measures this precisely post-extraction; this is
# a cheap early warning using only the raw HTML the fetcher already has.
_JS_HYDRATION_MARKER_RE = re.compile(r'<div[^>]+id=["\']__next["\']', re.IGNORECASE)
_BODY_RE = re.compile(r"<body[^>]*>(.*)</body>", re.DOTALL | re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
JS_HYDRATION_BODY_THRESHOLD = 2000


class RetryableError(Exception):
    pass


class FatalPermissionError(Exception):
    pass


class FatalContentError(Exception):
    pass


def _robots_allows(url):
    """Best-effort robots.txt check via the stdlib parser (a well-tested
    standard part -- not worth a custom parser for this). Absence or
    unreachability of robots.txt is NOT a disallow (very common, and
    RobotFileParser.read() already treats a 4xx other than 401/403 as
    allow-all internally); any OTHER read failure (DNS, timeout, connection
    reset) also fails OPEN here -- a momentarily-unreachable robots.txt must
    not block a legitimate fetch."""
    parsed = urllib.parse.urlsplit(url)
    robots_url = urllib.parse.urlunsplit(
        (parsed.scheme, parsed.netloc, "/robots.txt", "", ""))
    rp = urllib.robotparser.RobotFileParser()
    rp.set_url(robots_url)
    try:
        rp.read()
    except Exception:  # noqa: BLE001 -- fail open, see docstring
        return True
    return rp.can_fetch(USER_AGENT, url)


def fetch(url):
    """Returns {"html": str, "warnings": list[str]}. Raises RetryableError,
    FatalPermissionError, or FatalContentError -- never retries internally
    (INGESTION-V2-SPEC.md §8.2: retry policy is the job worker's, not built
    yet)."""
    if not _robots_allows(url):
        raise FatalPermissionError(f"robots.txt disallows fetching {url}")

    try:
        session = requests.Session()
        session.max_redirects = MAX_REDIRECTS
        r = session.get(url, timeout=TIMEOUT_SEC,
                        headers={"User-Agent": USER_AGENT},
                        allow_redirects=True)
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

    content_type = r.headers.get("Content-Type", "")
    if "html" not in content_type.lower() and content_type:
        # A blank Content-Type (some misconfigured servers) is tolerated;
        # an explicit non-HTML type (application/pdf, image/png, ...) is not.
        raise FatalContentError(
            f"unexpected content-type {content_type!r} for {url} (expected HTML)")

    html = r.text
    if not html or not html.strip():
        raise FatalContentError(f"empty response body for {url}")

    warnings = []
    if _JS_HYDRATION_MARKER_RE.search(html):
        body_match = _BODY_RE.search(html)
        body_text = _TAG_RE.sub("", body_match.group(1)) if body_match else html
        if len(body_text) < JS_HYDRATION_BODY_THRESHOLD:
            warnings.append("likely_js_hydrated")

    return {"html": html, "warnings": warnings}
