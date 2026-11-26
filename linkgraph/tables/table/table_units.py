"""The number locale, scale and currency of a whole table."""

from __future__ import annotations

import re

from .._units import (
    ABBREV_SCALE_RE, CAPTION_CELL_RE, CURRENCY_CODE_RE, CURRENCY_SYMBOL_RE, CURRENCY_WORD_RES, PERIOD_CAPTION_RE,
    REVERSE_SCALE_RE, SCALE_RE, SCALE_WORDS, SYMBOL_SCALE_CELL_RE, THOUSANDS_000S_RE, UNAMBIGUOUS_SYMBOLS,
    _caption_safe, detect_scale, symbol_compatible,
)
from .._cell_text import YEAR_TOKEN_RE, clean_cell, locale_evidence
from .._column_rules import (
    SHARES_TABLE_CAPTION_RE, excepted_counts, excepted_rows, excepts_what_is_noted, per_share_excepted,
    scale_exceptions,
)


class _TableUnits:
    def _resolve_locale(self) -> None:
        """
        Infer the number format from the table as a whole.

        A locale is a property of a document, not of a cell, and one cell
        rarely carries enough evidence. Reading "1,23" in isolation is a coin
        flip; reading it in a table that elsewhere contains "1.234,56" is not.
        Evidence is collected across every body cell, and a table containing
        both conventions is left undecided rather than forced.

        A table with no evidence at all falls back to the dot-decimal
        convention, recorded as such rather than assumed silently. That is what
        the overwhelming majority of EDGAR filings use, and the alternative is
        refusing every "1,234" in an ordinary US filing.
        """
        votes = {"comma_decimal": 0, "dot_decimal": 0}
        for row in self.body_rows:
            for c, cell in enumerate(row):
                # Column 0 is the label column and is never read as a value
                # (cell_facts skips it), so it must not vote on how values
                # are punctuated either: a par-value caption is prose about
                # shares, not a number in the table's convention (v2.10, D1).
                if c == 0 or not cell["origin"]:
                    continue
                found = locale_evidence(cell["text"])
                if found:
                    votes[found] += 1

        if votes["comma_decimal"] and votes["dot_decimal"]:
            self.locale_source = "conflicting"
            self._warn("TABLE_LOCALE_CONFLICT")
        elif votes["comma_decimal"] or votes["dot_decimal"]:
            self.number_locale = max(votes, key=lambda k: votes[k])
            self.locale_source = "table_inference"
        else:
            self.number_locale = "dot_decimal"
            self.locale_source = "default_edgar_convention"

    def _stacked_column_scales(self) -> dict[tuple[int, int], tuple[list[tuple[str, int]], range]]:
        """
        Header cells that give one column its scale from beneath its name, by (row, column), with the scale and the
        columns the cell spans. American Tower heads a column "Total NRSF (1)" and sets "(in thousands)" in the cell
        under it, over the same columns, and "Number of Data Centers" beside it has none: as the table's caption it made
        30 data centers 30,000. Microsoft's "(In millions)" under the dollar value of its buyback made 2,921,818 shares
        purchased 2.9 trillion, and Ford's "(In thousands)" under "Shares" gave its "Aggregate intrinsic value (In
        millions)" in thousands. Empty unless a column holding figures has no such cell over it, or two such cells
        differ: where every column carries the same one, it is the table's caption, as it always was.
        """
        found = {}
        for r, row in enumerate(self.matrix[: self.header_rows]):
            if len({(cell["text"] or "").strip() for cell in row}) == 1:
                continue
            for c, cell in enumerate(row):
                text = (cell["text"] or "").strip()
                if c == 0 or not cell["origin"] or not text or not _caption_safe(text):
                    continue
                symbol = SYMBOL_SCALE_CELL_RE.match(text)
                if symbol:
                    scales = [(symbol.group(1), SCALE_WORDS[symbol.group(2).lower()])]
                elif CAPTION_CELL_RE.match(text) or REVERSE_SCALE_RE.search(text):
                    scales = detect_scale(text)
                else:
                    continue
                name = next((self.matrix[up][c] for up in range(r - 1, -1, -1) if (self.matrix[up][c]["text"] or "").strip()), None)
                # A date over the cell is a heading for the period, which names no column.
                if (name is not None and name["origin"] and name["colspan"] == cell["colspan"]
                        and not CAPTION_CELL_RE.match(name["text"].strip()) and not YEAR_TOKEN_RE.search(name["text"])):
                    found[(r, c)] = (scales, range(c, c + cell["colspan"]))
        if not found:
            return {}
        covered = {c for _, columns in found.values() for c in columns}
        with_figures = {c for row in self.body_rows for c, cell in enumerate(row)
                        if c and cell["origin"] and cell["text"]
                        and clean_cell(cell["text"], "", self.number_locale)["value_type"] == "number"}
        if with_figures <= covered and len({tuple(scales) for scales, _ in found.values()}) == 1:
            return {}
        return found

    def _grid_caption_cells(self) -> list[str]:
        """
        Cells that can carry the table's own caption: any header-row cell and
        the label column of the body. Only cells without digits qualify, so a
        data value can never be read as a caption.
        """
        cells = []
        full_width = []
        after_period = []
        stacked = self._stacked_column_scales()
        for scales, columns in stacked.values():
            self.column_scales.update(dict.fromkeys(columns, scales))
        narrow: dict[str, set[int]] = {}
        for r, row in enumerate(self.matrix[: self.header_rows]):
            texts = [(c["text"] or "").strip() for c in row]
            if len(set(texts)) == 1 and texts[0]:
                # One cell spanning the whole table is its caption, whatever
                # else the text says: "SEGMENT RESULTS - USD ($) $ in Millions".
                full_width.append(texts[0])
            else:
                cells += [cell["text"] for c, cell in enumerate(row) if cell["origin"] and (r, c) not in stacked]
                for c, cell in enumerate(row):
                    if c and cell["origin"] and texts[c] and (r, c) not in stacked:
                        narrow.setdefault(texts[c], set()).update(range(c, c + cell["colspan"]))
        wide = set(full_width) | {(row[0]["text"] or "").strip() for row in self.matrix if row and row[0]["origin"]}
        wide |= {(cell["text"] or "").strip() for row in self.body_rows for cell in row[1:] if cell["origin"]}
        self._narrow_captions = {text: columns for text, columns in narrow.items() if text not in wide}
        body_labels = [row[0]["text"] for row in self.body_rows if row and row[0]["origin"]]
        # A row's label that ends in its own scale names that row's, not the table's: Sherwin-Williams' "Sales per
        # employee (thousands of dollars)" was read as the caption of its financial summary, whose text before says
        # millions, and every amount in it came out a thousand times too small. In the label column the reversed
        # order is a caption only where it opens the cell, as Con Edison's "(Millions of Dollars)" does.
        cells += [text for text in body_labels
                  if not (REVERSE_SCALE_RE.search(text or "") and not (text or "").lstrip().startswith("("))]
        # The label column may also give the caption after its period (PERIOD_CAPTION_RE). Such a cell is the table's
        # caption and is not then also read as a scale for one column.
        for row in self.matrix:
            text = (row[0]["text"] or "").strip() if row and row[0]["origin"] else ""
            if text and not CAPTION_CELL_RE.match(text) and PERIOD_CAPTION_RE.match(text):
                after_period.append(text)
        cells = [text for text in cells if (text or "").strip() not in after_period]
        # Some filers print the caption to the right of a section label
        # ("Fiscal Year 2025 | (In millions)"), so the rest of the grid is
        # consulted after the header and label column.
        cells += [c["text"] for row in self.body_rows for c in row[1:] if c["origin"]]
        out = [t for t in full_width if _caption_safe(t)]
        for text in cells:
            text = (text or "").strip()
            if not text or not _caption_safe(text):
                continue
            if CAPTION_CELL_RE.match(text) or REVERSE_SCALE_RE.search(text):
                out.append(text)
            elif SCALE_RE.search(text) or ABBREV_SCALE_RE.search(text) or THOUSANDS_000S_RE.search(text) or REVERSE_SCALE_RE.search(text):
                # A label that carries a scale ("Number of RSUs (in
                # thousands)") scopes it to that column or row. Recorded so
                # the table fails closed rather than multiplying everything.
                self.column_scoped_scales += detect_scale(text)
        return out + after_period

    def _resolve_scale(self) -> None:
        """
        Take the scale from the table's own caption first, then the title,
        then text preceding the table.

        The caption is often inside the grid: Workiva-built filings print
        "(In millions, except per share amounts)" as the table's top-left
        cell, and v2.10 never looked there. Every number in such a table was
        then reported under a status that asserted it was already absolute
        (v2.11, D3). A scale that is not established is now unresolved and the
        normalised value is withheld; absence of evidence is not evidence of
        absoluteness.
        """
        self.column_scoped_scales: list[tuple[str, int]] = []
        self.column_scales: dict[int, list[tuple[str, int]]] = {}      # a column's own, outranking the table's
        sources = [(text, "table_grid") for text in self._grid_caption_cells()]
        sources += [(self.title, "table_title"), (self.preceding_text, "preceding_text")]
        self.scale_exceptions: set[str] = set()
        self.excepted_rows: list[re.Pattern[str]] = []
        self.excepted_counts: list[re.Pattern[str]] = []
        self.excepts_noted = False
        self.per_share_excepted = any(per_share_excepted(text) for text, _ in sources)
        for text, origin in sources:
            found = detect_scale(text)
            if found:
                self.scales, self.scale_source = found, origin
                self.scale_exceptions = scale_exceptions(text)
                self.excepted_rows = excepted_rows(text)
                self.excepts_noted = excepts_what_is_noted(text)
                self.excepted_counts = excepted_counts(text)
                # "The following table shows the changes in shares of common
                # stock ... (in thousands)": the caption names shares as what
                # the table holds and no money at all, so the generic scale
                # is a shares scale and every plain number is a count. Apple's
                # share-activity table was USD on all twelve cells (v2.17,
                # D18, table level).
                caption = SHARES_TABLE_CAPTION_RE.search(text or "")
                if found == [("value", found[0][1])] and caption:
                    # the caption sentence: from the previous sentence boundary
                    # to the scale phrase. "amounts paid to repurchase shares of
                    # common stock (in millions)" is a money table.
                    start = max((text or "").rfind(".", 0, caption.start()), (text or "").rfind(":", 0, caption.start())) + 1
                    sentence = (text or "")[start:caption.end()]
                    if not re.search(r"\$|\bdollars?\b|\bamounts?\b|\bpaid\b|\bcost\b", sentence, re.IGNORECASE):
                        self.scales = [("shares", found[0][1])]
                break
        # The columns under the header cells the caption was read from, when it was read from no cell wider than them.
        captions = [(text or "").strip() for text, origin in sources if origin == "table_grid" and detect_scale(text)]
        self.caption_columns: set[int] | None = None
        if (self.scale_source == "table_grid" and captions and all(text in self._narrow_captions for text in captions)
                and all(detect_scale(text) == self.scales for text in captions)):
            self.caption_columns = set().union(*(self._narrow_captions[text] for text in captions))

        if len(self.scales) > 1:
            self._warn("TABLE_SCALE_MULTIPLE")
        if self.scale_source == "preceding_text":
            self._warn("TABLE_SCALE_FROM_PRECEDING_TEXT")
        if self.column_scoped_scales:
            self._warn("TABLE_SCALE_COLUMN_SCOPED")
        if not self.scales and not self.column_scoped_scales and self._has_plain_numbers():
            self._warn("TABLE_SCALE_UNRESOLVED")

    def _has_plain_numbers(self) -> bool:
        """Does any value cell outside a column with its own scale hold a plain number that a scale would apply to?"""
        for row in self.body_rows:
            for c, cell in enumerate(row[1:], 1):
                if cell["origin"] and cell["text"] and c not in self.column_scales:
                    parsed = clean_cell(cell["text"], "", self.number_locale)
                    if parsed["value_type"] == "number" and not parsed["unit"]:
                        return True
        return False

    def _resolve_currency(self) -> None:
        """
        Separate the printed symbol from an established currency.

        Filings print the symbol only on the first row of a block, so most
        cells in a money column carry no symbol at all and the caption has to
        supply the unit. What the caption supplies varies in strength: "USD"
        or "U.S. dollars" settles it, "$ in millions" does not. Both are
        recorded, and currency_source says which kind of evidence was used, so
        a 20-F filer reporting in Canadian dollars is never relabelled USD.
        """
        # The scale declaration usually carries the symbol: "$ in Millions".
        # Failing that, the first row of a money column prints it.
        subjects = [s for s, _ in self.scales]
        candidates = [self.title, self.preceding_text, " ".join(subjects)]
        # Header rows carry the caption on many tables ("in € m. (unless
        # stated otherwise)"); v2.12 never looked there and the balance sheet
        # lost its visible € without a flag (v2.13, D8). Header cells count
        # only when they agree on one symbol: a header with a $ column and a
        # € column establishes nothing table-wide.
        header_symbols = {sym for row in self.matrix[: self.header_rows]
                          for c in row if c["origin"]
                          for sym in CURRENCY_SYMBOL_RE.findall(c["text"] or "")}
        if len(header_symbols) == 1:
            candidates.append(next(iter(header_symbols)))
        elif len(header_symbols) > 1:
            self._warn("TABLE_CURRENCY_MIXED_HEADER_SYMBOLS")
        candidates += [c["text"] for row in self.body_rows for c in row if c["origin"]]
        for text in candidates:
            match = CURRENCY_SYMBOL_RE.search(text or "")
            if match:
                self.currency_symbol = match.group(0)
                break

        # A caption such as "in EUR m." names the currency by code; the scale
        # subject carries it, and it is as explicit as a code in the title.
        for text, origin in ((self.title, "table_title"),
                             (self.preceding_text, "preceding_text"),
                             (" ".join(subjects), "table_grid")):
            # Every currency the source names is gathered, and a source that
            # names more than one decides nothing: "NT dollar- and U.S.
            # dollar-denominated corporate bonds" used to settle a table as
            # USD because the U.S.-dollar phrase was matched first (v2.20,
            # D26). Word-list order never decides.
            named_set = {m.upper() for m in CURRENCY_CODE_RE.findall(text or "")}
            for pattern, currency in CURRENCY_WORD_RES:
                if pattern.search(text or ""):
                    named_set.add(currency)
            if len(named_set) != 1:
                if len(named_set) > 1:
                    self._warn("TABLE_CURRENCY_MIXED_NARRATIVE")
                continue
            named = named_set.pop()
            if symbol_compatible(self.currency_symbol, named):
                self.table_currency, self.currency_source = named, origin
                return
            # The narrative names a currency the table's own symbol cannot
            # denote. A passing mention is not evidence about this table
            # (v2.11, D4); record the conflict and keep looking.
            if "TABLE_CURRENCY_TEXT_SYMBOL_CONFLICT" not in self.warning_codes:   # site-level dedupe, as frozen
                self._warn("TABLE_CURRENCY_TEXT_SYMBOL_CONFLICT")

        if self.currency_symbol in UNAMBIGUOUS_SYMBOLS:
            self.table_currency = UNAMBIGUOUS_SYMBOLS[self.currency_symbol]
            self.currency_source = "symbol_unambiguous"
            return

        # Supplied by the caller, typically reconciled against the filing's own
        # XBRL monetary units. Trusted, but recorded as a separate source, and
        # only where the table's own symbol could denote it.
        # The filing's single currency resolves a bare "$"; it does not turn
        # a table with no currency evidence into money. v2.16 labelled
        # contents page numbers, ages, ratios and engine counts USD on
        # single-currency filings (v2.17, D19). A printed symbol is required.
        given = str(self.source.get("filing_currency", "")).upper()
        if given and self.currency_symbol and symbol_compatible(self.currency_symbol, given):
            self.table_currency = given
            self.currency_source = self.source.get("currency_source", "filing_context")
        elif self.currency_symbol:
            self._warn("TABLE_CURRENCY_SYMBOL_WITHOUT_CURRENCY")
