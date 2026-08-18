"""IV2-0-3 (INGESTION-V2-BACKLOG.md): registry of source-type fetchers.

Additive scaffolding only -- /ingest's existing YouTube control flow is NOT
rewired through this registry. Routing a live, heavily-tested code path
through new dispatch machinery for a registry holding exactly one entry
would be risk for no functional benefit today (the same caution that kept
locator.py's article/pdf_born/pdf_ocr/repo branches out of any live /digest
call path in IV2-0-1, applied here to /ingest instead). The youtube_video
entry registered in server.py wraps today's fetch_metadata and
_acquire_transcript_and_visual UNCHANGED, so the calling convention below is
fixed and testable ahead of Phase 2 registering a second, real fetcher --
at which point /ingest's dispatch can switch to this registry with two real
cases to design against, rather than one.
"""


class Fetcher:
    """A source-type fetcher has two phases, matching /ingest's existing
    two-phase job model (P1-2, I-NC25):

    resolve_meta(url) -> dict
        Fast, synchronous, called directly in the /ingest handler BEFORE a
        job is queued -- used to compute source_id and check idempotency
        (I-NC1) without doing any slow acquisition work.

    acquire(url, workdir, meta, want_visual, source_id) -> dict
        The potentially-slow part (download, transcode, OCR, clone), called
        inside the job worker with a scratch workdir already provisioned.
        Return shape is fetcher-specific; youtube_video's is
        {"transcript", "source", "visual"}, matching
        _acquire_transcript_and_visual's existing return triple.
    """

    def __init__(self, resolve_meta, acquire):
        self.resolve_meta = resolve_meta
        self.acquire = acquire


_FETCHERS: dict[str, "Fetcher"] = {}


def register(source_type, fetcher):
    _FETCHERS[source_type] = fetcher


def get(source_type):
    """Returns the registered Fetcher for source_type, or None."""
    return _FETCHERS.get(source_type)


def registered_types():
    return sorted(_FETCHERS)
