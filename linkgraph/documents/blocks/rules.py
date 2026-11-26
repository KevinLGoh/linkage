"""Block rules, ruleset unstructured_v2 (design sections 4 to 6): tree to ordered blocks plus an account of everything left
out. Rules read signals and document shape only, never financial meaning. They read the tree type and nothing
parser-specific, so benchmarks/parsing/ can run them over other parsers' trees as a differential check."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field

from ...core.errors import LinkgraphError
from .tree import Element, Text, dom_path, visible_characters

BLOCK_TAGS = {"address", "article", "aside", "blockquote", "body", "center", "dd", "details", "dir", "div", "dl", "dt",
              "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "html",
              "li", "main", "menu", "nav", "ol", "p", "pre", "section", "td", "th", "tr", "ul", "tbody", "thead", "tfoot",
              "caption", "#root"}
SKIP_TAGS = {"head", "script", "style", "title", "meta", "link", "noscript", "template", "ix:header"}
HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BULLETS = "•·●▪◦‣■▫○"
_MARKER_ONLY = re.compile(rf"^(?:[{BULLETS}]|\(?[0-9]{{1,2}}\)|\([a-z]{{1,3}}\)|[*†‡§])$")
_BULLET_LINE = re.compile(rf"^[{BULLETS}]")
_FOOTNOTE_LINE = re.compile(r"^(?:\(\d{1,2}\)|\([a-z]\)|[*†‡])\s*\S")
_PAGE_NUMBER = re.compile(r"^(?:page\s+)?(?:[A-Z]\s*-?\s*)?\d{1,3}$", re.IGNORECASE)
_DATE_LINE = re.compile(r"^(?:[A-Z][a-z]+ \d{1,2}, \d{4})(?: [A-Z][a-z]+ \d{1,2}, \d{4})*$")
_SENTENCE_END = ".:;?!"
_NUMBERED_NOTE = re.compile(r"^(?:\(\d{1,2}\)|\([a-z]\)|[*†‡]|\d{1,2}\s+[A-Z])")
_NOTE_LEAD = re.compile(r"^note\s+\d+[a-z]?[.:]?$", re.IGNORECASE)
_CONTINUED = re.compile(r"\(continued\)$", re.IGNORECASE)
_GLOSSARY_LINE = re.compile(r"^[A-Z][A-Za-z0-9.&/-]{1,14}: [A-Z]")
_HEADER_MAX = 160
# Digits, commas and points with a digit among them, in their signs. Written so that there is one way to read a cell:
# the commas and points before the first digit, the digit, then the rest. As "[\d,.]*\d[\d,.]*" it said the same and
# could be read as many ways as the cell has digits, each tried in turn when a cell of digits ends in something else:
# 20,000 digits and a letter took six seconds.
_NUMERIC_CELL = re.compile(r"^[$€£¥(]*\s*[,.]*\d[\d,.]*\s*[)%]*$|^[—–-]+$")
# The paths of a document's blocks may come to this many characters before it is refused (parse_blocks). The largest
# of the 75 filings in the corpus comes to under a megabyte.
MAX_PATH_CHARACTERS = 32_000_000
_ITEM_HEADING = re.compile(r"^(?:part\s+[ivx0-9]+\b|item\s*\d+[ab]?\s*[.:—–-]?\s*[A-Z\[])", re.IGNORECASE)
_NOTE_HEADING = re.compile(r"^note\s+\d+\s*[—–:.-]", re.IGNORECASE)
_SPACE = re.compile(r"[\s ]+")
_INVISIBLE = re.compile("[­​﻿]")
PROSE_TYPES = {"heading", "paragraph", "list_item", "footnote", "text"}


@dataclass(slots=True)
class Block:
    type: str
    text: str
    start: int | None = None
    end: int | None = None
    table_text: str = ""        # data-table contents: counted for coverage, never prose
    dom_path: str = ""
    signals: dict = field(default_factory=dict)
    rows: int = 0
    columns: int = 0


@dataclass(slots=True)
class Line:
    text: str
    start: int | None
    end: int | None
    bold: bool = False
    italic: bool = False
    underline: bool = False
    heading_tag: bool = False
    pre: bool = False
    size: str = ""
    artifact: bool = False
    centred: bool = False
    caption: bool = False
    layout: bool = False
    table_note: bool = False
    printed_lines: int = 1
    element: Element | None = None


@dataclass(slots=True)
class _Break:
    """A page-break marker between lines."""


@dataclass(slots=True)
class _Table:
    start: int | None
    end: int | None
    text: str
    rows: int = 0
    columns: int = 0
    element: Element | None = None


@dataclass(slots=True)
class Excluded:
    reason: str
    start: int | None
    end: int | None
    characters: int


@dataclass(slots=True)
class _Style:
    bold: bool = False
    italic: bool = False
    underline: bool = False
    pre: bool = False
    size: str = ""
    heading: bool = False
    centred: bool = False
    caption: bool = False


@dataclass(slots=True)
class _Run:
    pieces: list = field(default_factory=list)      # (text, start, end, style, element)


def normalise(text: str) -> str:
    return _SPACE.sub(" ", _INVISIBLE.sub("", text)).strip()


def _subtree_text(element: Element) -> list[Text]:
    found: list[Text] = []
    for child in element.children:
        if isinstance(child, Text):
            found.append(child)
        else:
            found.extend(_subtree_text(child))
    return found


def _style_of(element: Element, parent: _Style) -> _Style:
    css = element.attrs.get("style", "").lower().replace(" ", "")
    tag = element.tag
    weight = re.search(r"font-weight:([a-z0-9]+)", css)
    bold = parent.bold
    if weight:
        bold = weight.group(1) in {"bold", "bolder", "600", "700", "800", "900"}
    elif tag in {"b", "strong"}:
        bold = True
    italic = parent.italic or tag in {"i", "em"} or "font-style:italic" in css
    underline = parent.underline or tag == "u" or "text-decoration:underline" in css
    # Exactly `pre`: `pre-wrap` is ordinary flowing text and must not switch on printed-line merging.
    pre = parent.pre or bool(re.search(r"white-space:pre(;|$)", css)) or tag == "pre"
    size_match = re.search(r"font-size:([0-9.]+[a-z%]*)", css)
    size = size_match.group(1) if size_match else parent.size
    if not size_match and tag == "font" and element.attrs.get("size"):
        size = f"font{element.attrs['size']}"       # the old <font size="1"> scale, kept distinct from CSS sizes
    align = re.search(r"text-align:([a-z]+)", css)
    if align:
        centred = align.group(1) == "center"
    else:
        centred = parent.centred or tag == "center" or element.attrs.get("align", "").lower() == "center"
    return _Style(bold, italic, underline, pre, size,
                  parent.heading or tag in HEADING_TAGS, centred, parent.caption or tag in {"caption", "figcaption"})


def _hidden_reason(element: Element) -> str | None:
    if element.tag == "ix:header":
        return "ixbrl_header"
    if element.tag in SKIP_TAGS:
        return "non_content"
    css = element.attrs.get("style", "").lower().replace(" ", "")
    if "hidden" in element.attrs or "display:none" in css or "visibility:hidden" in css:
        return "hidden"
    return None


def _page_break(element: Element) -> bool:
    if element.tag == "hr":
        return True
    css = element.attrs.get("style", "").lower().replace(" ", "")
    return "page-break-after:always" in css or "page-break-before:always" in css or "break-after:page" in css


def _has_block(element: Element, memo: dict[int, bool]) -> bool:
    """Whether a block or a table is anywhere inside the element. It used to ask each child in turn by calling itself,
    from inside any(), and Python allows only about 3,300 such calls one inside another whatever the limit on calls is
    set to: a few thousand <font> tags left open, one inside the next, ended the reading with RecursionError. The
    elements are gone through here on a list of their own, and the answer is the same."""
    key = id(element)
    if key in memo:
        return memo[key]
    waiting = [element]
    while waiting:
        node = waiting[-1]
        found, asked = False, False
        for child in node.children:
            if not isinstance(child, Element):
                continue
            if child.tag in BLOCK_TAGS or child.tag == "table" or memo.get(id(child)):
                found = True
                break
            if id(child) not in memo:
                waiting.append(child)       # answer for this child first, then come back to its parent
                asked = True
                break
        if not asked:
            memo[id(node)] = found
            waiting.pop()
    return memo[key]


class _Collector:
    def __init__(self) -> None:
        self.memo: dict[int, bool] = {}
        self.excluded: list[Excluded] = []

    def _exclude(self, element: Element, reason: str) -> None:
        texts = [t for t in _subtree_text(element) if visible_characters(t.text)]
        self.excluded.append(Excluded(reason, texts[0].start if texts else None, texts[-1].end if texts else None,
                                      sum(visible_characters(t.text) for t in texts)))

    def _flush(self, run: _Run, out: list) -> None:
        pieces = [p for p in run.pieces if p[0]]
        run.pieces = []
        text = normalise("".join(p[0] for p in pieces))
        if not text:
            return
        visible = [p for p in pieces if normalise(p[0])]
        starts = [p[1] for p in visible]
        ends = [p[2] for p in visible]
        out.append(Line(text, None if None in starts else starts[0], None if None in ends else ends[-1],
                        bold=all(p[3].bold for p in visible), italic=all(p[3].italic for p in visible),
                        underline=all(p[3].underline for p in visible), heading_tag=all(p[3].heading for p in visible),
                        pre=any(p[3].pre for p in visible), size=visible[0][3].size,
                        centred=all(p[3].centred for p in visible), caption=all(p[3].caption for p in visible),
                        element=visible[0][4]))

    def walk(self, element: Element, style: _Style, run: _Run, out: list) -> None:
        for child in element.children:
            if isinstance(child, Text):
                run.pieces.append((child.text, child.start, child.end, style, element))
                continue
            reason = _hidden_reason(child)
            if reason is not None:
                self._exclude(child, reason)
                continue
            if child.tag == "br":
                self._flush(run, out)
                continue
            child_style = _style_of(child, style)
            if _page_break(child):
                self._flush(run, out)
                out.append(_Break())
                if child.tag == "hr":
                    continue
            if child.tag == "table":
                self._flush(run, out)
                self.table(child, child_style, out)
            elif child.tag in BLOCK_TAGS or _has_block(child, self.memo):
                self._flush(run, out)
                self.walk(child, child_style, run, out)
                self._flush(run, out)
            else:
                self.walk(child, child_style, run, out)

    def _rows(self, table: Element) -> tuple[list[Element], list]:
        """The table's rows, and anything else it holds directly: captions, stray text, cells with no row."""
        rows: list[Element] = []
        other: list = []

        def scan(node: Element) -> None:
            for child in node.children:
                if isinstance(child, Text):
                    other.append(child)
                elif child.tag == "tr":
                    rows.append(child)
                elif child.tag in {"thead", "tbody", "tfoot"}:
                    scan(child)
                else:
                    other.append(child)
        scan(table)
        return rows, other

    def _stray(self, parent: Element, nodes: list, style: _Style, out: list) -> None:
        """Content the table model has no place for is still content: it goes through as ordinary lines."""
        holder = Element(parent.tag, children=nodes, parent=parent.parent, index=parent.index)
        run = _Run()
        self.walk(holder, style, run, out)
        self._flush(run, out)

    def table(self, table: Element, style: _Style, out: list) -> None:
        rows, stray = self._rows(table)
        self._stray(table, stray, style, out)
        grid: list[list[list]] = []
        for row in rows:
            cells = []
            row_style = _style_of(row, style)
            stray_in_row: list = []
            for cell in row.children:
                if isinstance(cell, Element) and cell.tag in {"td", "th"}:
                    collected: list = []
                    run = _Run()
                    self.walk(cell, _style_of(cell, row_style), run, collected)
                    self._flush(run, collected)
                    # An <hr> in a cell is a ruling line under a figure, not a page break.
                    collected = [x for x in collected if not isinstance(x, _Break)]
                    if collected:
                        cells.append(collected)
                else:
                    stray_in_row.append(cell)
            if stray_in_row:
                collected = []
                self._stray(row, stray_in_row, row_style, collected)
                collected = [x for x in collected if not isinstance(x, _Break)]
                if collected:
                    cells.append(collected)
            if cells:
                grid.append(cells)
        if not grid:
            return
        lines_only = all(isinstance(item, Line) for row in grid for cell in row for item in cell)
        notes = [lines_only and _is_note_row(row) for row in grid]
        if lines_only and _is_data_table([row for row, note in zip(grid, notes) if not note]):
            self._emit_data_table(table, grid, notes, out)
            return
        for row in grid:
            if all(len(cell) == 1 and isinstance(cell[0], Line) for cell in row):
                out.append(_row_line(row))
            else:
                for cell in row:
                    for item in cell:
                        if isinstance(item, Line):
                            item.layout = True
                    out.extend(cell)

    def _emit_data_table(self, table: Element, grid: list, notes: list[bool], out: list) -> None:
        """Figures stay in table blocks. A note row between them becomes prose, splitting the table so blocks stay in
        source order and no byte belongs to two blocks."""
        segment: list = []

        def flush() -> None:
            if segment:
                lines = [item for row in segment for cell in row for item in cell]
                starts, ends = [x.start for x in lines], [x.end for x in lines]
                out.append(_Table(None if None in starts else starts[0], None if None in ends else ends[-1],
                                  " ".join(x.text for x in lines), len(segment), max(len(row) for row in segment), table))
                segment.clear()

        for row, note in zip(grid, notes):
            if not note:
                segment.append(row)
                continue
            flush()
            if all(len(cell) == 1 for cell in row):
                line = _row_line(row)
                line.table_note = True
                out.append(line)
            else:
                for cell in row:
                    for item in cell:
                        item.table_note = True
                        out.append(item)
        flush()


