"""HTML to a small tree on lxml, with every text node placed in the document's text stream.

lxml gives an element no position in the bytes beyond a line number, and a filing can hold megabytes on one line. So a
position here is a character offset into the text stream: the document's text nodes joined in document order. The stream
depends on lxml and the bytes alone, so an offset can be checked without the block rules.

lxml and libxml2 are pinned. Another version may repair damaged markup differently, which would move every offset. lxml's
pin is read from `requirements-structured.txt`, so the install and this check name one version."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from ..core.errors import LinkgraphError

REQUIREMENTS = Path(__file__).resolve().parent.parent / "requirements-structured.txt"
_PIN = re.compile(r"^\s*([A-Za-z0-9_.\-]+)\s*==\s*([0-9][0-9.]*)\s*(?:#.*)?$")


def pinned_version(distribution: str, requirements: Path = REQUIREMENTS) -> str:
    """The version a requirements file pins a distribution to, as written there.

    Raises:
        LinkgraphError: the file is missing or pins no version of the distribution.
    """
    try:
        lines = requirements.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise LinkgraphError(f"{requirements} cannot be read, so the pinned {distribution} is unknown ({exc})") from exc
    for line in lines:
        match = _PIN.match(line)
        if match and match.group(1).lower() == distribution.lower():
            return match.group(2)
    raise LinkgraphError(f"{requirements} pins no version of {distribution}")


_LXML = pinned_version("lxml")
PINNED_LXML = (*map(int, _LXML.split(".")), 0, 0, 0)[:4]        # etree.LXML_VERSION always has four parts
# The libxml2 that lxml's wheels for the pinned version bundle. No requirements line can pin it, so it is written here.
PINNED_LIBXML2 = (2, 14, 6)
# Recorded in every index's digest, so it must keep the pin's own spelling: "6.2.0", not LXML_VERSION's "6.2.0.0".
PARSER = f"lxml {_LXML}, libxml2 {'.'.join(map(str, PINNED_LIBXML2))}"
# libxml2's HTML parser stops building at about 2,047 levels and drops the rest of the document with no error, so a
# document is refused well before that. The deepest filing read so far nests 27 deep.
MAX_DEPTH = 1_500

_NOT_COUNTED = re.compile("[\\s ­​﻿]+")

# The envelope SEC puts round each document of a submission: <DOCUMENT><TYPE>..<SEQUENCE>..<FILENAME>..<DESCRIPTION>..<TEXT>,
# then the document, then </TEXT></DOCUMENT>. Given the whole of it, libxml2 opens its own <html><body> at <DOCUMENT> and
# then throws away the document's real <body> tag with its attributes, so the styles set there are lost. The document is
# therefore parsed on its own, and the envelope is put round its tree by hand.
_ENVELOPE_TAGS = ("document", "type", "sequence", "filename", "description", "text")
_ENVELOPE = re.compile(rb"\A(?P<before>\s*)<DOCUMENT>(?P<document>\s*)<TYPE>(?P<type>[^<]*)(?:<SEQUENCE>(?P<sequence>[^<]*))?"
                       rb"(?:<FILENAME>(?P<filename>[^<]*))?(?:<DESCRIPTION>(?P<description>[^<]*))?<TEXT>(?P<text>)", re.IGNORECASE)
_ENVELOPE_START = re.compile(rb"\A\s*<DOCUMENT>", re.IGNORECASE)
_ENVELOPE_END = re.compile(rb"</TEXT>(?P<between>\s*)</DOCUMENT>(?P<after>\s*)\Z", re.IGNORECASE)
# libxml2 reads nothing after </html>, with no error, and some filings close their body and html after the cover page and
# then go on for hundreds of pages. A browser keeps reading such a document as body content. The two end tags are taken
# out before parsing, which loses nothing: the parser closes both elements itself at the end of the bytes.
_ENDS_DOCUMENT = re.compile(rb"</(?:body|html)\s*>", re.IGNORECASE)


@dataclass(slots=True)
class Text:
    text: str
    start: int              # character offset into the text stream, inclusive
    end: int


@dataclass(slots=True)
class Element:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list = field(default_factory=list)
    parent: "Element | None" = None
    index: int = 1              # 1-based position among same-named siblings, for the path
    position: int = 0           # where the element opens in the text stream; an empty element has no other place
    envelope: bool = False      # one of the tags of SEC's envelope, put round the document's tree by hand
    discarded: list | None = None   # root only: comments and processing instructions (Discarded)


@dataclass(slots=True)
class Discarded:
    reason: str                 # comment or declaration
    start: int                  # where it sits in the text stream; it holds none of the stream itself
    end: int
    characters: int


def visible_characters(text: str) -> int:
    """Characters that count for conservation: whitespace and invisible format characters do not."""
    return len(_NOT_COUNTED.sub("", text))


def decode(raw: bytes) -> tuple[str, str]:
    """Strict UTF-8, else cp1252, else latin-1: deterministic, and every candidate reads the same characters."""
    for encoding in ("utf-8", "cp1252"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1"), "latin-1"


def _library() -> tuple[Any, Any]:
    """lxml, refused at any version but the pinned pair.

    Raises:
        LinkgraphError: lxml is not installed, or it or its libxml2 is another version.
    """
    try:
        from lxml import etree, html
    except ImportError as exc:
        raise LinkgraphError(f"lxml is not installed. The source index needs {PARSER}.") from exc
    if (etree.LXML_VERSION, etree.LIBXML_VERSION) != (PINNED_LXML, PINNED_LIBXML2):
        found = f"lxml {'.'.join(map(str, etree.LXML_VERSION))}, libxml2 {'.'.join(map(str, etree.LIBXML_VERSION))}"
        raise LinkgraphError(f"{found} is installed, but the source index is pinned to {PARSER}. Another version can build "
                             "another tree from the same bytes, so the pin moves only with a rerun of the comparisons.")
    return etree, html


def _inside_envelope(content: bytes) -> tuple[re.Match[bytes] | None, re.Match[bytes] | None, bytes]:
    """The envelope's opening and closing, if the document has one, and the bytes that are parsed: the document inside
    it, without the end tags that would stop the parser early.

    Raises:
        LinkgraphError: the document starts with an envelope in a form this does not read.
    """
    opening = _ENVELOPE.match(content)
    if opening is None and _ENVELOPE_START.match(content):
        raise LinkgraphError("the document starts with SEC's <DOCUMENT> envelope, but not in the form this reads, so it is not "
                             "read: parsed with the envelope, the styles set on the document's <body> would be lost unnoticed")
    closing = _ENVELOPE_END.search(content) if opening else None
    inner = content[opening.end():closing.start() if closing else len(content)] if opening else content
    return opening, closing, _ENDS_DOCUMENT.sub(b"", inner)


def document_text(content: bytes) -> str:
    """The document as the index parses it, decoded: for a second reader that must see the same document, since it too
    would stop at an early </html>."""
    return _inside_envelope(content)[2].decode(decode(content)[1])


def build_tree(content: bytes) -> Element:
    """The tree of one document's bytes, as SEC serves them less its delivery script.

    Raises:
        LinkgraphError: lxml reads no document from the bytes, or the document nests deeper than MAX_DEPTH.
    """
    etree, html = _library()
    _, encoding = decode(content)
    opening, closing, inner = _inside_envelope(content)
    read_as = encoding
    if encoding == "latin-1":
        # libxml2 does not know the name, and under its own name for it reads the bytes 0x80 to 0x9F as cp1252 does.
        inner, read_as = inner.decode("latin-1").encode("utf-8"), "utf-8"
    parser = html.HTMLParser(encoding=read_as, huge_tree=True, recover=True)
    try:
        source = html.document_fromstring(inner, parser=parser)
    except (etree.ParserError, etree.XMLSyntaxError) as exc:
        raise LinkgraphError(f"lxml read no document from the bytes ({exc})") from exc
    root = Element("#root", discarded=[])
    open_elements = [root]
    sibling_counts: list[dict[str, int]] = [{}]
    position = 0

    def add_text(value: str | None, to: Element | None = None) -> None:
        nonlocal position
        if value:
            (to or open_elements[-1]).children.append(Text(value, position, position + len(value)))
            position += len(value)

    def open_element(tag: str, attrs: dict[str, str], envelope: bool = False) -> None:
        counts = sibling_counts[-1]
        counts[tag] = counts.get(tag, 0) + 1
        element = Element(tag, attrs, parent=open_elements[-1], index=counts[tag], position=position, envelope=envelope)
        open_elements[-1].children.append(element)
        open_elements.append(element)
        sibling_counts.append({})
        if len(open_elements) > MAX_DEPTH:
            raise LinkgraphError(f"the document nests its elements more than {MAX_DEPTH:,} deep, at <{tag}>, so it is not read. "
                                 "libxml2 drops what lies deeper than about 2,047 levels with no error.")

    if opening:
        # The envelope's tags are never closed, so each holds its own value and then the next tag.
        add_text(opening.group("before").decode(encoding))
        for tag in _ENVELOPE_TAGS:
            if opening.group(tag) is not None:
                open_element(tag, {}, envelope=True)
                add_text(opening.group(tag).decode(encoding))
    envelope_depth = len(open_elements)

    # Walked as events, not by a function calling itself, so that depth is limited by MAX_DEPTH and nothing else.
    for event, node in etree.iterwalk(source, events=("start", "end", "comment", "pi")):
        if event == "start":
            open_element(node.tag.lower(), {str(k).lower(): v for k, v in node.attrib.items()})
            add_text(node.text)
        elif event == "end":
            open_elements.pop()
            sibling_counts.pop()
            add_text(node.tail)
        else:
            reason = "comment" if event == "comment" else "declaration"
            root.discarded.append(Discarded(reason, position, position, visible_characters(node.text or "")))
            add_text(node.tail)
    if closing:
        add_text(closing.group("between").decode(encoding), open_elements[envelope_depth - 2])
        add_text(closing.group("after").decode(encoding), root)
    return root


def path(element: Element | None) -> str:
    """The steps from the root to the element, such as /html[1]/body[1]/div[3]/p[2]. lxml's own paths do not resolve for
    a tag with a colon in it, as every Inline XBRL tag has, so the steps are counted here."""
    parts: list[str] = []
    while element is not None and element.parent is not None:
        parts.append(f"{element.tag}[{element.index}]")
        element = element.parent
    return "/" + "/".join(reversed(parts))


def resolve(root: Element, element_path: str) -> Element | None:
    """The element a path names in this tree, or None."""
    node = root
    for step in filter(None, element_path.split("/")):
        tag, _, number = step.rpartition("[")
        if not tag or not number.endswith("]") or not number[:-1].isdigit():
            return None
        found = next((child for child in node.children
                      if isinstance(child, Element) and child.tag == tag and child.index == int(number[:-1])), None)
        if found is None:
            return None
        node = found
    return node


def texts(element: Element) -> Iterator[Text]:
    """Every text node at or under the element, in document order."""
    waiting = [iter(element.children)]
    while waiting:
        child = next(waiting[-1], None)
        if child is None:
            waiting.pop()
        elif isinstance(child, Text):
            yield child
        else:
            waiting.append(iter(child.children))


def text_stream(root: Element) -> str:
    return "".join(node.text for node in texts(root))
