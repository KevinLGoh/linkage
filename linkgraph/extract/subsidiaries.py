"""Subsidiaries listed in an EX-21 exhibit, each as a name with its jurisdiction where the line gives one.

A list laid out as a table gives a name cell per row. A list of lines puts name and jurisdiction on one line ("Broadcom
Bermuda LP Bermuda"), so a known place is split off its end: a CLDR country, territory or US state name
(`reference.places`), or an ending a model judged to be a jurisdiction ("PRC", "England and Wales").

Titles, column labels, notes and file names are not entities. Structure settles most of them: the reader's header rows;
the first table's rows and the headings before the first that ends in a place, and later tables' repeats of those rows;
lines that lead in with a colon; notes without a place in a list whose lines give places; and lines that are a file name
or have no letter. A model's judgement of each exhibit's lines settles the rest. Both judgements are read from their cache only, and asked by
`extract/ex21_judge`; an ending not judged is no place, and an exhibit not judged keeps every line structure keeps.
"""

from __future__ import annotations

import functools
import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from ..llm import judge
from ..reference import places as cldr
from ..structured.table_view import row_text

JUDGED = Path(__file__).resolve().parents[1] / "annotation" / "llm_cache" / "ex21"
MODEL_FILE = "model"
KINDS = ("heading", "text", "paragraph", "list_item", "footnote")
LONGEST_LINE = 200
FILE_NAME = re.compile(r"^[\w.-]+\.(?:html?|txt)$", re.IGNORECASE)
NUMBERING = re.compile(r"^\(?\d{1,3}[.)]\s+")
FOOTNOTE = re.compile(r"\s*\(\d\)|\s*\*+")
# A footnote mark before a name, as the table reader shows it: "i Applied Materials 2 LLC", "(a) Atmel Sarl", "(*) Foo Ltd".
LETTER_MARK = re.compile(r"^(?:[ivx]{1,4}|[a-z]|\([^\s()]{1,3}\))\s+(?=[A-Z0-9])")
# One mark, or a run of the same one, before a name: "* Foo Ltd", "†† Foo Ltd", "• Foo Ltd". Whether it is a mark is
# its Unicode category, punctuation or symbol.
REPEATED_MARK = re.compile(r"^(\S)\1*\s+(?=[A-Z0-9])")
# "UCT Thermal Solutions, Inc. (a Delaware corporation)"
ASIDE = re.compile(r"\s*\(an?\s+([^()]+)\)", re.IGNORECASE)
# The capitalised words an aside opens with, before what it calls the company in lower case: "Swiss" in "a Swiss limited
# liability company".
CAPITALISED = re.compile(r"\A((?:[A-Z][\w.'’-]*\s+)+)(?=[a-z])")

JURISDICTION_QUESTION = judge.Question("ex21_jurisdiction", """You read the end of a line in a company's list of
subsidiaries (Exhibit 21 to an SEC filing). Say whether the text, taken whole, names the jurisdiction a company is organised
in: a country, a state, province or other subdivision, a territory, or such a place with the country it is in ("Delaware,
U.S."), written in full, abbreviated or informally ("PRC", "England and Wales", "Labuan"). Text that also holds part of a
company's name or a legal form ("Ltd. PRC", "Holdings Delaware") is not a jurisdiction. Where it is one, give its usual
English name. Call record_jurisdiction once.""", {
    "name": "record_jurisdiction",
    "description": "Record whether the text is a jurisdiction, and which.",
    "input_schema": {"type": "object", "required": ["jurisdiction", "name"], "properties": {
        "jurisdiction": {"type": "boolean"}, "name": {"type": "string", "description": "its usual English name, or empty"}}},
})
LINES_QUESTION = judge.Question("ex21_unlisted_lines", """You read the lines of a company's list of subsidiaries (Exhibit
21 to an SEC filing), numbered. Give the numbers of the lines that do not name a listed entity: titles, column labels,
dates, headings that group the list, notes and footnotes, addresses and page numbers. A line that names an entity, with or
without its jurisdiction, its ownership or a footnote mark, names a listed entity. Call record_lines once.""", {
    "name": "record_lines",
    "description": "Record the numbers of the lines that do not name a listed entity.",
    "input_schema": {"type": "object", "required": ["not_listed"], "properties": {
        "not_listed": {"type": "array", "items": {"type": "integer"}}}},
})


@dataclass(frozen=True)
class Subsidiary:
    name: str
    jurisdiction: str
    line: str                  # the row or line it came from, for the quote


