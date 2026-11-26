"""Read a table the narrative only marks the place of. This finds the <table> element around a passage's byte span and hands it to
the accepted structured parser. It adds no reading of its own, apart from `first_row_as_labels` for a table read without a header
`first_row_as_data_labels` for a table the parser found no header for, and `carry_labels` for a table continuing another,
all used on exhibits only, and leaves
documents/blocks/ and documents/passages/ as they are: their passages keep empty text, so no digest or identifier changes."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any

from . import parser as _tables

_TABLE_TAG = re.compile(rb"<(/?)table\b[^>]*>", re.IGNORECASE)
_PREFIX_SYMBOLS = ("$", "€", "£", "¥", "(")
PRECEDING_BYTES = 20_000    # room for a caption such as "in millions" above the table, which the parser reads


@dataclass(frozen=True)
class TableView:
    title: str
    column_labels: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    header_lines: tuple[str, ...] = ()      # the rows read as headers, as displayed, in case the parser took a data row for one
    scales: tuple[tuple[str, int], ...] = ()
    scale_source: str = "none"
    currency: str = ""
    warnings: tuple[str, ...] = field(default=())
    # What the caption says a scale does not cover: "per_share" for "(in millions, except per share data)", "shares" for
    # share counts. The parser already works this out for normalised values; without it a display reader sees one scale
    # for the whole table. Last, and not in the table benchmark's digest, so the recorded audit is unaffected.
    scale_exceptions: tuple[str, ...] = ()
    # Where the column labels change partway down: (index into rows, the labels from that row on). A table can set a
    # second block under a heading of its own, for another date or length of time, and column_labels are the first
    # block's. Not in the digest either.
    label_blocks: tuple[tuple[int, tuple[str, ...]], ...] = ()
    # The columns, as indexes into column_labels, that the scale does not reach: where it was read from a caption over
    # some columns only, and a column outside it shows a unit of its own. Southern's "(in millions)" stands over its two
    # columns of capital expenditure, beside columns of years and miles. A caption is often drawn short of the columns
    # it is for, so a column outside it with no such sign is not listed. Not in the digest either.
    columns_outside_scale: tuple[int, ...] = ()


def table_intervals(content: bytes) -> list[tuple[int, int]]:
    """Every balanced <table> element as (start, end), in the order they close, so an inner table comes before its outer one."""
    open_at: list[int] = []
    found: list[tuple[int, int]] = []
    for match in _TABLE_TAG.finditer(content):
        if not match.group(1):
            open_at.append(match.start())
        elif open_at:
            found.append((open_at.pop(), match.end()))
    return found


def enclosing(intervals: list[tuple[int, int]], start: int, end: int) -> tuple[int, int] | None:
    """The smallest table holding the whole span."""
    holding = [(a, b) for a, b in intervals if a <= start and end <= b]
    return min(holding, key=lambda pair: pair[1] - pair[0]) if holding else None


def read_table(content: bytes, start: int, end: int, encoding: str = "utf-8", *, find_header: bool = True) -> TableView | None:
    """`content` is the document as the narrative saw it, and (start, end) the passage's span. None if no table with rows is found.
    With `find_header` False every row is a row, for a table of names with no figures, whose leading rows would otherwise read as a header."""
    intervals = table_intervals(content)
    around = enclosing(intervals, start, end)
    if around is None:
        return None
    earlier = [b for _, b in intervals if b <= around[0]]
    begin = max(max(earlier, default=0), around[0] - PRECEDING_BYTES)
    piece = content[begin:around[1]]
    # A table set in a cell of a layout table: the layout tables it sits in are opened here and never closed, and the
    # parser read one of them, with more cells before this table than this table has, as the table to show. Without
    # their opening tags their words, "(In millions)" in a row above, are read as the text before this table.
    for a in sorted((a for a, b in intervals if begin <= a < around[0] and around[1] <= b), reverse=True):
        piece = piece[:a - begin] + b" " + piece[content.index(b">", a) + 1 - begin:]
    html = piece.decode(encoding, errors="replace")
    parsed = _tables.extract_tables(html, None, min_numeric_cells=0)
    if not parsed:
        return None
    table = max(parsed, key=lambda t: sum(len(row) for row in t.matrix))     # the outer one, if another table sits inside it
    groups, labels, rows, kept = _logical_rows(table.column_labels, table.body_rows)
    header = [" ".join(text for text in (_displayed(cell) for cell in row if cell.get("origin")) if text) for row in table.matrix[:table.header_rows]]
    blocks: tuple[tuple[int, tuple[str, ...]], ...] = ()
    if not rows or not find_header:
        # Every row was read as a header, as on a cover page, so there is no body to label: the whole table is rows.
        labels, rows = logical_rows([""] * len(table.matrix[0]), table.matrix)
        header = []
    else:
        blocks = _label_blocks(table, groups, kept)
    if not labels:
        return None
    exceptions = set(getattr(table, "scale_exceptions", ())) | ({"per_share"} if getattr(table, "per_share_excepted", False) else set())
    beyond = table._beyond_caption() if table.scales else set()
    outside = tuple(i for i, group in enumerate(groups) if i and beyond & set(group))
    return TableView(table.title, tuple(labels), tuple(tuple(row) for row in rows), tuple(line for line in header if line),
                     tuple((str(text), int(multiplier)) for text, multiplier in table.scales), table.scale_source,
                     table.table_currency, tuple(table.warnings), tuple(sorted(exceptions)) if table.scales else (), blocks,
                     outside)


# The words of a header row over a list of entities: what each column holds, how it is said, and the joining words between.
# A company's own name is rarely all of these words, and a place name is none of them, so a row of names and places fails.
_HEADER_WORDS = frozenset("""name names legal company companies entity entities subsidiary subsidiaries registrant affiliate affiliates
    parent jurisdiction jurisdictions state states country countries place where incorporated incorporation organized organised
    organization organisation formation formed domicile domiciled location laws law owned ownership owner percent percentage interest
    equity voting securities held business""".split())
_JOINING_WORDS = frozenset("""of or and the in which by under than other as all its a an s to at doing dba
    january february march april may june july august september october november december""".split())
_HEADER_TOKEN = re.compile(r"[a-z]+|\d+(?:\.\d+)?%|\d+|%|[^\sa-z\d]")
_DATE_NUMBER = re.compile(r"\d{1,2}|(?:19|20)\d\d")
_HEADER_PUNCTUATION = frozenset("()/,.:;'&-–—")
HEADER_CELL_CHARACTERS = 100


def _reads_as_header(cell: str) -> bool:
    """A cell such as "Name", "State or Other Jurisdiction of Incorporation" or "% Owned": header words only, with dates and
    percentages allowed, and at least one word that says what the column holds."""
    tokens = _HEADER_TOKEN.findall(cell.lower().replace("’", "'"))
    if len(cell) > HEADER_CELL_CHARACTERS or not tokens:
        return False
    allowed = all(token in _HEADER_WORDS or token in _JOINING_WORDS or token in _HEADER_PUNCTUATION or token.endswith("%")
                  or _DATE_NUMBER.fullmatch(token) for token in tokens)
    return allowed and any(token in _HEADER_WORDS or token == "%" for token in tokens)


# A row naming the whole list, "Subsidiaries of The Coca-Cola Company As of December 31, 2025", rather than a group within it,
# such as "U.S. Subsidiaries:", which belongs with the rows below it.
_LIST_TITLE = re.compile(r"\bexhibit\s+\d|\bsubsidiaries\s+of\b|\blist\s+of\b|\bas\s+of\b", re.IGNORECASE)


def _header_row(row: tuple[str, ...]) -> bool:
    """Every filled cell reads as a column header, and one past the first is filled. A cell ending in ":" with an empty cell after
    it is a label for a value written there, as a signature block's blank "Name:" line, not a header: "Organized Under Laws of:"
    heads its column at the end of its row."""
    filled = [i for i, cell in enumerate(row) if cell]
    if any(row[i].endswith(":") and i + 1 < len(row) and not row[i + 1] for i in filled):
        return False
    return bool(filled) and filled != [0] and all(_reads_as_header(row[i]) for i in filled)


def _title_row(row: tuple[str, ...]) -> bool:
    """Only the first cell filled, as a title in one cell spanning the table reads."""
    return [i for i, cell in enumerate(row) if cell] == [0]


def first_row_as_labels(view: TableView) -> TableView:
    """A table read without a header (`find_header` False), with its first row as the column labels if it reads as a header row
    over a list such as a subsidiary list: "Name | Jurisdiction". Each filled cell must read as a column header, a lone filled cell
    must not be the first (that is a title), and at least one row must follow. The header row may instead sit below a run of title
    rows (`_title_row`) of any length, and nothing need follow it then, since such a table is often only the header of a list
    continued in the tables after it. The title rows that open the table and name the whole list, as "Exhibit 21", "Subsidiaries
    of ..." or "... as of December 31, 2025" does, leave the rows for `header_lines`; any after them stay as rows, above the
    header's rows, since such a row may head a group. Any other table is returned as it is."""
    # A run of any length is safe: a title row fills only the first column, so the labels say nothing of the rows above the
    # header but what that column holds, and in a list that column holds names.
    if any(view.column_labels) or view.header_lines or len(view.rows) < 2 or len(view.column_labels) < 2:
        return view
    first = view.rows[0]
    if _header_row(first):
        return replace(view, column_labels=tuple(first), rows=view.rows[1:], header_lines=(row_text(first),))
    at = next((i for i, row in enumerate(view.rows[1:], 1) if not _title_row(row)), None)
    if not _title_row(first) or at is None or not _header_row(view.rows[at]):
        return view
    titles, header = view.rows[:at], view.rows[at]
    named = next((i for i, title in enumerate(titles) if not _LIST_TITLE.search(title[0])), at)
    return replace(view, column_labels=tuple(header), rows=(*titles[named:], *view.rows[at + 1:]),
                   header_lines=(*(row_text(title) for title in titles[:named]), row_text(header)))


