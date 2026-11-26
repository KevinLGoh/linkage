"""Plain-text document to canonical UnstructuredDocument, ruleset plaintext_v5. Exhibits filed before about 2001 are typed
text in SEC's SGML wrapper. The rules read the shape of the text only: lines, blank lines, indentation and aligned columns.
Spans are byte offsets into the document's content, as for HTML, and the HTML ruleset is not touched by anything here.

Each block's text is the bytes of its span, less the exclusions inside it, decoded, with every run of white space made one
space (rules.normalise). Every visible character is in one block or one exclusion."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from ...core.errors import LinkgraphError
from ...core.refs import Document, SourceRef, sha256
from ...sources.sec.delivery import without_delivery_script
from .models import (
    ROLES,
    Exclusion,
    SourceSpan,
    TableInfo,
    UnstructuredBlock,
    UnstructuredDocument,
    block_id,
    content_digest,
    frozen_signals,
)
from .rules import normalise
from .tree import decode, visible_characters

TEXT_RULESET = "plaintext_v5"

# SEC's wrapper: header fields whose value runs to the end of the line, and tags that mark structure. <TABLE>, <CAPTION>, <S>,
# <C> and <FN> are the old EDGAR table markup, <R> marks a revision.
_HEADER_FIELD = re.compile(r"^[ \t]*<(TYPE|SEQUENCE|FILENAME|DESCRIPTION)>.*?(?=\s*$)", re.IGNORECASE)
_TAG = re.compile(r"</?(?:DOCUMENT|TEXT|PAGE|TABLE|CAPTION|S|C|FN|R)>", re.IGNORECASE)
_RULE = re.compile(r"^[-=_*~ ]+$")
_PAGE_NUMBER = re.compile(r"^(?:page\s+)?(?:[A-Z]{1,2}\s*-\s*)?\d{1,3}\.?$|^-\s*\d{1,3}\s*-$|^[ivxl]{1,6}$", re.IGNORECASE)
# Only where page numbers sit, since a line such as "v." or "- ii -" elsewhere may be an entry of a list.
_ROMAN_PAGE_NUMBER = re.compile(r"^[ivxl]{1,6}\.$|^-\s*[ivxl]{1,6}\s*-$", re.IGNORECASE)
_NUMBERED_HEADING = re.compile(r"^(?:article|section|item|part|schedule|exhibit|annex|appendix)\s+[0-9IVXLC]+[A-Z]?\b",
                               re.IGNORECASE)
_DATE_LINE = re.compile(r"^[A-Z][a-z]+ \d{1,2}, \d{4}$")
_BULLET = re.compile(r"^(?:[•·●▪◦‣■▫○]|[o-]\s)")
_FOOTNOTE = re.compile(r"^[*†‡]")
_TABLE_NOTE = re.compile(r"^(?:[*†‡]|\(\d{1,2}\)|\([A-Za-z]\))\s*\S")
_SENTENCE_END = ".:;?!"
# A line to fill in, such as "Title:" or "Date: ______", repeats down a long contract's signature pages without being furniture.
_FORM_LABEL = re.compile(r"[:_]$|^(?:by|name|printed name|title|its|date|signature|witness|attest)\s*(?::|$)", re.IGNORECASE)
_GAP = re.compile(r"[ \t]{2,}")
_INVISIBLE_EDGES = re.compile("^[\\s\u00ad\u200b\ufeff]+|[\\s\u00ad\u200b\ufeff]+$")
FILL_SLACK = 15             # a printed line ending within this many columns of the measure fills it
MIN_FILL_COLUMN = 50        # and never short of this: typed text wraps at 60 to 80 columns, so a list of short lines fills nothing
MIN_TABLE_LINES = 3         # aligned lines outside EDGAR table markup that make a table
HEADING_MAX = 100
REPEATS_FOR_RUNNING_HEADER = 4    # and on at least half the pages: a signature block repeated page after page is content


@dataclass(slots=True)
class SourceLine:
    """One printed line. `text` is the decoded line with SEC's tags blanked to spaces, so its columns are the source's."""
    number: int             # 1-based line in the file
    start: int              # byte offset of the line's first character
    raw: str
    text: str
    encoding: str
    tags: list[tuple[int, int]] = field(default_factory=list)      # character ranges blanked out
    page_break: bool = False
    table_open: bool = False
    table_close: bool = False
    header_field: bool = False
    underlined: bool = False

    def byte(self, column: int) -> int:
        if self.encoding != "utf-8":
            return self.start + column
        return self.start + len(self.raw[:column].encode("utf-8"))

    @property
    def stripped(self) -> str:
        """Without white space or invisible characters, such as a byte-order mark, at either end."""
        return _INVISIBLE_EDGES.sub("", self.text)

    @property
    def indent(self) -> int:
        return len(self.text) - len(self.text.lstrip())

    @property
    def end_column(self) -> int:
        return len(self.text.rstrip())

    @property
    def rule(self) -> bool:
        return bool(self.stripped) and bool(_RULE.match(self.stripped)) and visible_characters(self.stripped) >= 3


def source_lines(content: bytes, encoding: str) -> list[SourceLine]:
    """Lines split on the bytes, so each offset is exact. A line ends at LF, with any CRs before it, or at a lone CR, as in a
    file saved on an old Mac. A form feed starts a new page, and so a new line, numbered as the line it is on."""
    lines: list[SourceLine] = []
    offset = number = 0
    for piece in content.split(b"\n"):
        number += 1
        part_offset = offset
        parts = piece.split(b"\f")
        for index, part in enumerate(parts):
            line_offset = part_offset
            # CRs just before the LF belong to its line end; any other CR ends a line of its own.
            for row, text in enumerate((part.rstrip(b"\r") if index == len(parts) - 1 else part).split(b"\r")):
                number += row > 0
                lines.append(_line(number, line_offset, text.decode(encoding), encoding, page_break=index > 0 and row == 0))
                line_offset += len(text) + 1
            part_offset += len(part) + 1
        offset += len(piece) + 1
    return lines


def _line(number: int, start: int, raw: str, encoding: str, page_break: bool) -> SourceLine:
    line = SourceLine(number, start, raw, raw, encoding, page_break=page_break)
    spans: list[tuple[int, int]] = []
    header = _HEADER_FIELD.match(raw)
    if header:
        spans.append((header.start(1) - 1, header.end()))
        line.header_field = True
    for match in _TAG.finditer(raw):
        if header and match.start() < header.end():
            continue
        spans.append((match.start(), match.end()))
        name = match.group(0).upper()
        line.page_break |= name == "<PAGE>"
        line.table_open |= name == "<TABLE>"
        line.table_close |= name == "</TABLE>"
    for a, b in spans:
        line.text = line.text[:a] + " " * (b - a) + line.text[b:]
    line.tags = sorted(spans)
    return line


@dataclass(slots=True)
class _Unit:
    kind: str               # table, lines
    lines: list[SourceLine]
    edgar: bool = False


def _units(lines: list[SourceLine]) -> list[_Unit]:
    """Runs of content lines: an EDGAR <TABLE> region whole, otherwise lines between blank lines, page breaks and tags."""
    units: list[_Unit] = []
    current: list[SourceLine] = []
    in_table = False

    def close(kind: str = "lines", edgar: bool = False) -> None:
        if current:
            units.append(_Unit(kind, list(current), edgar))
            current.clear()

    for line in lines:
        if line.table_open and not in_table:
            close()
            in_table = True
        boundary = line.page_break or line.header_field or (line.tags and not line.stripped)
        if in_table:
            if line.stripped:
                current.append(line)
            if line.table_close:
                close("table", edgar=True)
                in_table = False
            continue
        if line.rule and current and (_within(line, current[-1]) or _column_rule(line)):
            # Words underlined inside a line, such as a run-in heading, or the rule under a table's column labels: what it
            # rules goes on.
            current.append(line)
            continue
        if line.rule:                   # any other ruling line ends what it rules off, and may underline a heading
            if current and _underlines(line, current[-1]):
                current[-1].underlined = True
            close()
            continue
        if not line.stripped or boundary:
            close()
            if line.stripped:            # what follows <PAGE> on its line, such as a page number, stands alone
                units.append(_Unit("lines", [line]))
            continue
        current.append(line)
    close("table" if in_table else "lines", edgar=in_table)
    return units


def _underlines(rule: SourceLine, line: SourceLine) -> bool:
    """A rule under a heading ends where its words end. One running on past them, as after "By:", is a line to sign on."""
    return rule.indent >= line.indent - 1 and abs(rule.end_column - line.end_column) <= 1


def _within(rule: SourceLine, line: SourceLine) -> bool:
    return rule.indent >= line.indent - 1 and rule.end_column < line.end_column - 1


def _column_rule(rule: SourceLine) -> bool:
    """A rule in pieces, one under each column's label."""
    return len(re.findall(r"\S+", rule.stripped)) >= 2 and bool(_GAP.search(rule.stripped))


