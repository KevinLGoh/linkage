"""Which leading rows are headers, and the column labels they give."""

from __future__ import annotations

from typing import Any

from .._units import CAPTION_CELL_RE
from .._cell_text import (
    DASHES, PERIOD_LABEL_RE, YEAR_TOKEN_RE, _PERIOD_HEADING_RE, _SET_APART_MARK_RE, _split_closing,
    _strip_footnote_marks,
)
from .._column_rules import CHANGE_HEADING_RE, STRUCTURAL_YEAR_LABEL_RE


class _Headers:
    def _looks_like_header(self, row: list[dict[str, Any]], r: int) -> bool:
        """
        Decide headerness from several signals, in order of reliability.

        <th> alone is not enough: a great deal of filing HTML styles every cell
        as <td>, and a th-only rule then finds no header, labels every column
        blank and emits the header row itself as numeric data.

        Period labels are checked before the numeric test because a bare year
        is both. "2025" in a top row is a column heading; 167,045 is not.

        The period test tolerates non-numeric text beside the years. Requiring
        *every* non-first cell to be a period label meant a real header such as
        `| 2025 | 2024 | Change |` was rejected over the word "Change", after
        which the years were emitted as facts worth 2,025,000,000 and every
        column label came out blank. A header is therefore a row containing at
        least one period label and no cell that parses as a value.
        """
        cells = [c for c in row if c["origin"]]
        non_first = [c for c in row[1:] if c["origin"] and c["text"]]

        if not any(c["text"] for c in cells):
            return True                                   # spacer row
        label = (row[0]["text"] or "").strip() if row and row[0]["origin"] else ""
        if non_first:
            periods = [c for c in non_first if PERIOD_LABEL_RE.search(c["text"])]
            others = [c for c in non_first if c not in periods]
            if periods and not any(self._is_value_cell(c) for c in others):
                # A single bare year beside a plain label is not a header:
                # "Revenue | 2025" as the first data row of an "(In millions)"
                # table is an amount worth 2,025,000,000, and v2.14's first
                # candidate swallowed it as a header row. A lone period label
                # needs one more piece of evidence: an empty label column, a
                # label that itself names a period ("Fiscal Year"), two or
                # more period cells, other column names beside the year
                # ("Item | 2025 | Note"), or header/bold styling.
                if (not label or len(periods) >= 2 or STRUCTURAL_YEAR_LABEL_RE.match(label)
                        or any(c["header"] or c["bold"] for c in cells)
                        or any(c["text"] for c in others)
                        or not all(YEAR_TOKEN_RE.fullmatch(c["text"].strip()) for c in periods)):
                    return True                           # 2025 | 2024 | Change
            # A grouped heading, "2025 increase (decrease) from 2024", names
            # periods inside longer text. v2.12 stopped at such a row and the
            # period row beneath it became data: 2025, 2024 and 2023 were
            # emitted as EUR facts on eleven Deutsche Bank tables (v2.13, D7).
            # A leading row with no value cell and a year or period phrase
            # somewhere in a non-first cell is a header.
            if (not any(self._is_value_cell(c) for c in non_first)
                    and any(YEAR_TOKEN_RE.search(c["text"]) or PERIOD_LABEL_RE.search(c["text"])
                            for c in non_first)):
                return True
        if self._row_has_raw_values(row):
            return False                                  # real data, stop
        if all(c["header"] or not c["text"] for c in row):
            return True                                   # genuine <th> row
        if r < 2 and any(c["bold"] for c in row):
            return True                                   # bolded <td> header
        # v2.14, D10. The leading header block is decided from what is
        # visible, in order of reliability, and only while no value row has
        # been met (this method is not called after the first data row):
        #  - a caption cell anywhere in the row ("(In millions) (Unaudited)"
        #    alone, or beside column names);
        #  - a bold row that names columns (bold on a label-only row is a
        #    section heading, which stays data);
        #  - an empty label column with text beside it: "[blank] | Common
        #    Stock | Additional Paid-In Capital", "December 31,", "Page".
        # A row with a label in column 0 and plain text beside it, with no
        # bold, caption or period evidence, is data: "Weighted-average
        # remaining lease term | 5.9 years | 6.6 years".
        if any(CAPTION_CELL_RE.match((c["text"] or "").strip()) for c in cells):
            return True
        if non_first and any(c["bold"] for c in cells):
            return True
        if non_first and not (row[0]["origin"] and row[0]["text"]):
            return True
        # A leading row in which nothing is a value and no non-first cell
        # holds a digit names the columns: "Month | Total number of shares
        # purchased | Average price paid per share" (Deutsche Bank, no bold,
        # label in column 0). This method is only reached while every row
        # above was a header, and the digit test keeps "Weighted-average
        # remaining lease term | 5.9 years" as data. Footnote marks fused to
        # a word ("purchased1", "programs2 & 3") are not digits of a value,
        # and nor are marks set apart in brackets after a word: Wells Fargo's
        # "Calendar month | repurchased (1)" and Bank of America's "Weighted
        # Average (1)" ended the header above the row that names the columns.
        if non_first and not any(any(ch.isdigit() for ch in _SET_APART_MARK_RE.sub("", _strip_footnote_marks(c["text"])))
                                 for c in non_first):
            return True
        return False

    def _has_split_negative(self, row: list[dict[str, Any]]) -> bool:
        """
        Whether the row holds a negative set as two cells, "(14,451" and ")",
        which _row_cells puts back together (D5). Neither cell is a number
        on its own, so a row whose only figures are set this way had no
        value that the header scan could see. Microsoft bolds the current
        period's column, and a bold row with no value in it names columns:
        four rows of its market-risk table, each with a figure such as
        "(14,451" | ")", were taken into the header.
        """
        return any(c and cell["origin"] and cell["text"] and _split_closing(row, c, self.number_locale)[0]
                   for c, cell in enumerate(row))

    @staticmethod
    def _bare_years(row: list[dict[str, Any]]) -> list[str]:
        """The years of a row whose cells beside the label are bare years, two or more, and nothing else but dashes.
        Empty for any other row."""
        texts = [c["text"].strip() for c in row[1:] if c["origin"] and c["text"] and c["text"].strip() not in DASHES]
        return texts if len(texts) >= 2 and all(YEAR_TOKEN_RE.fullmatch(text) for text in texts) else []

    @staticmethod
    def _is_label_only(row: list[dict[str, Any]]) -> bool:
        """A row with words in its label column and nothing at all beside them."""
        return bool(row and row[0]["origin"] and row[0]["text"]) and not any(c["origin"] and c["text"] for c in row[1:])

    def _captions_the_periods_below(self, r: int, said: int) -> bool:
        """
        Whether row `r`, which has words in its label column and nothing
        beside them, sits above the row that names the periods, and so is
        part of the header. `said` is how many rows with something in them
        the header scan has read, this one included.

        JPMorgan heads a table "Year ended December 31," on one row, alone in
        the label column, and prints "(in millions) | 2025 | 2024 | 2023" on
        the next. A label with nothing beside it is a section heading
        anywhere else, so the scan stopped there, and the row of years came
        out as three amounts of about two billion dollars each. SLB does the
        same with "(Stated in millions)" over "December 31, | 2025 | 2024",
        Shell with a table's title, and Chevron with a title and a caption.

        The row below is the evidence, and it is required: such a row is a
        header only if the rows after it, read by the same rules, reach a
        header row that names a period beside its label before they reach a
        row of data, and within the header's allowance of rows. A heading
        over data, "Assets:" above "Cash | 3,036", is left as the section
        heading it is.
        """
        return self._is_label_only(self.matrix[r]) and self._periods_follow(r, said)

    def _names_columns_above_the_periods(self, r: int, said: int) -> bool:
        """
        Whether row `r`, which the other rules took for data, names columns
        and so is part of the header. `said` is as for
        _captions_the_periods_below.

        JPMorgan heads three pairs of columns "Securitized assets | 90 days
        past due | Net liquidation losses" and prints the years on the next
        row. A row with a line item in its label column and words beside it
        is a header only if none of those words holds a digit, since
        "Weighted-average remaining lease term | 5.9 years" is data, and "90
        days" holds one. The header ended above it: the names were reported
        as text and the columns had no names.

        As for a caption, the row below is the evidence, and it is required,
        and more is asked of it than of the row below a caption: the next row
        that says anything is the row of periods itself, with nothing beside
        its label but years, dates and phrases such as "Fiscal Year Ended",
        each as short as a column heading is. A later row that only mentions
        a year is not that: Home Depot's list of exhibits has "31.2 | * |
        Certification of ... pursuant to Rule 13a-14(a)" above a description
        with a date in it, and BP sets "$13-13.5bn, weighted to the first
        half" above a sentence about 2026. Unlike a caption, the row's words
        are the names of its columns, and go into their labels.
        """
        row = self.matrix[r]
        if not any(c["origin"] and c["text"] for c in row[1:]) or self._row_has_raw_values(row) or self._has_split_negative(row):
            return False
        if said >= self.MAX_HEADER_ROWS:
            return False
        below = next((j for j in range(r + 1, len(self.matrix)) if any(c["text"] for c in self.matrix[j] if c["origin"])), None)
        if below is None:
            return False
        said_below = [c["text"].strip() for c in self.matrix[below][1:] if c["origin"] and c["text"] and c["text"].strip() not in DASHES]
        return (bool(said_below) and self._looks_like_header(self.matrix[below], below)
                and all(len(text) <= self.MAX_PERIOD_HEADING and (YEAR_TOKEN_RE.fullmatch(text) or PERIOD_LABEL_RE.search(text))
                        for text in said_below))

    def _titles_the_columns_below(self, r: int, said: int) -> bool:
        """
        Whether row `r`, which has words in its label column and nothing
        beside them, and nothing but such rows and spacers above it, is a
        title over the row that names the columns. `said` is as for
        _captions_the_periods_below.

        A title on the table's first row is part of the header whatever
        follows. Bank of America sets two empty rows above each title, so
        its titles fell to the caption rule, which asks for periods below.
        Its preferred stock summary names columns, "Liquidation Preference
        per Share" and "Dividend per Share", and no period: the scan stopped
        at the title, no column had a label, and the amounts per share were
        read as millions of dollars.

        The rows below are the evidence, as for a caption: the next row with
        anything beside its label must be a header row by the header's own
        rules, within the header's allowance of rows, and figures must follow
        it. A table of words alone, such as ExxonMobil's signatures or Wells
        Fargo's glossary of acronyms, has bold rows of names that pass for
        headers one after another, so its title stays where it was. A row
        holding a negative set as two cells is data however it looks.
        """
        if not self._is_label_only(self.matrix[r]):
            return False
        if not all(self._is_label_only(row) or not any(c["text"] for c in row if c["origin"]) for row in self.matrix[:r]):
            return False
        names = None
        for j in range(r + 1, len(self.matrix)):
            row = self.matrix[j]
            if not any(c["text"] for c in row if c["origin"]):
                continue                                  # spacer row
            if said >= self.MAX_HEADER_ROWS * (1 if names is None else 2):
                return False
            said += 1
            if self._has_split_negative(row):
                return names is not None
            if names is None:
                if not self._is_label_only(row):
                    if not self._looks_like_header(row, j):
                        return False
                    names = j
            elif self._row_has_values(row):
                return True
            elif not (self._is_label_only(row) or self._looks_like_header(row, j)):
                return False
        return False

    def _periods_follow(self, r: int, said: int) -> bool:
        """Whether the rows after `r`, read by the header's rules, reach a header row that names a period beside its
        label before they reach a row of data, and within the header's allowance of rows."""
        for j in range(r + 1, len(self.matrix)):
            row = self.matrix[j]
            if not any(c["text"] for c in row if c["origin"]):
                continue                                  # spacer row
            if said >= self.MAX_HEADER_ROWS:
                return False
            said += 1
            if self._looks_like_header(row, j):
                if any(PERIOD_LABEL_RE.search(c["text"]) or YEAR_TOKEN_RE.search(c["text"]) for c in row[1:] if c["origin"] and c["text"]):
                    return True
            elif not self._is_label_only(row):
                return False
        return False

    @property
    def column_labels(self) -> list[str]:
        """The label of each column, from the header rows. Every cell asks for these, so they are worked out once for a
        header and kept: joining them again for each cell cost the length of every label, each time."""
        made = (self.header_rows, len(self.caption_rows), self.title)
        if getattr(self, "_labels_made", None) != made:
            self._labels, self._labels_made = self._join_column_labels(), made
        return list(self._labels)

    def _header_row_shifts(self) -> dict[int, int]:
        """
        The upper header rows set off to the left of the columns they name, by how far. Capital One draws "Year Ended
        December 31" and "Change" twelve grid columns left of "2025 | 2024 | 2023" and "2025 vs. 2024 | 2024 vs.
        2023", so "Change" stood over 2024 and 2023 and labelled them "Change 2024", while the changes had no heading
        above them. A row is set off where a cell naming a change stands over periods alone, and columns further right
        whose own heading names a change have nothing above them in that row; it moves right to the first of those.
        """
        if self.header_rows < 2:
            return {}
        width = len(self.matrix[0])
        low = self.matrix[self.header_rows - 1]
        lowest = [(low[c]["text"] or "").strip() for c in range(width)]
        shifts: dict[int, int] = {}
        for r, row in enumerate(self.matrix[: self.header_rows - 1]):
            for c in range(1, width):
                cell = row[c]
                text = (cell["text"] or "").strip()
                if not cell["origin"] or not text or len(text) > 40 or not CHANGE_HEADING_RE.search(text):
                    continue
                under = {lowest[k] for k in range(c, min(c + cell["colspan"], width)) if lowest[k]}
                if not under or not all(_PERIOD_HEADING_RE.fullmatch(u) for u in under):
                    continue
                bare = next((k for k in range(c + cell["colspan"], width) if lowest[k] and CHANGE_HEADING_RE.search(lowest[k])
                             and not (row[k]["text"] or "").strip()), None)
                if bare is not None:
                    shifts[r] = bare - c
                break
        return shifts

    def _join_column_labels(self) -> list[str]:
        if not self.matrix:
            return []
        width = len(self.matrix[0])
        labels = [""] * width
        shifts = self._header_row_shifts()
        for r, row in enumerate(self.matrix[: self.header_rows]):
            shift = shifts.get(r, 0)
            for c in range(width):
                # A caption over the periods, "Year ended December 31," or a sentence set across the whole table,
                # says nothing of any one column. In a column's label its words would be read as that column's
                # unit: "(in years)" or "%" in a title would make every figure beneath it years or a percentage.
                if c and r in self.caption_rows:
                    continue
                if c and shift and c - shift < 1:
                    continue
                text = row[c - shift if c else c]["text"]
                if text and text != self.title and text not in labels[c]:
                    labels[c] = f"{labels[c]} {text}".strip()
        labels[0] = labels[0] or "line_item"
        return labels