def _row_line(row: list) -> Line:
    """A row of single-line cells read as one line: a bullet and its text, or an item number and its title."""
    lines = [cell[0] for cell in row]
    starts, ends = [x.start for x in lines], [x.end for x in lines]
    return Line(" ".join(x.text for x in lines), None if None in starts else starts[0],
                None if None in ends else ends[-1], bold=all(x.bold for x in lines),
                italic=all(x.italic for x in lines), underline=all(x.underline for x in lines),
                heading_tag=all(x.heading_tag for x in lines), pre=any(x.pre for x in lines),
                size=lines[0].size, centred=all(x.centred for x in lines),
                caption=all(x.caption for x in lines), layout=True, element=lines[0].element)


def _is_note_row(row: list) -> bool:
    """A row holding one piece of prose and no figures: a numbered footnote, or a full sentence under the table."""
    texts = [" ".join(x.text for x in cell) for cell in row]
    # A short lead such as "Note 6." labels the note. A figure beside the text makes it a table row, however long it is.
    leads = [t for t in texts[:-1] if _MARKER_ONLY.match(t) or (len(t.split()) <= 2 and not any(c.isdigit() for c in t))
             or _NOTE_LEAD.match(t)]
    if len(leads) != len(texts) - 1:
        return False
    text = texts[-1]
    words = len(text.split())
    if (leads or _NUMBERED_NOTE.match(text)) and words >= 4 and (_MARKER_ONLY.match(leads[0]) if leads else True):
        return True
    return words >= 8 and text[-1] == "."


