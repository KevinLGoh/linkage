"""A document's tree to lines and data tables in source order, with an account of everything left out.

These are the block rules of unstructured_v3, carried over unchanged so that the new index gives the same blocks. They read
signals and document shape only, never financial meaning."""

from __future__ import annotations

import re
import unicodedata
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Iterator

from .tree import Element, Text, visible_characters

# Two rules of source_index_v1 that source_index_v2 does not have: the lines of SEC's envelope read as blocks of the
# document, and a line taken for a heading because it opens with "Item 7." or "Note 3". They are still here so that an
# index can be built as v1 was, which is what maps v1's passage ids to v2's. Once the stored ids are mapped, both go.
V1_ONLY = frozenset({"envelope_blocks", "item_note_headings"})
_without: ContextVar[frozenset[str]] = ContextVar("rules_without", default=V1_ONLY)


def without(rule: str) -> bool:
    return rule in _without.get()


@contextmanager
def as_v1() -> Iterator[None]:
    """Build with every rule of source_index_v1, for the length of the block."""
    token = _without.set(frozenset())
    try:
        yield
    finally:
        _without.reset(token)

BLOCK_TAGS = {"address", "article", "aside", "blockquote", "body", "center", "dd", "details", "dir", "div", "dl", "dt",
              "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "html",
              "li", "main", "menu", "nav", "ol", "p", "pre", "section", "td", "th", "tr", "ul", "tbody", "thead", "tfoot",
              "caption", "#root"}
SKIP_TAGS = {"head", "script", "style", "title", "meta", "link", "noscript", "template", "ix:header"}
HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BULLETS = "•·●▪◦‣■▫○"
_MARKER_ONLY = re.compile(rf"^(?:[{BULLETS}]|\(?[0-9]{{1,2}}\)|\([a-z]{{1,3}}\)|[*†‡§])$")
_BULLET_LINE = re.compile(rf"^[{BULLETS}]")
_FOOTNOTE_LINE = re.compile(r"^(?:\(\d{1,2}\)|\([a-z]\)|[*†‡])\s*\S")
_PAGE_NUMBER = re.compile(r"^(?:page\s+)?(?:[A-Z]\s*-?\s*)?\d{1,3}$", re.IGNORECASE)
_DATE_LINE = re.compile(r"^(?:[A-Z][a-z]+ \d{1,2}, \d{4})(?: [A-Z][a-z]+ \d{1,2}, \d{4})*$")
_SENTENCE_END = ".:;?!"
_NUMBERED_NOTE = re.compile(r"^(?:\(\d{1,2}\)|\([a-z]\)|[*†‡]|\d{1,2}\s+[A-Z])")
_NOTE_LEAD = re.compile(r"^note\s+\d+[a-z]?[.:]?$", re.IGNORECASE)
_CONTINUED = re.compile(r"\(continued\)$", re.IGNORECASE)
_GLOSSARY_LINE = re.compile(r"^[A-Z][A-Za-z0-9.&/-]{1,14}: [A-Z]")
_HEADER_MAX = 160
# Digits, commas and points with a digit among them, in their signs. Written so that there is one way to read a cell:
# the commas and points before the first digit, the digit, then the rest. As "[\d,.]*\d[\d,.]*" it said the same and
# could be read as many ways as the cell has digits, each tried in turn when a cell of digits ends in something else:
# 20,000 digits and a letter took six seconds.
_FIGURE_AFTER_SIGNS = re.compile(r"\s*[,.]*\d[\d,.]*\s*[)%]*$")
_DASHES = re.compile(r"^[—–-]+$")
_ITEM_HEADING = re.compile(r"^(?:part\s+[ivx0-9]+\b|item\s*\d+[ab]?\s*[.:—–-]?\s*[A-Z\[])", re.IGNORECASE)
_NOTE_HEADING = re.compile(r"^note\s+\d+\s*[—–:.-]", re.IGNORECASE)
_SPACE = re.compile(r"[\s ]+")
_INVISIBLE = re.compile("[­​﻿]")


@dataclass(slots=True)
class Line:
    text: str
    start: int | None
    end: int | None
    bold: bool = False
    italic: bool = False
    underline: bool = False
    heading_tag: bool = False
    pre: bool = False
    size: str = ""
    artifact: bool = False
    centred: bool = False
    caption: bool = False
    layout: bool = False
    table_note: bool = False
    printed_lines: int = 1
    element: Element | None = None