class Places:
    """The names split off the end of a line."""

    def __init__(self, names: Iterable[str]):
        # Longest first, so "United States of America" is split off before "America" could be.
        ordered = sorted({n for n in names if n.strip()}, key=len, reverse=True)
        either = "|".join(re.escape(n) for n in ordered) or "(?!)"
        self.ending = re.compile(r"[,(\s]+(" + either + r")\)?\.?$", re.IGNORECASE)
        self.inside = re.compile(r"(?<!\w)(?:" + either + r")(?!\w)", re.IGNORECASE)
        self.whole = re.compile(r"\(?(?:" + either + r")\)?\.?", re.IGNORECASE)

    def is_place(self, text: str) -> bool:
        return self.whole.fullmatch(text.strip()) is not None

    def aside(self, line: str) -> tuple[int, str] | None:
        """Where an aside that gives the jurisdiction starts, and the jurisdiction: the longest place it names, "Singapore"
        in "(a branch of a Singapore company)", else the capitalised words it opens with, "Chinese" in "(a Chinese
        corporation)". Another aside, "(a subsidiary of the Company)", is None."""
        for found in ASIDE.finditer(line):
            named = [place for place in self.inside.findall(found[1]) if place[0].isupper()]
            opening = CAPITALISED.match(found[1])
            if named or opening:
                return found.start(), max(named, key=len) if named else opening[1].strip()
        return None

    def ends_in_place(self, text: str) -> bool:
        """Whether the text is a place or ends in one: "Delaware", "USA (Delaware)"."""
        return self.ending.search(" " + text.strip()) is not None


@dataclass(frozen=True)
class Reading:
    """What `subsidiaries` reads besides the exhibit: the places, and the lines judged per exhibit not to name an entity,
    by the exhibit's judged text."""
    places: Places
    unlisted: dict[str, frozenset[int]]