def _is_data_table(grid: list[list[list]]) -> bool:
    """Layout tables hold prose in one or two cells per row; data tables hold figures or several real columns."""
    if len(grid) < 2:
        return False
    texts = [[" ".join(x.text for x in cell) for cell in row] for row in grid]
    total = sum(len(t) for row in texts for t in row)
    cells = sum(len(row) for row in texts)
    if total / cells > 200:
        return False
    with_figures = sum(1 for row in texts if len(row) >= 2 and any(_NUMERIC_CELL.match(t) for t in row[1:]))
    wide = sum(1 for row in texts if len(row) >= 3)
    return with_figures >= 2 or wide >= 2


def _mark_artifacts(items: list) -> None:
    lines = [x for x in items if isinstance(x, Line)]
    shape = Counter(re.sub(r"\d+", "#", x.text) for x in lines if len(x.text) <= _HEADER_MAX)
    boundary = [isinstance(x, _Break) or (isinstance(x, Line) and bool(_PAGE_NUMBER.match(x.text))) for x in items]
    for i, item in enumerate(items):
        if not isinstance(item, Line) or item.table_note:
            continue
        if _PAGE_NUMBER.match(item.text):
            item.artifact = True
        elif len(item.text) > _HEADER_MAX:
            continue
        elif _CONTINUED.search(item.text) and shape[re.sub(r"\d+", "#", item.text)] >= 2:
            item.artifact = True        # "(continued)" says it repeats, wherever the page boundary falls
        elif shape[re.sub(r"\d+", "#", item.text)] >= 4 and any(boundary[max(0, i - 3):i + 4]):
            item.artifact = True


