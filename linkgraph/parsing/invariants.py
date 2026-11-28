"""Checks that a source index loses, repeats and misplaces nothing. Each reads the tree and the index, never the block rules,
so a fault in the rules cannot hide itself."""

from __future__ import annotations

import bisect
import html
import re

from ..sources.sec.delivery import without_delivery_script
from .model import TEXT_EXCLUSIONS, SourceIndex
from .tree import Element, _NOT_COUNTED, build_tree, resolve, text_stream, texts, visible_characters

_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_TAG = re.compile(r"<[^>]*>")
# On the 2,079 HTML files of the corpus the share is 1.0000 for every one, damaged markup included. The document that
# libxml2 stopped reading after its cover page stood at about 0.01.
MINIMUM_STREAM_SHARE = 0.999


def _squeezed(text: str) -> str:
    return _NOT_COUNTED.sub("", text)


def round_trip_problems(index: SourceIndex, stream: str) -> list[str]:
    """Each block's text is the text stream between its offsets, less any exclusion inside them. A data table keeps no
    text, so conservation accounts for it instead."""
    excluded = sorted((e.start, e.end) for e in index.excluded if e.reason in TEXT_EXCLUSIONS and e.start is not None)
    problems = []
    for block in index.blocks:
        if block.kind == "table":
            continue
        pieces, cursor = [], block.start
        for start, end in excluded:
            if start >= cursor and end <= block.end:
                pieces.append(stream[cursor:start])
                cursor = end
        pieces.append(stream[cursor:block.end])
        if _squeezed("".join(pieces)) != _squeezed(block.text):
            problems.append(f"block {block.order} ({block.block_id}) does not reproduce from its offsets")
    return problems


def order_problems(index: SourceIndex) -> list[str]:
    """`order` runs 0..n and blocks start in increasing order."""
    problems = []
    for i, block in enumerate(index.blocks):
        if block.order != i:
            problems.append(f"block at position {i} has order {block.order}")
        if i and block.start <= index.blocks[i - 1].start:
            problems.append(f"block {i} starts at or before block {i - 1}")
    return problems


def overlap_problems(index: SourceIndex) -> list[str]:
    """No character of the stream belongs to two blocks. This is what real duplication is; repeated wording is not."""
    return [f"block {i} overlaps block {i - 1}" for i in range(1, len(index.blocks))
            if index.blocks[i].start < index.blocks[i - 1].end]


def identity_problems(index: SourceIndex) -> list[str]:
    ids = [b.block_id for b in index.blocks]
    return [] if len(ids) == len(set(ids)) else [f"{len(ids) - len(set(ids))} repeated block_id(s)"]


def conservation_problems(index: SourceIndex, stream: str) -> list[str]:
    """Every text character of the stream is in exactly one block, one table or one exclusion."""
    in_source = visible_characters(stream)
    in_blocks = sum(visible_characters(b.text) for b in index.blocks)
    in_tables = sum(b.table.text_characters for b in index.blocks if b.table is not None)
    excluded = sum(e.characters for e in index.excluded if e.reason in TEXT_EXCLUSIONS)
    accounted = in_blocks + in_tables + excluded
    problems = [] if len(stream) == index.characters else [f"the stream has {len(stream)} characters and the index records {index.characters}"]
    if in_source != accounted:
        problems.append(f"source has {in_source} characters; accounted for {accounted} "
                        f"(blocks {in_blocks}, tables {in_tables}, excluded {excluded})")
    return problems


def stream_share(stream: str, content: bytes, encoding: str) -> float:
    """The stream's visible characters as a share of those left when the bytes are stripped of comments and tags by
    pattern, with no parser. The two never agree exactly on damaged markup, so this is a coarse measure."""
    stripped = html.unescape(_TAG.sub("", _COMMENT.sub("", content.decode(encoding, "replace"))))
    expected = visible_characters(stripped)
    return 1.0 if not expected else visible_characters(stream) / expected


def source_problems(encoding: str, stream: str, content: bytes) -> list[str]:
    """The parser read the whole document. libxml2 can stop reading with no error, as after an early </html> or below its
    depth limit, and every other check here reads the tree it built, so none of them can see that."""
    share = stream_share(stream, content, encoding)
    if share >= MINIMUM_STREAM_SHARE:
        return []
    return [f"the text stream holds {share:.1%} of the characters found in the bytes without a parser, so part of the document may not have been read"]


def cell_problems(index: SourceIndex, stream: str) -> list[str]:
    """Each cell's text is the text stream between its offsets, less what the filing hides there."""
    excluded = sorted((e.start, e.end) for e in index.excluded if e.reason in TEXT_EXCLUSIONS and e.start is not None)
    starts = [start for start, _ in excluded]
    problems = []
    for table in index.tables:
        for row_number, row in enumerate(table.rows):
            for cell in row:
                if cell.start is None:
                    if cell.text:
                        problems.append(f"table {table.order} row {row_number}: a cell has text and no offsets")
                    continue
                pieces, cursor = [], cell.start
                for start, end in excluded[bisect.bisect_left(starts, cell.start):]:
                    if start >= cell.end:
                        break
                    if start >= cursor and end <= cell.end:
                        pieces.append(stream[cursor:start])
                        cursor = end
                pieces.append(stream[cursor:cell.end])
                if _squeezed("".join(pieces)) != _squeezed(cell.text):
                    problems.append(f"table {table.order} row {row_number}: a cell does not reproduce from its offsets")
    return problems


def path_problems(index: SourceIndex, root: Element) -> list[str]:
    """Each block's path names an element of the tree, and the block starts inside that element's text."""
    problems = []
    for block in index.blocks:
        element = resolve(root, block.path)
        if element is None:
            problems.append(f"block {block.order}: {block.path} names no element")
        elif not any(node.start <= block.start < node.end for node in texts(element)):
            problems.append(f"block {block.order} does not start inside {block.path}")
    return problems


def all_problems(index: SourceIndex, raw: bytes) -> dict[str, list[str]]:
    """`raw` is the document as received. The tree is built again from it, so the checks do not trust the index's own."""
    content = without_delivery_script(raw)[0]
    root = build_tree(content)
    stream = text_stream(root)
    return {"round_trip": round_trip_problems(index, stream), "order": order_problems(index),
            "overlap": overlap_problems(index), "identity": identity_problems(index),
            "conservation": conservation_problems(index, stream), "path": path_problems(index, root),
            "source": source_problems(index.encoding, stream, content), "cells": cell_problems(index, stream)}
