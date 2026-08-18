"""IV2-0-3 (INGESTION-V2-BACKLOG.md): registry of source-type extractors.

Genuinely EMPTY today -- no entry is registered, not even youtube_video.
Its chunking (_chunk_stream, in server.py's write_cko_entries) is inline,
never factored into a standalone extractor, so wrapping it here would
misrepresent today's architecture rather than describe it. This registry
exists only so the calling convention is fixed ahead of Phase 2's first
real extractor (article), matching fetchers/__init__.py's shape and its
same "additive scaffolding, not a live dispatch path" caution.
"""


class Extractor:
    """A source-type extractor turns raw fetched content into normalized
    entries -- the shape /index's text-mode payload accepts
    (INGESTION-V2-SPEC.md §2.2):

    extract(raw) -> list[{"content_type", "chunk_index", "locator", "text"}]
    """

    def __init__(self, extract):
        self.extract = extract


_EXTRACTORS: dict[str, "Extractor"] = {}


def register(source_type, extractor):
    _EXTRACTORS[source_type] = extractor


def get(source_type):
    """Returns the registered Extractor for source_type, or None."""
    return _EXTRACTORS.get(source_type)


def registered_types():
    return sorted(_EXTRACTORS)
