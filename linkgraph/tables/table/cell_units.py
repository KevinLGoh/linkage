"""The currency and scale of one cell."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from .._units import PREFIXED_SYMBOL_CURRENCY, SCALE_WORDS, symbol_compatible
from .._cell_text import _strip_footnote_marks, _tidy
from .._column_rules import POINTS_FLAGS, ROW_SCALE_RE


class _CellUnits:
    def _excepted_count(self, meaning: dict[str, Any], cls: dict[str, Any]) -> bool:
        """Whether a plain figure is a count the caption's scale leaves out (excepted_counts), by its row's label or
        its column's own headings."""
        if not self.excepted_counts or cls["symbol"] or cls["share_cell"] or cls["per_share_col"] or cls["column"].dollar:
            return False
        if meaning["per_share"] or cls["years_col"] or cls["ratio_row"] or cls["input_cell"]:
            return False
        texts = (_strip_footnote_marks(meaning["row_label"]), cls["column"].words)
        return any(pattern.search(text) for pattern in self.excepted_counts for text in texts)

    # What the reader may have said of a figure's unit that its tag then replaces.
    _UNIT_FLAGS = frozenset({"currency_unresolved", "unit_from_table_title", "currency_from_column_label", "unit_from_column_label", "unit_from_row_label",
                             "share_count", "shares_excepted_from_scale", "monetary_scale_not_applied_to_shares",
                             "shares_scale_from_local_heading", "shares_scale_from_row_label", "ratio_from_row_label",
                             "ratio_from_times_mark"})

    def _unit_from_tag(self, cell: dict[str, Any], parsed: dict[str, Any], symbol: str, currency_source: str,
                       cell_kind: str) -> tuple[str, str, str]:
        """
        The unit of a figure the filer tagged, where the reader's differs: (currency symbol, where the currency was
        learned, the cell's kind). The unit and the flags are written into `parsed`.

        A table says "$" and seldom which dollar. The reader will not guess, and is told the filing's currency only
        when the filing has one: 24 of the corpus's 52 tagged filings report in two or more, so every table of Duke
        Energy's, MetLife's and Shell's had no currency, 60,777 figures in all. And a table's currency is not every
        figure's: 354 counts of shares and 203 volumes and exchange rates were given the table's dollars. The tag's
        unit is each figure's own, defined in the filing (unit_definitions): its currency, or that it is a count of
        shares, an amount per share, or neither money nor shares.

        Where the reader already says what the tag says, nothing changes. An exhibit's units are defined in the
        main document, so its figures are left to the reader.
        """
        tag = cell.get("ix")
        if not tag or not tag.get("kind") or parsed["value_type"] != "number":
            return symbol, currency_source, cell_kind
        kind, currency = tag["kind"], tag.get("currency", "")
        printed = parsed["currency_symbol"]            # the cell's own, which is what the filing shows whatever the unit
        said = parsed["unit"]
        is_currency = len(said) == 3 and said.isupper()
        if kind in ("money", "per_share"):
            wanted_kind = "per_share_value" if kind == "per_share" else ("" if cell_kind in ("share_count", "per_share_value") else cell_kind)
            if said == currency and cell_kind == wanted_kind:
                return symbol, currency_source, cell_kind
            if symbol and not symbol_compatible(symbol, currency):
                symbol = printed if printed and symbol_compatible(printed, currency) else ""
            unit, cell_kind = currency, wanted_kind
            if said != currency:
                currency_source = "inline_xbrl"         # where the reader had the currency, how it learned it stands
        elif kind == "shares":
            if said == "shares" and not symbol:
                return symbol, currency_source, cell_kind
            unit, symbol, currency_source = "shares", "", ""
            cell_kind = cell_kind if cell_kind == "share_count" else "share_count"
        else:
            if not is_currency and (not symbol or symbol == printed):
                return symbol, currency_source, cell_kind     # the reader gave it no currency either
            unit, symbol, currency_source = ("" if is_currency else said), printed, ""
        parsed["unit"] = unit
        dropped = self._UNIT_FLAGS | ({"symbol_from_table_title"} if not symbol or symbol == printed else set())
        if kind == "shares":
            dropped = dropped - {"share_count"}
        parsed["flags"] = [flag for flag in parsed["flags"] if flag not in dropped] + ["unit_from_inline_xbrl"]
        if kind == "shares" and "share_count" not in parsed["flags"]:
            parsed["flags"].insert(-1, "share_count")
        return symbol, currency_source, cell_kind

    def _cell_currency(self, parsed: dict[str, Any], cls: dict[str, Any]) -> tuple[str, str]:
        """
        The currency of a cell: its symbol, and where its unit was learned
        from. The cell's own column outranks the table as a whole. The unit
        and the flags that say how it was found are written into `parsed`.
        """
        symbol, share_cell = cls["symbol"], cls["share_cell"]
        # years, times, an input or points: not money
        own_unit = (cls["years_col"] or cls["ratio_row"] or cls["input_cell"]
                    or any(flag in parsed["flags"] for flag in POINTS_FLAGS))
        currency_source = ""
        # A currency stated in the cell's own column label ("(in NT$
        # millions)", an "NT$" / "US$" header cell) is resolved per
        # column and outranks anything said about the table as a
        # whole; a table whose columns name two currencies resolves
        # each on its own and never takes one currency for both
        # (v2.20, D26). Only the prefixed, unambiguous symbols do
        # this; a bare "$" in a column label still decides nothing.
        col_symbol = cls["column"].prefixed_symbol
        if (parsed["value_type"] == "number" and not share_cell and not own_unit
                and col_symbol and not parsed["unit"]
                and (not symbol or symbol == "$" or symbol == col_symbol)):
            symbol = col_symbol
            parsed["unit"] = PREFIXED_SYMBOL_CURRENCY[col_symbol]
            currency_source = "column_label"
            parsed["flags"].append("currency_from_column_label")
        # A currency the cell's own column label names by code or by
        # word, "Year ended March 31, 2025 RMB (in millions)", outranks
        # table-wide evidence (v2.22, D41): Alibaba's 1,619 RMB-column
        # cells carried no unit, 565 of them a US$ symbol inherited
        # from the table title. D26 generalised from the prefixed
        # symbols to the vocabulary the table-level path already had.
        # Exactly one named currency; share counts are untouched.
        col_named = set(cls["column"].named) if parsed["value_type"] == "number" and not share_cell and not own_unit else set()
        # Bound: when the table's own caption states a money unit by
        # symbol ("in € m.") that the column's currency word does not
        # match, the column names a denomination, not the unit:
        # Deutsche Bank's funding breakdown "in EUR / in USD / in GBP"
        # under "in € m." is euros throughout (row 4, found by the
        # candidate diagnostic), and the table-wide unit stands.
        table_money_symbol = self.scales[0][0] if self.scales and self.scales[0][0] not in ("value", "shares", "units") else ""
        if (len(col_named) == 1 and not parsed["unit"] and self.table_currency != next(iter(col_named))
                and not (table_money_symbol and not symbol_compatible(table_money_symbol, next(iter(col_named))))):
            # where the table-wide path already resolves the same
            # currency, it keeps its provenance (rows 1-15 unchanged)
            named = next(iter(col_named))
            if not symbol or symbol_compatible(symbol, named):
                parsed["unit"] = named
                currency_source = "column_label"
                parsed["flags"].append("currency_from_column_label")
        if parsed["value_type"] == "number" and not share_cell and not own_unit:
            if not symbol and self.currency_symbol and (not parsed["unit"] or symbol_compatible(self.currency_symbol, parsed["unit"])):
                symbol = self.currency_symbol
                parsed["flags"].append("symbol_from_table_title")
            if not parsed["unit"] and self.table_currency:
                parsed["unit"] = self.table_currency
                currency_source = self.currency_source
                parsed["flags"].append("unit_from_table_title")
            elif not parsed["unit"] and symbol:
                # Magnitude is known, currency is not. Saying so beats
                # guessing USD and beats dropping the symbol.
                parsed["flags"].append("currency_unresolved")
        return symbol, currency_source

    def _cell_scale(self, parsed: dict[str, Any], meaning: dict[str, Any], cls: dict[str, Any]) -> tuple[Any, str, Any]:
        """
        A cell's value with the table's scale applied, or the reason it was
        not: (normalised value, normalization_status, the scale used for a
        share count). The flags that say why are written into `parsed`.
        """
        scales = cls["scales"]
        scale = scales[0][1] if len(scales) == 1 else None
        # Several table-wide scales, or a scale in a label that names one
        # column or row: nothing is multiplied, because which cells it reaches
        # is not known. Only a cell set under a column's own name says that.
        ambiguous = len(scales) > 1 or bool(self.column_scoped_scales)
        years_col, per_share_col, share_cell = cls["years_col"], cls["per_share_col"], cls["share_cell"]
        share_scale_local, row_share_scale = meaning["share_scale_local"], meaning["row_share_scale"]

        value = parsed["display_value"]
        normalized: Any = ""
        scale_used: Any = ""
        if value is None:
            status = "not_applicable"
        elif parsed["value_type"] == "period":
            normalized, status = value, "not_applicable"
        elif parsed["value_type"] == "percent":
            normalized, status = value / Decimal(100), "not_applicable"
        elif meaning["ambiguous_section"]:
            # The displayed figure is reported; the normalised one is
            # withheld because applying or withholding the scale would
            # be a coin flip. An agent sees the layout it does not
            # understand instead of a confident wrong number.
            status = "ambiguous_section_unit"
            parsed["flags"].append("section_child_unrecognized")
        elif years_col or cls["ratio_row"]:
            normalized, status = value, "not_applicable"
        elif meaning["per_share"] or per_share_col:
            normalized, status = value, "not_applicable"
            if meaning["from_section"]:
                parsed["flags"].append("per_share_from_section")
            if meaning["from_block"]:
                parsed["flags"].append("per_share_from_block")
            if cls["per_share_cell"]:
                parsed["flags"].append("per_share_from_cents")
            elif per_share_col:
                parsed["flags"].append("per_share_from_column")
        elif cls["input_cell"]:
            # Its unit is the input's, which a row names in words if at all: a price, a rate, a spread, a multiple.
            # Wells Fargo prints "2.1 - 6.4 %" with the sign at the high end only, and tags the low end 0.021.
            status = "scale_unresolved"
            parsed["flags"].append("valuation_input")
        elif any(flag in parsed["flags"] for flag in POINTS_FLAGS):
            # Points of a rate are in no unit the table states: Citigroup's 7 basis points of net interest margin
            # were $7 million under "In millions of dollars".
            status = "scale_unresolved"
        elif share_cell:
            parsed["unit"] = "shares"
            parsed["flags"].append("share_count")
            # Several declared scales still fail closed (v2.10 D2
            # policy): a shares scale beside a money scale is not
            # attributed row by row here.
            # The scale's subject names its unit class: "$ in
            # thousands" and "in € m." scale money, not share counts;
            # a generic "(In millions)" scales everything it does not
            # except. "except for shares" excepts them explicitly.
            money_scale = bool(scales) and scales[0][0] not in ("value", "shares", "units")
            # Money scales set under other columns' names say of shares what a money caption does: Chevron's
            # "(Billions of dollars)" under the dollar value of its buyback leaves the shares bought as printed.
            money_columns = (not scales and bool(self.column_scales)
                             and all(subject not in ("value", "shares", "units") for own in self.column_scales.values() for subject, _ in own))
            if share_scale_local or row_share_scale:
                local = share_scale_local or row_share_scale
                normalized, status, scale_used = _tidy(value * Decimal(local)), "applied", local
                parsed["flags"].append("shares_scale_from_local_heading" if share_scale_local else "shares_scale_from_row_label")
            elif ambiguous:
                status = "ambiguous"
            elif cls["shares_table"] and scale:
                normalized, status, scale_used = _tidy(value * Decimal(scale)), "applied", scale
            elif "shares" in self.scale_exceptions or (scale and money_scale) or money_columns:
                normalized, status, scale_used = value, "applied", 1
                parsed["flags"].append("shares_excepted_from_scale" if "shares" in self.scale_exceptions
                                       else "monetary_scale_not_applied_to_shares")
            elif scale:
                normalized, status, scale_used = _tidy(value * Decimal(scale)), "applied", scale
            else:
                status = "scale_unresolved"
        elif ambiguous:
            status = "ambiguous"
        elif cls["count_cell"] and scale and scales[0][0] not in ("value", "shares", "units"):
            # A count under "($ in millions)": the caption scales money, as it does not scale shares. Travelers' 21,090
            # reported claims were 21,090,000,000. A generic "(In millions)" still reaches it.
            normalized, status, scale_used = value, "applied", 1
            parsed["flags"].append("monetary_scale_not_applied_to_count")
        elif scale and self._excepted_count(meaning, cls):
            # The caption names the count its scale leaves out: MetLife's 57,601 "Asbestos personal injury claims at
            # year end", under "(In millions, except number of claims)", were 57,601,000,000.
            normalized, status, scale_used = value, "applied", 1
            parsed["flags"].append("count_excepted_from_scale")
        elif cls["ratio_unknown"]:
            # A ratio by its section, in a unit nothing in the section gives (_ratio_section_cells): withheld as a ratio,
            # neither money nor a guessed percentage.
            status = "scale_unresolved"
            parsed["unit"] = "ratio"
            parsed["flags"].append("ratio_unit_unresolved")
        elif ROW_SCALE_RE.search(meaning["row_label"]):
            # The row states its own scale, which is the one it is in whatever the table's is. This is reached only
            # where the table's own scale is certain or there is none. A label such as "Risk-weighted assets (in
            # billions)" otherwise leaves the whole table uncertain, as it did, and that is kept: letting the table's
            # scale through for the other rows gave Bank of America's capital ratios, printed with no sign, as
            # millions of dollars. With no scale at all the row's is the only one: ExxonMobil's "Net income (loss)
            # attributable to ExxonMobil (millions of dollars)" in its note on earnings per share.
            own = SCALE_WORDS[ROW_SCALE_RE.search(meaning["row_label"]).group(1).lower()]
            normalized, status = _tidy(value * Decimal(own)), "applied"
            if own != scale:
                parsed["flags"].append("scale_from_row_label")
                meaning["row_scale"] = own
        elif scale and (meaning.get("ratio_by_heading") or any(pattern.search(_strip_footnote_marks(meaning["row_label"]))
                                                               for pattern in self.excepted_rows)):
            # The caption says its scale does not reach this row, by its label or its heading (_ratio_rows_by_heading),
            # and does not say what the row is in. Nothing is multiplied: a ratio as that many millions of dollars is
            # worse than a ratio with no value.
            status = "scale_unresolved"
            parsed["flags"].append("excepted_from_scale")
            # A row under a heading of ratios is a ratio whose unit is not given. A label that only contains the word is not
            # enough: MetLife's "Add: Incremental debt to be at or below target leverage ratios | 437" is $437 million.
            if meaning.get("ratio_by_heading") == "ratio":
                parsed["unit"] = "ratio"
                parsed["flags"].append("ratio_unit_unresolved")
        elif scale and cls["beyond_caption"]:
            # The caption is set over other columns, and this one shows it is in another unit (_beyond_caption) without
            # always saying which.
            status = "scale_unresolved"
            parsed["flags"].append("beyond_caption")
        elif scale:
            normalized, status = _tidy(value * Decimal(scale)), "applied"
        else:
            # No scale established anywhere. v2.10 called this
            # "no_scale, display is absolute", which is an assertion
            # about the filing that nothing supported (v2.11, D3).
            status = "scale_unresolved"
        return normalized, status, scale_used