def _merge_markers(items: list) -> list:
    out: list = []
    pending: Line | None = None
    for item in items:
        if pending is not None and isinstance(item, Line):
            item = Line(f"{pending.text} {item.text}", pending.start, item.end, item.bold, item.italic, item.underline,
                        item.heading_tag, item.pre, item.size, centred=item.centred, caption=item.caption,
                        layout=item.layout or pending.layout, element=pending.element)
            pending = None
        elif pending is not None:
            out.append(pending)
            pending = None
        if isinstance(item, Line) and _MARKER_ONLY.match(item.text):
            pending = item
        else:
            out.append(item)
    if pending is not None:
        out.append(pending)
    return out


def _merge_printed_lines(items: list) -> list:
    """Rebuild paragraphs where a document has one element per printed line, such as TSMC's 20-F. A line that fills the
    measure continues into the next line with the same style; a short line ends its paragraph."""
    lines = [x for x in items if isinstance(x, Line)]
    if not lines or sum(x.pre for x in lines) / len(lines) < 0.5:
        return items
    lengths = sorted(len(x.text) for x in lines)
    measure = lengths[int(len(lengths) * 0.9)]
    out: list = []
    last_printed = 0        # length of the previous printed line, not of the paragraph built so far
    for item in items:
        previous = out[-1] if out else None
        # Narrow columns never reach the measure, so a sentence still open and a lower-case start also continue a line.
        continues = (isinstance(item, Line) and isinstance(previous, Line)
                     and (last_printed >= 0.75 * measure
                          or (previous.text[-1] not in _SENTENCE_END and item.text[0].islower())))
        if (continues and not item.artifact and not previous.artifact and previous.size == item.size
                and previous.bold == item.bold and not _BULLET_LINE.match(item.text)):
            previous.text = f"{previous.text} {item.text}"
            previous.end = None if previous.end is None or item.end is None else item.end
            previous.printed_lines += 1
        else:
            out.append(item)
        last_printed = len(item.text) if isinstance(item, Line) else 0
    return out