def _gaps(line: SourceLine) -> set[int]:
    """Columns inside the gaps of two or more spaces between a line's fields. Two spaces after a sentence are not a gap."""
    columns: set[int] = set()
    text = line.text.rstrip()
    for match in _GAP.finditer(text):
        if match.start() == 0 or match.end() == len(text):
            continue
        if match.end() - match.start() == 2 and text[match.start() - 1] in _SENTENCE_END:
            continue
        columns.update(range(match.start(), match.end()))
    return columns


def _has_gutter(columns: set[int]) -> bool:
    return any(c + 1 in columns for c in columns)


def _split_aligned(unit: _Unit) -> list[_Unit]:
    """Lines whose fields stand in the same columns, at least MIN_TABLE_LINES of them in a row, are a table."""
    out: list[_Unit] = []
    pending: list[SourceLine] = []
    lines = unit.lines
    i = 0
    while i < len(lines):
        shared = set() if lines[i].rule else _gaps(lines[i])
        j = i + 1
        while shared and j < len(lines):
            if lines[j].rule and _column_rule(lines[j]) and j + 1 < len(lines) and not lines[j + 1].rule:
                j += 1                  # the rule under the labels stays in the table
                continue
            if lines[j].rule or not _has_gutter(shared & _gaps(lines[j])):
                break
            shared &= _gaps(lines[j])
            j += 1
        if _has_gutter(shared) and j - i >= MIN_TABLE_LINES:
            if pending:
                out.append(_Unit("lines", pending))
                pending = []
            out.append(_Unit("table", lines[i:j]))
            i = j
        else:
            pending.append(lines[i])
            i += 1
    if pending:
        out.append(_Unit("lines", pending))
    return out


