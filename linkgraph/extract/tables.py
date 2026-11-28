"""Customer tables in a parsed filing: each table passage the text before it introduces as one, with its rows as the table
view gives them. The rules arm reads names from these rows (rules.extract_table); the source check verifies a quote
against the same rows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterator

from ..structured.table_view import row_text
from . import rules

CONTEXT_PASSAGES = 2


@dataclass(frozen=True)
class CustomerTable:
    passage: Any                  # the table passage
    context: str                  # the text passages just before it
    rows: tuple[str, ...]         # its body rows, each as displayed
    citation_rows: tuple[str, ...]   # every row a quote may be checked against: header lines, labels and body


def customer_tables(narrative: Any, read: Any) -> Iterator[CustomerTable]:
    """`read` is the `pipeline.Read` of the document whose passages `narrative` holds."""
    blocks = narrative.blocks
    for i, passage in enumerate(blocks):
        if passage.kind != "table":
            continue
        before = [p.text for p in blocks[max(0, i - CONTEXT_PASSAGES):i] if p.kind != "table" and p.text]
        context = " ".join(before)
        if not before or rules.table_intro(context) is None:
            continue
        view = read.view_at(passage.start, passage.end)
        if view is None:
            continue
        rows = tuple(row_text(row) for row in view.rows)
        yield CustomerTable(passage, context, rows, (*view.header_lines, row_text(view.column_labels), *rows))
