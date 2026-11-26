"""Note columns, mark columns and which rows and cells hold values."""

from __future__ import annotations

from typing import Any

from .._units import CURRENCY_SYMBOL_RE
from .._cell_text import DASHES, SPLIT_OPEN_RE, _LONE_MARK_RE, _split_closing, _strip_footnote_marks, clean_cell
from .._row_labels import NOTE_COLUMN_RE, quoted_rates, row_kind
from .._column_rules import _WHOLE_FIGURE_RE


class _Structure:
    # -- structure ------------------------------------------------------

    def _row_has_data(self, row: list[dict[str, Any]]) -> bool:
        """Any non-empty cell beside the label, dashes included; a note reference is not data (D35)."""
        notes = self.note_columns
        return any(c["origin"] and (c["text"] or "").strip() for i, c in enumerate(row) if i > 0 and i not in notes)

    @property
    def note_columns(self) -> set[int]:
        """
        Columns whose whole label is "Note" or "Notes" (v2.21, D35), from the
        final column labels. Recomputed whenever the labels change: the
        first candidate cached this while the leading header block was
        still being decided, when no "Note" label existed yet, and so
        missed the column for good on three corpus tables (review).
        """
        key = tuple(self.column_labels)
        if getattr(self, "_note_columns_key", None) != key:
            self._note_columns = {c for c, lab in enumerate(key)
                                  if c > 0 and NOTE_COLUMN_RE.match(_strip_footnote_marks(lab or ""))}
            self._note_columns_key = key
        return self._note_columns

    def _borrowed_label_columns(self) -> set[int]:
        """
        Columns with no header cell of their own: every header cell over one also spans a column that has one more.
        Visa sets its note marks in such columns, under "Nine Months Ended June 30, 2026" but beside "Series B", or
        under nothing but "(in millions, except per share data)".
        """
        width = len(self.matrix[0]) if self.matrix else 0
        cells: list[set[tuple[int, int]]] = []
        for c in range(width):
            over = set()
            for h in range(self.header_rows):
                row = self.matrix[h]
                text = (row[c]["text"] or "").strip()
                if not text:
                    continue
                # Each column under a spanning cell holds a copy of it, so the cell is known by where it starts.
                start = c
                while start > 0 and not row[start]["origin"] and row[start - 1]["text"] == row[c]["text"] \
                        and c - start + 1 < row[c]["colspan"]:
                    start -= 1
                over.add((h, start))
            cells.append(over)
        return {c for c in range(1, width) if any(cells[c] < cells[d] for d in range(1, width))}

    def _mark_columns(self, labels: list[str]) -> set[int]:
        """
        Columns that no label of their own names and that hold nothing but untagged "(n)": where Wells Fargo sets its
        note marks, beside a figure, "$ | 3,803 | (3)", or beside an input's name, "Default rate | (4) | 0.3". A column
        under a label of its own counts if its marks are set wider than the figures (_marks_set_wider_than_figures). Only
        candidates: _is_note_mark decides each cell by the row it is in.
        """
        key = (self.header_rows, tuple(labels))
        if getattr(self, "_mark_columns_key", None) != key:
            found: set[int] = set()
            borrowed = None
            for c in range(1, len(labels)):
                # A cell spanning into the column counts as what the column holds, unless it runs from the row's label:
                # a heading, or the note itself, as Exxon closes its reserves table with "(1) See previous pages ..."
                # across every column.
                rows = [row for row in self.body_rows if c < len(row) and (row[c]["text"] or "").strip()
                        and not (not row[c]["origin"] and row[0]["origin"] and row[0]["colspan"] > c)]
                filled = [row[c] for row in rows]
                if not filled or not all(not cell.get("ix") and _LONE_MARK_RE.match(cell["text"].strip()) for cell in filled):
                    continue
                if labels[c].strip():
                    borrowed = self._borrowed_label_columns() if borrowed is None else borrowed
                    if c not in borrowed and not self._marks_set_wider_than_figures(rows, c):
                        continue
                found.add(c)
            self._mark_columns_found, self._mark_columns_key = found, key
        return self._mark_columns_found

    def _marks_set_wider_than_figures(self, rows: list[list[dict[str, Any]]], c: int) -> bool:
        """
        Whether each "(n)" in column `c` of `rows` is set in a cell wider than every figure beside it, with the figure's
        currency symbol, as words are and figures are not. American Tower's Schedule III sets "(3)" across all three
        columns under "Initial cost to company", where its figures take two, "$ | 1,800.0 | " or "7,683.4 | ". A change
        is set as the figures beside it are: Procter & Gamble's "Foreign Exchange Impact" of "(3)" is as wide as the "4"
        and "1" in its row, and a change with no "$" takes the column the figures' "$" is in.
        """
        compared = False
        for row in rows:
            start = c
            while start > 0 and not row[start]["origin"]:
                start -= 1
            # Other marks are no measure of the figures: American Tower's "(2)" and "(5)" are as wide as its "(3)".
            widths = [cell["colspan"] + (row[i - 1]["colspan"] if self._carrier(row, i) else 0) for i, cell in enumerate(row)
                      if i > 0 and i != start and cell["origin"] and (cell.get("ix") or self._is_value_cell(cell))
                      and not (not cell.get("ix") and _LONE_MARK_RE.match((cell["text"] or "").strip()))]
            if not widths:
                continue
            if row[start]["colspan"] <= max(widths):
                return False
            compared = True
        return compared

    def _is_note_mark(self, row: list[dict[str, Any]], c: int, labels: list[str]) -> bool:
        """
        Whether cell `c` is a note mark in a column of marks (_mark_columns), by the row's other figures: each stands
        under a named column, or, where the header was not found, each is tagged and the mark is not. A negative in a
        column with no name has a figure with no name beside it: in a table that names no column, a 2007 10-K's
        "34 | (13) | 21", or in a row set out of line with its header, Pfizer's "Int'l. | 244 | 253 | (3)", where 244
        stands under no label and the "(3)" is a change of three percent.

        Under a label, borrowed from a spanning header (_borrowed_label_columns) or its own, only the tags count, and a
        currency symbol before the mark makes it money. A row with no other figure follows the rest of its column, so
        Wells Fargo's "(4)" beside its column names, set in the body, is a mark as the "(5)" further down is; or, with
        no label, it opens a note, "(1) | The amounts in this column reflect ...". Otherwise it is left as it is.
        """
        marks = self._mark_columns(labels)
        if c not in marks:
            return False
        by_row = self._note_mark_by_row(row, c, labels, marks)
        if by_row is not None:
            return by_row
        after = [cell for cell in row[c + 1:] if cell["origin"] and (cell["text"] or "").strip()]
        if not any((cell["text"] or "").strip() for cell in row[:c]) and after \
                and clean_cell(after[0]["text"], "", self.number_locale)["value_type"] == "text" \
                and sum(ch.isalpha() for ch in after[0]["text"]) > 1:
            return True
        decided = [self._note_mark_by_row(other, c, labels, marks) for other in self.body_rows
                   if c < len(other) and other[c]["origin"] and (other[c]["text"] or "").strip()]
        decided = [d for d in decided if d is not None]
        return bool(decided) and all(decided)

    def _note_mark_by_row(self, row: list[dict[str, Any]], c: int, labels: list[str], marks: set[int]) -> bool | None:
        """Whether the row's other figures make cell `c` a note mark (_is_note_mark), or None if it has none."""
        # The open half of a negative split over two cells, "(31" | ")", is a figure too, and so is a tagged dash.
        others = [(i, cell) for i, cell in enumerate(row)
                  if i > 0 and i not in marks and cell["origin"]
                  and (cell.get("ix") or self._is_value_cell(cell) or SPLIT_OPEN_RE.match(cell["text"] or ""))]
        if not others:
            return None
        tagged = all(cell.get("ix") for _, cell in others)
        if c < len(labels) and labels[c].strip():
            return tagged and not self._carrier(row, c)
        return tagged or all(i < len(labels) and labels[i].strip() for i, _ in others)

    @staticmethod
    def _is_note_continuation_row(row: list[dict[str, Any]]) -> bool:
        texts = [(c["text"] or "").strip() for c in row if c["origin"] and (c["text"] or "").strip()]
        return (len(texts) == 1 and bool(NOTE_COLUMN_RE.match(_strip_footnote_marks(texts[0])))
                and not (row[0]["text"] or "").strip())

    @staticmethod
    def _row_has_raw_values(row: list[dict[str, Any]]) -> bool:
        """Any numeric-looking cell beside the label, before any semantics (used while headers are decided)."""
        return any(
            clean_cell(c["text"])["value_type"] in ("number", "percent")
            for c in row[1:] if c["origin"]
        )

    def _row_has_values(self, row: list[dict[str, Any]]) -> bool:
        notes = self.note_columns
        return any(
            clean_cell(c["text"])["value_type"] in ("number", "percent")
            for i, c in enumerate(row) if i > 0 and c["origin"] and i not in notes
        )

    def _whole_figures(self, row: list[dict[str, Any]]) -> bool:
        """Whether every cell beside the label is a whole figure or a dash, as a row of counts prints them."""
        texts = [c["text"].strip() for i, c in enumerate(row)
                 if i > 0 and c["origin"] and i not in self.note_columns and c["text"].strip()]
        return all(text in DASHES or _WHOLE_FIGURE_RE.match(text) for text in texts)

    def _effective_row_kind(self, row: list[dict[str, Any]]) -> str:
        """
        The row's kind from its label and, for one form, its own values
        (v2.21, D31). A label that quotes a rate, "Common stock dividends
        ($3.24 per share)" or "Cash dividends declared of $0.66 per common
        share", reads as a per-share label; in Con Edison's and Peoples
        Bancorp's equity statements the cells beside it are the dividend
        totals in millions or thousands, left unscaled as -1,127 and -6,901.
        The filing itself settles it: the table carries a money scale with a
        per-share exception, the row has parsed numbers, and none of them is
        the quoted rate, so the rate is descriptive and the row is money.
        Apple's "declared at $2.18 per share or RSU" rows, whose values do
        not parse, are left as they are. Used by cell_facts and by
        _per_share_block_rows alike, so a descriptive row is never a D24
        anchor.
        """
        label = row[0]["text"] if row else ""
        kind = row_kind(label)
        if kind != "per_share_value":
            return kind
        # The values are the evidence, whatever the caption says or does not say: Chevron's statement of equity has
        # no caption the reader finds, and Alphabet's does not except per-share amounts, and in both "Cash dividends
        # ($6.04 per share) | (11,336)" is the total. Where the table has no scale the row then has no value, which
        # is better than 11,336 dollars a share.
        rates = quoted_rates(_strip_footnote_marks(label))
        if not rates:
            return kind
        values = []
        for c, cell in enumerate(row):
            if c == 0 or not cell["origin"] or not (cell["text"] or "").strip():
                continue
            parsed = clean_cell(cell["text"], cell.get("footnote", ""), self.number_locale)
            if parsed["value_type"] == "number":
                values.append(abs(parsed["display_value"]))
        if values and all(v not in rates for v in values):
            return ""
        return kind

    @staticmethod
    def _next_text(row: list[dict[str, Any]], c: int) -> str:
        """The text of the next printed cell after cell `c`, or ""."""
        return next((later["text"].strip() for later in row[c + 1:] if later["origin"] and later["text"]), "")

    def _figure_at(self, row: list[dict[str, Any]], c: int) -> tuple[dict[str, Any], int]:
        """
        Cell `c` cleaned, and the last cell it takes up. A figure set as two cells, "(36" and ")", is put back
        together as _row_cells puts it (_split_closing), and ends at the ")". Northern Trust prints its falls in percent
        this way, and a rule that read "(36" by itself saw no figure there.
        """
        closing, last = _split_closing(row, c, self.number_locale)
        if closing:
            return clean_cell(row[c]["text"] + closing.replace("%)", ")%"), "", self.number_locale), last
        return clean_cell(row[c]["text"], "", self.number_locale), c

    @staticmethod
    def _carrier(row: list[dict[str, Any]], c: int) -> str:
        """The currency symbol printed in a cell of its own just before cell `c`, as in "$" | "64", or ""."""
        if c > 0 and row[c - 1]["origin"]:
            before = (row[c - 1]["text"] or "").strip()
            if before and CURRENCY_SYMBOL_RE.fullmatch(before):
                return before
        return ""

    def _is_value_cell(self, cell: dict[str, Any]) -> bool:
        """True when a cell holds a parseable number or percentage."""
        return clean_cell(cell["text"], "", self.number_locale)["value_type"] in (
            "number", "percent"
        )
