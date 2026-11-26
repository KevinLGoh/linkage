"""filings Document to canonical UnstructuredDocument (design section 4). Deterministic: same bytes and ruleset, same
digest. Text in a filing is written by the issuer and is stored exactly; nothing here acts on it."""

from __future__ import annotations

import re

from ...core.errors import LinkgraphError
from ...sources.sec.delivery import without_delivery_script
from ...core.refs import Document, SourceRef, sha256
from .models import (
    BLOCK_TYPES,
    EXCLUSION_REASONS,
    ROLES,
    RULESET,
    Exclusion,
    SourceSpan,
    TableInfo,
    UnstructuredBlock,
    UnstructuredDocument,
    block_id,
    content_digest,
    frozen_signals,
)
from .rules import parse_blocks
from .tree import build_tree, decode, visible_characters

_HTML_MARK = re.compile(rb"<(?:html|body|div|p|table|font|span)\b", re.IGNORECASE)
_SNIFF_BYTES = 1 << 20


def _refuse_non_html(document: Document) -> None:
    """Plain-text and PDF filings are refused, never parsed as HTML (design section 2)."""
    head = document.content[:_SNIFF_BYTES]
    if head[:5] == b"%PDF-":
        raise LinkgraphError(f"{document.ref.name}: a PDF is not supported by {RULESET}")
    if not _HTML_MARK.search(head):
        raise LinkgraphError(f"{document.ref.name}: no HTML markup found; plain-text filings are not supported by {RULESET}")


def extract(document: Document, *, role: str) -> UnstructuredDocument:
    """`role` is `primary_html` or `exhibit`, from the caller's filing index: this layer never guesses it."""
    if role not in ROLES:
        raise LinkgraphError(f"role: {role!r} is not one of {sorted(ROLES)}")
    _refuse_non_html(document)
    # Parsed without SEC's delivery script, so its random path cannot reach anything derived here.
    content, removed = without_delivery_script(document.content)
    content_hash = sha256(content)
    _, encoding = decode(content)
    raw_blocks, raw_excluded = parse_blocks(build_tree(content))

    blocks: list[UnstructuredBlock] = []
    for order, raw in enumerate(raw_blocks):
        if raw.type not in BLOCK_TYPES:
            raise LinkgraphError(f"internal: unknown block type {raw.type!r}")
        if raw.start is None or raw.end is None:
            raise LinkgraphError(f"internal: block {order} has no source position")
        table = None
        if raw.type == "table":
            table = TableInfo(raw.rows, raw.columns, visible_characters(raw.table_text))
        blocks.append(UnstructuredBlock(block_id(content_hash, RULESET, raw.start, raw.end), order, raw.type, raw.text,
                                        sha256(raw.text.encode("utf-8")), SourceSpan(raw.start, raw.end, raw.dom_path),
                                        frozen_signals(raw.signals), table))
    excluded = tuple(Exclusion(e.reason, e.start, e.end, e.characters) for e in raw_excluded)
    if any(e.reason not in EXCLUSION_REASONS for e in excluded):
        raise LinkgraphError("internal: unknown exclusion reason")
    source = SourceRef(document.ref.id, document.ref.name, role, document.size, document.ref.filing)
    frozen_blocks = tuple(blocks)
    return UnstructuredDocument(source, content_hash, removed, RULESET, encoding, frozen_blocks, excluded,
                                content_digest(source, content_hash, RULESET, encoding, frozen_blocks, excluded))