def judged(question: judge.Question, folder: Path = JUDGED) -> dict[str, dict[str, Any]]:
    """Every cached answer to this wording of `question`, by input, from the model the ask command last named in the
    question's folder. Nothing is asked here."""
    where = folder / question.family
    if not (where / MODEL_FILE).exists():
        return {}
    model = (where / MODEL_FILE).read_text(encoding="utf-8").strip()
    answers = {}
    for path in sorted(where.glob("*.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        if entry.get("version") == question.version and entry.get("model") == model:
            answers[entry["input"]] = entry["answer"]
    return answers


def jurisdiction_endings(answers: dict[str, dict[str, Any]]) -> list[str]:
    return [ending for ending, answer in answers.items() if isinstance(answer, dict) and answer.get("jurisdiction") is True]


def unlisted_numbers(text: str, answer: Any) -> frozenset[int] | None:
    """The line numbers in a judgement of `text`, or None where any is not one of its lines, so a garbled answer is no
    answer."""
    count = len(text.splitlines())
    numbers = answer.get("not_listed") if isinstance(answer, dict) else None
    if not isinstance(numbers, list) or not all(isinstance(n, int) and 1 <= n <= count for n in numbers):
        return None
    return frozenset(numbers)


def reading_of(place_names: Iterable[str], folder: Path = JUDGED) -> Reading:
    unlisted = {}
    for text, answer in judged(LINES_QUESTION, folder).items():
        numbers = unlisted_numbers(text, answer)
        if numbers is not None:
            unlisted[text] = numbers
    return Reading(Places([*place_names, *jurisdiction_endings(judged(JURISDICTION_QUESTION, folder))]), unlisted)


@functools.cache
def default_reading() -> Reading:
    """The CLDR names and the judgements cached so far, read once.

    Raises:
        LinkgraphError: the CLDR files are missing, unpinned, or no longer match their pins.
    """
    return reading_of(cldr.names())


def is_mark(character: str) -> bool:
    return unicodedata.category(character)[0] in "PS"


def _marked(line: str) -> bool:
    """Whether the line opens with a footnote mark or a bullet."""
    mark = REPEATED_MARK.match(line)
    return bool(LETTER_MARK.match(line) or (mark and is_mark(mark.group(1))))


def unmarked(line: str) -> str:
    """The line without a leading footnote mark, bullet or number, or the footnote marks after its name."""
    line = LETTER_MARK.sub("", line)
    mark = REPEATED_MARK.match(line)
    if mark and is_mark(mark.group(1)):
        line = line[mark.end():]
    return FOOTNOTE.sub("", NUMBERING.sub("", line))


def _split(line: str, places: Places) -> tuple[str, str]:
    line = unmarked(line)
    aside = places.aside(line)
    if aside:
        return line[:aside[0]].strip(" ,."), aside[1]
    match = places.ending.search(line)
    if not match or match.start() == 0:
        return line.strip(" ,."), ""
    name, place = line[:match.start()], match.group(1)
    # "Delaware, U.S.": a state before a comma and a country is part of the jurisdiction.
    if "," in line[match.start():match.start(1)]:
        inner = places.ending.search(name.rstrip(" ,"))
        if inner and inner.start() > 0:
            name, place = name.rstrip(" ,")[:inner.start()], f"{inner.group(1)}, {place}"
    return name.strip(" ,."), place


def _named(text: str) -> bool:
    """Whether the text can be a name by its shape: it has a letter and is not a file name."""
    return any(c.isalpha() for c in text) and not FILE_NAME.match(text)


def table_rows(read: Any) -> list[list[tuple[list[str], str]]]:
    """Each table's rows with a name and a second cell, as their cells and their text. The reader's header rows are not
    among them."""
    tables = []
    for view in read.views():
        rows = []
        for row in view.rows:
            cells = [c.strip() for c in row if c and c.strip()]
            if len(cells) >= 2:
                rows.append((cells, row_text(row)))
        tables.append(rows)
    return tables


def text_lines(read: Any, *, kinds: bool = False) -> list[Any]:
    """The exhibit's distinct lines of text, each with the kind it first has where `kinds` is set."""
    lines: dict[str, str] = {}
    for block in read.index.blocks:
        line = block.text.strip()
        if block.kind in KINDS and 0 < len(line) < LONGEST_LINE:
            lines.setdefault(line, block.kind)
    return list(lines.items()) if kinds else list(lines)


def judged_text(read: Any) -> tuple[str, list[str]]:
    """The exhibit's rows and lines, numbered, as the lines judgement reads them, and the lines in that order."""
    lines = list(dict.fromkeys([*(text for rows in table_rows(read) for _, text in rows), *text_lines(read)]))
    return "\n".join(f"{n}. {' '.join(line.split())}" for n, line in enumerate(lines, 1)), lines


def _after_first_place(items: list[Any], is_placed: Any) -> list[Any]:
    """The items from the first one that ends in a place, where most from there on do; else all of them, as in a list of
    names only that has one name ending in a place."""
    first = next((i for i, item in enumerate(items) if is_placed(item)), 0)
    rest = items[first:]
    return rest if 2 * sum(1 for item in rest if is_placed(item)) >= len(rest) else items


def subsidiaries(read: Any, registrant: str = "", *, reading: Reading | None = None) -> list[Subsidiary]:
    """Every listed entity, from the exhibit's tables where they hold rows with a name and a second cell, else its lines.
    `read` is the exhibit's `pipeline.Read`.

    Raises:
        LinkgraphError: no `reading` is given and the CLDR place names are not fetched.
    """
    reading = reading or default_reading()
    places = reading.places
    text, judged_lines = judged_text(read)
    numbers = reading.unlisted.get(text, frozenset())
    unlisted = {judged_lines[n - 1] for n in numbers}
    found: list[Subsidiary] = []
    labels: set[str] | None = None
    for rows in table_rows(read):
        body = _after_first_place(rows, lambda row: places.ends_in_place(row[0][-1]))
        leading = {line for _, line in rows[:len(rows) - len(body)]}
        # A list broken across pages goes on in a table of its own, whose first row is an entity unless it repeats the
        # first table's column labels.
        if labels is None:
            labels = leading if rows else None
        else:
            body = [row for row in rows if row[1] not in labels or row[1] not in leading]
        for cells, line in body:
            if _named(cells[0]) and line not in unlisted:
                # The row gives the jurisdiction its own cell, so a place in the name cell is part of the name:
                # "Xilinx Ireland | Ireland".
                name = unmarked(cells[0])
                aside = places.aside(name)
                if aside:
                    name = name[:aside[0]]
                found.append(Subsidiary(name.strip(" ,."), aside[1] if aside else cells[-1], line))
    own = registrant.lower().split()[0] if registrant else ""
    split = [(line, kind, *_split(line, places)) for line, kind in text_lines(read, kinds=True) if _named(line)]
    placed = any(place for *_, place in split)
    from_lines = []
    uncertain = 0
    first = next((i for i, item in enumerate(split) if item[3]), 0)
    after = {line for line, *_ in split[first:]}
    for line, kind, name, place in split:
        # Headings before the first line with a place are the list's titles. Text there may be an entity without one
        # ("1. Linear Technology (U.K.) Limited"), so only the reader's headings go.
        if kind == "heading" and line not in after:
            continue
        # The registrant's own name heads most lists; a line that is only that name is its title, not an entity. A line
        # ending in a colon leads into the list.
        if not name or line in unlisted or line.endswith(":") or (own and line.lower().startswith(own) and not place):
            continue
        # In a list whose lines give places, a footnote without one is a note on the list, not a listed entity, whether
        # the reader typed it a footnote or it opens with a mark ("(*) Inactive").
        if placed and not place and (kind == "footnote" or _marked(line)):
            continue
        from_lines.append(Subsidiary(name, place, line))
        uncertain += placed and not place and (kind == "heading" or line not in after)
    # A list in layout tables shows its rows as lines too; the larger reading is the fuller one. In a list whose lines give
    # places, a line with none that is a heading or comes before the first with one is as likely a group heading or a
    # lead-in ("Foreign Subsidiaries", "The following are subsidiaries of…") as an entity, so it does not count.
    return found if found and len(found) >= len(from_lines) - uncertain else from_lines