def _measure(lines: list[SourceLine]) -> int:
    """The column most prose lines end at: the 90th percentile of where the lines end."""
    ends = sorted(line.end_column for line in lines)
    return ends[int(len(ends) * 0.9)] if ends else 0


def _printed_blocks(unit: _Unit, measure: int) -> tuple[list[list[SourceLine]], bool]:
    """Join a chunk's lines into blocks. A line that fills the measure goes on into the next, and so does a long line whose
    sentence the next line takes up in lower case, or, outside a list, a short one straight after a full line. In a list,
    where most lines are short, a line that fills the measure goes on only into an indented line under it, as a name wrapped
    onto a second line."""
    content = [line for line in unit.lines if not line.rule]
    fills = [line.end_column >= max(measure - FILL_SLACK, MIN_FILL_COLUMN) for line in content]
    listing = len(content) >= 3 and sum(fills) * 2 < len(content)
    blocks: list[list[SourceLine]] = []
    for index, line in enumerate(content):
        previous = content[index - 1] if index else None
        # A short line straight after a full one, in prose, was broken early by the typist.
        broken = not listing and index >= 2 and fills[index - 2]
        joins = previous is not None and not _BULLET.match(line.stripped) and (
            _runs_on(previous, line, 0 if broken else MIN_FILL_COLUMN)
            or (fills[index - 1] and (not listing or line.indent > previous.indent)))
        if joins and blocks:
            blocks[-1].append(line)
        else:
            blocks.append([line])
    return blocks, listing


