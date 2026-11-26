"""Read a plain-text table block, as the plain-text block rules found it, into rows. Columns are where every row leaves a gutter
of two or more spaces or a dot leader, and a name wrapped onto more lines is one row; there are no scales, currencies or
warnings, since nothing here reads the figures."""

from __future__ import annotations

from ..documents.blocks.text import abbreviated_words, source_lines, table_rows
from .reader import TableView


def read_text_table(content: bytes, start: int, end: int, encoding: str, *, find_header: bool = True) -> TableView | None:
    """`content` is the document as the blocks were read from it, and (start, end) a table block's span. None if the lines there
    have fewer than two columns."""
    every = source_lines(content, encoding)
    lines = [line for line in every if line.stripped and start <= line.byte(line.indent) and line.byte(line.end_column) <= end]
    table = table_rows(lines, find_header, abbreviated_words(every))
    if table is None:
        return None
    return TableView("", table.column_labels, table.rows, header_lines=table.header_lines)
