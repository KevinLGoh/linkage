"""Customer tables in a parsed filing: each table passage the text before it introduces as one, with its rows as the table
reader gives them. The rules arm reads names from these rows (rules.extract_table); the source check verifies a quote
against the same rows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterator

from ..tables import reader
from . import rules

CONTEXT_PASSAGES = 2


@dataclass(frozen=True)
class CustomerTable:
    passage: Any                  # the table passage
    context: str                  # the text passages just before it
    rows: tuple[str, ...]         # its body rows, as reader.row_text gives them
    citation_rows: tuple[str, ...]   # every row a quote may be checked against: header lines, labels and body


def customer_tables(narrative: Any, content: bytes, encoding: str) -> Iterator[CustomerTable]:
    blocks = narrative.blocks
    for i, passage in enumerate(blocks):
        if passage.kind != "table":
            continue
        before = [p.text for p in blocks[max(0, i - CONTEXT_PASSAGES):i] if p.kind != "table" and p.text]
        context = " ".join(before)
        if not before or rules.table_intro(context) is None:
            continue
        view = reader.read_table(content, passage.start, passage.end, encoding)
        if view is None:
            continue
        rows = tuple(reader.row_text(row) for row in view.rows)
        yield CustomerTable(passage, context, rows, (*view.header_lines, reader.row_text(view.column_labels), *rows))