def _runs_on(previous: SourceLine, line: SourceLine, floor: int) -> bool:
    """A sentence left open on a line reaching `floor` and taken up in lower case on the next: a line wrapped short of the
    measure."""
    return previous.end_column >= floor and previous.stripped[-1] not in _SENTENCE_END and line.stripped[:1].islower()


def _column_spans(body: list[SourceLine], written: frozenset[str] = frozenset()) -> list[tuple[int, int]]:
    """The columns of a table: the stretches that some line uses, between gutters of two or more columns no line uses. A dot
    leader is gutter, since it often runs straight into the next column's figure."""
    texts = [_without_leaders(line.text, written).rstrip() for line in body]
    width = max((len(text) for text in texts), default=0)
    used = [any(c < len(text) and text[c] not in " \t" for text in texts) for c in range(width)]
    spans: list[tuple[int, int]] = []
    c = 0
    while c < width:
        if not used[c]:
            c += 1
            continue
        start = c
        while c < width and used[c]:
            c += 1
        if spans and start - spans[-1][1] < 2:
            spans[-1] = (spans[-1][0], c)
        else:
            spans.append((start, c))
    return spans


_FIELD = re.compile(r"\S+(?: \S+)*")
_LEADER = re.compile(r"\.{2,}|(?:\. ){2,}\.?")
# A leader typed straight after one of these keeps its first dot, as the word's own period: a common abbreviation, a word with
# a period inside, or a capitalised word of two to four letters with no vowel, such as "Pvt" or "Kft", which no English word
# is. Letter case keeps out "LLC" and "GmbH", which are not written with a period.
_ABBREVIATED = re.compile(r"(?:\b(?i:inc|ltd|ltda|co|cos|corp|bros|pty|pte|bhd|sdn|cia|mfg|assn|etc|jr|sr|no|nos|st)"
                          r"|[A-Za-z]\.[A-Za-z]{1,3}|\b[B-DF-HJ-NP-TV-Z][b-df-hj-np-tv-xz]{1,3})$")
# A period that cannot end a sentence: before a comma or semicolon, a word in lower case, or a gutter and the next column.
# Two spaces after a period are a sentence's spacing, as in `_gaps`.
_INNER_PERIOD = re.compile(r"\b([A-Za-z]{2,})\.(?=[,;]| [a-z]|[ \t]{3,}[^\s.])")
_LAST_WORD = re.compile(r"[A-Za-z]+$")


def _written_with_period(lines: list[SourceLine]) -> frozenset[str]:
    """Words the lines write with a period that cannot end a sentence, such as "Intl" in "Acme Intl., Ltd." or "PVT" in
    "Acme PVT.    India": abbreviations, whatever their letters."""
    return frozenset(match.group(1) for line in lines for match in _INNER_PERIOD.finditer(line.text))


_PERIOD_BEFORE_COMMA = re.compile(r"\b([A-Za-z]{2,})\.(?=[,;])")


def abbreviated_words(lines: list[SourceLine]) -> frozenset[str]:
    """Words a document writes anywhere with a period before a comma or semicolon, as "Acme Intl., Ltd." in its prose. Outside
    a table only this form marks abbreviations alone: a period before a word in lower case may be a slip of typing, and one
    before a wide gap a sentence's end or a section's number."""
    return frozenset(match.group(1) for line in lines for match in _PERIOD_BEFORE_COMMA.finditer(line.text))


def _without_leaders(text: str, written: frozenset[str] = frozenset()) -> str:
    """Dot leaders, runs of two or more dots or of dots and spaces, blanked to spaces column for column. A single period after
    a word is not a leader; when a leader runs on from an abbreviation such as "Inc", "Pvt" or "B.V", or from a word in
    `written`, its first dot is kept."""
    def blank(match: re.Match) -> str:
        word = _LAST_WORD.search(text, 0, match.start())
        keep = 1 if _ABBREVIATED.search(text, 0, match.start()) or (word and word.group(0) in written) else 0
        return match.group(0)[:keep] + " " * (len(match.group(0)) - keep)
    return _LEADER.sub(blank, text)