def carry_labels(view: TableView, previous: TableView) -> TableView | None:
    """`view` with the column labels of `previous`, the table it continues, as a subsidiary list split over several tables, each
    a page, gives its header row only once: `view` has no labels or header lines of its own, and `previous` has labels over as
    many columns. None otherwise. The labels are not text of `view`'s table, so a caller must say where they came from."""
    if any(view.column_labels) or view.header_lines or not any(previous.column_labels) \
            or len(previous.column_labels) != len(view.column_labels):
        return None
    return replace(view, column_labels=previous.column_labels)


_MONTH_DAY = re.compile(r"\b(?:january|february|march|april|may|june|july|august|september|october|november|december)\s+\d{1,2}\b", re.IGNORECASE)
_YEAR = re.compile(r"\b(?:19|20)\d\d\b")
LABEL_CELL_CHARACTERS = 60
LABEL_CELL_WORDS = 8


def _reads_as_label(cell: str) -> bool:
    """A short column label such as "Product/Project", "Year Ended June 30," or "2026": no sentence, and no figure but a date. A
    cell ending in a colon, "Contact:", names the value beside it, and "/s/ Jane Roe" is a signature, so neither is a label."""
    if len(cell) > LABEL_CELL_CHARACTERS or len(cell.split()) > LABEL_CELL_WORDS or cell.endswith((".", "!", "?", ";", ":")) \
            or ". " in cell or cell.startswith("/s/"):
        return False
    if _YEAR.fullmatch(cell):
        return True
    rest = _YEAR.sub("", _MONTH_DAY.sub("", cell))
    return any(c.isalpha() for c in cell) and not any(c.isdigit() or c in "$€£¥%" for c in rest)


