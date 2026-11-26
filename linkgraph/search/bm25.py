"""BM25 search over one filing's passages, on an in-memory SQLite FTS5 index built for each call.

Building takes milliseconds, so nothing is stored and nothing can go stale. Query words reach FTS5 only as quoted strings,
through a bound parameter, so a query has no syntax: it cannot use operators, name columns or fail to parse. Equal scores go
to the earlier passage, so a result never depends on the order SQLite happens to return."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Iterable

from ..core.errors import LinkgraphError
from ..documents.passages import NarrativeBlock

METHOD = "bm25_v1"
MAX_QUERY_CHARACTERS = 1000
MAX_TERMS = 64
SCORE_DIGITS = 9


@dataclass(frozen=True)
class Settings:
    tokenizer: str = "porter unicode61 remove_diacritics 2"
    heading_context: bool = True        # a passage also matches on the headings above it
    heading_passages: bool = False      # a heading can be returned as a result itself


DEFAULT_SETTINGS = Settings()


@dataclass(frozen=True)
class Hit:
    rank: int
    score: float                        # larger is better, and only comparable within one result
    passage: NarrativeBlock


@dataclass(frozen=True)
class SearchResult:
    method: str
    terms: tuple[str, ...]
    total_matches: int
    hits: tuple[Hit, ...]


def query_terms(query: str) -> tuple[str, ...]:
    """The distinct words of a query, in order. Control characters separate words, since a NUL would end the text FTS5 reads."""
    if not isinstance(query, str):
        raise LinkgraphError(f"query: {query!r} is not a string")
    if len(query) > MAX_QUERY_CHARACTERS:
        raise LinkgraphError(f"query: {len(query)} characters is above the limit of {MAX_QUERY_CHARACTERS}")
    cleaned = "".join(" " if not c.isprintable() else c for c in query)
    terms: dict[str, str] = {}
    for word in cleaned.split():
        if any(c.isalnum() for c in word):
            terms.setdefault(word.casefold(), word)
    if not terms:
        raise LinkgraphError("query: it contains no words to search for")
    if len(terms) > MAX_TERMS:
        raise LinkgraphError(f"query: {len(terms)} distinct words is above the limit of {MAX_TERMS}")
    return tuple(terms.values())


def match_expression(terms: Iterable[str]) -> str:
    """Any word may match. A word FTS5 splits, such as 10-K, must match as adjoining tokens."""
    return " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)


def search(passages: Iterable[NarrativeBlock], query: str, *, section: str | None = None, limit: int = 10,
           settings: Settings = DEFAULT_SETTINGS) -> SearchResult:
    """`section` narrows the results, not the index, so a score means the same with or without it."""
    terms = query_terms(query)
    indexed = [p for p in passages if p.text and (settings.heading_passages or p.kind != "heading")]
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute(f"CREATE VIRTUAL TABLE passages USING fts5(body, context, tokenize='{settings.tokenizer}')")
        connection.executemany("INSERT INTO passages(rowid, body, context) VALUES (?, ?, ?)",
                               ((i, p.text, " ".join(p.heading_path) if settings.heading_context else "")
                                for i, p in enumerate(indexed)))
        rows = connection.execute("SELECT rowid, bm25(passages) FROM passages WHERE passages MATCH ?",
                                  (match_expression(terms),)).fetchall()
    except sqlite3.Error as exc:
        raise LinkgraphError(f"search could not run: this Python's SQLite may lack FTS5 ({exc})") from exc
    finally:
        connection.close()
    # Rounded before comparing, so a difference in the last bit between platforms cannot reorder equal scores.
    matches = sorted(((round(-score, SCORE_DIGITS), indexed[rowid]) for rowid, score in rows
                      if section is None or indexed[rowid].section_key == section),
                     key=lambda match: (-match[0], match[1].index))
    return SearchResult(METHOD, terms, len(matches),
                        tuple(Hit(rank, score, passage) for rank, (score, passage) in enumerate(matches[:limit], 1)))
