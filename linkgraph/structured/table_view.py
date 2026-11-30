"""A table of the source index as a reader sees it: its header lines, its column labels and its rows.

Two layers. The first lays the index's cells out in columns: a spanning cell is set in every place it spans, a column of
currency symbols goes with the value beside it, and a column that holds nothing goes. That is the old table reader's rule,
carried over unchanged, and it names no header. The second takes a role for each row of the table, as the table join
gives them from edgartools, and sets the leading header rows apart as header lines and column labels.

Every word is the index's. With no roles, every row is a row and no header is named.

What the old view held and this one does not: scales, currency, the labels of a second block of rows, and warnings.
edgartools gives none of them, and nothing here says that one was looked for.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any, Sequence

from ..parsing.model import SourceIndex, SourceTable

HEADER = "header"
# A table is not laid out past this many places: a span is taken at its word, so a few cells can claim millions.
MAX_GRID_CELLS = 1_000_000


@dataclass(frozen=True)
class TableView:
    table: int                              # the table's order in the index
    title: str                              # its caption, where edgartools reads one
    header_lines: tuple[str, ...]           # the leading rows read as headers, each as displayed
    column_labels: tuple[str, ...]          # one for each column of `rows`
    rows: tuple[tuple[str, ...], ...]       # every other row with text, each as its cells by column
    headings_in_rows: tuple[int, ...]       # indexes into `rows` of rows edgartools reads as headers partway down
    headers_from: str                       # edgartools, or none where no row was named a header


def row_text(row: Sequence[str]) -> str:
    return " ".join(cell for cell in row if cell)


def grid(table: SourceTable) -> list[list[dict[str, Any]]]:
    """The table's cells in rows of equal width. A cell that spans is in each place it spans, marked as the origin in
    the first. Empty for a table that claims more than MAX_GRID_CELLS places."""
    if sum(cell.rowspan * cell.colspan for row in table.rows for cell in row) > MAX_GRID_CELLS:
        return []
    occupied: dict[tuple[int, int], dict[str, Any]] = {}
    width = 0
    for r, row in enumerate(table.rows):
        col = 0
        for cell in row:
            while (r, col) in occupied:
                col += 1
            for dr in range(cell.rowspan):
                for dc in range(cell.colspan):
                    occupied[(r + dr, col + dc)] = {"text": cell.text, "colspan": cell.colspan, "rowspan": cell.rowspan,
                                                    "origin": dr == 0 and dc == 0}
            col += cell.colspan
            width = max(width, col)
    height = max((r for r, _ in occupied), default=-1) + 1
    if height * width > MAX_GRID_CELLS:
        return []
    blank = {"text": "", "colspan": 1, "rowspan": 1, "origin": False}
    return [[occupied.get((r, c), blank) for c in range(width)] for r in range(height)]


def _is_currency(character: str) -> bool:
    return unicodedata.category(character) == "Sc"


def _is_prefix_symbol(text: str) -> bool:
    """One currency sign or an opening bracket, set before the value it belongs to."""
    return text == "(" or (len(text) == 1 and _is_currency(text))


def _is_symbol(text: str) -> bool:
    """A mark that belongs with the number beside it, not a value of its own."""
    return bool(text) and all(c in "%)(" or c.isspace() or _is_currency(c) for c in text)


def _split_on_conflict(group: list[int], body: list[list[dict[str, Any]]]) -> list[list[int]]:
    """Columns under one label are one column only until a row has two real cells in them. Then they are two columns, as with an amount
    and a percentage, or two years under a shared heading. A column of currency symbols goes with the value after it."""
    def content(row: list[dict[str, Any]], c: int) -> bool:
        cell = row[c]
        return bool(cell["origin"] and cell["text"] and not _is_symbol(cell["text"]))

    parts: list[list[int]] = []
    current: list[int] = []
    for c in group:
        if current and any(content(row, c) and any(content(row, d) for d in current) for row in body):
            leading = []
            while current and all(not row[current[-1]]["text"] or _is_prefix_symbol(row[current[-1]]["text"].strip()) for row in body):
                leading.insert(0, current.pop())
            parts.append(current)
            current = leading
        current.append(c)
    parts.append(current)
    return [part for part in parts if part]


def logical_rows(labels: Sequence[str], body: list[list[dict[str, Any]]]) -> tuple[list[str], list[list[str]], list[int]]:
    """Columns as a reader sees them: the labels, the rows, and for each row its index in `body`.

    The grid sets a spanning cell in each column it spans, and "$ 6.1" sits in two, so a row reads as label, label, label, $, 6.1.
    A column holding only echoes of a span goes, adjoining columns under one label or none become one, and each real cell counts
    once, in order. Two real cells never share a column, apart from the symbols that go with a value. A cell spanning rows repeats
    on each, since each row needs it. Nothing displayed is lost, and a label can repeat when one heading covers several columns."""
    width = len(labels)
    used = [c for c in range(width) if any(row[c]["origin"] and row[c]["text"] for row in body)]
    runs: list[list[int]] = []
    for c in used:
        if runs and labels[runs[-1][-1]] == labels[c]:
            runs[-1].append(c)
        else:
            runs.append([c])
    groups = [part for run in runs for part in _split_on_conflict(run, body)]
    out_rows: list[list[str]] = []
    kept: list[int] = []
    for index, row in enumerate(body):
        out: list[str] = []
        for group in groups:
            texts: list[str] = []
            for c in group:
                cell = row[c]
                text = cell["text"]
                # A cell spanning rows repeats on each row, but only once across a row, even if it also spans columns.
                echoes_left = c and not cell["origin"] and cell["colspan"] > 1 and row[c - 1]["text"] == text
                if text and not echoes_left and (cell["origin"] or (cell["rowspan"] > 1 and text not in texts)):
                    texts.append(text)
            out.append(" ".join(texts))
        for i in range(len(out) - 1):
            # A currency symbol left at the end of one cell belongs to the value in the next, as with "741 $" then "163".
            ending = out[i].rsplit(" ", 1)
            if len(ending) == 2 and _is_prefix_symbol(ending[1]) and out[i + 1]:
                out[i], out[i + 1] = ending[0], f"{ending[1]} {out[i + 1]}"
        if any(out):
            out_rows.append(out)
            kept.append(index)
    return [labels[group[0]] for group in groups], out_rows, kept


def _labels(header: list[list[dict[str, Any]]], body: list[list[dict[str, Any]]], width: int) -> list[str]:
    """A label for each column of the grid: the text of the header cells that stand over it, from the top down. A column
    with no label that holds nothing but the symbols set before a value, as a column of "$" does, takes the label of
    the column after it, so that the symbol and its value are read as one column."""
    labels = []
    for c in range(width):
        over: list[str] = []
        for row in header:
            if row[c]["text"] and row[c]["text"] not in over:
                over.append(row[c]["text"])
        labels.append(" ".join(over))
    for c in range(width - 2, -1, -1):
        if not labels[c] and all(not row[c]["text"] or _is_prefix_symbol(row[c]["text"].strip()) for row in body):
            labels[c] = labels[c + 1]
    return labels


def view(table: SourceTable, roles: Sequence[str] | None = None, title: str | None = None) -> TableView | None:
    """The table as a reader sees it, or None if it shows no text. `roles` has one entry for each row of `table`, as
    `tables.join` gives them; only "header" is read here.

    The rows read as headers before the first other row with text are the header lines. A header named partway down
    stays a row, in its place, and is pointed out. A table whose every row is named a header has no body to label, so
    all of its rows are rows and no header is named, as the old reader had it: a list must not vanish into its header."""
    cells = grid(table)
    if not cells or not any(cell["origin"] and cell["text"] for row in cells for cell in row):
        return None
    # A row the table has only because a cell above spans down into it has no role of its own.
    named = [roles[r] == HEADER if roles is not None and r < len(roles) else False for r in range(len(cells))]
    with_text = [r for r, row in enumerate(cells) if any(cell["text"] for cell in row)]
    leading = 0
    while leading < len(with_text) and named[with_text[leading]]:
        leading += 1
    if leading == len(with_text):
        leading = 0
        named = [False] * len(cells)
    header_rows = with_text[:leading]
    body = [cells[r] for r in with_text[leading:]]
    labels, rows, kept = logical_rows(_labels([cells[r] for r in header_rows], body, len(cells[0])), body)
    _, header_lines, _ = logical_rows([""] * len(cells[0]), [cells[r] for r in header_rows])
    body_rows = with_text[leading:]
    return TableView(table.order, title or "", tuple(row_text(line) for line in header_lines), tuple(labels),
                     tuple(tuple(row) for row in rows), tuple(i for i, at in enumerate(kept) if named[body_rows[at]]),
                     "edgartools" if header_rows or any(named) else "none")


def table_at(index: SourceIndex, start: int, end: int) -> SourceTable | None:
    """The smallest table that holds the whole of a range of the text stream, as a passage has."""
    holding = [table for table in index.tables if table.start <= start and end <= table.end]
    return min(holding, key=lambda table: table.end - table.start) if holding else None


def view_problems(table: SourceTable, shown: TableView | None) -> list[str]:
    """Every row of the table that has text is shown once, as a header line or as a row, with all of its text."""
    cells = grid(table)
    with_text = [row for row in cells if any(cell["text"] for cell in row)]
    if shown is None:
        return ["the table has text and no view"] if any(cell["origin"] and cell["text"] for row in cells for cell in row) else []
    lines = [*shown.header_lines, *(row_text(row) for row in shown.rows)]
    if len(lines) != len(with_text):
        return [f"the table has {len(with_text)} rows with text and the view shows {len(lines)}"]
    problems = []
    for number, (row, line) in enumerate(zip(with_text, lines)):
        missing = [cell["text"] for cell in row if cell["origin"] and cell["text"] and cell["text"] not in line]
        if missing:
            problems.append(f"row {number} of the view lacks {missing[0]!r}")
    return problems