def first_row_as_data_labels(view: TableView) -> TableView:
    """A data table the parser found no header for, with its first row as the column labels if it reads as one: every cell
    filled, but perhaps the first, each a short label (`_reads_as_label`) and none repeated, over at least one row with a cell that
    is not, such as a figure or a sentence. A press release sets "Product/Project | Milestone | Recent Development" over rows of
    prose this way. Any other table is returned as it is."""
    if any(view.column_labels) or view.header_lines or len(view.rows) < 2 or len(view.column_labels) < 2:
        return view
    first = view.rows[0]
    filled = [cell for cell in first[1:] if cell] if not first[0] else [cell for cell in first if cell]
    if len(filled) < 2 or len(filled) != len(first) - (not first[0]) or len(set(filled)) != len(filled) \
            or not all(_reads_as_label(cell) for cell in filled):
        return view
    if all(_reads_as_label(cell) for row in view.rows[1:] for cell in row if cell):
        return view
    return replace(view, column_labels=tuple(first), rows=view.rows[1:], header_lines=(row_text(first),))


def _label_blocks(table: Any, groups: list[list[int]], kept: list[int]) -> tuple[tuple[int, tuple[str, ...]], ...]:
    """
    The parser's labels for each block below a heading inside the table, as (index into rows, labels), with the columns
    grouped as rows group them. The parser keys a block by the first body row under its heading, and the rows here leave
    out empty body rows, so a block starts at the first row kept from that one on. A block whose labels differ within
    one column of the rows says nothing certain of that column, and its label there is left empty.
    """
    found = table.label_blocks()
    out: list[tuple[int, tuple[str, ...]]] = []
    for body_row in sorted(found):
        at = next((i for i, kept_row in enumerate(kept) if kept_row >= body_row), None)
        if at is None:
            continue
        block = found[body_row]
        labels = []
        for group in groups:
            said = {block[c] for c in group if c < len(block)}
            labels.append(said.pop() if len(said) == 1 else "")
        if out and out[-1][0] == at:
            out[-1] = (at, tuple(labels))
        else:
            out.append((at, tuple(labels)))
    return tuple(out)


def _displayed(cell: dict[str, Any]) -> str:
    """The cell's text with its superscript marks where the filing puts them: a mark before the text stays before it, apart
    from the text by a space, and any other mark follows the text, joined to it as before."""
    text, footnote, before = cell.get("text") or "", cell.get("footnote") or "", cell.get("footnote_before") or ""
    if not before:
        return f"{text}{footnote}"
    # The parser's footnote is every mark of the cell in order, so it starts with the marks before the text.
    return f"{before} {text}{footnote.removeprefix(before).strip()}"