def _points(size: str) -> float | None:
    match = re.fullmatch(r"([0-9.]+)(pt|px)", size)
    if not match:
        return None
    return float(match.group(1)) * (0.75 if match.group(2) == "px" else 1)


def _body_size(items: list) -> float | None:
    """The size most of the document's text is set in."""
    weights: Counter = Counter()
    for item in items:
        if isinstance(item, Line):
            points = _points(item.size)
            if points is not None:
                weights[points] += len(item.text)
    return weights.most_common(1)[0][0] if weights else None


def _classify(line: Line, body_size: float | None = None) -> str:
    text = line.text
    if line.artifact:
        return "page_artifact"
    if line.caption:
        return "caption"
    if _BULLET_LINE.match(text):
        return "list_item"
    if _FOOTNOTE_LINE.match(text) or line.table_note:
        return "footnote"
    letters = [c for c in text if c.isalpha()]
    # A signature date, a bare year, a parenthetical label or a glossary entry is not a heading, however it is styled.
    if (_DATE_LINE.match(text) or not letters or (text[0] == "(" and text[-1] == ")") or _GLOSSARY_LINE.match(text)):
        return "text"
    if line.italic and not line.bold and not line.underline and len(text) > 150:
        return "paragraph"      # a whole passage set in italics
    if line.heading_tag:
        return "heading"
    if len(text) <= 200 and (_ITEM_HEADING.match(text) or _NOTE_HEADING.match(text)):
        return "heading"
    if len(text) <= 300 and (line.bold or line.italic or line.underline):
        return "heading"
    if len(text) <= 150 and all(c.isupper() for c in letters):
        return "heading"
    # Title case alone is weak evidence, and in a layout table it is usually a name or a job title, unless it is also
    # set larger than the body text.
    points = _points(line.size)
    larger = points is not None and body_size is not None and points > body_size
    if len(text) <= 80 and text[-1] not in ".;:," and (not line.layout or larger):
        words = [w for w in text.split() if w[0].isalpha() and len(w) > 3]
        if words and sum(w[0].isupper() for w in words) / len(words) >= 0.6:
            return "heading"
    if len(text) > 80 or text[-1] in ".:;?!":
        return "paragraph"
    return "text"


