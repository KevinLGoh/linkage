"""One document's bytes to its source index: ordered blocks located in the text stream, and an account of the text left out.
Deterministic: the same bytes under the same index name and pinned parser give the same digest. The text is the issuer's
and is stored exactly; nothing here acts on it."""

from __future__ import annotations

import hashlib
import re
import sys
from contextlib import contextmanager
from typing import Iterator

from ..core.errors import LinkgraphError
from ..sources.sec.delivery import without_delivery_script
from . import kinds, parts
from .invariants import source_problems
from .lines import Line, _Table, as_v1
from .model import (EXCLUSION_REASONS, INDEX, INDEX_V1, KINDS, Exclusion, SourceBlock, SourceIndex, TableInfo, block_id, content_digest,
                    frozen_signals)
from .tree import MAX_DEPTH, PARSER, build_tree, decode, path, text_stream, visible_characters

_HTML_MARK = re.compile(rb"<(?:html|body|div|p|table|font|span)\b", re.IGNORECASE)
_SNIFF_BYTES = 1 << 20
# The paths of a document's blocks may come to this many characters before it is refused: every block records the path
# from the root to itself, so many blocks nested deep are as much output as the two multiplied.
MAX_PATH_CHARACTERS = 32_000_000
_CALLS_PER_LEVEL = 4


def _refuse_non_html(raw: bytes, name: str) -> None:
    """Plain-text and PDF documents are refused, never parsed as HTML."""
    head = raw[:_SNIFF_BYTES]
    if head[:5] == b"%PDF-":
        raise LinkgraphError(f"{name}: a PDF is not supported by {INDEX}")
    if not _HTML_MARK.search(head):
        raise LinkgraphError(f"{name}: no HTML markup found; plain-text documents are not supported by {INDEX}")


@contextmanager
def _deep_calls() -> Iterator[None]:
    """The rules go down the tree by calling themselves, a few calls to a level, so the limit on calls is raised to what
    MAX_DEPTH needs while they run, and put back."""
    before = sys.getrecursionlimit()
    sys.setrecursionlimit(max(before, _CALLS_PER_LEVEL * MAX_DEPTH + 1_000))
    try:
        yield
    finally:
        sys.setrecursionlimit(before)


def build_index(raw: bytes, name: str, *, index: str = INDEX) -> SourceIndex:
    """The source index of one HTML document as received from SEC. `index` names the rules it is built by: the current
    ones, or those of source_index_v1, whose ids stored links and sheets may still hold.

    Raises:
        LinkgraphError: the document is not HTML, nests too deep, or its blocks' paths pass MAX_PATH_CHARACTERS; or
            `index` is no index this can build.
    """
    if index == INDEX_V1:
        with as_v1():
            return _build(raw, name, INDEX_V1)
    if index != INDEX:
        raise LinkgraphError(f"{index!r} is not an index this builds; it builds {INDEX} and {INDEX_V1}")
    return _build(raw, name, INDEX)


def _build(raw: bytes, name: str, index: str) -> SourceIndex:
    _refuse_non_html(raw, name)
    # Parsed without SEC's delivery script, so its random path cannot reach anything derived here.
    content, removed = without_delivery_script(raw)
    content_hash = hashlib.sha256(content).hexdigest()
    _, encoding = decode(content)
    root = build_tree(content)
    stream = text_stream(root)
    # Checked here and not only in the invariants: nothing downstream can tell a document that was read in part.
    unread = source_problems(encoding, stream, content)
    if unread:
        raise LinkgraphError(f"{name}: {unread[0]}, so it is not read")
    with _deep_calls():
        items, left_out = kinds.read(root)
        anchors, links, tables = parts.read(root)
    body_size = kinds.body_size(items)

    blocks: list[SourceBlock] = []
    paths = 0
    for item in items:
        if isinstance(item, Line):
            kind, text, table, signals = kinds.kind_of(item, body_size), item.text, None, kinds.signals_of(item)
        elif isinstance(item, _Table):
            kind, text, table, signals = "table", "", TableInfo(item.rows, item.columns, visible_characters(item.text)), {}
        else:
            continue
        if kind not in KINDS:
            raise LinkgraphError(f"internal: unknown block kind {kind!r}")
        if item.start is None or item.end is None:
            raise LinkgraphError(f"internal: block {len(blocks)} has no position in the text stream")
        element_path = path(item.element)
        paths += len(element_path)
        if paths > MAX_PATH_CHARACTERS:
            raise LinkgraphError(f"{name}: the document's blocks sit so deep that the paths to them pass {MAX_PATH_CHARACTERS:,} "
                                 f"characters after {len(blocks):,} blocks, so it is not read. This is markup left open over and over.")
        blocks.append(SourceBlock(block_id(content_hash, index, item.start, item.end), len(blocks), kind, text,
                                  hashlib.sha256(text.encode("utf-8")).hexdigest(), item.start, item.end, element_path,
                                  frozen_signals(signals), table))

    excluded = [Exclusion(e.reason, e.start, e.end, e.characters) for e in (*left_out, *(root.discarded or ()))]
    excluded.sort(key=lambda e: (e.start is None, e.start or 0, e.end or 0, e.reason))
    if any(e.reason not in EXCLUSION_REASONS for e in excluded):
        raise LinkgraphError("internal: unknown exclusion reason")
    arguments = (content_hash, index, PARSER, encoding, len(stream), tuple(blocks), tuple(excluded), anchors, links, tables)
    return SourceIndex(name, content_hash, removed, *arguments[1:], content_digest(*arguments))
