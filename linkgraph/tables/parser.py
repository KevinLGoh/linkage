"""
HTML table extraction, for presentation fidelity and for untagged numbers.

Four things distinguish this from a naive scrape.

1. A real occupancy grid. Financial tables use rowspan as well as colspan for
   stacked headers. Resolving only colspan shifts columns silently, producing a
   CSV that looks valid and is wrong.

2. Header detection that does not rely on <th>. A great deal of filing HTML
   styles every cell as <td>, so a th-only rule finds no header at all, labels
   the columns blank and then emits the header row itself as data.

3. Scale and currency read from the text preceding a table, not only from
   inside it. Filings routinely put "(In millions, except per-share amounts)"
   in a div above the table. The source of the scale is recorded rather than
   implied.

4. Values are never reduced to a bare number. Each cell keeps its raw text,
   display value, unit, scale and normalisation status, so a percentage can
   never be mistaken for a dollar amount downstream.

Arithmetic is Decimal throughout. Binary floats are the wrong representation
for money, and a tool whose purpose is retrieving exact figures should not
introduce representation error of its own.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any

from . import warning_registry as _wr
from ._units import detect_scale, unit_definitions
from ._cell_text import clean_cell, locale_evidence
from ._row_labels import row_kind
from .table.structure import _Structure
from .table.headers import _Headers
from .table.periods import _Periods
from .table.table_units import _TableUnits
from .table.ratio_rows import _RatioRows
from .table.rate_columns import _RateColumns
from .table.changes import _Changes
from .table.cell_units import _CellUnits
from .table.cell_class import _CellClass
from .table.facts import _Facts

__all__ = [
    "Table",
    "extract_tables",
    "clean_cell",
    "detect_scale",
    "locale_evidence",
    "row_kind",
]


# ================================================================ parser

_FONT_WEIGHT_RE = re.compile(r"font-weight\s*:\s*(bold|bolder|[6-9]00)\b", re.IGNORECASE)


_VALIGN_SUPER_RE = re.compile(r"vertical-align\s*:\s*(super|text-top)\b", re.IGNORECASE)


def _css_super(style: str) -> bool:
    """True when an inline style raises the text as a superscript."""
    return bool(style) and bool(_VALIGN_SUPER_RE.search(style))


def _css_bold(style: str) -> bool:
    """True when an inline style declares a bold weight."""
    return bool(style) and bool(_FONT_WEIGHT_RE.search(style))


class _TableReader(HTMLParser):
    """
    Collects tables, keeping class, span and superscript information, plus the
    block text immediately preceding each table.
    """

    BLOCK_TAGS = {"div", "p", "span", "b", "strong", "font", "h1", "h2", "h3", "h4"}
    CONTEXT_CHARS = 400

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[dict[str, Any]] = []
        self._stack: list[list[list[dict[str, Any]]]] = []
        self._contexts: list[str] = []
        # What each open table was in the middle of when a table began inside one of its cells: its row, its cell and
        # that cell's text so far. See _begin_table.
        self._held: list[tuple[Any, ...]] = []
        # For each open table, what a table that begins inside it has before it: the table's own preceding text, then
        # the words of its cells so far. See _begin_table.
        self._said: list[list[str]] = []
        self._rows: list[list[dict[str, Any]]] | None = None
        self._row: list[dict[str, Any]] | None = None
        self._cell: dict[str, Any] | None = None
        self._buf: list[str] = []
        self._sup: list[str] = []
        self._lead: list[str] = []      # the superscript text that came before any of the cell's own text
        self._in_sup = False
        self._sup_tags: list[str] = []
        self._outside: list[str] = []

    @staticmethod
    def _span(value: str | None) -> int:
        try:
            return max(1, min(int(value or 1), 200))
        except (TypeError, ValueError):
            return 1

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "table":
            self._begin_table()
            return
        if tag in ("tr", "td", "th") and self._said:
            self._said[-1].append(" ")
        if tag == "tr" and self._rows is not None:
            self._flush_row()
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._flush_cell()
            self._cell = {
                "class": a.get("class", ""),
                "colspan": self._span(a.get("colspan")),
                "rowspan": self._span(a.get("rowspan")),
                "header": tag == "th",
                "bold": _css_bold(a.get("style", "")),
            }
            self._buf, self._sup, self._lead = [], [], []
        elif tag == "ix:nonfraction" and self._cell is not None:
            # The filer's own statement of what the figure in this cell is: its concept, its unit and the power of
            # ten it is shown in. Two figures tagged in one cell are two facts, and the cell is then left to the
            # caption as an untagged one is.
            self._cell["ix"] = None if "ix" in self._cell else {
                "name": a.get("name", ""), "unit": a.get("unitref", ""), "scale": a.get("scale", ""), "format": a.get("format", "")}
            if _css_bold(a.get("style", "")):
                self._cell["bold"] = True
        elif tag == "sup" and self._cell is not None:
            self._in_sup = True
            self._sup_tags.append(tag)
        elif self._cell is not None and _css_super(a.get("style", "")):
            # Footnote marks printed as <span style="vertical-align:super">
            # rather than <sup>: Deutsche Bank uses 1,515 of them and no
            # <sup>. Folding the mark into the value turned 29.1% into 29.18%
            # (v2.14, D12).
            self._in_sup = True
            self._sup_tags.append(tag)
            if _css_bold(a.get("style", "")):
                self._cell["bold"] = True
        elif tag in ("b", "strong") and self._cell is not None:
            self._cell["bold"] = True
        elif self._cell is not None and _css_bold(a.get("style", "")):
            # Filing agents bold a header with font-weight on a span or div,
            # not with <b>: "font-weight:700" on AirSculpt's and Microsoft's
            # column names (v2.14, D10).
            self._cell["bold"] = True
        elif tag in ("br", "p", "div") and self._cell is not None:
            self._buf.append(" ")

    def _begin_table(self) -> None:
        """
        Start a table, which may be inside a cell of another.

        The rows were kept one list to a table, but the row and the cell being read were kept once, for whichever
        table was innermost. So a table inside a cell took over the row its cell was in: the cells already read in
        that row, "Outer label" and "111", became the first row of the inner table, and when the inner table ended
        the outer one had no row left, so the cells after it in the same row, "999", were dropped. Both tables came
        out wrong, and each looked like a table.

        Each table now has its own row and cell. What the outer one was reading is put aside here and taken up again
        where the inner one ends (_end_table). The text of the inner table is the inner table's: it is not also the
        text of the cell it sits in.

        A table inside a cell had no preceding text, so an "(In millions)" in a row above it, in its own cell or above
        the table around it was never read, and its figures were taken as units. Its preceding text is now that of the
        table around it and that table's words up to here; a second table in the same one gets the words since the
        first, as tables one after another do outside any table.
        """
        before = self._said[-1] if self._said else self._outside
        preceding = re.sub(r"\s+", " ", "".join(before)).strip()[-self.CONTEXT_CHARS:]
        before.clear()
        self._said.append([preceding])
        self._held.append((self._row, self._cell, self._buf, self._sup, self._lead, self._in_sup, self._sup_tags))
        self._row, self._cell, self._buf, self._sup, self._lead, self._in_sup, self._sup_tags = None, None, [], [], [], False, []
        self._stack.append([])
        self._contexts.append(preceding)
        self._rows = self._stack[-1]

    def _end_table(self) -> None:
        """End the innermost open table, keep it if it has rows, and go back to what the table around it was reading."""
        self._flush_row()
        rows = self._stack.pop()
        context = self._contexts.pop()
        self._said.pop()
        if rows:
            self.tables.append({"rows": rows, "preceding_text": context})
        self._rows = self._stack[-1] if self._stack else None
        self._row, self._cell, self._buf, self._sup, self._lead, self._in_sup, self._sup_tags = self._held.pop()

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            (self._sup if self._in_sup else self._buf).append(data)
            if self._in_sup and not "".join(self._buf).strip():
                self._lead.append(data)
        (self._said[-1] if self._said else self._outside).append(data)

    def _flush_cell(self) -> None:
        if self._cell is None:
            return
        self._cell["text"] = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        self._cell["footnote"] = re.sub(r"\s+", " ", "".join(self._sup)).strip()
        # Kept only where a mark comes before the cell's text, so every other cell has the keys it always had.
        lead = re.sub(r"\s+", " ", "".join(self._lead)).strip()
        if lead and self._cell["text"]:
            self._cell["footnote_before"] = lead
        if self._row is not None:
            self._row.append(self._cell)
        self._cell = None
        self._buf, self._sup, self._lead = [], [], []

    def _flush_row(self) -> None:
        self._flush_cell()
        if self._row and self._rows is not None:
            self._rows.append(self._row)
        self._row = None

    def handle_endtag(self, tag: str) -> None:
        if self._sup_tags and tag == self._sup_tags[-1]:
            self._sup_tags.pop()
            self._in_sup = bool(self._sup_tags)
        elif tag in ("td", "th"):
            self._sup_tags = []
            self._in_sup = False
            self._flush_cell()
        elif tag == "tr":
            self._flush_row()
        elif tag == "table":
            if self._stack:
                self._end_table()

    def close(self) -> None:
        while self._stack:          # a table the document never closed, and any it was inside: each keeps its own rows
            self._end_table()
        super().close()


MAX_GRID_CELLS = 1_000_000


def build_matrix(rows: list[list[dict[str, Any]]]) -> list[list[dict[str, Any]]]:
    """
    Resolve rowspan and colspan into a rectangular matrix.

    Each cell is placed at the first free column of its row, then reserved
    across every row and column it spans. Continuation positions carry the same
    text with origin=False so a caller can tell a real value from a span echo.
    """
    # A span is believed up to 200 either way, so one cell can claim 40,000 places in the grid, and a table of ninety
    # such cells, four kilobytes of markup, was laid out as 3.6 million of them. The largest table of the 75 filings
    # in the corpus is 23,103 places. A table that claims more than MAX_GRID_CELLS is not laid out, and is no table.
    if sum(cell["rowspan"] * cell["colspan"] for row in rows for cell in row) > MAX_GRID_CELLS:
        return []
    occupied: dict[tuple[int, int], dict[str, Any]] = {}
    max_col = 0

    for r, row in enumerate(rows):
        col = 0
        for cell in row:
            while (r, col) in occupied:
                col += 1
            for dr in range(cell["rowspan"]):
                for dc in range(cell["colspan"]):
                    occupied[(r + dr, col + dc)] = {
                        "text": cell["text"],
                        "footnote": cell.get("footnote", ""),
                        **({"footnote_before": cell["footnote_before"]} if "footnote_before" in cell else {}),
                        "class": cell["class"],
                        "header": cell["header"],
                        "bold": cell.get("bold", False),
                        # Carried through so a caller can tell a cell that
                        # genuinely spans the table from one that merely
                        # happens to be the only text in its row.
                        "colspan": cell["colspan"],
                        "rowspan": cell["rowspan"],
                        "origin": dr == 0 and dc == 0,
                        "ix": cell.get("ix") if dr == 0 and dc == 0 else None,
                    }
            col += cell["colspan"]
            max_col = max(max_col, col)

    height = max((r for r, _ in occupied), default=-1) + 1
    if height * max_col > MAX_GRID_CELLS:        # few places claimed, far apart: the rectangle around them is the cost
        return []
    blank = {"text": "", "footnote": "", "class": "", "header": False,
             "bold": False, "colspan": 1, "rowspan": 1, "origin": False, "ix": None}
    return [[occupied.get((r, c), dict(blank)) for c in range(max_col)] for r in range(height)]


# ================================================================ table model

class Table(
    _Structure, _Headers, _Periods, _TableUnits, _RatioRows, _RateColumns, _Changes, _CellUnits, _CellClass, _Facts,
):
    """One parsed table, as a display grid plus normalised cell facts."""

    MAX_HEADER_ROWS = 6
    MAX_PERIOD_HEADING = 60     # characters: "Three Months Ended September 27, 2026" is 37, and a sentence is more

    def __init__(self, table_id: str, matrix: list[list[dict[str, Any]]],
                 source: dict[str, Any] | None = None, preceding_text: str = "") -> None:
        self.table_id = table_id
        self.matrix = matrix
        self.source = source or {}
        self.preceding_text = preceding_text
        self.title = ""
        self.scales: list[tuple[str, int]] = []
        self.scale_source = "none"
        self.table_currency = ""
        self.currency_symbol = ""
        self.currency_source = "none"
        self.number_locale = ""
        self.header_rows = 0
        self.caption_rows: set[int] = set()     # header rows that are a caption over the periods, not a column's name
        self.warnings: list[str] = []
        # v2.32, Stage 1b: the registry code of each entry in self.warnings, parallel by index.
        self.warning_codes: list[str] = []
        self._analyse()

    def _analyse(self) -> None:
        if not self.matrix:
            return
        width = len(self.matrix[0])

        # MAX_HEADER_ROWS is an allowance of rows that say something. A spacer
        # row does not use it up: Bank of America sets every table with two or
        # three empty rows above its title and two more beneath it, so the
        # sixth row was reached before the row of years, which then came out
        # as data: 2025 as an amount worth 2,025,000,000, and every figure
        # below it with no period in its column label (67 tables of its 10-K,
        # and Citigroup's and Wells Fargo's the same way).
        said, header_years = 0, []
        for r, row in enumerate(self.matrix):
            if any(c["text"] for c in row if c["origin"]):
                if said >= self.MAX_HEADER_ROWS:
                    break
                said += 1
            elif r >= self.MAX_HEADER_ROWS:
                continue                                  # a spacer this far down is header only if a header row follows

            # A caption is a cell that actually spans the table, or one sitting
            # alone in the label column. Treating "the only text in row 0" as a
            # caption ate the year from a single-period table: the row
            # ["", "2025"] became title="2025" and left the column unlabelled,
            # so every fact in a one-year note lost its period.
            if r == 0:
                labelled = [(c, i) for i, c in enumerate(row) if c["origin"] and c["text"]]
                if len(labelled) == 1 and width > 1:
                    cell, index = labelled[0]
                    if cell.get("colspan", 1) >= width or index == 0:
                        self.title = cell["text"]
                        self.header_rows = 1
                        continue

            if self._has_split_negative(row):
                break                                     # "(14,451" and ")": a value, whatever else the row looks like
            if self._looks_like_header(row, r):
                # A header names its years once. A second row of bare years that are other years is data:
                # ExxonMobil's "Kazakhstan | 2020 | — | 2025" after "Canada | 2001 | — | 2025", under "Country of
                # Operation | Open Tax Years", and the row for each country after it. The same years again are
                # the header still: Mexco sets "2026 | 2025" above "Year Ended March 31" and again below it.
                years = self._bare_years(row)
                if years:
                    if header_years and years != header_years:
                        break
                    header_years = years
                self.header_rows = r + 1
            elif self._captions_the_periods_below(r, said):
                self.header_rows = r + 1
                self.caption_rows.add(r)
            elif self._names_columns_above_the_periods(r, said):
                self.header_rows = r + 1
            elif self._titles_the_columns_below(r, said):
                self.header_rows = r + 1
                self.caption_rows.add(r)
            else:
                break
        # D37 (v2.22): Alibaba prints the column heading "Notes" as a lone
        # cell on the row just after the header block; it belongs to the
        # header, its spanned columns are note columns (D35), and it is not
        # a fact.
        if self.header_rows < len(self.matrix) and self._is_note_continuation_row(self.matrix[self.header_rows]):
            self.header_rows += 1

        self._resolve_locale()
        self._resolve_scale()
        self._resolve_currency()

    @property
    def body_rows(self) -> list[list[dict[str, Any]]]:
        return self.matrix[self.header_rows:]

    def numeric_cell_count(self) -> int:
        """
        Numeric-looking evidence for table selection. A note reference that
        parsed as a number before D35 made it text still counts here, so a
        table that is only a listing of note references (Peoples Bancorp's
        contractual-obligations index) is kept and exported as references
        rather than dropped (review of the first v2.21 candidate).
        """
        n = 0
        for f in self.cell_facts():
            if f["value_type"] in ("number", "percent"):
                n += 1
            elif "note_reference" in f["flags"] and clean_cell(f["raw_text"])["value_type"] in ("number", "percent"):
                n += 1
        return n

    def _warn(self, code: str, **params: Any) -> None:
        """v2.32, Stage 1b: the only way a table warning is emitted. The prose
        comes from the registry and is byte-identical to the frozen literal;
        the code is kept in the parallel list."""
        self.warnings.append(_wr.render(code, **params))
        self.warning_codes.append(code)


def extract_tables(html: str, source: dict[str, Any] | None = None,
                   min_numeric_cells: int = 3) -> list[Table]:
    """Parse every table in a document, dropping layout tables."""
    reader = _TableReader()
    reader.feed(html)
    reader.close()
    units = unit_definitions(html) if "nonfraction" in html.lower() else {}

    tables: list[Table] = []
    for i, found in enumerate(reader.tables):
        for row in found["rows"]:
            for cell in row:
                if cell.get("ix"):
                    cell["ix"]["kind"], cell["ix"]["currency"] = units.get(cell["ix"]["unit"], ("", ""))
        matrix = build_matrix(found["rows"])
        if not matrix or len(matrix[0]) < 2:
            continue
        table = Table(f"table_{i:03d}", matrix, source, found.get("preceding_text", ""))
        if min_numeric_cells <= 0 or table.numeric_cell_count() >= min_numeric_cells:
            tables.append(table)
    return tables
