"""Rows and sections whose figures are ratios, percentages or per-share amounts."""

from __future__ import annotations

from typing import Any

from .._units import CURRENCY_SYMBOL_RE
from .._cell_text import _strip_footnote_marks, clean_cell
from .._row_labels import BALANCE_ROW_RE
from .._column_rules import (
    ASSUMED_RATE_ROW_RE, ASSUMPTIONS_HEADING_RE, BARE_ROW_SCALE_RE, BASIS_POINTS_CELL_RE, CHANGE_HEADING_RE,
    PERCENT_NAME_ROW_RE, PERCENT_ROW_RE, RATIO_OF_HEADING_RE, RATIO_SECTION_HEADING_RE, REQUIREMENT_ROW_RE,
    ROW_RATE_NAME_RE, ROW_SCALE_RE, SCALE_EXCEPTION_ROWS, STRONG_PERCENT_ROW_RE, TIMES_MARK_RE, TIMES_NAME_ROW_RE,
    YIELD_NAME_ROW_RE, _EMPLOYEE_ROW_RE, column_label,
)


class _RatioRows:
    def _per_share_block_rows(self) -> set[int]:
        """
        Rows that belong to a per-share reconciliation block (v2.19, D24).

        Con Edison's adjusted-earnings table, "(Millions of Dollars, except
        per share amounts)", reconciles reported to adjusted earnings twice:
        first in millions, then per share, with the same row labels in the
        same order. The per-share block is bracketed by two recognised
        per-share rows ("Reported earnings per share ... (basic)" $5.66 and
        "Adjusted earnings per share (Non-GAAP)" $5.70); the 28 cells between
        them are not recognised and took the millions scale: 0.18 became
        180,000 (row 10 of the validation corpus).

        The document states the block's meaning four ways, and all four are
        required: the caption excepts per-share amounts; a recognised
        per-share row opens the block; another closes it; and the block
        reads as a reconciliation of the money block above it, at least half
        of its labels having already appeared above the opening row. The
        block is then taken whole, so a shortened label ("Net mark-to-market
        effects" for "... (net of tax)") is inside it too. Recognised row
        semantics keep precedence: a share-count row inside the bracket stays
        a count (Meta's EPS note repeats "Shares used in computation of basic
        EPS" after a per-share row). A bracket with no repeated labels, such
        as a selected-data table with a money row between two per-share
        rows, is not a block and is left alone.
        """
        if not getattr(self, "per_share_excepted", False):
            return set()
        kinds = [self._effective_row_kind(row) for row in self.body_rows]
        has_values = [self._row_has_values(row) for row in self.body_rows]
        anchors = [i for i, k in enumerate(kinds) if k == "per_share_value" and has_values[i]]
        out: set[int] = set()
        label_of = lambda i: (self.body_rows[i][0]["text"] or "").strip()
        for n, (start, end) in enumerate(zip(anchors, anchors[1:])):
            inside = [i for i in range(start + 1, end) if has_values[i]]
            candidates = [i for i in inside if kinds[i] == ""]
            if not candidates:
                continue
            # D30 (v2.21) bound: a reconciliation block restates the money
            # block immediately above it, so its repeated labels must come
            # from the rows between the previous anchor (or the table start)
            # and the opening anchor, in the same order; and no "Balance"
            # row (an opening or closing balance is never a per-share
            # reconciliation line) may lie inside the bracket. Peoples
            # Bancorp's equity statement, whose year blocks repeat every
            # label around two dividend rows, fails both; Con Edison's
            # adjusted-earnings table passes both.
            if any(BALANCE_ROW_RE.match(label_of(i)) for i in range(start + 1, end)):
                continue
            source_start = anchors[n - 1] + 1 if n else 0
            source = [label_of(i) for i in range(source_start, start) if label_of(i)]
            inside_labels = [label_of(i) for i in inside]
            pos = 0
            repeated = 0
            ordered = True
            for lab in inside_labels:
                if lab in source:
                    j = next((k for k in range(pos, len(source)) if source[k] == lab), None)
                    if j is None:
                        ordered = False
                        break
                    pos = j + 1
                    repeated += 1
            if ordered and repeated * 2 >= len(inside):
                out.update(candidates)
        return out

    def _ratio_rows_by_heading(self) -> dict[int, str]:
        """
        Rows a heading or the row above names as ratios, where the caption's scale leaves ratios or percentages out:
        "percent" where it says "% of", "excepted" where it only names what the caption excepts.

        JPMorgan prints the sign on a block's first figure only. Under "(in millions, except per share data and
        ratios)" its "Capital ratios - Standardized" heads "CET1 capital | 14.6 %", "Tier 1 capital | 15.5" and "Total
        capital | 17.4", and the last two were millions of dollars. Allstate's "Expense ratio" heads the same labels
        as the money above it, "Amortization of DAC | 12.1". A heading reaches the rows below it until a blank row,
        another heading or a row with a printed currency symbol, which is money: MetLife's "Ratio of free cash flow to
        adjusted earnings:" heads the "$ 4,890" and "$ 5,943" it is worked out from. "Tier 1 capital" and "Total
        capital" are money everywhere else, so the row's own label never decides it.

        A heading that says "% of" says it under any caption: Amazon's "Percent of Net Sales:", under "(in millions)",
        heads "Fulfillment | 15.4", which was $15.4 million. The rest needs a caption that excepts something.
        """
        excepts = bool(self.excepted_rows)
        out: dict[int, str] = {}
        heading = ""
        previous_percent = False
        for r, row in enumerate(self.body_rows):
            label = _strip_footnote_marks(row[0]["text"] if row else "")
            if r in self.local_header_rows or not any((c["text"] or "").strip() for c in row):
                heading, previous_percent = "", False
                continue
            if label and not self._row_has_values(row) and not self._row_has_data(row):
                heading = ("percent" if PERCENT_ROW_RE.search(label)
                           else ("ratio" if RATIO_SECTION_HEADING_RE.search(label) else "excepted")
                           if excepts and any(pattern.search(label) for pattern in self.excepted_rows) else "")
                previous_percent = False
                continue
            money = any(c["origin"] and (CURRENCY_SYMBOL_RE.fullmatch((c["text"] or "").strip())
                                         or clean_cell(c["text"] or "", "", self.number_locale)["currency_symbol"])
                        for c in row[1:])
            if money:
                heading = ""
            elif heading:
                out[r] = heading
            elif excepts and previous_percent and REQUIREMENT_ROW_RE.match(label):
                out[r] = "percent"
            previous_percent = bool(PERCENT_ROW_RE.search(label)) and not money
        return out

    def _percent_cells_by_name(self) -> dict[int, frozenset[int]]:
        """
        The columns of each row whose bare figures are percentages signed on the block's first figure, where the
        caption's scale leaves percentages out, or whatever is noted otherwise, and the row's label or heading names a
        margin, ratio or rate (PERCENT_NAME_ROW_RE). Capital One's "(Dollars in millions, except as noted)" is over
        "30+ day performing delinquency rate | 3.93 | %" and then "30+ day delinquency rate | 3.94", which was $3.94
        million. A row named for a yield, rate or return anywhere in its label (YIELD_NAME_ROW_RE) continues a block,
        so "Net interest margin | 7.84" heads "Return on average assets(5) | 0.35", which was $350,000, and JPMorgan's
        "Return on common equity | 17 %" heads "Return on tangible common equity | 20". Printing the sign on every
        figure but its changes in basis points, it opens one: "Average yield on loans | 17.95 | %" heads "Total net
        revenue margin | 17.40", which was $17.4 million. The signs alone are not enough without the name, so "Total
        debt to capitalization | 71.5 %" does not sign Sherwin-Williams' "Current ratio | 1.0" below it.

        UnitedHealth prints the sign on the first and last rows of a block only. Under "(in millions, except
        percentages and per share data)", "Medical care ratio (a) | 89.1 %" heads "Operating cost ratio | 13.3",
        "Operating margin | 4.2" and "Tax rate | 12.9", which were $13,300,000, $4,200,000 and $12,900,000; under its
        "Operating margin" heading, "UnitedHealthcare | 2.7 %" heads "Optum Health | (0.3)". A figure is one only where
        the first figure of the block in its own column carries the "%" and has as many decimal places, so Microsoft's
        "Gross margin | 62,559 | 53,630 | 17%", whose sign is its change's, stays money, as does an "Operating margin |
        612" below a "40.0 %". A block runs while every row is so named and none prints a currency symbol, and ends at a
        blank row or a heading. A figure of a thousand or more is never one. Nor is any in a block where a figure is
        marked in times (TIMES_MARK_RE): Sherwin-Williams' "Financial Ratios" opens with "Return on sales | 6.3 %" and
        has "Asset turnover | 0.9 | x" and "Current ratio | 1.0" among its rows, and a block of two units signs neither.
        """
        if SCALE_EXCEPTION_ROWS["percent"] not in self.excepted_rows and not self.excepts_noted:
            return {}
        out: dict[int, set[int]] = {}
        # Each column's first figure in the block: its decimal places if it carries the sign, else None.
        signed: dict[int, int | None] = {}
        heading_named = False
        # The rows read in the block so far, and whether one of its figures is marked in times.
        block: set[int] = set()
        timed = False

        def end_block() -> None:
            nonlocal block, timed
            if timed:
                for r in block:
                    out.pop(r, None)
            block, timed = set(), False

        for r, row in enumerate(self.body_rows):
            label = _strip_footnote_marks(row[0]["text"] if row else "")
            if r in self.local_header_rows or not self._row_has_data(row):
                signed = {}
                end_block()
                heading_named = r not in self.local_header_rows and bool(PERCENT_NAME_ROW_RE.search(label))
                continue
            figures: list[tuple[int, dict[str, Any], bool]] = []
            money = False
            for c, cell in enumerate(row):
                text = (cell["text"] or "").strip()
                if c == 0 or not cell["origin"] or not text or c in self.note_columns:
                    continue
                parsed = clean_cell(text, "", self.number_locale)
                if CURRENCY_SYMBOL_RE.fullmatch(text) or parsed["currency_symbol"]:
                    money = True
                if parsed["value_type"] in ("number", "percent"):
                    after = next((later["text"].strip() for later in row[c + 1:] if later["origin"] and later["text"]), "")
                    figures.append((c, parsed, parsed["value_type"] == "percent" or after == "%"))
                    timed = timed or bool(TIMES_MARK_RE.match(after))
            if money:
                signed, heading_named = {}, False
                end_block()
                continue
            if not (heading_named or PERCENT_NAME_ROW_RE.search(label) or (block and YIELD_NAME_ROW_RE.search(label))):
                signed = {}
                end_block()
                # A change in basis points neither signs nor spoils: Capital One's "(111)bps" or "57 | bps".
                if not (figures and YIELD_NAME_ROW_RE.search(label)
                        and all(has_sign or BASIS_POINTS_CELL_RE.fullmatch(self._next_text(row, c)) for c, _, has_sign in figures)):
                    continue
            block.add(r)
            if TIMES_NAME_ROW_RE.search(label):
                continue
            for c, parsed, has_sign in figures:
                places = -parsed["display_value"].as_tuple().exponent
                if has_sign:
                    signed[c] = places
                elif signed.setdefault(c, None) == places and abs(parsed["display_value"]) < 1000:
                    out.setdefault(r, set()).add(c)
                else:
                    signed[c] = None
        end_block()
        return {r: frozenset(columns) for r, columns in out.items()}

    def _percent_cells_by_row(self, row: list[dict[str, Any]], row_label: str, labels: list[str]) -> frozenset[int]:
        """
        The bare figures of a row named for a rate, a ratio, a margin or an assumption (ROW_RATE_NAME_RE) whose first
        figure carries a "%": Wells Fargo's "Ratio of MSRs to related loans serviced for others | 0.79 | % | 0.94" and
        "Discount rate assumption | 7.2 | % | 12.8 | 4.0 | 2.9", Bank of America's "Supplementary leverage ratio | 5.7
        % | 5.0" and PepsiCo's "Operating margin | 12.2 % | 14.0". Not in a column of changes, where PepsiCo's "(1.8)" is
        in points and left to the rules for change columns (_percent_change_cells). Only where every other figure in the row
        is printed to the same places as the first and lies within a hundred, and nothing in the row carries a currency
        symbol or a mark in times or basis points. Shell's "Discount rate for pension plans | 4.9% | 4.5% | 8,283 |
        (6,705)" gives the change in its obligation beside each rate, and a debt table's "4.82% | 9,922 | 7,389" its
        balances.

        A row named for a measure that is a percentage by its name (STRONG_PERCENT_ROW_RE) needs no sign: its figures
        are percentages where none carries a sign or a currency symbol and each lies within a hundred. Capital One's
        "Efficiency ratio(10) | 57.08 | 54.93 | 55.23", after a blank row in its selected data, was $57,080,000.
        """
        name = _strip_footnote_marks(row_label)
        strong = bool(STRONG_PERCENT_ROW_RE.match(name))
        if not strong and not ROW_RATE_NAME_RE.search(name):
            return frozenset()
        figures: list[tuple[int, dict[str, Any], bool]] = []
        for c in range(1, len(row)):
            cell = row[c]
            text = (cell["text"] or "").strip()
            if not cell["origin"] or not text or c in self.note_columns:
                continue
            if CURRENCY_SYMBOL_RE.search(text):
                return frozenset()
            parsed, last = self._figure_at(row, c)
            if parsed["value_type"] not in ("number", "percent"):
                continue
            after = self._next_text(row, last)
            if TIMES_MARK_RE.match(after) or BASIS_POINTS_CELL_RE.fullmatch(after):
                return frozenset()
            if not CHANGE_HEADING_RE.search(labels[c] if c < len(labels) else ""):
                figures.append((c, parsed, parsed["value_type"] == "percent" or after == "%"))
        if strong and figures and not any(signed for _, _, signed in figures) \
                and all(abs(parsed["display_value"]) < 100 for _, parsed, _ in figures):
            return frozenset(c for c, _, _ in figures)
        if len(figures) < 2 or not figures[0][2]:
            return frozenset()
        places = -figures[0][1]["display_value"].as_tuple().exponent
        bare = [(c, parsed) for c, parsed, signed in figures[1:] if not signed]
        if not all(-parsed["display_value"].as_tuple().exponent == places and abs(parsed["display_value"]) < 100 for _, parsed in bare):
            return frozenset()
        return frozenset(c for c, _ in bare)

    def _percent_cells_by_assumptions(self) -> dict[int, frozenset[int]]:
        """
        The columns of each row whose bare figures are percentages under a heading of assumptions (ASSUMPTIONS_HEADING_RE)
        whose first row signs them, under any caption. Bank of America heads "Discount rate | 5.67 | % | 5.13 | %" and
        then "Expected return on plan assets | 6.50 | 6.50" with "Weighted-average assumptions used to determine net cost",
        and "(Dollars in millions)" made each 6.50 $6.5 million; the same label above the heading, "Expected return on
        plan assets | (1,188)", is money. A column is signed by the block's first figure in it, and a bare figure below
        is a percentage where it has as many decimal places and lies within a hundred. The block ends at a blank row,
        another heading or a row that prints a currency symbol. Only a row named for a rate, return or yield is read:
        Ford's "Expected stock option term (years) | 7.1" sits below "Expected volatility | 30.0 %".
        """
        cells = self._section_cells(lambda label: bool(ASSUMPTIONS_HEADING_RE.search(label)),
                                    lambda label: bool(ASSUMED_RATE_ROW_RE.search(label)), ratios=False)
        return {r: frozenset(columns) for r, columns in cells.items()}

    def _ratio_section_cells(self) -> dict[int, dict[int, str]]:
        """
        What each bare figure is under a heading that names ratios (RATIO_SECTION_HEADING_RE), under any caption: "percent"
        or "times" where the section's first figure in its column carries a "%" or a mark in times and it is printed to
        as many places, and "unknown" where nothing in the section says which. KeyCorp heads "CAPITAL RATIOS" over "Tier 1
        risk-based capital | 13.46 | %" and then "Total risk-based capital | 15.70", which "Dollars in millions" made
        $15.7 million. A heading says the rows are ratios, not whether in percent or times, so a column with no mark, or
        with both, is withheld as a ratio of unknown unit rather than read as money. A heading "Ratio of … to …" heads
        its own parts, as MetLife's "Ratio of free cash flow to adjusted earnings:" heads its dollars. The section ends
        as a block of assumptions does, and also at a row that is not a ratio by its kind or its size
        (_ends_ratio_section). Columns of changes are left to the rules for changes.
        """
        made = (self.header_rows, len(self.caption_rows))
        if getattr(self, "_ratio_sections_made", None) != made:
            self._ratio_sections = self._section_cells(
                lambda label: bool(RATIO_SECTION_HEADING_RE.search(label)) and not RATIO_OF_HEADING_RE.match(label),
                lambda label: True, ratios=True)
            self._ratio_sections_made = made
        return self._ratio_sections

    def _section_cells(self, opens: Any, reads: Any, ratios: bool) -> dict[int, dict[int, str]]:
        """
        The bare figures of the sections that a heading opens (`opens`), in the rows it reads (`reads`), by the section's
        first figure in each column: a percentage where that figure carries a "%" and the bare one is printed to as many
        places and lies within a hundred (within a thousand for ratios). A section ends at a blank row, another heading or
        a row that prints a currency symbol. For ratios also "times", and "unknown" where the column is unmarked or marked
        both ways; elsewhere a mark in times or basis points ends the section.
        """
        out: dict[int, dict[int, str]] = {}
        signed: dict[int, tuple[str, int] | None] | None = None
        section: list[int] = []
        mixed: set[int] = set()

        def close() -> None:
            nonlocal signed, section, mixed
            for r in section:
                for c in [c for c in out.get(r, {}) if c in mixed]:
                    if ratios:
                        out[r][c] = "unknown"
                    else:
                        del out[r][c]
            signed, section, mixed = None, [], set()

        labels = self.column_labels
        blocks = self._local_header_blocks()
        for r, row in enumerate(self.body_rows):
            labels = blocks.get(r, labels)
            label = _strip_footnote_marks(row[0]["text"] if row else "")
            if r in self.local_header_rows or not self._row_has_data(row):
                close()
                if r not in self.local_header_rows and opens(label):
                    signed = {}
                continue
            if signed is None:
                continue
            figures: list[tuple[int, dict[str, Any], str]] = []
            ended = False
            for c in range(1, len(row)):
                text = (row[c]["text"] or "").strip()
                if not row[c]["origin"] or not text or c in self.note_columns:
                    continue
                if CURRENCY_SYMBOL_RE.search(text):
                    ended = True
                    break
                parsed, last = self._figure_at(row, c)
                if parsed["value_type"] not in ("number", "percent"):
                    continue
                if ratios and CHANGE_HEADING_RE.search(labels[c] if c < len(labels) else ""):
                    continue
                after = self._next_text(row, last)
                if BASIS_POINTS_CELL_RE.fullmatch(after) or (TIMES_MARK_RE.match(after) and not ratios):
                    if ratios:
                        continue
                    ended = True
                    break
                mark = "x" if TIMES_MARK_RE.match(after) else "%" if parsed["value_type"] == "percent" or after == "%" else ""
                figures.append((c, parsed, mark))
            if ended or (ratios and self._ends_ratio_section(row, label, figures)):
                close()
                continue
            if not reads(label):
                continue
            section.append(r)
            for c, parsed, mark in figures:
                places = -parsed["display_value"].as_tuple().exponent
                if c not in signed:
                    signed[c] = (mark, places) if mark else None
                    if not mark and ratios:
                        out.setdefault(r, {})[c] = "unknown"
                elif mark:
                    if signed[c] and signed[c][0] != mark:
                        mixed.add(c)
                else:
                    anchor = signed[c]
                    if anchor and anchor[1] == places and abs(parsed["display_value"]) < (1000 if ratios else 100):
                        out.setdefault(r, {})[c] = "percent" if anchor[0] == "%" else "times"
                    elif ratios:
                        out.setdefault(r, {})[c] = "unknown"
        close()
        return out

    def _ends_ratio_section(self, row: list[dict[str, Any]], label: str, figures: list[tuple[int, dict[str, Any], str]]) -> bool:
        """Whether a row under a heading of ratios is something else, and the section has ended: a count or an amount of
        shares or per share, a row that states its own scale, a count of employees, or a figure of a thousand or more,
        as JPMorgan's "Headcount | 317,233" under "Selected ratios and metrics"."""
        return (self._effective_row_kind(row) in ("share_count", "per_share_value")
                or bool(ROW_SCALE_RE.search(label) or BARE_ROW_SCALE_RE.search(label) or _EMPLOYEE_ROW_RE.search(label))
                or any(abs(parsed["display_value"]) >= 1000 for _, parsed, _ in figures))

    def _percent_marker(self, row: list[dict[str, Any]], c: int,
                        labels: list[str]) -> str:
        """
        Why a bare number should be read as a percentage, or "" if it should not.

        Two deterministic signals, no guessing. The immediately following cell
        holding nothing but "%" is the layout filings actually use. A column
        label carrying "%" covers the other common shape, where the marker sits
        in the header instead of beside every value.
        """
        # The column label is deterministic evidence and is checked first. The
        # adjacent-cell walk used to run first and returned "" as soon as it
        # met any non-empty cell, so the first "in %" column of a table with a
        # second monetary comparison group to its right was read as money and
        # multiplied by a million (v2.13, D9, Deutsche Bank income statement:
        # 3 became 3,000,000 EUR).
        # A caption fragment in the label is not the column's name: "(In millions, except % and per share data)" says
        # what the scale leaves out, and it made every column beneath it a percentage. It is taken out first, as D36
        # takes it out before the per-share and share tests.
        column = column_label(labels[c] if c < len(labels) else "")
        if column.percent and not column.basis_points:
            return "percent_from_column_label"
        # The word has the same standing as the symbol. Berkshire heads its
        # MD&A comparison columns "Percentage change 2024 vs 2023" and prints
        # the "%" beside the first row's value only, so every later cell in
        # the column was read as money and scaled: (5.5) became -5,500,000
        # on 61 cells over 7 tables (row 8, v2.19, D23). Whole word, singular
        # only: Meta's column labels carry the caption fragment "(in
        # millions, except percentages)" and those columns hold money. Both the
        # sign and the word are read once for a label, in column_label.
        for cell in row[c + 1:]:
            if not cell["origin"] or not cell["text"]:
                continue
            return "percent_from_adjacent_cell" if cell["text"].strip() == "%" else ""
        return ""