def _cells(line: SourceLine, spans: list[tuple[int, int]], written: frozenset[str] = frozenset()) -> list[str]:
    cells = [""] * len(spans)
    for match in _FIELD.finditer(_without_leaders(line.text, written)):
        a, b = match.span()
        overlap = [min(b, e) - max(a, s) for s, e in spans]
        best = max(range(len(spans)), key=lambda k: (overlap[k], -abs(spans[k][0] - a)))
        cells[best] = f"{cells[best]} {match.group(0)}".strip()
    return cells


@dataclass(frozen=True)
class TextTable:
    header_lines: tuple[str, ...]           # the lines read as column labels, as printed
    column_labels: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


_OPEN_END = re.compile(r"(?:[,&/(-]|\b(?:of|de|del|des|du|da|do|and|the|for|y|e|et|und|in|on|to|at|by|with|or))$",
                       re.IGNORECASE)
_TAKEN_UP = re.compile(r"&|(?:and|of)\b", re.IGNORECASE)


def _left_open(name: str) -> bool:
    """A name ending in a connector or a comma, or with a bracket it has not closed, as "Acme Laboratories (Puerto"."""
    return bool(_OPEN_END.search(name)) or name.count("(") > name.count(")") or name.count("[") > name.count("]")


def _rows(body: list[SourceLine], spans: list[tuple[int, int]], written: frozenset[str]) -> list[list[str]]:
    """One row per entry: a name wrapped onto more lines is joined, cell by cell. A line with only its first column filled
    goes on into the indented lines under it until one fills the other columns, or else ends the row above when it is
    indented further than that row, the row's name is left open, as after "of" or a comma or inside a bracket, or the line
    takes it up in lower case or with "&", "and" or "of". Where most rows are set apart by
    blank lines, such a line set solid under a row ends it too. In a table of three or more columns, a row whose last column
    is empty, as a contents entry whose title wraps before its page number, takes the lines that go on in the column it
    ended in, with its first column empty; lines above the first row to fill the first column are column labels, and are
    left as printed. A label such as "Subsidiaries:" is a row of its own. Otherwise a line filling any
    other column never joins one that does."""
    rows: list[list[str]] = []
    starts: list[SourceLine] = []
    labels: list[bool] = []
    open_head = False                   # the last row has only its first column so far
    gaps = [b.number - a.number for a, b in zip(body, body[1:])]
    spaced = len(gaps) >= 2 and sum(gap > 1 for gap in gaps) * 2 > len(gaps)
    for i, line in enumerate(body):
        cells = _cells(line, spans, written)
        first_only = bool(cells[0]) and not any(cells[1:])
        label = first_only and cells[0].endswith(":")
        heads = i + 1 < len(body) and body[i + 1].indent > line.indent
        solid = spaced and i > 0 and gaps[i - 1] == 1
        first = next((k for k, cell in enumerate(cells) if cell), 0)
        wraps = (len(spans) >= 3 and any(row[0] for row in rows) and first >= 1 and not rows[-1][-1] and not labels[-1]
                 and first == max((k for k, cell in enumerate(rows[-1]) if cell), default=-1))
        joins = bool(rows) and not label and (
            wraps or (open_head and line.indent > starts[-1].indent)
            or (first_only and not labels[-1] and (solid or not heads and (
                line.indent > starts[-1].indent or _left_open(rows[-1][0]) or cells[0][:1].islower()
                or bool(_TAKEN_UP.match(cells[0]))))))
        if joins:
            rows[-1] = [" ".join(filter(None, pair)) for pair in zip(rows[-1], cells)]
            open_head = open_head and first_only
            continue
        rows.append(cells)
        starts.append(line)
        labels.append(label)
        open_head = first_only and not label
    return rows


