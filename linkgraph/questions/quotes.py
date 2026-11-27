"""Choose what to quote from a passage or a table, verbatim, so the source check can find it.

Query words are found with the tokenizer the search uses, so "margins" and "changed" count for "margin" and "change", as they
did when the passage was ranked. A quote starts and ends at white space in the passage's own text, never inside a word or a
number, because the source check refuses a quote that is part of a longer word or number ("36.9" inside "$136.9")."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from typing import Sequence

from ..search import DEFAULT_SETTINGS
from ..search.bm25 import match_expression

MAX_SENTENCES = 2
MAX_QUOTE_CHARACTERS = 400

# Words a question needs but a quote should not be chosen for. They still reach the search, which weighs them itself.
FUNCTION_WORDS = frozenset("""
a an the and or but of in on at to for by with from as into over under about during than then so if not no
is are was were be been being do does did has have had will would shall should can could may might
what why how when where which who whom whose that this these those it its their there they them we our us you your i me my
much many any some
""".split())

_BEGIN, _END = "", ""
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])[\"'”’)\]]*\s+")


@dataclass(frozen=True)
class Quote:
    text: str
    matched_terms: tuple[str, ...]


def content_terms(terms: Sequence[str]) -> tuple[str, ...]:
    """The query's terms less function words, or all of them when nothing else is left."""
    kept = tuple(t for t in terms if t.casefold().strip("?!.,;:'\"()") not in FUNCTION_WORDS)
    return kept or tuple(terms)


def term_spans(texts: Sequence[str], terms: Sequence[str]) -> list[dict[str, list[tuple[int, int]]]]:
    """For each text, where each term matches it, as character spans."""
    found: list[dict[str, list[tuple[int, int]]]] = [{} for _ in texts]
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute(f"CREATE VIRTUAL TABLE t USING fts5(body, tokenize='{DEFAULT_SETTINGS.tokenizer}')")
        connection.executemany("INSERT INTO t(rowid, body) VALUES (?, ?)",
                               ((i, text) for i, text in enumerate(texts) if _BEGIN not in text and _END not in text))
        for term in terms:
            for rowid, marked in connection.execute("SELECT rowid, highlight(t, 0, ?, ?) FROM t WHERE t MATCH ?",
                                                    (_BEGIN, _END, match_expression([term]))):
                found[rowid][term] = _marked_spans(marked)
    finally:
        connection.close()
    return found


def _marked_spans(marked: str) -> list[tuple[int, int]]:
    spans, at, start = [], 0, None
    for character in marked:
        if character == _BEGIN:
            start = at
        elif character == _END:
            spans.append((start, at))
        else:
            at += 1
    return spans


def _sentences(text: str) -> list[tuple[int, int]]:
    spans, start = [], 0
    for brk in _SENTENCE_BREAK.finditer(text):
        spans.append((start, brk.start() + len(brk.group().rstrip())))
        start = brk.end()
    spans.append((start, len(text)))
    return [_stripped(text, s, e) for s, e in spans if text[s:e].strip()]


def _stripped(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def _covered(spans: dict[str, list[tuple[int, int]]], start: int, end: int) -> tuple[list[str], int]:
    inside = {term: sum(1 for s, e in found if start <= s and e <= end) for term, found in spans.items()}
    return [term for term, count in inside.items() if count], sum(inside.values())


def _trimmed(text: str, start: int, end: int, spans: dict[str, list[tuple[int, int]]]) -> tuple[int, int]:
    """A run of whole white-space-separated words of at most MAX_QUOTE_CHARACTERS inside start:end, carrying the most terms. It
    starts at a word holding a term, so the quote does not open on words that carry none."""
    if end - start <= MAX_QUOTE_CHARACTERS:
        return start, end
    words = [(start + m.start(), start + m.end()) for m in re.finditer(r"\S+", text[start:end])]
    holding = {i for i, (first, stop) in enumerate(words) for found in spans.values() for s, _ in found if first <= s < stop}
    best: tuple[tuple[int, int], tuple[int, int]] | None = None
    for i, (first, _) in enumerate(words):
        if holding and i not in holding:
            continue
        last = None
        for _, stop in words[i:]:
            if stop - first > MAX_QUOTE_CHARACTERS:
                break
            last = stop
        if last is None:
            continue
        terms, occurrences = _covered(spans, first, last)
        key = (len(terms), occurrences)
        if best is None or key > best[0]:
            best = (key, (first, last))
    return (start, end) if best is None else best[1]


def from_text(text: str, spans: dict[str, list[tuple[int, int]]]) -> Quote:
    """The window of up to MAX_SENTENCES adjoining sentences carrying the most distinct terms, then the fewest sentences, then
    the most occurrences, then the earliest. With no term in the text, as when a passage matched on its headings alone, the
    first sentence."""
    sentences = _sentences(text)
    best = None
    for size in range(1, MAX_SENTENCES + 1):
        for i in range(len(sentences) - size + 1):
            start, end = sentences[i][0], sentences[i + size - 1][1]
            terms, occurrences = _covered(spans, start, end)
            key = (-len(terms), size, -occurrences, start)
            if best is None or key < best[0]:
                best = (key, start, end)
    if best is None:
        return Quote(text.strip(), ())
    start, end = _trimmed(text, best[1], best[2], spans)
    return Quote(text[start:end], tuple(_covered(spans, start, end)[0]))


def from_lines(lines: Sequence[str], spans: Sequence[dict[str, list[tuple[int, int]]]]) -> Quote | None:
    """The one displayed line of a table carrying the most distinct terms, then holding a figure, then the most occurrences, then
    the earliest; with no term in any, the first line with a figure. A table is checked one row at a time, so lines are never
    joined."""
    best = None
    for at, line in enumerate(lines):
        if not any(c.isalnum() for c in line):
            continue
        terms, occurrences = _covered(spans[at], 0, len(line))
        key = (-len(terms), not any(c.isdigit() for c in line), -occurrences, at)
        if best is None or key < best[0]:
            best = (key, Quote(line, tuple(terms)))
    return None if best is None else best[1]
