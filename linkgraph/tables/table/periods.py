"""The period labels over each block of columns."""

from __future__ import annotations

import re
from typing import Any

from .._units import CAPTION_CELL_RE, CURRENCY_SYMBOL_RE, PREFIXED_SYMBOL_RE, detect_scale
from .._cell_text import DASHES, PERIOD_LABEL_RE, YEAR_TOKEN_RE, _strip_footnote_marks
from .._column_rules import CHANGE_HEADING_RE, STRUCTURAL_YEAR_LABEL_RE


class _Periods:
    def label_blocks(self) -> dict[int, list[str]]:
        """Where the column labels change partway down the table, by the body row its heading starts on: the labels from
        that row on, one for each column of the grid. The rows of each block's own heading are in local_header_rows."""
        found = self._local_header_blocks()
        return {self._heading_starts.get(r, r): labels for r, labels in found.items()}

    def _local_header_blocks(self) -> dict[int, list[str]]:
        """
        Column labels re-stated by a header block inside the table body
        (v2.20, D27). Returns {first data row index after the block: labels}.

        TSMC's hedge tables (row 12 of the validation corpus) hold two
        sections in one HTML table: "Hedging Instruments" with a "Contract
        Amount (US$ in Millions)" column, then "Hedged Items" with its own
        header rows, "Asset Carrying Amount" / "NT$" / "(In Millions)". The
        initial column label leaked into the second section, and D26 then
        asserted USD on an NT$3,129.2 million carrying amount that the
        instance tags in TWD. Local column evidence outranks stale
        table-initial column evidence.

        Narrow, as observed: a block is a run of consecutive body rows with
        no values, immediately before a row with values, in which one row is
        a symbol row (every non-empty cell beside the label is a standalone
        currency symbol, at least one of them prefixed, "NT$" / "US$"). The
        block's cell texts are joined top-down per column into the new
        labels; a column the block does not mention gets an empty label and
        so fails closed rather than keeping the old one.

        The rows of a recognised block are header rows, not data: they are
        recorded in self.local_header_rows and cell_facts() does not emit
        them, exactly as the table's leading header rows are not emitted
        (D10 treats header strings surfacing as text facts as a defect; a
        header block inside the body is no different, and its "(In
        Millions)" cells were coming out as paren_negative text; D28).
        """
        out: dict[int, list[str]] = {}
        self._heading_starts: dict[int, int] = {}    # the first data row of a block -> the first row of its heading
        self.local_header_rows: set[int] = set()
        width = len(self.matrix[0]) if self.matrix else 0
        pending: list[tuple[int, list[dict[str, Any]]]] = []
        for r, row in enumerate(self.body_rows):
            if self._row_has_values(row):
                if pending and any(self._is_symbol_row(p) for _, p in pending):
                    labels = [""] * width
                    for c in range(1, width):
                        parts = [(p[c]["text"] or "").strip() for _, p in pending if c < len(p) and p[c]["origin"]]
                        labels[c] = " ".join(x for x in parts if x)
                    labels[0] = "line_item"
                    out[r] = labels
                    self._heading_starts[r] = pending[0][0]
                    self.local_header_rows.update(i for i, _ in pending)
                pending = []
            elif self._row_has_data(row):
                pending.append((r, row))
            # an empty spacer row (TSMC prints one between the block and
            # its first data row) neither joins nor ends the block
        self.period_block_rows: set[int] = set()
        for rows, labels in self._period_blocks() + self._one_period_blocks() + self._label_column_blocks():
            if self.local_header_rows.isdisjoint(rows) and rows[-1] + 1 not in out:
                out[rows[-1] + 1] = labels
                self._heading_starts[rows[-1] + 1] = rows[0]
                self.local_header_rows.update(rows)
                self.period_block_rows.update(rows)
        return out

    def _label_column_blocks(self) -> list[tuple[list[int], list[str]]]:
        """
        The blocks inside the body whose period is set in the label column, where the header sets it there too.

        BP heads a table "At 31 December 2025" in its label column, and halfway down puts "At 31 December 2024" there,
        alone, over the same rows a year earlier. JPMorgan repeats its whole header row, "December 31, 2024 (in
        millions) | Consumer | Credit card | Wholesale", with the earlier date in the label column. The labels of the
        value columns name no date, so the label column's is the only one, and it said 2025 over 220 figures of 2024
        in the corpus.

        The heading is the header's own text in the label column with other years in it, and nothing else: "At 31
        December 2024" for "At 31 December 2025", "2024" for "2025". Beside it the row has nothing, or the words of
        that header row in the same order. Rows just above or below it that repeat another header row belong to it.
        Exactly one header row may set a period in the label column, and the block needs figures below it. Its labels
        are the header's, with the label column's text put in place of that row's.
        """
        body = self.body_rows
        header = [r for r in range(self.header_rows) if r not in self.caption_rows]
        if not header or not body:
            return []

        def norm(text: str) -> str:
            return re.sub(r"[\s\u200b\ufeff\u00a0]+", " ", text or "").strip()

        def beside(row: list[dict[str, Any]]) -> list[str]:
            return [norm(cell["text"]) for c, cell in enumerate(row) if c and cell["origin"] and norm(cell["text"])]

        def template(text: str) -> str:
            """The text with its periods taken out: years, and quarters written as "4Q25"."""
            return re.sub(r"\b[1-4]Q\d{2}\b", "QQ", YEAR_TOKEN_RE.sub("YYYY", text))

        def dated_in(rows: list[int]) -> list[int]:
            return [h for h in rows if len(YEAR_TOKEN_RE.findall(norm(self.matrix[h][0]["text"]))) == 1]

        # Acme United titles each block "For the twelve months ended December 31, 2025" alone in the label column, a
        # caption, and its header rows name no period. The caption's date is then the label column's period.
        dated = dated_in(header) or dated_in(sorted(self.caption_rows))
        if len(dated) != 1:
            return []
        swapped = dated[0]
        in_force = norm(self.matrix[swapped][0]["text"])
        names = beside(self.matrix[swapped])
        name_cells = [c for c, cell in enumerate(self.matrix[swapped]) if c and cell["origin"] and norm(cell["text"])]
        others = [beside(self.matrix[h]) for h in header if h != swapped and beside(self.matrix[h])]
        captions = {norm(self.matrix[h][0]["text"]) for h in self.caption_rows if h != swapped} - {""}

        def repeats_another_header_row(row: list[dict[str, Any]]) -> bool:
            if self._is_label_only(row):
                return norm(row[0]["text"]) in captions
            return not norm(row[0]["text"]) and bool(beside(row)) and beside(row) in others

        blocks: list[tuple[list[int], list[str]]] = []
        for r, row in enumerate(body):
            label = norm(row[0]["text"]) if row and row[0]["origin"] else ""
            if not label or label == in_force or template(label) != template(in_force) or len(label) > self.MAX_PERIOD_HEADING + 40:
                continue
            # Beside it: nothing, or the header row's names again, whose own periods may move on too: Citigroup's
            # "4Q25 NCL ratio" is "4Q24 NCL ratio" a year earlier.
            said = beside(row)
            if said and [template(t) for t in said] != [template(t) for t in names]:
                continue
            rows = [r]
            j = r - 1
            while j >= 0 and len(rows) < self.MAX_HEADER_ROWS:
                if not any(norm(c["text"]) for c in body[j] if c["origin"]):
                    j -= 1
                    continue
                if not repeats_another_header_row(body[j]):
                    break
                rows.insert(0, j)
                j -= 1
            j = r + 1
            while j < len(body) and len(rows) < self.MAX_HEADER_ROWS and repeats_another_header_row(body[j]):
                rows.append(j)
                j += 1
            if blocks and set(rows) & set(blocks[-1][0]):
                continue
            if not any(self._row_has_values(body[k]) for k in range(rows[-1] + 1, len(body))):
                continue
            in_force = label
            width = len(self.matrix[0])
            labels = [""] * width
            for h in range(self.header_rows):
                for c in range(width):
                    if c and h in self.caption_rows:
                        continue
                    text = self.matrix[h][c]["text"]
                    if h == swapped and c == 0:
                        text = label
                    elif h == swapped and said:
                        # a spanned cell's echoes carry its text, so each column takes the name of the cell it is under
                        start = max((n for n in name_cells if n <= c and self.matrix[h][c]["text"] == self.matrix[h][n]["text"]), default=None)
                        if start is not None:
                            text = said[name_cells.index(start)]
                    if text and text != self.title and text not in labels[c]:
                        labels[c] = f"{labels[c]} {text}".strip()
            labels[0] = labels[0] or "line_item"
            blocks.append((rows, labels))
        return blocks

    def _one_period_blocks(self) -> list[tuple[list[int], list[str]]]:
        """
        The blocks inside the body under a heading that names one period, or one measure, where a row of the header
        named another.

        Bank of America sets a table's figures at December 31, 2025, then a row with nothing in it but "December 31,
        2024", spanning the same columns as the header's "December 31, 2025", then the same figures a year earlier.
        _period_blocks wants two periods or more in a heading, so the earlier block kept the header's date: 349 figures
        in 15 tables of the corpus said 2025 and were tagged 2024. Before the header was found, they said nothing.

        J&J does the same with lengths of time: "Fiscal Third Quarter Ended" over its segments, and partway down a row
        "Fiscal Nine Months Ended", spanning the same columns, over the nine months. Every label said the third quarter.

        The heading's row has nothing in its label column, and each of its cells sits exactly where a cell of one header
        row does, the same columns spanned, and is a period of the same kind: a year where the header has a year, a
        date or phrase with a year where it has one, a length of time with no year where it has one. Or it is words
        where the header has words: Bank of America heads its credit derivatives "Carrying Value", and partway down
        sets "Maximum Payout/Notional" over the same columns, and those rows were labelled carrying values. The block's labels are the header's with that row's cells put in
        place of the header's, joined as the header's labels are; a heading this does not match makes no block. Rows
        just below that repeat a header row exactly, as Realty Income repeats "U.S. | U.K. | Other | Total", belong to
        the heading. Like the header, a block has at most MAX_HEADER_ROWS rows, and it needs figures below it.
        """
        body = self.body_rows
        header = [r for r in range(self.header_rows) if r not in self.caption_rows]
        width = len(self.matrix[0]) if self.matrix else 0
        if not header or not body:
            return []

        def kind(text: str) -> str:
            if YEAR_TOKEN_RE.fullmatch(text):
                return "year"
            return "dated" if YEAR_TOKEN_RE.search(text) else "length" if PERIOD_LABEL_RE.search(text) else "words"

        def heading_cells(row: list[dict[str, Any]]) -> list[tuple[int, int, str]] | None:
            """The cells beside the label, if none is a figure: what a heading partway down can be."""
            found = []
            for c, cell in enumerate(row):
                text = (cell["text"] or "").strip() if c and cell["origin"] else ""
                if not text:
                    continue
                # Words only: a row of dashes or of "n/a" is a row with nothing to report, and a caption such as
                # "(Dollars in millions)" says what the figures are counted in, not which ones these are.
                if len(text) > self.MAX_PERIOD_HEADING or self._is_value_cell(cell) and not YEAR_TOKEN_RE.fullmatch(text) \
                        or len(YEAR_TOKEN_RE.findall(text)) > 1:
                    return None
                if kind(text) == "words" and (sum(ch.isalpha() for ch in text) < 2 or CAPTION_CELL_RE.match(text) or detect_scale(text)):
                    return None
                found.append((c, cell.get("colspan", 1), text))
            return found or None

        def spans(row: list[dict[str, Any]]) -> dict[tuple[int, int], str]:
            return {(c, cell.get("colspan", 1)): (cell["text"] or "").strip() for c, cell in enumerate(row) if c and cell["origin"] and (cell["text"] or "").strip()}

        header_spans = {r: spans(self.matrix[r]) for r in header}
        blocks: list[tuple[list[int], list[str]]] = []
        # The period each header cell stands for at the row reached: the header's own, until a heading changes it. A
        # third block can go back to the header's period, and its labels are then the header's again, not the second's.
        current: dict[tuple[int, int, int], str] = {}
        for r, row in enumerate(body):
            label = (row[0]["text"] or "").strip() if row and row[0]["origin"] else ""
            cells = None if label else heading_cells(row)
            # One period or one name, in one cell or repeated across several. A row of other years is a list, or a
            # heading for _period_blocks: First Republic's "2024 | 2027" beside each director is the year appointed
            # and the year the term ends.
            if not cells or len({text for _, _, text in cells}) != 1:
                continue
            # Words name what the figures under them are, so there must be figures under them. Over a column of words,
            # they are a section of the rows or one of the column's own entries: Hormel's "Refrigerated Foods" under
            # "Principal Segment", Kellogg's "Liability Derivatives:" under "Balance Sheet Location".
            if kind(cells[0][2]) == "words" and not all(
                    any(self._is_value_cell(body[j][k]) for j in range(r + 1, min(len(body), r + 1 + self.MAX_HEADER_ROWS * 2))
                        for k in range(c, min(width, c + span)) if body[j][k]["origin"]) for c, span, _ in cells):
                continue
            # The one header row in which every cell of the heading sits where a cell of its kind does.
            rows_matching = [h for h in header if all((c, span) in header_spans[h] and kind(header_spans[h][(c, span)]) == kind(text)
                                                      for c, span, text in cells)]
            if len(rows_matching) != 1:
                continue
            swapped = rows_matching[0]
            if all(current.get((swapped, c, span), header_spans[swapped][(c, span)]) == text for c, span, text in cells):
                continue                                  # the period already in force: nothing changes here
            block = [r]
            for j in range(r + 1, min(len(body), r + self.MAX_HEADER_ROWS)):
                if not any(c["text"] for c in body[j] if c["origin"]):
                    continue
                said = spans(body[j])
                repeated = [h for h in header if said == header_spans[h]] if said and not (body[j][0]["text"] or "").strip() else []
                if repeated:
                    block.append(j)
                    continue
                break
            if not any(self._row_has_values(body[j]) for j in range(block[-1] + 1, len(body))):
                continue
            for j in block[1:]:
                # A header row said again is the header's own again: Bank of America's "Carrying Value" under
                # "December 31, 2024", after a block under "Maximum Payout/Notional".
                for h in header:
                    if spans(body[j]) == header_spans[h]:
                        current = {key: text for key, text in current.items() if key[0] != h}
            current.update({(swapped, c, span): text for c, span, text in cells})
            put = {(h, c + k): text for (h, c, span), text in current.items() for k in range(span)}
            labels = [""] * width
            for h in range(self.header_rows):
                for c in range(width):
                    if c and h in self.caption_rows:
                        continue
                    text = put.get((h, c), self.matrix[h][c]["text"])
                    if text and text != self.title and text not in labels[c]:
                        labels[c] = f"{labels[c]} {text}".strip()
            labels[0] = labels[0] or "line_item"
            if labels == (blocks[-1][1] if blocks else self.column_labels):
                continue                                  # the labels in force already: the heading changes nothing
            blocks.append((block, labels))
        return blocks

    def _restates_periods(self, row: list[dict[str, Any]], top: list[str]) -> bool:
        """
        Whether a body row names the periods of the columns again, as the
        header did: every cell beside the label is a year or a date, and
        there are at least two.

        A row of years is not always that. ExxonMobil lists the tax years
        still open in each country, "Kazakhstan | 2020 | 2025", Citigroup the
        "Year in which the ultimate rate is reached | 2036 | 2031", Southern
        the "Beginning year" of a decommissioning. Each of those has a line
        item in its label column, and every restated header in the corpus
        with other periods than the header's has none. So the label decides:
        it is empty; or it is a caption, as the label column of a header is
        ("(Dollars in millions)", "Year ended December 31,"); or the row says
        exactly what the header said, column for column, whatever its label.

        Headings of changes may follow the periods: Capital One sets "December
        31, 2025 | December 31, 2024 | Change" under its yearly figures.
        """
        cells = [(c, cell["text"].strip()) for c, cell in enumerate(row)
                 if c and cell["origin"] and cell["text"] and cell["text"].strip() not in DASHES]
        periods = [c for c, text in cells if YEAR_TOKEN_RE.fullmatch(text) or (
            PERIOD_LABEL_RE.search(text) and YEAR_TOKEN_RE.search(text) and not self._is_value_cell(row[c]))]
        if len(periods) < 2 or not all(c in periods or (c > periods[-1] and CHANGE_HEADING_RE.search(text)
                                                        and len(text) <= self.MAX_PERIOD_HEADING
                                                        and not self._is_value_cell(row[c]))
                                       for c, text in cells):
            return False
        label = _strip_footnote_marks((row[0]["text"] or "").strip()) if row[0]["origin"] else ""
        if not label or CAPTION_CELL_RE.match(label) or detect_scale(label) \
                or STRUCTURAL_YEAR_LABEL_RE.match(label) or PERIOD_LABEL_RE.search(label):
            return True
        return all(c < len(top) and text in top[c] for c, text in cells)

    def _heads_a_block(self, row: list[dict[str, Any]], r: int, top: list[str]) -> bool:
        """
        Whether a body row beside a row that restates the periods is part of
        the same header: it has words beside its label, none of them a value,
        and it would have been a header row at the top of the table. A row
        with a line item in its label column must show it another way too:
        bold or header cells, a caption for a label, or the header's own
        words again in the same columns.
        """
        if not self._row_has_data(row) or self._row_has_raw_values(row) or self._has_split_negative(row) \
                or not self._looks_like_header(row, r):
            return False
        label = _strip_footnote_marks((row[0]["text"] or "").strip()) if row[0]["origin"] else ""
        if not label or CAPTION_CELL_RE.match(label) or detect_scale(label) or PERIOD_LABEL_RE.search(label):
            return True
        if any(cell["header"] or cell["bold"] for cell in row if cell["origin"] and cell["text"]):
            return True
        return all(c < len(top) and cell["text"].strip() in top[c] for c, cell in enumerate(row) if c and cell["origin"] and cell["text"])

    def _period_blocks(self) -> list[tuple[list[int], list[str]]]:
        """
        The header blocks inside the body that name the periods again, each
        as (its rows, the column labels it gives).

        A table is often several tables set one under another, each with its
        own heading. Starbucks sets a segment's revenue for the quarters
        ended "Jun 28, 2026 | Jun 29, 2025" and beneath it, under a second
        heading, its long-lived assets at "Jun 28, 2026 | Sep 28, 2025": the
        second heading was read as a row of text, and the assets of
        September 28 were labelled June 29. Bank of America's second block
        adds a third year, which was labelled 2024 for 2023 or not at all;
        its segment tables name two businesses over each block of years, and
        every block's figures were labelled with the first two; Visa's and
        Pfizer's second block is for nine months and was labelled three. In
        the 75 filings of the corpus, 52 tables do this.

        A block is found from the row that restates the periods
        (_restates_periods). The rows directly above it and below it that
        would be header rows at the top of the table belong to it: the names
        over the periods, "(In millions)" under them. A row with only a
        label is not one: "Assets" under the periods is the heading of the
        rows that follow, as it would be anywhere. Like the header, a block
        has at most MAX_HEADER_ROWS rows, and a spacer is none of them. The
        labels are joined as the header's are, and a column the block does
        not name has no label: its old one said something the block no
        longer says. The block's rows are header rows and are not reported
        as facts (local_header_rows).
        """
        body = self.body_rows
        top = self.column_labels
        width = len(self.matrix[0]) if self.matrix else 0
        blocks: list[tuple[list[int], list[str]]] = []
        last = -1

        def says_something(row: list[dict[str, Any]]) -> bool:
            return any(cell["text"] for cell in row if cell["origin"])

        for r, row in enumerate(body):
            if r <= last or not self._restates_periods(row, top):
                continue
            # A run of rows of years that are other years is a list: the country beside each is the line item.
            years = self._bare_years(row)
            neighbours = [n for n in (next((body[j] for j in range(r - 1, last, -1) if says_something(body[j])), None),
                                      next((body[j] for j in range(r + 1, len(body)) if says_something(body[j])), None)) if n]
            if years and any(self._bare_years(n) not in ([], years) for n in neighbours):
                continue
            rows = [r]
            for step in (-1, 1):
                j = r + step
                while last < j < len(body) and len(rows) < self.MAX_HEADER_ROWS:
                    if says_something(body[j]):
                        if not self._heads_a_block(body[j], self.header_rows + j, top):
                            break
                        rows.append(j)
                    j += step
            rows.sort()
            if not any(self._row_has_values(body[j]) for j in range(rows[-1] + 1, len(body))):
                continue                                  # nothing under it to label
            labels = [""] * width
            for j in rows:
                for c in range(1, width):
                    text = body[j][c]["text"]
                    if text and text not in labels[c]:
                        labels[c] = f"{labels[c]} {text}".strip()
            if labels:
                labels[0] = "line_item"
            blocks.append((rows, labels))
            last = rows[-1]
        return blocks

    @staticmethod
    def _is_symbol_row(row: list[dict[str, Any]]) -> bool:
        texts = [(c["text"] or "").strip() for c in row[1:] if c["origin"] and (c["text"] or "").strip()]
        return bool(texts) and all(CURRENCY_SYMBOL_RE.fullmatch(t) for t in texts) and any(PREFIXED_SYMBOL_RE.fullmatch(t) for t in texts)