def table_rows(lines: list[SourceLine], find_header: bool = True,
               abbreviated: frozenset[str] = frozenset()) -> TextTable | None:
    """Column labels and rows of a plain-text table. Lines above a ruling line near its top are the column labels, each column's
    words read down; without one, or without `find_header`, there are no labels. The other lines are the rows, split where the
    columns' gutters are, with a name wrapped onto more lines joined into one row (`_rows`), and dot leaders dropped; a word
    in `abbreviated` (`abbreviated_words` of the whole document) keeps its period before a leader. None if the lines have
    fewer than two columns."""
    rules = [i for i, line in enumerate(lines) if line.rule]
    head = rules[0] if find_header and rules and rules[0] <= 6 and any(not line.rule for line in lines[rules[0]:]) else 0
    header = [line for line in lines[:head] if not line.rule]
    body = [line for line in lines[head:] if not line.rule]
    written = _written_with_period(lines) | abbreviated
    spans = _column_spans(body, written)
    if len(spans) < 2 or not body:
        return None
    labels = [" ".join(" ".join(parts).split()) for parts in zip(*(_cells(line, spans, written) for line in header))]
    return TextTable(tuple(" ".join(line.text.split()) for line in header), tuple(labels),
                     tuple(tuple(row) for row in _rows(body, spans, written)))


@dataclass(slots=True)
class _Context:
    measure: int
    near_break: set[int]            # line numbers of the first and last two content lines of each page
    pages: int
    shapes: Counter


def _centred(line: SourceLine, measure: int) -> bool:
    length = len(line.stripped)
    return (line.indent >= 8 and line.end_column < measure - 4
            and abs(line.indent + length / 2 - measure / 2) <= 8)


def _shape(text: str) -> str:
    return re.sub(r"\d+", "#", " ".join(text.split()))


def _classify(lines: list[SourceLine], text: str, first: bool, listing: bool, centred: bool, context: _Context) -> tuple[str, dict]:
    signals: dict = {}
    if len(lines) > 1:
        signals["printed_lines"] = len(lines)
        if _FOOTNOTE.match(text):
            return "footnote", signals
        return ("list_item" if _BULLET.match(text) else "paragraph"), signals
    line = lines[0]
    near = line.number in context.near_break
    if (_PAGE_NUMBER.match(text) and (near or (first and not listing))) or (near and _ROMAN_PAGE_NUMBER.match(text)):
        return "page_artifact", {"page_number": True}
    repeats = context.shapes[_shape(text)]
    if (len(text) <= 160 and near and repeats >= max(REPEATS_FOR_RUNNING_HEADER, context.pages / 2)
            and not _FORM_LABEL.search(text)):
        return "page_artifact", {"running_header": True}
    if line.underlined:
        signals["underline"] = True
    if centred:
        signals["centred"] = True
    if _FOOTNOTE.match(text):
        return "footnote", signals
    if _BULLET.match(text):
        return "list_item", signals
    letters = [c for c in text if c.isalpha()]
    plain = not letters or bool(_DATE_LINE.match(text)) or (text[0] == "(" and text[-1] == ")")
    if not plain and len(text) <= HEADING_MAX:
        capitals = len(letters) >= 2 and all(c.isupper() for c in letters)
        if line.underlined or _NUMBERED_HEADING.match(text) or centred or (capitals and (first or not listing)):
            return "heading", signals
    if listing:
        return ("paragraph" if len(text) > 80 else "text"), signals
    return ("paragraph" if len(text) > 80 or text[-1] in _SENTENCE_END else "text"), signals


def _centred_lines(unit: _Unit, measure: int) -> set[int]:
    """Lines set in the middle of the measure. A line that starts where the line before or after it starts is left-aligned,
    as in an address or a signature block placed to the right."""
    lines = [line for line in unit.lines if not line.rule]
    return {line.number for i, line in enumerate(lines) if _centred(line, measure)
            and not any(0 <= j < len(lines) and lines[j].indent == line.indent for j in (i - 1, i + 1))}


def _near_breaks(lines: list[SourceLine]) -> set[int]:
    content: list[SourceLine] = []
    breaks = [0]
    for line in lines:
        if line.page_break:
            breaks.append(len(content))         # the page starts at the next content line, which may be on this line
        if line.stripped and not line.rule:
            content.append(line)
    breaks.append(len(content))
    return {content[i].number for b in breaks for i in range(b - 2, b + 2) if 0 <= i < len(content)}


