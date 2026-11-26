"""What kind of figure one cell holds."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from .._cell_text import _strip_footnote_marks, _tag_power, _tidy, clean_cell
from .._row_labels import is_per_share_label, without_exception_fragments
from .._column_rules import (
    BASIC_OR_DILUTED_ROW_RE, FAIR_VALUE_COLUMN_RE, INPUT_STATISTIC_RE, NAMES_AN_AMOUNT_RE, POINTS_FLAGS,
    RATIO_UNIT_ROW_RE, ROW_IN_YEARS_RE, SHARE_COLUMN_RE, SHARE_NAMED_ACCOUNT_RE, TIMES_MARK_RE, TIMES_NAME_ROW_RE,
    VALUATION_INPUTS_RE, _count_words, _in_cents, column_label,
)


class _CellClass:
    def _cell_fact(self, base: dict[str, Any], meaning: dict[str, Any], r: int, c: int, row: list[dict[str, Any]],
                   parsed: dict[str, Any], labels: list[str]) -> dict[str, Any]:
        """The record of one cell: what kind of value it is, in what currency and at what scale. cell_facts adds
        the record's status and its evidence identity, which are both worked out from the finished record."""
        cls = self._cell_class(meaning, c, row, parsed, labels)
        symbol, currency_source = self._cell_currency(parsed, cls)
        normalized, status, scale_used = self._cell_scale(parsed, meaning, cls)
        value = parsed["display_value"]
        scale = cls["scales"][0][1] if len(cls["scales"]) == 1 else None
        scale = (scale_used if cls["share_cell"] or scale_used != "" else meaning.get("row_scale") or scale) if status == "applied" else ""
        # A figure the filer tagged says itself what power of ten it is shown in, which is what a caption can only
        # say of a whole table and with exceptions it leaves to the reader: "(in millions, except ratios, headcount
        # and where otherwise noted)". Where the tag and the caption agree, nothing changes. Where no scale was
        # found, or the caption's gave another value, the tag's is used: Travelers' counts of claims were each a
        # million times too large, and 38,199 tagged figures in the corpus had no value at all. A figure tagged in
        # hundredths that is still a number here is no percentage (_tagged_percentage) but money in its hundredths:
        # BP's dividends of "6.1761" pence per share are 0.061761 pounds, and were 6.1761 pounds.
        # A count the table shows is as printed, which its tag multiplies by a thousand or more, is not settled by the
        # tag: MetLife tags its "Cumulative Number of Reported Claims" in millions, so 221,367 claims were 221 billion.
        # Neither is overruled, and the figure is withheld.
        power = _tag_power(row[c])
        counted = any(flag in parsed["flags"] for flag in ("monetary_scale_not_applied_to_count", "count_excepted_from_scale"))
        if power is not None and power >= 3 and counted and parsed["value_type"] == "number" and value is not None:
            normalized, status, scale = "", "scale_unresolved", ""
            parsed["flags"].append("inline_xbrl_scale_conflicts_with_table_unit")
        elif power is not None and parsed["value_type"] == "number" and value is not None:
            tagged = _tidy(value * Decimal(1).scaleb(power))
            if normalized == "" or normalized != tagged:
                normalized, status, scale = tagged, "applied", Decimal(1).scaleb(power) if power < 0 else 10 ** power
                parsed["flags"] = [flag for flag in parsed["flags"] if flag not in ("excepted_from_scale", "valuation_input", "beyond_caption",
                                                                                    "ratio_unit_unresolved", *POINTS_FLAGS)] + ["scale_from_inline_xbrl"]
                if parsed["unit"] == "ratio":
                    parsed["unit"] = ""
        cell_kind = "" if "note_reference" in parsed["flags"] else cls["cell_kind"]
        symbol, currency_source, cell_kind = self._unit_from_tag(row[c], parsed, symbol, currency_source, cell_kind)
        return {
            **base,
            **({"scale_source": "table_grid"} if cls["own_scale"] else {}),
            "row_index": r,
            "col_index": c,
            "row_label": meaning["row_label"],
            "row_section": meaning["row_section"],
            "row_kind": cell_kind,
            "col_label": labels[c] if c < len(labels) else "",
            "raw_text": parsed["raw_text"],
            "display_value": "" if value is None else value,
            "normalized_value": normalized,
            "value_type": parsed["value_type"],
            "unit": parsed["unit"],
            "currency_symbol": symbol,
            "currency_source": currency_source,
            "scale": scale,
            "normalization_status": status,
            "footnote": parsed["footnote"],
            "flags": ";".join(parsed["flags"]),
        }

    def _cell_class(self, meaning: dict[str, Any], c: int, row: list[dict[str, Any]], parsed: dict[str, Any],
                    labels: list[str]) -> dict[str, Any]:
        """
        What kind of value a cell holds, from its column and its row: a
        number of years, a ratio, an amount per share, a count of shares, an
        input to a fair value, or money.
        """
        kind, per_share = meaning["kind"], meaning["per_share"]
        symbol = parsed["currency_symbol"]
        # A column that declares its own unit (v2.19, D25): the
        # value is a plain number in that unit, not money, and the
        # table's scale does not reach it.
        column = column_label(labels[c] if c < len(labels) else "")
        years_col = parsed["value_type"] == "number" and column.in_years
        if years_col:
            parsed["unit"] = "years"
            parsed["flags"].append("unit_from_column_label")
        # An input to a fair value is not an amount, and the table's money scale does not reach it: Goldman Sachs'
        # weighted average "Duration (years)" of 3.6 was 3,600,000, Bank of America's price input "$53" was $53 million.
        input_cell = (parsed["value_type"] == "number" and c in self._input_columns()
                      and c < len(self._labels) and labels[c] == self._labels[c])
        if input_cell and not years_col and ROW_IN_YEARS_RE.search(_strip_footnote_marks(meaning["row_label"])):
            years_col = True
            parsed["unit"] = "years"
            parsed["flags"].append("unit_from_row_label")
        # A row that names times as its unit holds a ratio, which has no currency and no scale, and so does a figure
        # marked in times: Sherwin-Williams' "Asset turnover | 0.9 | x" was 900,000 dollars. A currency symbol in the
        # cell outranks either, as it does a percent in one.
        plain = parsed["value_type"] == "number" and not years_col and not symbol and not self._carrier(row, c)
        named_times = plain and bool(RATIO_UNIT_ROW_RE.search(meaning["row_label"])
                                     or TIMES_NAME_ROW_RE.search(_strip_footnote_marks(meaning["row_label"])))
        marked_times = plain and not named_times and bool(TIMES_MARK_RE.match(self._next_text(row, c)))
        section = meaning.get("section", {}).get(c, "")
        section_times = plain and not named_times and not marked_times and section == "times"
        ratio_row = named_times or marked_times or section_times
        if named_times:
            parsed["flags"].append("ratio_from_row_label")
        if marked_times:
            parsed["flags"].append("ratio_from_times_mark")
        if section_times:
            parsed["flags"].append("ratio_from_section_anchor")
        # A share count is not money: it takes no currency, and the
        # caption's monetary scale applies to it only when the caption
        # does not except shares. "($000s, except for shares)" left
        # 56,181,689 shares as 56,181,689,000 USD (v2.14, D13);
        # Microsoft's "(In millions, except per share amounts)" really
        # does report 7,434 million shares and still scales.
        col_text = column.text
        # A per-share column, "Dividend Per Share" over date rows, is
        # the mirror of a per-share row. v2.14 read per-share meaning
        # from the row label only and scaled Microsoft's 0.83 to
        # 830,000 under "(In millions)" (v2.15, D14). The cell's
        # kind is written out so a reader never has to rediscover it
        # from the column label.
        # The column label is tested with the same predicate as the
        # row label, acronym included (v2.18, D21 symmetry).
        # A caption fragment in the label is taken out before these tests (D36, v2.22): column.words.
        # Two things a per-share column is not. A row that is itself a count of shares: Allstate's "Weighted average
        # common shares outstanding" under such a column was 267.1 for 267,100,000. And a column under a heading that
        # says "per share" beside another under the same heading whose own name says it (_beside_a_per_share_column).
        beside = c in self._beside_a_per_share_column() and c < len(self._labels) and labels[c] == self._labels[c]
        per_share_col = parsed["value_type"] == "number" and not per_share and column.per_share and kind != "share_count" and not beside
        # A row named only for basic or diluted earnings, with no heading that says per share: MetLife's "Basic |
        # 4.74 | 5.98" under its net income, SLB's "Basic | 3,374 | 1,421 | 2.38" whose last figure is the earnings
        # per share. Where the caption says its scale leaves amounts per share out, a figure there given to the cent,
        # and under a thousand, is one. The others in the row are as they were.
        per_share_cell = (parsed["value_type"] == "number" and not per_share and not per_share_col and kind != "share_count"
                          and self.per_share_excepted and BASIC_OR_DILUTED_ROW_RE.match(_strip_footnote_marks(meaning["row_label"]))
                          and _in_cents(parsed))
        per_share_col = per_share_col or per_share_cell
        cell_kind = "per_share_value" if per_share_col else kind
        equity_account, share_column = column.equity_account, column.shares
        if beside:
            # Its label says "per share" only through the heading over it, which is what kept a column that names
            # shares from being one: "Basic Earnings Per Share" over "Weighted-Average Shares Outstanding (B)".
            share_column = bool(SHARE_COLUMN_RE.search(column.words)) and not SHARE_NAMED_ACCOUNT_RE.search(column.words)
        # A bare currency symbol in the cell just before the value is
        # its carrier ("$" | "64"): the value is money whatever the
        # row label says about shares.
        carrier = self._carrier(row, c)
        # A scale set under the column's own name (_stacked_column_scales) holds only while the header's labels do.
        own = c < len(self._labels) and labels[c] == self._labels[c] and self.column_scales.get(c)
        scales = own or self.scales
        shares_table = len(scales) == 1 and scales[0][0] == "shares"
        # A "$" in the label of a column that names shares says its cells are money: Shell heads a column of its
        # buyback table "Euro shares Weighted average price ($)", and 32.91 came out as a count of shares. A caption
        # fragment in the label, "($000s, except for shares)", is not the column's own words. A row that is itself
        # a count of shares stays one under any label: BP's weighted average number of shares sits under "$ million".
        share_cell = (parsed["value_type"] == "number" and not symbol and not carrier and not years_col and not ratio_row
                      and not input_cell and not column.amount
                      and ((share_column and not column.dollar) or (kind == "share_count" and not equity_account) or shares_table))
        return {"symbol": symbol, "years_col": years_col, "ratio_row": ratio_row, "col_text": col_text, "column": column,
                "ratio_unknown": plain and section == "unknown",
                "scales": scales, "own_scale": bool(own),
                "beyond_caption": not own and c in self._beyond_caption() and c < len(self._labels) and labels[c] == self._labels[c],
                "per_share_col": per_share_col, "per_share_cell": per_share_cell, "cell_kind": cell_kind, "shares_table": shares_table,
                "share_cell": share_cell, "input_cell": input_cell,
                "count_cell": self._is_count(parsed, meaning, self._own_column(c, labels, column), symbol or carrier,
                                             share_cell or per_share_col or years_col or ratio_row or input_cell)}

    def _own_column(self, c: int, labels: list[str], column: Any) -> Any:
        """
        Column c's label without the headings set over every column, which name the table and not the column:
        Allstate titles a table "Gross unrealized losses and fair value by type …" over its "Number of issues", and
        the title's "value" made the issues an amount, a million times too many. Under a block's own labels, the
        column as labelled.
        """
        own = self._own_headings()
        if c >= len(self._labels) or labels[c] != self._labels[c] or c not in own:
            return column
        return column_label(" ".join(own[c]))

    @staticmethod
    def _is_count(parsed: dict[str, Any], meaning: dict[str, Any], column: Any, money: Any, other_kind: bool) -> bool:
        """Whether a figure is a count of things other than shares, by its row's or its column's label, which states no
        scale of its own."""
        if parsed["value_type"] != "number" or money or other_kind or column.amount or column.dollar:
            return False
        labels = [_count_words(_strip_footnote_marks(meaning["row_label"])), _count_words(column.words)]
        # ExxonMobil's "Number of regular employees (thousands)" says its own scale, without "in". A heading of counts
        # over the row (heads_counts) has already been read for both.
        return ((bool(meaning.get("counted")) or any(names_count for names_count, _ in labels))
                and not any(names_scale for _, names_scale in labels))

    def _in_cents(self, row: list[dict[str, Any]]) -> bool:
        """Whether every figure beside a row's label is given to the cent and under a thousand, and there is one."""
        figures = [clean_cell(cell["text"], "", self.number_locale) for c, cell in enumerate(row) if c and cell["origin"] and cell["text"]]
        figures = [parsed for parsed in figures if parsed["value_type"] == "number"]
        return bool(figures) and all(_in_cents(parsed) for parsed in figures)

    def _beside_a_per_share_column(self) -> set[int]:
        """
        The columns that sit under a heading that says "per share" but are not themselves amounts per share: beside
        them, under the same heading, is a column whose own name says it.

        Visa sets "Basic Earnings Per Share" over three columns, "Income Allocation (A)", "Weighted-Average Shares
        Outstanding (B)" and "Earnings per Share = (A)/(B)". A column's label is every heading above it joined, so
        all three said "per share", and the income and the shares were left as printed: 4,966 for $4,966 million.
        The heading names what the three work out together, and the third column is the one that is it.

        Where no column under the heading says so itself, the heading is all there is and speaks for each of them:
        Morgan Stanley's "Weighted Average Award Date Fair Value" over "Unvested" and "Vested". A cell as wide as
        the heading or wider is not one column's own name: the years, or a caption across the table.
        """
        made = (self.header_rows, len(self.caption_rows))
        if getattr(self, "_beside_made", None) == made:
            return self._beside
        self.column_labels                      # the header's labels are kept as self._labels
        beside: set[int] = set()
        width = len(self.matrix[0]) if self.matrix else 0

        def says(text: str) -> bool:
            return is_per_share_label(without_exception_fragments(_strip_footnote_marks(text)))

        for r, row in enumerate(self.matrix[: self.header_rows]):
            if r in self.caption_rows:
                continue
            for first, heading in enumerate(row):
                span = heading.get("colspan", 1)
                if not heading["origin"] or span < 2 or not heading["text"] or not says(heading["text"]):
                    continue
                own: dict[int, str] = {}
                for c in range(first, min(width, first + span)):
                    below = [self.matrix[under][c] for under in range(r + 1, self.header_rows) if under not in self.caption_rows]
                    own[c] = " ".join(cell["text"] for cell in below if cell["text"] and cell.get("colspan", 1) < span)
                if any(says(name) for name in own.values()):
                    beside.update(c for c, name in own.items() if name.strip() and not says(name))
        self._beside, self._beside_made = beside, made
        return beside

    def _input_columns(self) -> set[int]:
        """
        The columns of a table of fair value inputs that hold a statistic of an input: its range, its weighted average,
        its low or its high. The table must name the inputs (VALUATION_INPUTS_RE) in a column or in the sentence before
        it, and have a column for the fair value or the amount. The statistic is read from a column's own words: a
        heading set over every column, Capital One's "Quantitative Information about Level 3 Fair Value Measurements",
        is the table's subject and not the column's.
        """
        made = (self.header_rows, len(self.caption_rows))
        if getattr(self, "_inputs_made", None) == made:
            return self._inputs
        labels = self.column_labels
        inputs: set[int] = set()
        named = [*labels[1:], self.title, self.preceding_text[-300:]]
        if any(VALUATION_INPUTS_RE.search(text) for text in named) and any(FAIR_VALUE_COLUMN_RE.search(label) for label in labels[1:]):
            width = len(labels)
            parts: list[list[str]] = [[] for _ in range(width)]
            for r, row in enumerate(self.matrix[: self.header_rows]):
                if r in self.caption_rows:
                    continue
                for c in range(1, width):
                    text = row[c]["text"]
                    if text and text != self.title and text not in parts[c]:
                        parts[c].append(text)
            data = [c for c in range(1, width) if parts[c] and labels[c] != labels[0]]
            shared = set.intersection(*(set(parts[c]) for c in data)) if len(data) > 1 else set()
            for c in data:
                own = _strip_footnote_marks(" ".join(text for text in parts[c] if text not in shared))
                if INPUT_STATISTIC_RE.search(own) and not NAMES_AN_AMOUNT_RE.search(own):
                    inputs.add(c)
        self._inputs, self._inputs_made = inputs, made
        return inputs
