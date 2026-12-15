"""Choose what to quote from a passage or a table, verbatim, so the source check can find it.

Query words are found with the tokenizer the search uses, so "margins" and "changed" count for "margin" and "change", as they
did when the passage was ranked. A quote starts and ends at white space in the passage's own text, never inside a word or a
number, because the source check refuses a quote that is part of a longer word or number ("36.9" inside "$136.9")."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from typing import Mapping, Sequence

from ..search import DEFAULT_SETTINGS
from ..search.bm25 import match_expression

MAX_SENTENCES = 2
MAX_QUOTE_CHARACTERS = 400


_BEGIN, _END = "", ""
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])[\"'”’)\]]*\s+")


@dataclass(frozen=True)
class Quote:
    text: str
    matched_terms: tuple[str, ...]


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


Weights = Mapping[str, float]


def _covered(spans: dict[str, list[tuple[int, int]]], start: int, end: int,
             weights: Weights | None = None) -> tuple[list[str], float, int]:
    """The terms inside start:end, their summed weight (1 each without weights) and how often they occur."""
    inside = {term: sum(1 for s, e in found if start <= s and e <= end) for term, found in spans.items()}
    terms = [term for term, count in inside.items() if count]
    return terms, sum((weights or {}).get(term, 1.0) for term in terms), sum(inside.values())


def _trimmed(text: str, start: int, end: int, spans: dict[str, list[tuple[int, int]]],
             weights: Weights | None = None) -> tuple[int, int]:
    """A run of whole white-space-separated words of at most MAX_QUOTE_CHARACTERS inside start:end, carrying the most term weight. It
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
        _, weight, occurrences = _covered(spans, first, last, weights)
        key = (weight, occurrences)
        if best is None or key > best[0]:
            best = (key, (first, last))
    return (start, end) if best is None else best[1]


def from_text(text: str, spans: dict[str, list[tuple[int, int]]], weights: Weights | None = None) -> Quote:
    """The window of up to MAX_SENTENCES adjoining sentences whose distinct terms weigh most (each counts 1 without
    `weights`), then the fewest sentences, then the most occurrences, then the earliest. With no term in the text, as when a
    passage matched on its headings alone, the first sentence."""
    sentences = _sentences(text)
    best = None
    for size in range(1, MAX_SENTENCES + 1):
        for i in range(len(sentences) - size + 1):
            start, end = sentences[i][0], sentences[i + size - 1][1]
            _, weight, occurrences = _covered(spans, start, end, weights)
            key = (-weight, size, -occurrences, start)
            if best is None or key < best[0]:
                best = (key, start, end)
    if best is None:
        return Quote(text.strip(), ())
    start, end = _trimmed(text, best[1], best[2], spans, weights)
    return Quote(text[start:end], tuple(_covered(spans, start, end)[0]))


def from_lines(lines: Sequence[str], spans: Sequence[dict[str, list[tuple[int, int]]]], weights: Weights | None = None) -> Quote | None:
    """The one displayed line of a table whose distinct terms weigh most, then holding a figure, then the most occurrences, then
    the earliest; with no term in any, the first line with a figure. A table is checked one row at a time, so lines are never
    joined."""
    best = None
    for at, line in enumerate(lines):
        if not any(c.isalnum() for c in line):
            continue
        terms, weight, occurrences = _covered(spans[at], 0, len(line), weights)
        key = (-weight, not any(c.isdigit() for c in line), -occurrences, at)
        if best is None or key < best[0]:
            best = (key, Quote(line, tuple(terms)))
    return None if best is None else best[1]
