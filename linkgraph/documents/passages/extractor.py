"""UnstructuredDocuments of one filing to a canonical NarrativeDocument. Deterministic. A filing is the unit, because the
content an item describes can sit in an exhibit. Filing text is the issuer's; nothing here acts on it."""

from __future__ import annotations

from typing import Sequence

from ...core.errors import LinkgraphError
from ...core.refs import FilingId
from ..blocks.models import UnstructuredDocument
from .grouping import Piece, group
from .hierarchy import HeadingStack, style_of
from .models import RULESET, NarrativeBlock, NarrativeDocument, Section, content_digest, narrative_id
from .sections import FORMS, detect_sections


def extract_narrative(documents: Sequence[UnstructuredDocument], *, form: str) -> NarrativeDocument:
    """`documents` are one filing's, primary first. A form with no section rules keeps every passage and assigns no items."""
    if not documents:
        raise LinkgraphError("A filing needs at least one document.")
    filings = {d.source.filing for d in documents}
    if len(filings) != 1:
        raise LinkgraphError("All documents must belong to one filing.")
    names = [d.source.name for d in documents]
    if len(names) != len(set(names)):
        raise LinkgraphError("Document names within a filing must be distinct.")
    status = "ok" if form in FORMS else "unsupported_form"
    sections, notes = detect_sections(form, tuple(documents))
    if status != "ok":
        notes = [f"form {form} has no section rules; passages carry no item"]

    blocks: list[NarrativeBlock] = []
    artifacts = 0
    structural: list[Section] = []
    for document in documents:
        own = [s for s in sections if s.document == document.source.name]
        default = "front_matter" if document is documents[0] else "exhibit_other"
        ranges: list[tuple[str, str, str, list]] = []
        starts = [s.start_order for s in own] + [len(document.blocks)]
        if starts[0] > 0 and document.blocks:
            ranges.append((default, "content", default, list(document.blocks[:starts[0]])))
            first = document.blocks[0]
            structural.append(Section(default, None, None, default, document.source.name, first.block_id, first.order,
                                      "content", "structural", None))
        for index, section in enumerate(own):
            ranges.append((section.key, section.role, section.title, list(document.blocks[section.start_order:starts[index + 1]])))
        for key, role, title, members in ranges:
            pieces, left_out = group(members)
            artifacts += left_out
            stack = HeadingStack(title)
            for position, piece in enumerate(pieces):
                blocks.append(_passage(piece, position, key, role, stack, document, len(blocks)))

    ordered = sorted(structural + sections, key=lambda s: (names.index(s.document), s.start_order))
    sources = tuple(d.source for d in documents)
    digests = tuple(d.digest for d in documents)
    filing: FilingId | None = next(iter(filings))
    frozen = tuple(blocks)
    arguments = (filing, form, RULESET, status, sources, digests, tuple(ordered), frozen, artifacts, tuple(notes))
    return NarrativeDocument(filing, form, RULESET, status, sources, digests, tuple(ordered), frozen, artifacts,
                             tuple(notes), content_digest(*arguments))


def _passage(piece: Piece, position: int, key: str, role: str, stack: HeadingStack, document: UnstructuredDocument,
             index: int) -> NarrativeBlock:
    first = piece.blocks[0]
    if piece.kind == "heading" and position > 0:
        stack.enter(piece.text, style_of(first.text, first.signals))
    ids = tuple(b.block_id for b in piece.blocks)
    return NarrativeBlock(narrative_id(RULESET, ids), index, piece.kind, piece.text, key, role, stack.path(),
                          document.source.name, ids, first.span.start, piece.blocks[-1].span.end)
