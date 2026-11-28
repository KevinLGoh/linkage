"""A stand-in for edgartools in tests of the loader and the facade, so they run without the library.

It reads a test page's own markup: a bold "Item N" or "SIGNATURES" line is a section, and a table's leading rows are its
header rows where their first cell is empty, or else its first row where that row holds no digit and names no value.
It is not edgartools' reading; it only gives the pipeline hints of the right shape for the page under test."""

import html
import re
from unittest import mock

from linkgraph.structured.edgartools import SectionHint, SectionHints, TableHint, TableHints

_TAG = re.compile(r"<[^>]*>")
_HEADING = re.compile(r"<b>\s*(?:Item\s+(\d+(?:\.\d+)?[A-Za-z]?)\b[^<]*|(SIGNATURES))\s*</b>", re.IGNORECASE)
_TABLE = re.compile(r"<table\b[^>]*>(?:(?!<table\b).)*?</table>", re.IGNORECASE | re.DOTALL)
_ROW = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.IGNORECASE | re.DOTALL)
_CELL = re.compile(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", re.IGNORECASE | re.DOTALL)


def _words(markup: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", markup)).split())


def _alnum(text: str) -> str:
    return "".join(c for c in text if c.isalnum())


def document_hints(text: str, form: str, with_sections: bool = True) -> tuple[SectionHints | None, TableHints]:
    sections = []
    for match in _HEADING.finditer(text):
        item = match.group(1)
        name = "signatures" if item is None else f"item_{item.replace('.', '').lower()}"
        sections.append(SectionHint(name, "pattern", None, _alnum(_words(text[match.start():match.start() + 2000]))[:48]))
    tables = []
    for order, table in enumerate(_TABLE.finditer(text)):
        rows = [tuple(_words(cell) for cell in _CELL.findall(row)) for row in _ROW.findall(table.group(0))]
        rows = [row for row in rows if any(row)]
        leading = 0
        while leading < len(rows) - 1 and not rows[leading][0]:
            leading += 1
        if not leading and len(rows) > 1 and not any(c.isdigit() for cell in rows[0] for c in cell) and not rows[0][0].endswith(":"):
            leading = 1
        tables.append(TableHint(order, tuple(rows[:leading]), tuple(rows[leading:]), (), None, "GENERAL"))
    return (SectionHints("edgartools", "6.4.0", form, tuple(sections), ()) if with_sections else None,
            TableHints("edgartools", "6.4.0", tuple(tables), ()))


def in_place_of_edgartools():
    """A patch that puts this stand-in where the pipeline asks edgartools."""
    return mock.patch("linkgraph.structured.edgartools.document_hints", document_hints)