@dataclass(slots=True)
class _Break:
    """A page-break marker between lines."""


@dataclass(slots=True)
class _Table:
    start: int | None
    end: int | None
    text: str
    rows: int = 0
    columns: int = 0
    element: Element | None = None


@dataclass(slots=True)
class Excluded:
    reason: str
    start: int | None
    end: int | None
    characters: int


@dataclass(slots=True)
class _Style:
    bold: bool = False
    italic: bool = False
    underline: bool = False
    pre: bool = False
    size: str = ""
    heading: bool = False
    centred: bool = False
    caption: bool = False


@dataclass(slots=True)
class _Run:
    pieces: list = field(default_factory=list)      # (text, start, end, style, element)


def normalise(text: str) -> str:
    return _SPACE.sub(" ", _INVISIBLE.sub("", text)).strip()


def _subtree_text(element: Element) -> list[Text]:
    found: list[Text] = []
    for child in element.children:
        if isinstance(child, Text):
            found.append(child)
        else:
            found.extend(_subtree_text(child))
    return found


def _style_of(element: Element, parent: _Style) -> _Style:
    css = element.attrs.get("style", "").lower().replace(" ", "")
    tag = element.tag
    weight = re.search(r"font-weight:([a-z0-9]+)", css)
    bold = parent.bold
    if weight:
        bold = weight.group(1) in {"bold", "bolder", "600", "700", "800", "900"}
    elif tag in {"b", "strong"}:
        bold = True
    italic = parent.italic or tag in {"i", "em"} or "font-style:italic" in css
    underline = parent.underline or tag == "u" or "text-decoration:underline" in css
    # Exactly `pre`: `pre-wrap` is ordinary flowing text and must not switch on printed-line merging.
    pre = parent.pre or bool(re.search(r"white-space:pre(;|$)", css)) or tag == "pre"
    size_match = re.search(r"font-size:([0-9.]+[a-z%]*)", css)
    size = size_match.group(1) if size_match else parent.size
    if not size_match and tag == "font" and element.attrs.get("size"):
        size = f"font{element.attrs['size']}"       # the old <font size="1"> scale, kept distinct from CSS sizes
    align = re.search(r"text-align:([a-z]+)", css)
    if align:
        centred = align.group(1) == "center"
    else:
        centred = parent.centred or tag == "center" or element.attrs.get("align", "").lower() == "center"
    return _Style(bold, italic, underline, pre, size,
                  parent.heading or tag in HEADING_TAGS, centred, parent.caption or tag in {"caption", "figcaption"})


def _hidden_reason(element: Element) -> str | None:
    if element.tag == "ix:header":
        return "ixbrl_header"
    if element.tag in SKIP_TAGS:
        return "non_content"
    css = element.attrs.get("style", "").lower().replace(" ", "")
    if "hidden" in element.attrs or "display:none" in css or "visibility:hidden" in css:
        return "hidden"
    return None


def _page_break(element: Element) -> bool:
    if element.tag == "hr":
        return True
    css = element.attrs.get("style", "").lower().replace(" ", "")
    return "page-break-after:always" in css or "page-break-before:always" in css or "break-after:page" in css


def _has_block(element: Element, memo: dict[int, bool]) -> bool:
    """Whether a block or a table is anywhere inside the element. It used to ask each child in turn by calling itself,
    from inside any(), and Python allows only about 3,300 such calls one inside another whatever the limit on calls is
    set to: a few thousand <font> tags left open, one inside the next, ended the reading with RecursionError. The
    elements are gone through here on a list of their own, and the answer is the same."""
    key = id(element)
    if key in memo:
        return memo[key]
    waiting = [element]
    while waiting:
        node = waiting[-1]
        found, asked = False, False
        for child in node.children:
            if not isinstance(child, Element):
                continue
            if child.tag in BLOCK_TAGS or child.tag == "table" or memo.get(id(child)):
                found = True
                break
            if id(child) not in memo:
                waiting.append(child)       # answer for this child first, then come back to its parent
                asked = True
                break
        if not asked:
            memo[id(node)] = found
            waiting.pop()
    return memo[key]


