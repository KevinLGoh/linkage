"""The cell facts that a table gives as its output."""

from __future__ import annotations

import re
from typing import Any

from ...core import status as status_module
from ...core import evidence_ids as _ev
from .._units import SCALE_WORDS
from .._cell_text import (
    _as_note_reference, _split_closing, _strip_footnote_marks, _tagged_percentage, clean_cell, is_bare_year,
)
from .._row_labels import (
    CATEGORY_HEADING_RE, LOCAL_SHARE_ROW_RE, MILLION_SHARES_ROW_RE, RATE_IN_HEADING_RE, SECTION_CHILD_RE,
    SECTION_LABEL_RE, SHARE_SCALE_HEADING_RE, row_kind,
)
from .._column_rules import (
    BARE_ROW_SCALE_RE, BASIS_POINTS_CELL_RE, PERCENT_ROW_RE, PERCENT_UNIT_ROW_RE, STRUCTURAL_YEAR_LABEL_RE,
    column_label, heads_counts,
)


class _SectionState:
    """Where a walk down a table's rows stands: the heading the rows are under and what it says about them, and whether
    a local shares section is open. Table.cell_facts moves it on a row at a time."""

    __slots__ = ("label", "kind", "confirmed", "persistent", "share_scale", "counted")

    def __init__(self) -> None:
        self.share_scale = 0        # a local "Number of shares in million" section (D34)
        self.counted = ""           # a heading of counts of things, "Unit counts", over the rows that are its counts
        self.close()

    def close(self) -> None:
        """No section is open. A local shares section, which outlives a nested subheading, is left as it is, and so is
        a heading of counts, whose rows are each unrecognised and would otherwise close it."""
        self.label = ""
        self.kind = ""
        self.confirmed = False      # has a recognised child been seen yet?
        self.persistent = False     # an explicit category heading (D29)


