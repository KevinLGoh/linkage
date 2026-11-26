"""Columns that print the change between two other columns."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from .._units import CURRENCY_SYMBOL_RE
from .._cell_text import (
    _SET_APART_MARK_RE, _change_interval, _difference_scales, _overlaps, _rounding_interval, _strip_footnote_marks,
    clean_cell,
)
from .._column_rules import CHANGE_HEADING_RE, CHANGE_IN_POINTS_ROW_RE, RATE_ROW_RE


class _Changes:
    def _own_headings(self) -> dict[int, list[str]]:
        """The header texts of each data column but the label column's, less a heading set over every column, which is
        the table's subject and not a column's, and less the note marks."""
        made = (self.header_rows, len(self.caption_rows), self.title)
        if getattr(self, "_own_made", None) != made:
            self._own, self._own_made = self._join_own_headings(), made
        return self._own

    def _join_own_headings(self) -> dict[int, list[str]]:
        labels = self.column_labels
        width = len(labels)
        parts: list[list[str]] = [[] for _ in range(width)]
        shifts = self._header_row_shifts()
        for r, row in enumerate(self.matrix[: self.header_rows]):
            if r in self.caption_rows:
                continue
            shift = shifts.get(r, 0)
            for c in range(1 + shift, width):
                text = row[c - shift]["text"]
                if text and text != self.title and text not in parts[c]:
                    parts[c].append(text)
        data = [c for c in range(1, width) if parts[c] and labels[c] != labels[0]]
        shared = set.intersection(*(set(parts[c]) for c in data)) if len(data) > 1 else set()
        return {c: [_SET_APART_MARK_RE.sub("", _strip_footnote_marks(text)) for text in parts[c] if text not in shared] for c in data}

    def _percent_change_cells(self) -> tuple[dict[int, frozenset[int]], dict[int, dict[int, str]]]:
        """
        The cells of each row whose bare figures are changes signed on the column's first figure only: those that are
        percentages, and those withheld, by the flag that says why: changes in points of a rate, and changes that may
        as well be amounts (_changes_between_figures). UnitedHealth heads
        "$ 43,419 | 14 %" for premiums "Change 2025 vs. 2024", then prints "3,154 | 6" for products and "(8,048) |
        (104)" for Optum Health's earnings, and "(in millions, except percentages)" made each 6 and (104) millions.

        The column's own heading names a change (CHANGE_HEADING_RE), and its first figure carries a "%" and none of
        its figures a currency symbol (_signed_on_first_figure), or the first figure to carry a "%" lies further
        down, with no currency symbol above it (_signed_further_down). Where the heading is over two figures in a row,
        the change in dollars and the change in percent, only the right one is read. Johnson & Johnson's "Operations
        Change", which is no change between the figures beside it, is read where it and "Currency Change" add up to
        the row's change (_parts_of_a_change).

        A table of stacked blocks is read block by block, each under its own labels and judged on its own rows (the
        top block on the table's own headings): Capital One sets "December 31, 2025 | December 31, 2024 | Change" under
        its yearly figures, and its period-end changes sit under the yearly table's 2023 amounts, signed "$".
        """
        made = (self.header_rows, len(self.caption_rows))
        if getattr(self, "_changes_made", None) == made:
            return self._changes
        percents: dict[int, set[int]] = {}
        withheld: dict[int, dict[int, str]] = {}
        own = self._own_headings()
        blocks = self._local_header_blocks()
        starts = sorted(blocks)
        ends = [self._heading_starts[r] for r in starts] + [len(self.body_rows)]
        stacked = [(self.column_labels, {c for c in own if any(CHANGE_HEADING_RE.search(text) for text in own[c])},
                    range(0, ends[0]))]
        for start, end in zip(starts, ends[1:]):
            labels = blocks[start]
            data = [c for c in range(1, len(labels)) if labels[c] and labels[c] != labels[0]]
            named = {c for c in data if CHANGE_HEADING_RE.search(labels[c])}
            # A change named over every column is the block's subject, as Citigroup's "One-percentage-point decrease".
            stacked.append((labels, named if len(named) < len(data) else set(), range(start, end)))
        for labels, changed, rows in stacked:
            if not changed:
                continue
            rows = [r for r in rows if r not in self.local_header_rows]
            width = len(labels)
            signed: list[range] = []
            further_down: set[int] = set()
            start = 1
            while start < width:
                end = start
                while end + 1 < width and labels[end + 1] == labels[start]:
                    end += 1
                if start in changed:
                    column = self._percent_part(range(start, end + 1), rows)
                    if column and self._signed_on_first_figure(column, rows):
                        signed.append(column)
                    elif column and self._signed_further_down(column, rows):
                        signed.append(column)
                        further_down.add(column[0])
                start = end + 1
            # Only the changes themselves are left out of the figures they are worked from. Capital One sets its
            # "Change" heading over its 2024 figures, which are still the ones its "2025 vs. 2024" is worked from.
            others = {c for column in signed for c in column}
            for column in signed:
                for r, c, kind in self._changes_between_figures(column, others, rows, column[0] in further_down):
                    if kind == "percent":
                        percents.setdefault(r, set()).add(c)
                    else:
                        withheld.setdefault(r, {})[c] = kind
            self._parts_of_a_change(signed, percents, rows)
        self._changes = ({r: frozenset(columns) for r, columns in percents.items()},
                         withheld)
        self._changes_made = made
        return self._changes

    def _signed_further_down(self, column: range, rows: list[int]) -> bool:
        """
        Whether the first figure in these grid columns and body rows to carry a "%" signs the column, as
        _signed_on_first_figure asks of the rows from it on, and no figure above it carries a currency symbol. Capital
        One prints the change in its average auto loans bare, "80,009 | 74,692 | 7", and first signs the column on its
        average deposits, "25%". For columns of changes only, whose bare figures are each checked against the figures
        beside them.
        """
        for i, r in enumerate(rows):
            row = self.body_rows[r]
            for c in column:
                if not row[c]["origin"] or not row[c]["text"]:
                    continue
                parsed, last = self._figure_at(row, c)
                after = self._next_text(row, last)
                if parsed["value_type"] == "percent" or (parsed["value_type"] == "number" and after == "%"):
                    above = [self.body_rows[e][k]["text"] for e in rows[:i] for k in column
                             if self.body_rows[e][k]["origin"] and self.body_rows[e][k]["text"]]
                    return i > 0 and self._signed_on_first_figure(column, rows[i:]) and not any(
                        CURRENCY_SYMBOL_RE.fullmatch(text.strip())
                        or clean_cell(text, "", self.number_locale)["currency_symbol"] for text in above)
        return False

    def _parts_of_a_change(self, signed: list[range], out: dict[int, set[int]], rows: list[int]) -> None:
        """
        Add to `out` the figures of two signed change columns that add up to their row's change in percent, in these
        body rows. Johnson & Johnson splits its "Total Change" into "Operations Change" and "Currency Change", "18.8 |
        17.0 | 1.8" for DARZALEX, and neither part is a change between the figures beside it, so each was millions.
        Where a row has exactly three such figures and one is already its change in percent, the other two are
        percentages where they add up to it, to the places they are printed.
        """
        for r in rows:
            row = self.body_rows[r]
            figures = []
            for column in signed:
                cells = [c for c in column if row[c]["origin"] and row[c]["text"]]
                parsed = [(c, self._figure_at(row, c)[0]) for c in cells]
                parsed = [(c, p) for c, p in parsed if p["value_type"] in ("number", "percent")]
                if len(parsed) == 1:
                    figures.append(parsed[0])
            if len(figures) != 3:
                continue
            known = [i for i, (c, p) in enumerate(figures) if p["value_type"] == "percent" or c in out.get(r, ())]
            if len(known) != 1:
                continue
            total = figures[known[0]][1]
            parts = [figures[i] for i in range(3) if i != known[0]]
            if any(p["value_type"] != "number" for _, p in parts):
                continue
            slack = sum(Decimal(5).scaleb(p["display_value"].as_tuple().exponent - 1)
                        for p in (total, *(p for _, p in parts)))
            if abs(sum(p["display_value"] for _, p in parts) - total["display_value"]) <= slack:
                out.setdefault(r, set()).update(c for c, _ in parts)

    def _percent_part(self, column: range, rows: list[int]) -> range | None:
        """The grid columns of the right-hand figure where one of these body rows has two under one heading, or all of
        them where none has; None where a row has more than two, or the left figure of a row lies among the right
        ones."""
        found = [[c for c in column if row[c]["origin"] and row[c]["text"]
                  and self._figure_at(row, c)[0]["value_type"] in ("number", "percent")]
                 for row in (self.body_rows[r] for r in rows)]
        pairs = [figures for figures in found if len(figures) == 2]
        if any(len(figures) > 2 for figures in found):
            return None
        if not pairs:
            return column
        split = min(right for _, right in pairs)
        if any(left >= split for left, _ in pairs):
            return None
        return range(split, column[-1] + 1)

    def _changes_between_figures(self, column: range, changes: set[int], rows: list[int],
                                 signed_further_down: bool = False) -> list[tuple[int, int, str]]:
        """
        The cells of these grid columns and body rows whose bare figure is a change between two figures side by side
        earlier in the row, outside the columns of changes, either way round, as (row, column, what it is: "percent",
        or the flag it is withheld under, "change_in_points" or "change_amount_or_percent"). Each figure stands for any value that rounds to it, so a change worked from the filer's unrounded
        amounts still agrees.

        A figure may be the percentage change, or the difference itself (_difference_scales). What the row's own
        figures are tells which:
          - a rate, by its label (RATE_ROW_RE, CHANGE_IN_POINTS_ROW_RE) or a "%" on one of its figures: a difference is
            a change in points. Capital One's "Net interest margin | 7.84 | 6.88 | 96" is 96 basis points, and its
            "Common dividend payout ratio | 64.52% | 20.67% | 44" is 44 points, not a rise of 212%. One that is only the
            percentage change is read as that where the label names no rate.
          - an amount: the difference of two amounts is an amount, and a column signed with a "%" and no currency
            holds none, so the figure is a percentage. Northern Trust's treasury management fees, "69.0 | 67.4 | 2",
            rose 2.4%, and differ by 1.6 millions. Not where the figure is their difference in hundredths, which is
            how a change in basis points of rates printed without a sign reads: "Loans past due | 0.35 | 0.99 | (64)"
            is a fall of 64.6% and of 64 basis points, and is taken to be in points. A difference in hundredths of
            figures printed to one place is weak, and gives way to a percentage that another pair agrees with:
            Northern Trust's "Banking Service Fees | 50.9 | 55.0 | 54.9 | (7)" fell 7.5%, and 55.0 against 54.9 is
            anything from 0 to 20 hundredths. With nothing to outweigh it, Capital One's "Tier 1 capital | 15.3 |
            14.8 | 14.2 | 50" is still 50 basis points.

        In a column signed only further down (_signed_further_down), whose first figures carry no sign, an amount's
        change that is also their plain difference is withheld: "Royalties | 106 | 100 | 6" is 6% and $6 million
        alike, and nothing above it says which.
        """
        found: list[tuple[int, int, str]] = []
        for r in rows:
            row = self.body_rows[r]
            label = _strip_footnote_marks(row[0]["text"] if row else "")
            named = bool(RATE_ROW_RE.search(label) or CHANGE_IN_POINTS_ROW_RE.search(label))
            cells = [(c, self._figure_at(row, c)[0]) for c in column if row[c]["origin"] and row[c]["text"]]
            cells = [(c, parsed) for c, parsed in cells if parsed["value_type"] == "number"]
            if len(cells) != 1:
                continue
            c, parsed = cells[0]
            earlier = [self._figure_at(row, e) for e in range(1, column[0])
                       if e not in changes and row[e]["origin"] and row[e]["text"]]
            gone = self._fell_to_nothing([figure for figure, _ in earlier], parsed)
            earlier = [(last, figure) for figure, last in earlier if figure["value_type"] in ("number", "percent")]
            rate = named or any(figure["value_type"] == "percent" or self._next_text(row, last) == "%" for last, figure in earlier)
            figures = [figure["display_value"] for _, figure in earlier]
            printed = _rounding_interval(parsed["display_value"])
            agrees = False
            scales: set[int] = set()
            firm_hundredths = False
            for one, other in zip(figures, figures[1:]):
                pair_agrees = False
                pair_scales: set[int] = set()
                for newer, older in ((one, other), (other, one)):
                    # A cost printed below nought changes by its size: UnitedHealth's provision for income taxes,
                    # "(4,829)" to "(1,890)", is a fall of 61%.
                    pair_agrees = pair_agrees or _overlaps(_change_interval(newer, older), printed) or (
                        newer < 0 and older < 0 and _overlaps(_change_interval(-newer, -older), printed))
                    # Any pair, not only the one that agrees: in "2.43 | 2.40 | 2.46 | 3" the 3 is 3 basis points
                    # for 2025 against 2024, and 2.40 to 2.46 is a rise of 2.5%.
                    pair_scales |= _difference_scales(newer, older, parsed["display_value"])
                agrees = agrees or pair_agrees
                scales |= pair_scales
                # Figures to one place may each be 5 hundredths out, so their difference in hundredths spans 20.
                places = min(-one.as_tuple().exponent, -other.as_tuple().exponent)
                firm_hundredths = firm_hundredths or (100 in pair_scales and (pair_agrees or places >= 2))
            in_points = bool(scales) if rate else firm_hundredths or (100 in scales and not agrees)
            if in_points:
                found.append((r, c, "change_in_points"))
            elif agrees and not named:
                found.append((r, c, "change_amount_or_percent" if signed_further_down and 1 in scales else "percent"))
            elif gone and not agrees and not scales and not named and not signed_further_down:
                found.append((r, c, "percent"))
        return found

    @staticmethod
    def _fell_to_nothing(cells: list[dict[str, Any]], change: dict[str, Any]) -> bool:
        """
        Whether a change printed as 100 or (100), with no currency symbol, stands beside exactly one pair of cells side
        by side of which one is a dash and the other a figure other than nought: an amount that went to nothing, which
        no arithmetic on the figures can show. Northern Trust's "Visa Indemnification Benefit | – | (23.1) | (100)" went
        from (23.1) to none in 2012. The sign is the filer's. A dash beside a word, "N/M" or "N/A", is no such pair.
        """
        if change["currency_symbol"] or change["display_value"] is None or abs(change["display_value"]) != 100 \
                or change["display_value"].as_tuple().exponent != 0:
            return False
        # The closing cell of a figure set in two, "(23.1" | ")", and a sign in a cell of its own are part of a figure.
        cells = [cell for cell in cells if cell["raw_text"].strip() not in (")", ")%", "%)", "%")]
        marks = [cell for cell in cells if "dash_or_empty" in cell["flags"] or cell["value_type"] in ("number", "percent")]
        if len(marks) != len(cells):
            return False
        pairs = [(one, other) for one, other in zip(marks, marks[1:])
                 if ("dash_or_empty" in one["flags"]) != ("dash_or_empty" in other["flags"])]
        return len(pairs) == 1 and all(cell["display_value"] != 0 for cell in pairs[0] if "dash_or_empty" not in cell["flags"])