class _Collector:
    def __init__(self) -> None:
        self.memo: dict[int, bool] = {}
        self.excluded: list[Excluded] = []

    def _exclude(self, element: Element, reason: str) -> None:
        texts = [t for t in _subtree_text(element) if visible_characters(t.text)]
        self.excluded.append(Excluded(reason, texts[0].start if texts else None, texts[-1].end if texts else None,
                                      sum(visible_characters(t.text) for t in texts)))

    def _flush(self, run: _Run, out: list) -> None:
        pieces = [p for p in run.pieces if p[0]]
        run.pieces = []
        text = normalise("".join(p[0] for p in pieces))
        if not text:
            return
        visible = [p for p in pieces if normalise(p[0])]
        starts = [p[1] for p in visible]
        ends = [p[2] for p in visible]
        out.append(Line(text, None if None in starts else starts[0], None if None in ends else ends[-1],
                        bold=all(p[3].bold for p in visible), italic=all(p[3].italic for p in visible),
                        underline=all(p[3].underline for p in visible), heading_tag=all(p[3].heading for p in visible),
                        pre=any(p[3].pre for p in visible), size=visible[0][3].size,
                        centred=all(p[3].centred for p in visible), caption=all(p[3].caption for p in visible),
                        element=visible[0][4]))

    def walk(self, element: Element, style: _Style, run: _Run, out: list) -> None:
        for child in element.children:
            if isinstance(child, Text):
                if element.envelope and without("envelope_blocks"):
                    # The envelope's own words, a form type or a file name, are SEC's and not the filing's.
                    if visible_characters(child.text):
                        self.excluded.append(Excluded("sec_envelope", child.start, child.end, visible_characters(child.text)))
                    continue
                run.pieces.append((child.text, child.start, child.end, style, element))
                continue
            reason = _hidden_reason(child)
            if reason is not None:
                self._exclude(child, reason)
                continue
            if child.tag == "br":
                self._flush(run, out)
                continue
            child_style = _style_of(child, style)
            if _page_break(child):
                self._flush(run, out)
                out.append(_Break())
                if child.tag == "hr":
                    continue
            if child.tag == "table":
                self._flush(run, out)
                self.table(child, child_style, out)
            elif child.tag in BLOCK_TAGS or _has_block(child, self.memo):
                self._flush(run, out)
                self.walk(child, child_style, run, out)
                self._flush(run, out)
            else:
                self.walk(child, child_style, run, out)

    def _rows(self, table: Element) -> tuple[list[Element], list]:
        """The table's rows, and anything else it holds directly: captions, stray text, cells with no row."""
        rows: list[Element] = []
        other: list = []

        def scan(node: Element) -> None:
            for child in node.children:
                if isinstance(child, Text):
                    other.append(child)
                elif child.tag == "tr":
                    rows.append(child)
                elif child.tag in {"thead", "tbody", "tfoot"}:
                    scan(child)
                else:
                    other.append(child)
        scan(table)
        return rows, other

    def _stray(self, parent: Element, nodes: list, style: _Style, out: list) -> None:
        """Content the table model has no place for is still content: it goes through as ordinary lines."""
        holder = Element(parent.tag, children=nodes, parent=parent.parent, index=parent.index)
        run = _Run()
        self.walk(holder, style, run, out)
        self._flush(run, out)

    def table(self, table: Element, style: _Style, out: list) -> None:
        rows, stray = self._rows(table)
        self._stray(table, stray, style, out)
        grid: list[list[list]] = []
        for row in rows:
            cells = []
            row_style = _style_of(row, style)
            stray_in_row: list = []
            for cell in row.children:
                if isinstance(cell, Element) and cell.tag in {"td", "th"}:
                    collected: list = []
                    run = _Run()
                    self.walk(cell, _style_of(cell, row_style), run, collected)
                    self._flush(run, collected)
                    # An <hr> in a cell is a ruling line under a figure, not a page break.
                    collected = [x for x in collected if not isinstance(x, _Break)]
                    if collected:
                        cells.append(collected)
                else:
                    stray_in_row.append(cell)
            if stray_in_row:
                collected = []
                self._stray(row, stray_in_row, row_style, collected)
                collected = [x for x in collected if not isinstance(x, _Break)]
                if collected:
                    cells.append(collected)
            if cells:
                grid.append(cells)
        if not grid:
            return
        lines_only = all(isinstance(item, Line) for row in grid for cell in row for item in cell)
        notes = [lines_only and _is_note_row(row) for row in grid]
        if lines_only and _is_data_table([row for row, note in zip(grid, notes) if not note]):
            self._emit_data_table(table, grid, notes, out)
            return
        for row in grid:
            if all(len(cell) == 1 and isinstance(cell[0], Line) for cell in row):
                out.append(_row_line(row))
            else:
                for cell in row:
                    for item in cell:
                        if isinstance(item, Line):
                            item.layout = True
                    out.extend(cell)

    def _emit_data_table(self, table: Element, grid: list, notes: list[bool], out: list) -> None:
        """Figures stay in table blocks. A note row between them becomes prose, splitting the table so blocks stay in
        source order and no byte belongs to two blocks."""
        segment: list = []

        def flush() -> None:
            if segment:
                lines = [item for row in segment for cell in row for item in cell]
                starts, ends = [x.start for x in lines], [x.end for x in lines]
                out.append(_Table(None if None in starts else starts[0], None if None in ends else ends[-1],
                                  " ".join(x.text for x in lines), len(segment), max(len(row) for row in segment), table))
                segment.clear()

        for row, note in zip(grid, notes):
            if not note:
                segment.append(row)
                continue
            flush()
            if all(len(cell) == 1 for cell in row):
                line = _row_line(row)
                line.table_note = True
                out.append(line)
            else:
                for cell in row:
                    for item in cell:
                        item.table_note = True
                        out.append(item)
        flush()


