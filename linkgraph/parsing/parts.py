"""What the index holds beside its blocks: every anchor and link, and every table with its cells.

The old blocks kept none of these. A section is found through the anchor its contents page links to, a fact through its
element's id, and a table's rows through its cells, so each is placed in the text stream here, where the blocks are."""

from __future__ import annotations

from typing import Iterator

from .lines import Line, _Collector, _Run, _Style, _Table, _hidden_reason
from .model import Anchor, Cell, Link, SourceTable
from .tree import Element, path, texts

MAX_SPAN = 1_000


def _visible_elements(root: Element) -> Iterator[tuple[Element, bool, int]]:
    """Every element in document order, with whether it sits in text left out of the blocks, and how many tables it is in."""
    waiting: list[tuple[Element, bool, int]] = [(root, False, 0)]
    while waiting:
        element, hidden, tables = waiting.pop()
        yield element, hidden, tables
        inside = tables + (element.tag == "table")
        for child in reversed(element.children):
            if isinstance(child, Element):
                waiting.append((child, hidden or _hidden_reason(child) is not None, inside))


def _end(element: Element) -> int:
    last = None
    for last in texts(element):
        pass
    return element.position if last is None else last.end


def _span(value: str | None) -> int:
    return min(int(value), MAX_SPAN) if value and value.strip().isdigit() and int(value) > 0 else 1


def _cell(collector: _Collector, element: Element) -> Cell:
    """A cell's text as the block rules read it: each line of the cell, and the text of any table set inside it, joined by
    a space."""
    found: list = []
    run = _Run()
    collector.walk(element, _Style(), run, found)
    collector._flush(run, found)
    pieces = [item for item in found if isinstance(item, (Line, _Table)) and item.text]
    hidden = sum(excluded.characters for excluded in collector.excluded)
    collector.excluded.clear()
    return Cell(" ".join(item.text for item in pieces), pieces[0].start if pieces else None, pieces[-1].end if pieces else None,
                _span(element.attrs.get("colspan")), _span(element.attrs.get("rowspan")), element.tag == "th", hidden)


def read(root: Element) -> tuple[tuple[Anchor, ...], tuple[Link, ...], tuple[SourceTable, ...]]:
    """The document's anchors, links and tables, each in document order. The caller allows for deep markup, as for the rules."""
    anchors: list[Anchor] = []
    links: list[Link] = []
    tables: list[SourceTable] = []
    collector = _Collector()
    for element, hidden, depth in _visible_elements(root):
        if element.attrs.get("id"):
            anchors.append(Anchor(element.attrs["id"], "id", element.position, hidden))
        if element.tag == "a":
            # A name locates only on an <a>; on a field of a form, say, it is that field's name.
            if element.attrs.get("name"):
                anchors.append(Anchor(element.attrs["name"], "name", element.position, hidden))
            if element.attrs.get("href"):
                links.append(Link(element.attrs["href"], element.position, _end(element), hidden))
        if element.tag == "table" and not hidden:
            rows, _ = collector._rows(element)
            cells = tuple(tuple(_cell(collector, cell) for cell in row.children if isinstance(cell, Element) and cell.tag in {"td", "th"})
                          for row in rows)
            tables.append(SourceTable(len(tables), element.position, _end(element), path(element), depth, cells))
    return tuple(anchors), tuple(links), tuple(tables)