def _exclusions(lines: list[SourceLine], page_numbers: list[SourceLine]) -> list[Exclusion]:
    """SEC's tags, ruling lines, and the page numbers inside a block joined across them."""
    inside = {id(line) for line in page_numbers}
    found: list[Exclusion] = []
    for line in lines:
        ranges = list(line.tags)
        if line.rule or id(line) in inside:
            ranges += [m.span() for m in re.finditer(r"\S+", line.text)]
        for a, b in sorted(ranges):
            characters = visible_characters(line.raw[a:b])
            if characters:
                found.append(Exclusion("non_content", line.byte(a), line.byte(b), characters))
    return found


def _block_text(lines: list[SourceLine]) -> str:
    return normalise("\n".join("" if line.rule else line.text for line in lines))


def _span(lines: list[SourceLine]) -> tuple[int, int]:
    content = [line for line in lines if line.stripped and not line.rule] or lines
    return content[0].byte(content[0].indent), content[-1].byte(content[-1].end_column)


@dataclass(slots=True)
class _Raw:
    type: str
    lines: list[SourceLine]
    signals: dict
    table: TableInfo | None = None


_CLOSED = '.:;?!)"”’'           # as for joining passages across a printed page number


# Visibly open: a comma, a blank to fill in or a word in lower case. A lettered list entry such as "d." or "iv)" starts anew.
_OPEN_BEFORE_BLANK = re.compile(r"(?:[,_]|\b[a-z]+)$")
_ENUMERATOR = re.compile(r"^[a-z]{1,4}[.)]\s")


def _continuation(raw: _Raw, group: list[SourceLine], lines: list[SourceLine], index: dict[int, int]) -> str | None:
    """The signal of a paragraph the source split with nothing visible between the two pieces, a sentence left open before
    the split and one taken up in lower case after it, or None. At a page break with no page number or header printed at it,
    any open sentence goes on ("across_page_break"); on one page, across blank lines only, one visibly open, as before a
    line left blank to fill in ("across_blank_line")."""
    if raw.type not in {"paragraph", "text", "list_item"} or group[0].page_break:
        return None
    between = lines[index[id(raw.lines[-1])] + 1:index[id(group[0])]]
    before, after = _block_text(raw.lines), _block_text(group)
    if not between or any(line.stripped for line in between) or not after[:1].islower():
        return None
    if any(line.page_break for line in between):
        return "across_page_break" if before[-1] not in _CLOSED else None
    if any(line.tags for line in between) or not _OPEN_BEFORE_BLANK.search(before) or _ENUMERATOR.match(after):
        return None
    return "across_blank_line"


def _page_numbers_crossed(raws: list[_Raw], group: list[SourceLine], lines: list[SourceLine], index: dict[int, int]) -> int:
    """How many page numbers, such as a footer and the next page's header, stand between a list entry left open and a chunk
    taking it up in lower case after the break, or 0. Passages join only paragraphs and short lines across a page number, so
    the entry is one block here, with the page numbers left out of its text."""
    count = 0
    while count < len(raws) and raws[-1 - count].signals.get("page_number"):
        count += 1
    if not count or count == len(raws) or raws[-1 - count].type != "list_item":
        return 0
    numbers = {id(line) for raw in raws[-count:] for line in raw.lines}
    between = lines[index[id(raws[-1 - count].lines[-1])] + 1:index[id(group[0])]]
    before, after = _block_text(raws[-1 - count].lines), _block_text(group)
    crossed = any(line.page_break for line in between) and all(not line.stripped or id(line) in numbers for line in between)
    taken_up = after[:1].islower() and not _BULLET.match(after) and not _ENUMERATOR.match(after)
    return count if crossed and taken_up and before[-1] not in _CLOSED else 0


_OPEN_WORD = re.compile(r"\b[a-z]+$")


def _uncentre(raws: list[_Raw]) -> None:
    """A line read as a heading only for being centred, such as a paragraph's first line set under a wide indent, is text
    when it ends in a word in lower case that the next block takes up in lower case. A centred line ending in a comma, as a
    party's name above "as Agent" on a signature page, stays a heading."""
    raw = next((raw for raw in reversed(raws) if raw.type != "page_artifact"), None)
    if raw is None or raw.type != "heading" or dict(raw.signals) != {"centred": True}:
        return
    text = _block_text(raw.lines)
    if _OPEN_WORD.search(text) and not _NUMBERED_HEADING.match(text):
        raw.type = "paragraph" if len(text) > 80 else "text"