def _signals(line: Line) -> dict:
    signals: dict = {}
    for name in ("bold", "italic", "underline", "centred"):
        if getattr(line, name):
            signals[name] = True
    if line.heading_tag:
        signals["heading_tag"] = True
    if line.layout:
        signals["layout_table"] = True
    if line.size:
        signals["font_size"] = line.size
    if line.table_note:
        signals["table_note"] = True
    if line.printed_lines > 1:
        signals["printed_lines"] = line.printed_lines
    return signals


def parse_blocks(root: Element) -> tuple[list[Block], list[Excluded]]:
    collector = _Collector()
    items: list = []
    run = _Run()
    collector.walk(root, _Style(), run, items)
    collector._flush(run, items)
    items = _merge_markers(items)
    _mark_artifacts(items)
    items = _merge_printed_lines(items)
    body_size = _body_size(items)
    blocks: list[Block] = []
    paths = 0
    for item in items:
        if isinstance(item, Line):
            blocks.append(Block(_classify(item, body_size), item.text, item.start, item.end, dom_path=dom_path(item.element),
                                signals=_signals(item)))
        elif isinstance(item, _Table):
            blocks.append(Block("table", "", item.start, item.end, item.text, dom_path=dom_path(item.element),
                                rows=item.rows, columns=item.columns))
        else:
            continue
        # Every block records the path from the root to itself, so a document of many blocks nested deep is as much
        # work, and as much output, as the two multiplied: 20,000 paragraphs each one <font> deeper than the last took
        # half a minute, and their paths came to two gigabytes. A real filing's paths come to under a megabyte.
        paths += len(blocks[-1].dom_path)
        if paths > MAX_PATH_CHARACTERS:
            raise LinkgraphError(f"the document's blocks sit so deep that the paths to them pass {MAX_PATH_CHARACTERS:,} characters after "
                             f"{len(blocks):,} blocks, so it is not read. This is markup left open over and over.")
    excluded = collector.excluded + [Excluded(d.reason, d.start, d.end, d.characters) for d in root.discarded or []]
    excluded.sort(key=lambda e: (e.start is None, e.start or 0, e.end or 0, e.reason))
    return blocks, excluded


def blocks_from_tree(root: Element) -> list[Block]:
    return parse_blocks(root)[0]


def digest(blocks: list[Block]) -> str:
    rows = [[b.type, b.text, b.start, b.end, b.table_text] for b in blocks]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
