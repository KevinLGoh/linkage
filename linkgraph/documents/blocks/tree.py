"""HTML to a small tree with byte positions, on the pinned copy of html.parser in _html_parser (selected by the U1 benchmark
because it alone reports source positions). The block rules read this tree and nothing parser-specific, so benchmarks/parsing/ can
feed them other parsers' trees as a differential check. Positions are None only on those tooling trees, never here."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field

from ...core.errors import LinkgraphError
from ._html_parser import HTMLParser

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
TABLE_TAGS = {"table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption", "colgroup"}
CLOSES_P = {"p", "div", "table", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "hr", "center"}
_P_SCOPE = {"td", "th", "table", "body", "div", "li", "blockquote"}

_NOT_COUNTED = re.compile("[\\s\u00a0\u00ad\u200b\ufeff]+")

# Filing HTML nests deeply when tags are unclosed; the tree and the rules recurse over it.
sys.setrecursionlimit(100_000)

# How deep elements may nest before a document is refused. The deepest of the 75 filings in the corpus is 27, an
# exhibit from 2007 with its tags left open, and markup that is only careless can go far past that, so the limit is
# set where the reading itself stops: the rules go down the tree by calling themselves, a few calls to a level, and
# the limit on calls above allows no more than this. Beyond it the error would be Python's own, which is not a
# refusal. A document this deep is refused long before, if it also has much in it: see rules.MAX_PATH_CHARACTERS.
MAX_DEPTH = 10_000

# What _close_implied asks of the open elements, each answered by the nearest one whose tag is in the set: is a
# paragraph open, or is something in the way that keeps one from being closed; and the same for a cell, a row and a
# list item. The builder keeps the positions of those elements as it goes (_StdlibBuilder._nearest).
_ASKED = {"p": {"p"} | _P_SCOPE, "cell": {"td", "th", "tr", "table"}, "row": {"tr", "table"}, "li": {"li", "ul", "ol", "table"}}


@dataclass(slots=True)
class Text:
    text: str
    start: int | None = None
    end: int | None = None


@dataclass(slots=True)
class Element:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list = field(default_factory=list)
    parent: "Element | None" = None
    index: int = 1              # 1-based position among same-named siblings, for the DOM path
    discarded: list | None = None   # root only: markup that never reached the tree (Discarded)


@dataclass(slots=True)
class Discarded:
    reason: str                 # comment, declaration or unparsed_markup
    start: int
    end: int | None
    characters: int


def visible_characters(text: str) -> int:
    """Characters that count for conservation: whitespace and invisible format characters do not."""
    return len(_NOT_COUNTED.sub("", text))


def dom_path(element: Element | None) -> str:
    parts: list[str] = []
    while element is not None and element.parent is not None:
        parts.append(f"{element.tag}[{element.index}]")
        element = element.parent
    return "/" + "/".join(reversed(parts))


def decode(raw: bytes) -> tuple[str, str]:
    """Strict UTF-8, else cp1252, else latin-1: deterministic, and every candidate reads the same characters."""
    for encoding in ("utf-8", "cp1252"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1"), "latin-1"


class _ByteMap:
    """Character offset to byte offset, in sublinear time: filings can hold megabytes on one line."""

    STEP = 4096

    def __init__(self, text: str, encoding: str) -> None:
        self.text = text
        self.encoding = encoding
        self.table: list[int] = []
        if encoding == "utf-8":
            total = 0
            for i in range(0, len(text), self.STEP):
                self.table.append(total)
                total += len(text[i:i + self.STEP].encode("utf-8"))

    def __call__(self, char_offset: int) -> int:
        if self.encoding != "utf-8":
            return char_offset          # single-byte encodings
        chunk = char_offset // self.STEP
        if chunk >= len(self.table):
            return self.table[-1] + len(self.text[(len(self.table) - 1) * self.STEP:char_offset].encode("utf-8")) \
                if self.table else 0
        return self.table[chunk] + len(self.text[chunk * self.STEP:char_offset].encode("utf-8"))


class _StdlibBuilder(HTMLParser):
    """html.parser events to a tree. Text ends where the next event begins, which is exact even with entities."""

    def __init__(self, text: str, encoding: str) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Element("#root", discarded=[])
        self.stack = [self.root]
        self._sibling_counts: list[dict[str, int]] = [{}]
        # The open elements were searched from the innermost outwards at every tag: for a paragraph to close, for the
        # element an end tag names. A document that leaves its tags open makes that search as long as the document, at
        # every tag: 20,000 unclosed <font> tags, each with a paragraph in it, took half a minute, and 100,000 would
        # take hours. What each search was for is kept here as the elements open and close, so no search is longer
        # than what it closes. The tree that comes out is the same.
        self._open: dict[str, int] = {}                     # how many elements of each tag are open
        self._since_table: list[dict[str, int]] = [{}]      # the same, of those opened since the innermost open table
        self._nearest: dict[str, list[int]] = {asked: [] for asked in _ASKED}   # stack positions, innermost last
        self._source_length = len(text)
        self._byte_offset = _ByteMap(text, encoding)
        self._source_lines = [0]
        position = text.find("\n")
        while position >= 0:
            self._source_lines.append(position + 1)
            position = text.find("\n", position + 1)
        self._open_text: tuple[Text, int] | None = None
        self._open_discard: Discarded | None = None

    def _source_position(self) -> int:
        line, column = self.getpos()
        return self._source_lines[line - 1] + column

    def _discard(self, reason: str, data: str) -> None:
        self._finish_open_text()
        self._open_discard = Discarded(reason, self._byte_offset(self._source_position()), None, visible_characters(data))
        self.root.discarded.append(self._open_discard)

    def handle_discarded(self, data: str) -> None:
        self._discard("unparsed_markup", data)

    def _finish_open_text(self, at: int | None = None) -> None:
        if self._open_discard is not None:
            self._open_discard.end = self._byte_offset(self._source_position() if at is None else at)
            self._open_discard = None
        if self._open_text is not None:
            node, _ = self._open_text
            node.end = self._byte_offset(self._source_position() if at is None else at)
            self._open_text = None

    def _push_element(self, element: Element) -> None:
        position = len(self.stack)
        tag = element.tag
        self.stack.append(element)
        self._sibling_counts.append({})
        self._open[tag] = self._open.get(tag, 0) + 1
        self._since_table[-1][tag] = self._since_table[-1].get(tag, 0) + 1
        if tag == "table":
            self._since_table.append({})        # what opens from here on is inside this table
        for asked, tags in _ASKED.items():
            if tag in tags:
                self._nearest[asked].append(position)
        if position >= MAX_DEPTH:
            raise LinkgraphError(f"the document nests its elements more than {MAX_DEPTH:,} deep, at <{tag}>, so it is not read. "
                             "The deepest filing read so far nests 27 deep: this is markup left open over and over.")

    def _pop_elements(self, index: int) -> None:
        for element in reversed(self.stack[index:]):
            if element.tag == "table":
                self._since_table.pop()          # everything opened inside it has just gone
            self._since_table[-1][element.tag] -= 1
            self._open[element.tag] -= 1
        for positions in self._nearest.values():
            while positions and positions[-1] >= index:
                positions.pop()
        del self.stack[index:]
        del self._sibling_counts[index:]

    def _nearest_is(self, asked: str, tags: set[str]) -> int | None:
        """The position of the nearest open element that answers `asked`, if its tag is one of `tags`. None if the
        nearest is one that is in the way, or there is none."""
        positions = self._nearest[asked]
        return positions[-1] if positions and self.stack[positions[-1]].tag in tags else None

    def _close_implied(self, tag: str) -> None:
        if tag in CLOSES_P:
            open_paragraph = self._nearest_is("p", {"p"})
            if open_paragraph is not None:
                self._pop_elements(open_paragraph)
        asked, closing = {"td": ("cell", {"td", "th"}), "th": ("cell", {"td", "th"}), "tr": ("row", {"tr"}), "li": ("li", {"li"})}.get(tag, ("", set()))
        if asked:
            open_one = self._nearest_is(asked, closing)
            if open_one is not None:
                self._pop_elements(open_one)    # popping a row also ends its open cell

    def _attach_element(self, tag: str, attrs: list) -> Element:
        counts = self._sibling_counts[-1]
        counts[tag] = counts.get(tag, 0) + 1
        element = Element(tag, {k: (v or "") for k, v in attrs}, parent=self.stack[-1], index=counts[tag])
        self.stack[-1].children.append(element)
        return element

    def handle_starttag(self, tag: str, attrs: list) -> None:
        self._finish_open_text()
        self._close_implied(tag)
        element = self._attach_element(tag, attrs)
        if tag not in VOID:
            self._push_element(element)

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        self._finish_open_text()
        self._close_implied(tag)
        self._attach_element(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        self._finish_open_text()
        # An end tag closes the nearest open element of its name. A stray one never escapes a table: it is looked for
        # only among what has opened since the innermost open table, unless it is itself a part of a table. If no such
        # element is open there is nothing to look for, and if one is, the search ends at it.
        within = self._open if tag in TABLE_TAGS else self._since_table[-1]
        if not within.get(tag):
            return
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                self._pop_elements(i)
                return

    def handle_data(self, data: str) -> None:
        self._finish_open_text()
        start = self._source_position()
        node = Text(data, self._byte_offset(start))
        self.stack[-1].children.append(node)
        self._open_text = (node, start)

    def handle_comment(self, data: str) -> None:
        self._discard("comment", data)

    def handle_decl(self, decl: str) -> None:
        self._discard("declaration", decl)

    def handle_pi(self, data: str) -> None:
        self._discard("declaration", data)

    def unknown_decl(self, data: str) -> None:
        if data.startswith("CDATA["):       # html.parser reports CDATA here; its text is still content
            self._finish_open_text()
            content = data[len("CDATA["):]
            start = self._source_position() + len("<![CDATA[")
            self.stack[-1].children.append(Text(content, self._byte_offset(start), self._byte_offset(start + len(content))))
        else:
            self._discard("declaration", data)

    def finish(self) -> Element:
        self.close()
        self._finish_open_text(self._source_length)
        return self.root


def build_tree(raw: bytes) -> Element:
    text, encoding = decode(raw)
    builder = _StdlibBuilder(text, encoding)
    builder.feed(text)
    return builder.finish()