def _is_symbol(text: str) -> bool:
    """A mark that belongs with the number beside it, not a value of its own."""
    return bool(text) and all(c in "$€£¥%)(" or c.isspace() for c in text)


def _split_on_conflict(group: list[int], body: list[list[dict[str, Any]]]) -> list[list[int]]:
    """Columns under one label are one column only until a row has two real cells in them. Then they are two columns, as with an amount
    and a percentage, or two years under a shared heading. A column of currency symbols goes with the value after it."""
    def content(row: list[dict[str, Any]], c: int) -> bool:
        cell = row[c]
        return bool(cell.get("origin") and _displayed(cell) and not _is_symbol(_displayed(cell)))

    parts: list[list[int]] = []
    current: list[int] = []
    for c in group:
        if current and any(content(row, c) and any(content(row, d) for d in current) for row in body):
            leading = []
            while current and all(not _displayed(row[current[-1]]) or _displayed(row[current[-1]]).strip() in ("$", "€", "£", "¥", "(") for row in body):
                leading.insert(0, current.pop())
            parts.append(current)
            current = leading
        current.append(c)
    parts.append(current)
    return [part for part in parts if part]


def logical_rows(labels: list[str], body: list[list[dict[str, Any]]]) -> tuple[list[str], list[list[str]]]:
    """See _logical_rows: the labels and the rows."""
    _, out_labels, grid, _ = _logical_rows(labels, body)
    return out_labels, grid


def _logical_rows(labels: list[str], body: list[list[dict[str, Any]]]) -> tuple[list[list[int]], list[str], list[list[str]], list[int]]:
    """Columns as a reader sees them. The parser gives a grid in which a spanning cell fills each column it spans, and "$ 6.1" sits in
    two, so a row reads as label, label, label, $, 6.1. It marks which cell is real (origin) and which an echo of a span, so a column
    holding only echoes goes, adjoining columns under one label or none become one, and each real cell counts once, in order. Two real
    cells never share a column, apart from the symbols that go with a value. A cell spanning rows repeats on each, since each row needs it.
    Nothing displayed is lost, and a label can repeat when one heading covers several columns."""
    width = len(labels)
    used = [c for c in range(width) if any(row[c].get("origin") and _displayed(row[c]) for row in body)]
    runs: list[list[int]] = []
    for c in used:
        if runs and labels[runs[-1][-1]] == labels[c]:
            runs[-1].append(c)
        else:
            runs.append([c])
    groups = [part for run in runs for part in _split_on_conflict(run, body)]
    grid: list[list[str]] = []
    kept: list[int] = []            # the index in body of each row of grid
    for index, row in enumerate(body):
        out: list[str] = []
        for group in groups:
            texts: list[str] = []
            for c in group:
                cell = row[c]
                # The parser sets a superscript mark apart from the text. It goes back where it was, since it is how a reader finds the note.
                text = _displayed(cell)
                # A cell spanning rows repeats on each row, but only once across a row, even if it also spans columns.
                echoes_left = c and not cell.get("origin") and cell.get("colspan", 1) > 1 and _displayed(row[c - 1]) == text
                if text and not echoes_left and (cell.get("origin") or (cell.get("rowspan", 1) > 1 and text not in texts)):
                    texts.append(text)
            out.append(" ".join(texts))
        for i in range(len(out) - 1):
            # A currency symbol left at the end of one cell belongs to the value in the next, as with "741 $" then "163".
            ending = out[i].rsplit(" ", 1)
            if len(ending) == 2 and ending[1] in _PREFIX_SYMBOLS and out[i + 1]:
                out[i], out[i + 1] = ending[0], f"{ending[1]} {out[i + 1]}"
        if any(out):
            grid.append(out)
            kept.append(index)
    return groups, [labels[group[0]] for group in groups], grid, kept


def mid_table_headings(rows: tuple[tuple[str, ...], ...]) -> tuple[dict[str, Any], ...]:
    """A row with nothing in its label cell and words but no figures elsewhere is often a heading partway down, such as "Fiscal Nine
    Months Ended". It can mean the column labels stop applying below it, which this cannot work out, so it only points the row out."""
    found = []
    for index, row in enumerate(rows):
        filled = [cell for cell in row[1:] if cell]
        if not row[0] and filled and all(any(c.isalpha() for c in cell) and not any(c.isdigit() for c in cell.replace("20", "", 1)) or re.fullmatch(r"(19|20)\d\d", cell) for cell in filled) \
                and any(any(c.isalpha() for c in cell) for cell in filled) and index:
            found.append({"row": index, "text": " ".join(filled)})
    return tuple(found)


def row_text(row: tuple[str, ...]) -> str:
    return " ".join(cell for cell in row if cell)