def _row_line(row: list) -> Line:
    """A row of single-line cells read as one line: a bullet and its text, or an item number and its title."""
    lines = [cell[0] for cell in row]
    starts, ends = [x.start for x in lines], [x.end for x in lines]
    return Line(" ".join(x.text for x in lines), None if None in starts else starts[0],
                None if None in ends else ends[-1], bold=all(x.bold for x in lines),
                italic=all(x.italic for x in lines), underline=all(x.underline for x in lines),
                heading_tag=all(x.heading_tag for x in lines), pre=any(x.pre for x in lines),
                size=lines[0].size, centred=all(x.centred for x in lines),
                caption=all(x.caption for x in lines), layout=True, element=lines[0].element)


def _is_note_row(row: list) -> bool:
    """A row holding one piece of prose and no figures: a numbered footnote, or a full sentence under the table."""
    texts = [" ".join(x.text for x in cell) for cell in row]
    # A short lead such as "Note 6." labels the note. A figure beside the text makes it a table row, however long it is.
    leads = [t for t in texts[:-1] if _MARKER_ONLY.match(t) or (len(t.split()) <= 2 and not any(c.isdigit() for c in t))
             or _NOTE_LEAD.match(t)]
    if len(leads) != len(texts) - 1:
        return False
    text = texts[-1]
    words = len(text.split())
    if (leads or _NUMBERED_NOTE.match(text)) and words >= 4 and (_MARKER_ONLY.match(leads[0]) if leads else True):
        return True
    return words >= 8 and text[-1] == "."


def _is_numeric_cell(text: str) -> bool:
    """A figure, after any currency signs (Unicode category Sc) and opening brackets, or a run of dashes."""
    opening = next((i for i, c in enumerate(text) if c != "(" and unicodedata.category(c) != "Sc"), len(text))
    return bool(_FIGURE_AFTER_SIGNS.match(text, opening) or _DASHES.match(text))


def _is_data_table(grid: list[list[list]]) -> bool:
    """Layout tables hold prose in one or two cells per row; data tables hold figures or several real columns."""
    if len(grid) < 2:
        return False
    texts = [[" ".join(x.text for x in cell) for cell in row] for row in grid]
    total = sum(len(t) for row in texts for t in row)
    cells = sum(len(row) for row in texts)
    if total / cells > 200:
        return False
    with_figures = sum(1 for row in texts if len(row) >= 2 and any(_is_numeric_cell(t) for t in row[1:]))
    wide = sum(1 for row in texts if len(row) >= 3)
    return with_figures >= 2 or wide >= 2
