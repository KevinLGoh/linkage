"""The documents a filing lists: read from its -index.htm page, or, where that page has no document table, as when SEC builds
it with JavaScript, from its -index-headers.html page. Names come only from these pages of the filing, never from a caller."""

from __future__ import annotations

import html
import re
from typing import Sequence

from . import filings as _index

_EXHIBIT_TYPE = re.compile(r"EX-\d+", re.IGNORECASE)
_ANY_EXHIBIT = re.compile(r"EX-\d+(\.|$)", re.IGNORECASE)
_HTML_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.html?", re.IGNORECASE)
_TEXT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.txt", re.IGNORECASE)
_READ_NAME = re.compile(rf"{_HTML_NAME.pattern}|{_TEXT_NAME.pattern}", re.IGNORECASE)
_FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.[A-Za-z0-9]+")


def _type_pattern(types: Sequence[str]) -> re.Pattern[str]:
    return re.compile("(?:" + "|".join(re.escape(t) for t in types) + r")(\.|$)", re.IGNORECASE)


def exhibit_names(raw: bytes, types: Sequence[str]) -> list[tuple[str, str]]:
    """(type, name) of each HTML or plain-text document an index page lists under one of `types` or a numbered part of one, in
    page order: EX-10 takes EX-10 and EX-10.1 but not EX-101. Names that are not plain file names are ignored."""
    return _names(raw, _type_pattern(types), _READ_NAME)


def _names(raw: bytes, pattern: re.Pattern[str], names: re.Pattern[str] = _HTML_NAME) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    header: list[str] | None = None
    for row in _index.index_page_rows(raw):
        lowered = [cell.lower() for cell in row]
        if "document" in lowered and "type" in lowered:
            header = lowered
        elif header is not None and len(row) == len(header):
            name = (row[header.index("document")].split() or [""])[0]
            listed_type = row[header.index("type")]
            if pattern.match(listed_type) and names.fullmatch(name):
                found.append((listed_type, name))
    return found


def exhibit_13_names(raw: bytes) -> list[str]:
    """HTML EX-13 documents listed on an index page, in page order. Names that are not plain file names are ignored. A plain-text
    EX-13 is left out, so `load` reads only what it always has."""
    return [name for _, name in _names(raw, _type_pattern(("EX-13",)))]


# SEC's header page for a filing: its SGML header, with each document's <TYPE> and <FILENAME>, shown as text, so the tags may be
# written as entities. Only the HTML tags that page is made of are dropped before reading, so SGML tags written raw survive.
_HEADER_PAGE_TAGS = re.compile(r"</?(?:html|head|title|body|pre|a|b|i|p|br|hr|div|span|font)\b[^>]*>", re.IGNORECASE)
_HEADER_DOCUMENT = re.compile(r"<DOCUMENT>(.*?)(?=<DOCUMENT>|\Z)", re.IGNORECASE | re.DOTALL)
_HEADER_FIELD = {field: re.compile(rf"<{field}>[ \t]*([^\s<]+)", re.IGNORECASE) for field in ("TYPE", "FILENAME")}
HEADERS_NOTE = ("the filing's index page lists no documents, as when SEC builds its table with JavaScript, so its exhibits were "
                "listed from the filing's header page instead")


def header_page_names(raw: bytes) -> list[tuple[str, str]]:
    """(type, name) of each exhibit with a plain file name on a filing's -index-headers.html page, in page order."""
    text = html.unescape(_HEADER_PAGE_TAGS.sub("", raw.decode("utf-8", "replace")))
    found = []
    for document in _HEADER_DOCUMENT.finditer(text):
        fields = {field: pattern.search(document.group(1)) for field, pattern in _HEADER_FIELD.items()}
        if fields["TYPE"] and fields["FILENAME"]:
            listed_type, name = fields["TYPE"].group(1), fields["FILENAME"].group(1)
            if _ANY_EXHIBIT.match(listed_type) and _FILE_NAME.fullmatch(name):
                found.append((listed_type, name))
    return found


def has_document_table(raw: bytes) -> bool:
    return any("document" in lowered and "type" in lowered for lowered in ([cell.lower() for cell in row] for row in _index.index_page_rows(raw)))


def all_exhibit_names(raw: bytes) -> list[tuple[str, str]]:
    """(type, name) of every exhibit with a plain file name on an index page, in page order, including those of a kind that is
    not read, such as a PDF, so that they can be named."""
    return _names(raw, _ANY_EXHIBIT, _FILE_NAME)