class _Facts:
    # -- outputs --------------------------------------------------------

    def cell_facts(self) -> list[dict[str, Any]]:
        """
        One record per non-empty cell, with value semantics preserved.

        normalization_status explains what happened to the scale:
          applied                 one unambiguous scale, multiplied
          ambiguous               several scales declared, nothing multiplied
          ambiguous_section_unit  an unrecognised row inside an open section,
                                  where applying the scale and withholding it
                                  are equally defensible
          not_applicable          percentages, per-share rows, unparsed cells
          scale_unresolved        no scale established; normalised value withheld

        The work is done a row at a time and then a cell at a time, in this
        order: what the row is (_row_meaning), what each cell says
        (_row_cells), what kind of value that is (_cell_class), its currency
        (_cell_currency), and its scale (_cell_scale).
        """
        labels = self.column_labels
        local_labels = self._local_header_blocks()
        base = self._fact_base()

        facts: list[dict[str, Any]] = []
        state = _SectionState()
        self._share_scale_rows: set[int] = set()
        block_rows = self._per_share_block_rows()
        ratio_rows = self._ratio_rows_by_heading()
        named_percent_cells = self._percent_cells_by_name()
        for r, columns in self._percent_cells_by_assumptions().items():
            named_percent_cells[r] = named_percent_cells.get(r, frozenset()) | columns
        sections = self._ratio_section_cells()
        for r, kinds in sections.items():
            named_percent_cells[r] = named_percent_cells.get(r, frozenset()) | {c for c, kind in kinds.items() if kind == "percent"}
        percent_change_cells, withheld_change_cells = self._percent_change_cells()
        for r, row in enumerate(self.body_rows):
            if r in local_labels:
                # A later header block inside the same table replaces the
                # column labels from here on (v2.20, D27).
                labels = local_labels[r]
            if r in self.local_header_rows:
                # the block's own rows are headers, not facts (v2.20, D28)
                state.counted = ""
                if r in self.period_block_rows:
                    # Whatever section was open belongs to the block above. The row of periods ended it before, as
                    # a row of figures under no known heading.
                    state.close()
                    state.share_scale = 0
                continue
            meaning = self._row_meaning(r, row, state, block_rows)
            if meaning is None:
                continue
            meaning["ratio_by_heading"] = ratio_rows.get(r, "")
            meaning["section"] = sections.get(r, {})
            for c, parsed in self._row_cells(row, meaning["row_label"], labels, meaning["ratio_by_heading"] == "percent",
                                             named_percent_cells.get(r, frozenset()) | percent_change_cells.get(r, frozenset()),
                                             withheld_change_cells.get(r, {})):
                facts.append(self._cell_fact(base, meaning, r, c, row, parsed, labels))
                # v2.32, Stage 1b: the additive status is a function of three
                # fields of the record just built, so it is derived from that
                # record rather than from the working variables.
                facts[-1]["status"] = status_module.html_status(facts[-1])
                # Stage 3: positional identity of the cell in this document.
                facts[-1]["evidence_id"] = _ev.evidence_id("html_cell_v1", _ev.html_identity(facts[-1]))
        return facts

    def _fact_base(self) -> dict[str, Any]:
        """The fields every record of this table carries: which table, and which document it was read from."""
        base = {
            "table_id": self.table_id,
            "table_title": self.title,
            "scale_source": self.scale_source,
            "source_document": self.source.get("source_document", ""),
            "source_url": self.source.get("source_url", ""),
            "source_sha256": self.source.get("source_sha256", ""),
            "extraction_route": self.source.get("extraction_route", "html_table"),
            "source_type": self.source.get("source_type", "html_numeric_parse"),
            "confidence": self.source.get("confidence", "medium"),
        }
        for key in ("cik", "company_name", "ticker", "form", "accession",
                    "filing_date", "report_date"):
            base[key] = self.source.get(key, "")
        return base

    def _row_meaning(self, r: int, row: list[dict[str, Any]], state: "_SectionState",
                     block_rows: set[int]) -> dict[str, Any] | None:
        """
        What row `r` is, given the headings above it: its section, its kind
        and the share scale that applies to it. `state` is the walk down the
        rows so far, and is moved on by this row. None for a row that is only
        the heading of a local shares section, which has no cells to report.
        """
        row_label = row[0]["text"] if row else ""
        # A heading of counts is not a section above: its rows are unrecognised, each of which closes one. It ends at
        # any other row without figures, a blank one included, so that it reaches only the block printed under it.
        if not self._row_has_values(row):
            state.counted = row_label if row_label and not self._row_has_data(row) and heads_counts(row_label) else ""
        # D34 (v2.21): a whole heading "Number of shares in million(s)"
        # opens a local shares section, scaled by a million, that the
        # table's money scale does not touch. Deutsche Bank's EPS note
        # prints it between the numerator block and the denominator
        # block; the section outlives the nested "Effect of dilutive
        # securities:" subheading and ends at a per-share row, at an
        # unrecognised row with values, or at the table's end.
        if row_label and not self._row_has_values(row) and not self._row_has_data(row) \
                and SHARE_SCALE_HEADING_RE.match(_strip_footnote_marks(row_label)):
            state.share_scale = 1_000_000
            state.close()
            return None
        if state.share_scale:
            self._share_scale_rows.add(r)

        # A label with no values beside it is a heading, not data, and it
        # states the unit for the rows below it. Without this, the "Basic"
        # and "Diluted" rows under "Earnings per share:" look like plain
        # numbers and get multiplied by the table's millions scale.
        # A heading has nothing beside it at all. A row whose cells are
        # dashes ("Add: Effect of dilutive securities | — | —") is a data
        # row with nothing to report, not a heading; once D18 made its
        # label a recognised kind, v2.17's first candidate promoted it to
        # a section and stamped every row beneath it (D20).
        if row_label and not self._row_has_values(row) and not self._row_has_data(row):
            heading_kind = row_kind(row_label)
            if heading_kind == "per_share_value" and RATE_IN_HEADING_RE.search(_strip_footnote_marks(row_label)):
                heading_kind = ""                        # the heading gives the rate, so its rows are the totals
            if SECTION_LABEL_RE.search(row_label) or heading_kind:
                state.label, state.kind = row_label, heading_kind
                state.confirmed = False
                state.persistent = bool(CATEGORY_HEADING_RE.match(_strip_footnote_marks(row_label)))
            else:
                state.close()

        # The row speaks for itself where it can. Where it cannot, the
        # section supplies the meaning, but only to labels that plausibly
        # belong to it. Inheriting by default let "Earnings per share:"
        # claim every row after it, so a Revenue line further down came out
        # unscaled at 100 instead of 100,000,000.
        #
        # A section ends at the first numeric row that is not one of its
        # children. Whether that row is trustworthy depends on whether the
        # section was ever understood:
        #
        #   heading -> Basic -> Revenue      Basic confirms the section had
        #                                    recognised members, so Revenue
        #                                    is an ordinary continuation
        #   heading -> Per ADS, basic        nothing confirmed it, so this
        #                                    row may well be a child written
        #                                    in wording the vocabulary does
        #                                    not know
        #
        # The second case fails closed. Applying the scale and withholding
        # it differ by six orders of magnitude, and the parser has just
        # read "Earnings per share:" immediately above, so it has real
        # reason to doubt itself. The section ends either way.
        row_section = state.label
        own_kind = self._effective_row_kind(row)
        if state.share_scale and not own_kind and LOCAL_SHARE_ROW_RE.match(_strip_footnote_marks(row_label)):
            own_kind = "share_count"
        if state.share_scale and self._row_has_values(row) and own_kind != "share_count":
            state.share_scale = 0
        # Walmart's "Unit counts" ends its table, but a block of counts can be followed by money with no heading
        # between, as Coca-Cola's shares outstanding are by "Common Stock". A row of another kind, or one that prints
        # a currency, a decimal or a percent, is not a count, and the counts have ended.
        if state.counted and self._row_has_values(row) and (own_kind or r in block_rows or not self._whole_figures(row)):
            state.counted = ""
        counted = state.counted if self._row_has_values(row) else ""
        if counted and re.match(r"\s*total\b", row_label, re.IGNORECASE):
            # The total closes the block: Walmart prints "Retail square feet at period end", in millions, straight
            # under its count of units in its segment tables.
            state.counted = ""
        bare_scale = BARE_ROW_SCALE_RE.search(_strip_footnote_marks(row_label))
        row_share_scale = (1_000_000 if MILLION_SHARES_ROW_RE.search(_strip_footnote_marks(row_label))
                           else SCALE_WORDS[bare_scale.group(1).lower()] if bare_scale else 0)
        ambiguous_section = False
        if own_kind:
            kind = own_kind
            # A section states the meaning of its own rows, not of
            # everything after it. It takes the kind of its first
            # recognised row ("Denominator:" becomes a share-count
            # section at "Weighted-average basic shares"), keeps rows of
            # that kind, and ends at a recognised row of another kind:
            # "Basic earnings per share" is not part of "Denominator:"
            # (v2.17, D20).
            if state.label and not state.kind:
                state.kind = own_kind
            elif state.label and own_kind != state.kind:
                row_section = ""
                # A whole heading for data per share also holds the share count its amounts are computed on.
                # Sherwin-Williams' "Per Share Information" begins with "Average shares outstanding - diluted
                # (thousands)", and the book value of 40.07 below it was taken as money.
                if not (state.persistent and own_kind == "share_count"):
                    state.close()
        elif r in block_rows:
            # An unrecognised row inside a per-share reconciliation
            # block (v2.19, D24): see _per_share_block_rows.
            kind = "per_share_value"
        elif state.kind and SECTION_CHILD_RE.search(row_label):
            kind = state.kind
            state.confirmed = True
        elif state.kind == "per_share_value" and self._in_cents(row):
            # Under a heading for amounts per share, a row whose figures are all given to the cent is one of them:
            # Citigroup's "Net income | 7.11 | 6.03" under "Basic earnings per share" was $7,110,000.
            kind = "per_share_value"
            state.confirmed = True
        else:
            kind = ""
            if self._row_has_values(row):
                if state.kind and not state.confirmed:
                    kind, ambiguous_section = "unknown", True
                else:
                    row_section = ""
                if not (state.persistent and ambiguous_section):
                    # D20: an unrecognised row ends the section. D29: an
                    # explicit "Per Share Data" heading outlives it; the
                    # row itself still fails closed above.
                    state.close()

        per_share = kind == "per_share_value"
        from_block = per_share and r in block_rows
        from_section = per_share and not own_kind and not from_block
        return {"row_label": row_label, "row_section": row_section or counted, "counted": counted, "kind": kind,
                "ambiguous_section": ambiguous_section, "per_share": per_share, "from_block": from_block, "from_section": from_section,
                "share_scale_local": state.share_scale, "row_share_scale": row_share_scale}

    def _row_cells(self, row: list[dict[str, Any]], row_label: str, labels: list[str], percent_by_heading: bool = False,
                   signed_by_block: frozenset[int] = frozenset(), withheld_changes: dict[int, str] | None = None):
        """
        Each cell of a row that has something to report, as (column, what
        the cell says): its text parsed, a negative split over two cells put
        back together, and a note reference, a year or a percentage told
        apart from an amount, or from a figure in basis points (POINTS_FLAGS).
        """
        consumed: set[int] = set()
        signed_by_row = self._percent_cells_by_row(row, row_label, labels)
        for c, cell in enumerate(row):
            if c == 0 or not cell["text"] or not cell["origin"] or c in consumed:
                continue
            text = cell["text"]
            split_flag = ""
            # A negative is often typeset as two cells, "(623" and ")". The
            # opening cell alone is text to clean_cell and the value was
            # lost without a trace (v2.11, D5).
            closing, last = _split_closing(row, c, self.number_locale)
            if closing:
                text, split_flag = text + closing.replace("%)", ")%"), "paren_split"
                consumed.add(last)
            parsed = clean_cell(text, cell.get("footnote", ""), self.number_locale)
            if split_flag:
                parsed["flags"].append(split_flag)
            if parsed["value_type"] == "empty":
                continue
            if c in self.note_columns and parsed["value_type"] != "empty" and "dash_or_empty" not in parsed["flags"]:
                # A cell under a column headed "Note"/"Notes" is a
                # cross-reference, never the row's amount (v2.21, D35):
                # Deutsche Bank's "Provision for credit losses | 19" was
                # €19,000,000. Kept as text with the raw reference.
                parsed = _as_note_reference(parsed)
            if (parsed["value_type"] == "number" and not parsed["currency_symbol"]
                    and is_bare_year(text)
                    and (column_label(labels[c] if c < len(labels) else "").structural_year
                         or STRUCTURAL_YEAR_LABEL_RE.match(_strip_footnote_marks(row_label)))):
                parsed["value_type"] = "period"          # v2.14, D11
                parsed["flags"].append("year_token")

            # Filings routinely put the digit and its "%" in adjacent
            # cells: <td>6</td><td>%</td>. Detecting percentages only
            # inside a cell body then leaves the digit looking like an
            # ordinary number, and it inherits the table's scale: a 6%
            # change was reported as 6,000,000 with
            # normalization_status=applied. Confidently wrong, and not even
            # flagged as ambiguous.
            if parsed["value_type"] == "number":
                source_of_percent = self._percent_marker(row, c, labels)
                # The cell's own currency symbol outranks a word in its column's label: "$ (13,582)" is money, and
                # under a label with "percentage" in it was reported as -135.82 percent. The symbol may be printed
                # in the cell or in a cell of its own just before it.
                if source_of_percent == "percent_from_column_label" and (parsed["currency_symbol"] or self._carrier(row, c)):
                    source_of_percent = ""
                # The filer's own tag says so: a ratio shown in hundredths is a percentage. Southern prints its plan
                # assets as "30 | 12 | 9" under "(in millions)", with no sign anywhere, and tags each as 0.30.
                if not source_of_percent and _tagged_percentage(cell):
                    source_of_percent = "percent_from_inline_xbrl"
                # The row's own label says so where neither the column nor the cell does: "Allowance for loan losses
                # as a percentage of total loans | 0.99 | % | 1.03 | 1.15", with the sign beside the first figure or
                # beside none. A figure with a currency symbol is money whatever the label says.
                if not source_of_percent and any(pattern.search(_strip_footnote_marks(row_label))
                                                 for pattern in (PERCENT_ROW_RE, PERCENT_UNIT_ROW_RE)) \
                        and not (parsed["currency_symbol"] or self._carrier(row, c)):
                    source_of_percent = "percent_from_row_label"
                if not source_of_percent and percent_by_heading:
                    source_of_percent = "percent_from_heading"
                if not source_of_percent and c in signed_by_row:
                    source_of_percent = "percent_from_row_first_figure"
                if not source_of_percent and (c in self._rate_columns() or c in signed_by_block):
                    source_of_percent = "percent_from_first_figure"
                if source_of_percent:
                    parsed["value_type"] = "percent"
                    parsed["unit"] = "percent"
                    parsed["flags"].append(source_of_percent)
                elif BASIS_POINTS_CELL_RE.fullmatch(self._next_text(row, c)):
                    parsed["flags"].append("basis_points_from_adjacent_cell")
                elif (column_label(labels[c] if c < len(labels) else "").basis_points
                      and not (parsed["currency_symbol"] or self._carrier(row, c))):
                    parsed["flags"].append("basis_points_from_column_label")
                elif withheld_changes and c in withheld_changes:
                    parsed["flags"].append(withheld_changes[c])
            # After the percent tests: American Tower prints a change shifted out from under its label, "68.4 | 74.1 |
            # (8) | %", and the "%" beside it makes it a figure.
            if parsed["value_type"] == "number" and self._is_note_mark(row, c, labels):
                parsed = _as_note_reference(parsed)
            yield c, parsed
