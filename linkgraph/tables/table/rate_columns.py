"""Columns whose figures are rates rather than amounts."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from .._units import CURRENCY_SYMBOL_RE
from .._cell_text import _strip_footnote_marks, _tag_power, clean_cell
from .._column_rules import (
    ALLOCATION_HEADING_RE, COMPARISON_HEADING_RE, HUNDRED_FIGURE_RE, NUMBERED_CAPTION_RE, RATE_HEADING_RE, RATE_ROW_RE,
    RATIO_SECTION_HEADING_RE, SCALE_EXCEPTION_ROWS, UNIT_CELL_RE, WHOLE_TOTAL_LABEL_RE, YEAR_FIGURE_RE,
)


class _RateColumns:
    def _rate_columns(self) -> set[int]:
        """
        The columns of rates that print their sign on the first figure only, as a column of amounts prints its "$".
        Citigroup heads a column "Weighted-average yield(1)" beside the amortized cost and fair value of its
        securities, and prints "4.56 | %" on the first row of each block and on its total but "3.90" on the rows
        between, which "In millions of dollars" made $3.9 million.

        A column is one when one of its own headings ends in a word that names a rate (RATE_HEADING_RE), its first
        figure carries a "%", in the cell or in the cell after it, and none of its figures carries a currency symbol. A
        heading set over every column is the table's subject and not a column's. A first figure in a row that names a
        rate has the row's sign and not the column's: BP's "Interest rate | 5.64%" heads a column of exchange rates.
        A table of stacked blocks is left as it was.

        So is a column whose own heading ends in "Allocation" (ALLOCATION_HEADING_RE) and whose figures all lie from 0
        to 100. Southern Company prints the target and actual allocations of its plan assets "41%" for equity, then
        "30" for fixed income and "12" for real estate, beside its fair values "(in millions)".

        So is any column of a table whose caption names ratios (_caption_names_ratios), whose figures are all printed to the
        same places: Capital One's "Table 12.1: Capital Ratios Under Basel III" heads "Minimum Capital Adequacy | 4.5 %"
        and then "6.0", "8.0", which were millions of dollars, and "Well-Capitalized | N/A" and then "6.0%" and "10.0".
        This is Capital One's alone among the filings read, and Zions' "Schedule 33 CAPITAL RATIOS" in one read by hand.

        So is a column that shares out a whole, whatever its heading says (_adds_up_to_a_hundred). Citigroup heads its
        corporate credit portfolio by rating "December 31, 2025" and prints "49 | %" for AAA/AA/A, "29" for BBB and
        "100 | %" on the total, with no scale at all.
        """
        made = (self.header_rows, len(self.caption_rows))
        if getattr(self, "_rates_made", None) == made:
            return self._rates
        labels = self.column_labels
        width = len(labels)
        rates: set[int] = set()
        own = self._own_headings()
        named = {c for c in own if any(RATE_HEADING_RE.search(text) for text in own[c])}
        allotted = {c for c in own if any(ALLOCATION_HEADING_RE.search(text) for text in own[c])}
        # Only a table with a figure of 100 in some cell can share out a whole, which spares the walk below for most.
        whole = any(HUNDRED_FIGURE_RE.fullmatch(cell["text"].strip()) for row in self.body_rows for cell in row[1:]
                    if cell["origin"] and cell["text"])
        paired = SCALE_EXCEPTION_ROWS["percent"] in self.excepted_rows
        captioned = self._caption_names_ratios()
        signs = paired or any((cell["text"] or "").strip() == "%" for row in self.body_rows for cell in row[1:] if cell["origin"])
        if (named or allotted or whole or signs or captioned) and not self._local_header_blocks():
            start = 1
            while start < width:
                end = start
                while end + 1 < width and labels[end + 1] == labels[start]:
                    end += 1
                column = range(start, end + 1)
                if ((start in named or (start in allotted and self._within_a_hundred(column))
                     or (whole and labels[start] != labels[0] and self._adds_up_to_a_hundred(column))
                     or (captioned and labels[start] != labels[0] and self._printed_alike(column)))
                        and self._signed_on_first_figure(column)):
                    rates.update(column)
                elif signs and labels[start] != labels[0] and not any(COMPARISON_HEADING_RE.search(text) for text in own.get(start, [])):
                    rates.update(self._percent_beside_amount(column, bookended=not paired))
                start = end + 1
        self._rates, self._rates_made = rates, made
        return rates

    def _caption_names_ratios(self) -> bool:
        """Whether the table's title, or the numbered caption at the end of the text before it (NUMBERED_CAPTION_RE), names
        ratios."""
        caption = NUMBERED_CAPTION_RE.search(" ".join((self.preceding_text or "")[-160:].split()))
        return any(RATIO_SECTION_HEADING_RE.search(text) for text in (self.title, caption.group(1) if caption else ""))

    def _printed_alike(self, column: range) -> bool:
        """Whether every figure in these grid columns is printed to the same places, as a column of ratios under one
        caption is: Capital One's "Minimum Capital Adequacy" prints "4.5 %", "6.0", "8.0"."""
        places = {clean_cell(row[c]["text"], "", self.number_locale)["display_value"].as_tuple().exponent
                  for row in self.body_rows for c in column if row[c]["origin"] and row[c]["text"]
                  and clean_cell(row[c]["text"], "", self.number_locale)["value_type"] in ("number", "percent")}
        return len(places) == 1

    def _percent_beside_amount(self, column: range, bookended: bool = False) -> range:
        """
        The right-hand grid columns of a pair under one heading, an amount and its percentage, where the percentage is
        signed on its first figure only and its partner there on "$": Southern Company sets "$ | 1,050 | 21.0 | %" for
        its federal statutory rate under each company, then "254 | 5.1" for state income tax, and "(in millions,
        except percentages)" made the 5.1 $5.1 million. Under a caption that excepts percentages that is enough; a row
        named for a rate may sign it, since its "$" partner says the "%" is the column's. Empty where it is no such pair. A pair
        under a heading that compares periods is a change, and is left to the rules for change columns
        (_percent_change_cells), which know a change in points from one in percent.

        Under any other caption the pair must also close as it opened (`bookended`): the last figure in the right-hand
        columns carries a "%" and its partner a "$". Allstate's reconciliation, under "($ in millions)", opens with "U.S.
        federal statutory tax rate | $ | 2,763 | 21.0 | %" and closes with "Effective tax rate | $ | 2,890 | 22.0 | %",
        and its "State income taxes | 54 | 0.9" was $900,000; Alphabet's revenues by geography close with "Total revenues
        | $ | 307,394 | 100 | %", and its EMEA's 30 was $30 million.
        """
        rows = list(range(len(self.body_rows)))
        part = self._percent_part(column, rows)
        if not part or part[0] == column[0]:
            return range(0)
        left = range(column[0], part[0])
        for row in self.body_rows:
            figures = [(c, *self._figure_at(row, c)) for c in part if row[c]["origin"] and row[c]["text"]]
            figures = [(c, parsed, last) for c, parsed, last in figures if parsed["value_type"] in ("number", "percent")]
            if not figures:
                if any(row[c]["origin"] and row[c]["text"] and CURRENCY_SYMBOL_RE.search(row[c]["text"]) for c in part):
                    return range(0)
                continue
            if not (self._signed_beside_money(row, part, left) and self._no_currency_in(part)):
                return range(0)
            if not bookended:
                return part
            closing = next(row for row in reversed(self.body_rows)
                           if any(row[c]["origin"] and row[c]["text"] and self._figure_at(row, c)[0]["value_type"] in ("number", "percent")
                                  for c in part))
            return part if closing is not row and self._signed_beside_money(closing, part, left) else range(0)
        return range(0)

    def _signed_beside_money(self, row: list[dict[str, Any]], part: range, left: range) -> bool:
        """Whether the row's first figure in the grid columns `part` carries a "%" and a figure in `left` a "$"."""
        figures = [(c, *self._figure_at(row, c)) for c in part if row[c]["origin"] and row[c]["text"]]
        figures = [(c, parsed, last) for c, parsed, last in figures if parsed["value_type"] in ("number", "percent")]
        if not figures:
            return False
        _, parsed, last = figures[0]
        signed = parsed["value_type"] == "percent" or self._next_text(row, last) == "%"
        return signed and any(row[k]["origin"] and row[k]["text"] and (CURRENCY_SYMBOL_RE.search(row[k]["text"]) or self._carrier(row, k))
                              for k in left)

    def _no_currency_in(self, part: range) -> bool:
        """Whether no figure in these grid columns carries a currency symbol, in its cell or in one of its own."""
        return not any(row[c]["origin"] and row[c]["text"] and (CURRENCY_SYMBOL_RE.search(row[c]["text"]) or self._carrier(row, c))
                       for row in self.body_rows for c in part)

    def _beyond_caption(self) -> set[int]:
        """
        The columns outside the header cells the caption was read from (caption_columns) that show they are in another
        unit, which the caption does not reach. Southern Company sets "(in millions)" under its capital expenditures
        only: beside them "Program Duration (years)" made 18 years 18,000,000, and "Last Year of Program" made 2029
        2,029,000,000, as its "Maturity" did 2077. MetLife sets "(Dollars in millions)" under every column but "NAIC
        Designation", whose 1 to 6 were millions of dollars. Southern's pension tables set it under the levels of fair
        value, and its target and actual allocations beside them, "41%" on the first row and "30" below, were millions
        wherever the tag was not read. A caption's cell is often drawn short of the columns it is
        for, so a column outside it with no such sign still takes it: Southern's "Total" beside "(in millions)" over its
        levels of fair value, and Travelers' IBNR reserves beside "(dollars in millions)" over its first years, are
        millions. A column with a figure whose tag agrees with the caption is never one.
        """
        made = (self.header_rows, len(self.caption_rows))
        if getattr(self, "_beyond_made", None) == made:
            return self._beyond
        beyond: set[int] = set()
        covered = self.caption_columns
        if covered and len(self.scales) == 1:
            power = len(str(self.scales[0][1])) - 1
            labels = self.column_labels
            width = len(labels)
            start = 1
            while start < width:
                end = start
                while end + 1 < width and labels[end + 1] == labels[start]:
                    end += 1
                column = range(start, end + 1)
                if labels[start] != labels[0] and not covered.intersection(column) and self._in_another_unit(column, power):
                    beyond.update(column)
                start = end + 1
        self._beyond, self._beyond_made = beyond, made
        return beyond

    def _in_another_unit(self, column: range, power: int) -> bool:
        """Whether these grid columns, which share a label, show their figures are not in the caption's power of ten: a
        heading of their own names a unit, every figure is a year, the figures count 1, 2, 3 down the rows as a rating's
        grades do, or the first figure is signed "%"."""
        figures = [cell for row in self.body_rows for cell in (row[c] for c in column)
                   if cell["origin"] and cell["text"] and clean_cell(cell["text"], "", self.number_locale)["value_type"] == "number"]
        if not figures:
            return False
        tags = [_tag_power(cell) for cell in figures if _tag_power(cell) is not None]
        if power in tags:
            return False
        texts = [cell["text"].strip() for cell in figures]
        headings = {(row[c]["text"] or "").strip() for row in self.matrix[: self.header_rows] for c in column}
        return (any(UNIT_CELL_RE.match(text) for text in headings)
                or all(YEAR_FIGURE_RE.fullmatch(text) for text in texts)
                or (len(texts) >= 3 and texts == [str(n) for n in range(1, len(texts) + 1)])
                or self._signed_on_first_figure(column))

    def _signed_on_first_figure(self, column: range, rows: list[int] | None = None) -> bool:
        """Whether the first figure in these grid columns, which share a label, carries a "%", none of the figures
        carries a currency symbol, in the cell or in a cell of its own, and no row has two figures in them: in these
        body rows, or in all of them."""
        first: bool | None = None
        places: int | None = None
        for row in self.body_rows if rows is None else (self.body_rows[r] for r in rows):
            figures = 0
            for c in column:
                cell = row[c]
                if not cell["origin"] or not cell["text"]:
                    continue
                if CURRENCY_SYMBOL_RE.fullmatch(cell["text"].strip()):
                    return False
                parsed, last = self._figure_at(row, c)
                after = self._next_text(row, last)
                # Northern Trust's first yield in a column is "— | %": the dash carries the column's sign.
                signed_dash = "dash_or_empty" in parsed["flags"] and after == "%"
                if parsed["value_type"] not in ("number", "percent") and not signed_dash:
                    continue
                figures += 1
                # Simon prints a note mark after the rate, "3.80 | % | (44)": a second figure under the heading.
                if parsed["currency_symbol"] or self._carrier(row, c) or figures > 1:
                    return False
                exponent = parsed["display_value"].as_tuple().exponent if parsed["display_value"] is not None else None
                if first is None:
                    # A "$" on a figure before the column says the row is amounts and the sign is the column's: Wells
                    # Fargo's "Statutory federal income tax expense and rate | $ | 4,978 | 21.0 | %" under "Amount" and "Rate".
                    # Every figure below must then be printed as that one is: Realty Income's "Interest rate swaps | $ |
                    # 2,105.0 | 3.47%" heads note marks, "(5)" and "(6)", under "Weighted Average Strike Rate".
                    named = bool(RATE_ROW_RE.search(_strip_footnote_marks(row[0]["text"])))
                    priced = named and any(row[k]["origin"] and row[k]["text"] and CURRENCY_SYMBOL_RE.search(row[k]["text"]) for k in range(1, column[0]))
                    first = (parsed["value_type"] == "percent" or after == "%") and (priced or not named)
                    places = exponent if priced else None
                elif places is not None and exponent is not None and exponent != places:
                    return False
        return bool(first)

    def _within_a_hundred(self, column: range) -> bool:
        """Whether every figure in these grid columns, which share a label, lies from 0 to 100, as a share of a whole
        does."""
        for row in self.body_rows:
            for c in column:
                cell = row[c]
                if not cell["origin"] or not cell["text"]:
                    continue
                parsed = clean_cell(cell["text"], "", self.number_locale)
                if parsed["value_type"] in ("number", "percent") and not 0 <= parsed["display_value"] <= 100:
                    return False
        return True

    def _adds_up_to_a_hundred(self, column: range) -> bool:
        """
        Whether these grid columns, which share a label, share out a whole: their first figure carries a "%", and so
        does a total of exactly 100 in a row labelled "Total" or not labelled at all (WHOLE_TOTAL_LABEL_RE), and the
        figures above each such total, back to the one before, add up to exactly 100. A dash counts as nought, and a
        figure below nought counts against the others: Coca-Cola's Corporate takes "(13.2)" of its operating income.
        The first figure after a total carries a "%" of its own, and figures after the last total must each lie from 0
        to 100, as Citigroup's clusters of International, "16 | %" for Europe and "7" for LATAM, do. The "%" must be in
        the cell or in a cell of its own within the column or just after it, never further along the row. Shares
        rounded to a total of 99 or 101 are not read.

        A line can be followed by its own parts, which then count once: Citigroup's corporate credit by industry gives
        "Real estate | 11" and beneath it "Commercial | 8" and "Residential | 3", and its lines add up to 111. Where the
        lines come to more than 100, some of those followed by two or more lines that add up to them exactly must
        account for the excess exactly (_parts_account_for).
        """
        first, closed, block, after_last, values = True, 0, Decimal(0), True, []
        for row in self.body_rows:
            figures = [(c, clean_cell(row[c]["text"], "", self.number_locale)) for c in column
                       if row[c]["origin"] and row[c]["text"]]
            figures = [(c, parsed) for c, parsed in figures if parsed["value_type"] in ("number", "percent")]
            if len(figures) != 1:
                continue
            c, parsed = figures[0]
            value = parsed["display_value"]
            signed = parsed["value_type"] == "percent" or self._percent_beside(row, c, column)
            if first and not signed:
                return False
            first = False
            if value == 100 and signed and WHOLE_TOTAL_LABEL_RE.fullmatch(_strip_footnote_marks(row[0]["text"]).strip()):
                if block != 100 and not self._parts_account_for(values, block - 100):
                    return False
                first, closed, block, after_last, values = True, closed + 1, Decimal(0), True, []
                continue
            block += value
            values.append(value)
            after_last = after_last and 0 <= value <= 100
        return closed > 0 and after_last

    @staticmethod
    def _parts_account_for(values: list[Decimal], excess: Decimal) -> bool:
        """Whether some lines above nought, each followed by two or more lines that add up to it exactly, and none
        overlapping another, come to exactly `excess`. A chance match can stand beside the real one: Citigroup's
        "Asset managers and funds | 3" is followed by "2" and "1", so the lines are tried in sets, not all at once."""
        candidates = [(i, k) for i in range(len(values)) if values[i] > 0
                      for k in range(i + 3, len(values) + 1) if sum(values[i + 1:k]) == values[i]]
        def search(start: int, after: int, left: Decimal) -> bool:
            if left == 0:
                return True
            return any(search(n + 1, k, left - values[i]) for n, (i, k) in enumerate(candidates[start:], start)
                       if i >= after and values[i] <= left)
        return excess > 0 and len(candidates) <= 12 and search(0, 0, excess)

    @staticmethod
    def _percent_beside(row: list[dict[str, Any]], c: int, column: range) -> bool:
        """Whether the next cell printed after grid column c is a "%" of its own, within the column or just after it."""
        later = next((i for i in range(c + 1, len(row)) if row[i]["origin"] and row[i]["text"].strip()), None)
        return later is not None and later <= column[-1] + 1 and row[later]["text"].strip() == "%"