def text_blocks(content: bytes, encoding: str) -> tuple[list[_Raw], list[Exclusion]]:
    lines = source_lines(content, encoding)
    index = {id(line): i for i, line in enumerate(lines)}
    units = [part for unit in _units(lines) for part in (_split_aligned(unit) if unit.kind == "lines" else [unit])]
    prose = [line for unit in units if unit.kind == "lines" for line in unit.lines if not line.rule]
    pages = 1 + sum(line.page_break for line in lines)
    context = _Context(_measure(prose), _near_breaks(lines), pages, Counter(_shape(line.stripped) for line in prose))
    abbreviated = abbreviated_words(lines)
    raws: list[_Raw] = []
    page_numbers: list[SourceLine] = []
    for unit in units:
        if unit.kind == "table":
            body = [line for line in unit.lines if not line.rule]
            if not body or not _block_text(unit.lines):
                continue
            read = table_rows(unit.lines, abbreviated=abbreviated)
            columns = len(read.rows[0]) if read else 1
            info = TableInfo(len(body), columns, visible_characters(_block_text(unit.lines)))
            raws.append(_Raw("table", unit.lines, {"edgar_table" if unit.edgar else "aligned_columns": True}, info))
            continue
        groups, listing = _printed_blocks(unit, context.measure)
        centred = _centred_lines(unit, context.measure)
        for position, group in enumerate(groups):
            text = _block_text(group)
            if not text:
                continue                    # invisible characters only, such as a byte-order mark
            kind, signals = _classify(group, text, position == 0, listing, group[0].number in centred, context)
            if kind in {"paragraph", "text"} and text[:1].islower() and group[0].number not in centred:
                _uncentre(raws)
            across = _continuation(raws[-1], group, lines, index) if position == 0 and raws else None
            crossed = position == 0 and kind in {"paragraph", "text"} and not across and _page_numbers_crossed(
                raws, group, lines, index)
            if crossed:
                page_numbers += [line for raw in raws[-crossed:] for line in raw.lines]
                del raws[-crossed:]
                across = "across_page_number"
            if across:
                joined = raws[-1].lines + group
                kind, signals = _classify(joined, _block_text(joined), False, listing, False, context)
                raws[-1] = _Raw(kind, joined, {**signals, across: True})
                continue
            if kind in {"paragraph", "text"} and raws and raws[-1].type in {"table", "footnote"} and _TABLE_NOTE.match(text):
                kind = "footnote"           # numbered notes straight under a table
            raws.append(_Raw(kind, group, signals))
    return raws, _exclusions(lines, page_numbers)


def extract_text(document: Document, *, role: str) -> UnstructuredDocument:
    """A plain-text document to blocks under TEXT_RULESET. `role` is as for `extract`. A PDF is refused."""
    if role not in ROLES:
        raise LinkgraphError(f"role: {role!r} is not one of {sorted(ROLES)}")
    if document.content[:5] == b"%PDF-":
        raise LinkgraphError(f"{document.ref.name}: a PDF is not supported by {TEXT_RULESET}")
    content, removed = without_delivery_script(document.content)
    content_hash = sha256(content)
    _, encoding = decode(content)
    raws, excluded = text_blocks(content, encoding)
    blocks: list[UnstructuredBlock] = []
    for raw in raws:
        text = _block_text(raw.lines)
        start, end = _span(raw.lines)
        blocks.append(UnstructuredBlock(block_id(content_hash, TEXT_RULESET, start, end), len(blocks), raw.type, text,
                                        sha256(text.encode("utf-8")), SourceSpan(start, end, f"/line[{raw.lines[0].number}]"),
                                        frozen_signals(raw.signals), raw.table))
    source = SourceRef(document.ref.id, document.ref.name, role, document.size, document.ref.filing)
    frozen_blocks, frozen_excluded = tuple(blocks), tuple(excluded)
    return UnstructuredDocument(source, content_hash, removed, TEXT_RULESET, encoding, frozen_blocks, frozen_excluded,
                                content_digest(source, content_hash, TEXT_RULESET, encoding, frozen_blocks, frozen_excluded))
