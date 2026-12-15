"""BM25 search over one filing's passages, on an in-memory SQLite FTS5 index built for each call.

Building takes milliseconds, so nothing is stored and nothing can go stale. Query words reach FTS5 only as quoted strings,
through a bound parameter, so a query has no syntax: it cannot use operators, name columns or fail to parse. Equal scores go
to the earlier passage, so a result never depends on the order SQLite happens to return.

Each pair of adjoining content words in the query is also searched as a phrase, in the same BM25 sum as the single words.
A phrase is weighed by its own rarity, as a word is, so "lead times" ranks a passage that says it above one with "lead" and
"time" apart, with no weight to tune. A phrase matches only where both its words do, so it never adds a passage to the
results, and a query of one content word scores as plain BM25."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Iterable

from ..core.errors import LinkgraphError
from ..parsing.document import NarrativeBlock

METHOD = "bm25_v2"
MAX_QUERY_CHARACTERS = 1000
MAX_TERMS = 64
SCORE_DIGITS = 9

# Closed-class English words, which a phrase pair skips: "inventory and" says no more than "inventory".
FUNCTION_WORDS = frozenset("""
a an the and or but of in on at to for by with from as into over under about during than then so if not no
is are was were be been being do does did has have had will would shall should can could may might
what why how when where which who whom whose that this these those it its their there they them we our us you your i me my
much many any some
""".split())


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
    phrases: tuple[str, ...] = ()


def _words(query: str) -> list[str]:
    """The query's words in order, repeats kept. Control characters separate words, since a NUL would end the text FTS5 reads."""
    if not isinstance(query, str):
        raise LinkgraphError(f"query: {query!r} is not a string")
    if len(query) > MAX_QUERY_CHARACTERS:
        raise LinkgraphError(f"query: {len(query)} characters is above the limit of {MAX_QUERY_CHARACTERS}")
    cleaned = "".join(" " if not c.isprintable() else c for c in query)
    return [word for word in cleaned.split() if any(c.isalnum() for c in word)]


def _bare(word: str) -> str:
    return word.casefold().strip("?!.,;:'\"()")


def is_function_word(word: str) -> bool:
    return _bare(word) in FUNCTION_WORDS


def query_phrases(query: str) -> tuple[str, ...]:
    """The distinct pairs of adjoining words of a query in which neither word is a function word, in order."""
    words = _words(query)
    phrases: dict[str, str] = {}
    for first, second in zip(words, words[1:]):
        if not is_function_word(first) and not is_function_word(second):
            phrases.setdefault(f"{_bare(first)} {_bare(second)}", f"{first} {second}")
    return tuple(phrases.values())


def query_terms(query: str) -> tuple[str, ...]:
    """The distinct words of a query, in order."""
    terms: dict[str, str] = {}
    for word in _words(query):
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
    terms, phrases = query_terms(query), query_phrases(query)
    indexed = [p for p in passages if p.text and (settings.heading_passages or p.kind != "heading")]
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute(f"CREATE VIRTUAL TABLE passages USING fts5(body, context, tokenize='{settings.tokenizer}')")
        connection.executemany("INSERT INTO passages(rowid, body, context) VALUES (?, ?, ?)",
                               ((i, p.text, " ".join(p.heading_path) if settings.heading_context else "")
                                for i, p in enumerate(indexed)))
        rows = connection.execute("SELECT rowid, bm25(passages) FROM passages WHERE passages MATCH ?",
                                  (match_expression((*terms, *phrases)),)).fetchall()
    except sqlite3.Error as exc:
        raise LinkgraphError(f"search could not run: this Python's SQLite may lack FTS5 ({exc})") from exc
    finally:
        connection.close()
    # Rounded before comparing, so a difference in the last bit between platforms cannot reorder equal scores.
    matches = sorted(((round(-score, SCORE_DIGITS), indexed[rowid]) for rowid, score in rows
                      if section is None or indexed[rowid].section_key == section),
                     key=lambda match: (-match[0], match[1].index))
    return SearchResult(METHOD, terms, len(matches),
                        tuple(Hit(rank, score, passage) for rank, (score, passage) in enumerate(matches[:limit], 1)), phrases)
