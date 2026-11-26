"""The validation invariants of design section 8, as pure checks over a document and its bytes. Each returns problems, an
empty list meaning the invariant holds. They read the source again independently of the block rules' choices."""

from __future__ import annotations

import html
import re

from .models import TEXT_EXCLUSIONS, UnstructuredDocument
from .rules import _subtree_text
from .text import TEXT_RULESET
from .tree import build_tree, decode, visible_characters

_TAG = re.compile(r"<[^>]*>")
_NOT_COUNTED = re.compile("[\\s ­​﻿]+")


def _squeezed(text: str) -> str:
    return _NOT_COUNTED.sub("", text)


def round_trip_problems(document: UnstructuredDocument, raw: bytes) -> list[str]:
    """Each block's text is reproduced by re-normalising the bytes at its span, less any exclusion inside the span."""
    if document.ruleset == TEXT_RULESET:
        return _text_round_trip_problems(document, raw)
    _, encoding = decode(raw)
    excluded = sorted((e.start, e.end) for e in document.excluded if e.start is not None)
    problems = []
    for block in document.blocks:
        if block.block_type == "table":
            continue
        pieces, cursor = [], block.span.start
        for start, end in excluded:
            if start >= cursor and end <= block.span.end:
                pieces.append(raw[cursor:start])
                cursor = end
        pieces.append(raw[cursor:block.span.end])
        text = b"".join(pieces).decode(encoding, "replace")
        if _squeezed(html.unescape(_TAG.sub("", text))) != _squeezed(block.text):
            problems.append(f"block {block.order} ({block.block_id}) does not reproduce from its span")
    return problems


def order_problems(document: UnstructuredDocument) -> list[str]:
    """`order` runs 0..n and spans start in increasing order."""
    problems = []
    for i, block in enumerate(document.blocks):
        if block.order != i:
            problems.append(f"block at position {i} has order {block.order}")
        if i and block.span.start <= document.blocks[i - 1].span.start:
            problems.append(f"block {i} starts at or before block {i - 1}")
    return problems


def overlap_problems(document: UnstructuredDocument) -> list[str]:
    """No byte of the source belongs to two blocks. This is what real duplication is; repeated wording is not."""
    return [f"block {i} overlaps block {i - 1}" for i in range(1, len(document.blocks))
            if document.blocks[i].span.start < document.blocks[i - 1].span.end]


def identity_problems(document: UnstructuredDocument) -> list[str]:
    ids = [b.block_id for b in document.blocks]
    return [] if len(ids) == len(set(ids)) else [f"{len(ids) - len(set(ids))} repeated block_id(s)"]


def conservation_problems(document: UnstructuredDocument, raw: bytes) -> list[str]:
    """Every text character in the source is in exactly one block, one table or one exclusion."""
    if document.ruleset == TEXT_RULESET:
        return _text_conservation_problems(document, raw)
    in_source = sum(visible_characters(t.text) for t in _subtree_text(build_tree(raw)))
    in_blocks = sum(visible_characters(b.text) for b in document.blocks)
    in_tables = sum(b.table.text_characters for b in document.blocks if b.table is not None)
    excluded = sum(e.characters for e in document.excluded if e.reason in TEXT_EXCLUSIONS)
    accounted = in_blocks + in_tables + excluded
    if in_source == accounted:
        return []
    return [f"source has {in_source} characters; accounted for {accounted} "
            f"(blocks {in_blocks}, tables {in_tables}, excluded {excluded})"]


def _text_round_trip_problems(document: UnstructuredDocument, raw: bytes) -> list[str]:
    """Plain text has no markup or entities, so the span's bytes less its exclusions are compared as they are. A table's text
    is in its block, so tables are checked too."""
    _, encoding = decode(raw)
    excluded = sorted((e.start, e.end) for e in document.excluded if e.start is not None)
    problems = []
    for block in document.blocks:
        pieces, cursor = [], block.span.start
        for start, end in excluded:
            if start >= cursor and end <= block.span.end:
                pieces.append(raw[cursor:start])
                cursor = end
        pieces.append(raw[cursor:block.span.end])
        if _squeezed(b"".join(pieces).decode(encoding, "replace")) != _squeezed(block.text):
            problems.append(f"block {block.order} ({block.block_id}) does not reproduce from its span")
    return problems


def _text_conservation_problems(document: UnstructuredDocument, raw: bytes) -> list[str]:
    """Every visible character of the decoded bytes is in one block's text or one exclusion. A plain-text table keeps its text
    in its block, so its TableInfo count is not added again."""
    text, _ = decode(raw)
    in_source = visible_characters(text)
    in_blocks = sum(visible_characters(b.text) for b in document.blocks)
    excluded = sum(e.characters for e in document.excluded if e.reason in TEXT_EXCLUSIONS)
    if in_source == in_blocks + excluded:
        return []
    return [f"source has {in_source} characters; accounted for {in_blocks + excluded} (blocks {in_blocks}, excluded {excluded})"]


def all_problems(document: UnstructuredDocument, raw: bytes) -> dict[str, list[str]]:
    return {"round_trip": round_trip_problems(document, raw), "order": order_problems(document),
            "overlap": overlap_problems(document), "identity": identity_problems(document),
            "conservation": conservation_problems(document, raw)}
