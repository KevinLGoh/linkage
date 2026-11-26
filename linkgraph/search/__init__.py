"""Find passages by the words they contain. Retrieval helps a reader reach filing text: it never defines what a filing says,
and passing over a passage says nothing about it. Everything here derives from documents/passages/ and is rebuilt when asked."""

from .bm25 import (
    DEFAULT_SETTINGS,
    MAX_QUERY_CHARACTERS,
    MAX_TERMS,
    METHOD,
    Hit,
    SearchResult,
    Settings,
    query_terms,
    search,
)

__all__ = ["DEFAULT_SETTINGS", "MAX_QUERY_CHARACTERS", "MAX_TERMS", "METHOD", "Hit", "SearchResult", "Settings", "query_terms", "search"]
