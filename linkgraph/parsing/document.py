"""One filing's documents as passages under sections: what search, extraction and the checks read.

The passages are those of `passages`, whose identity depends on the blocks alone. A section is a place in a document
where an item starts, given from outside: the section join places edgartools' sections on the index's blocks. Every
passage keeps a section, and one before any named section is under front_matter, so no section can hide a passage.

The attribute names are those the old narrative had (`narrative_id`, `section_key`, `heading_path`), since every
consumer reads them. A `narrative_id` is now the passage id of `passages_v1`."""

from __future__ import annotations

import bisect
import hashlib
import json
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ..core.errors import LinkgraphError
from .model import SourceBlock, SourceIndex
from .passages import RULESET, group, passage_id

PASSAGE_KINDS = frozenset({"heading", "paragraph", "list_item", "footnote", "caption", "text", "table"})
STATUSES = frozenset({"ok", "no_sections"})     # no_sections keeps every passage and assigns no items


@dataclass(frozen=True)
class Section:
    key: str                # item_7, part_ii_item_1a, item_2_02 (8-K), front_matter, exhibit_other, signatures, or
                            # exhibit_21 for an exhibit read on its own
    part: str | None
    item: str | None
    title: str
    document: str           # document name within the filing
    start_block_id: str
    start_order: int
    role: str               # content
    method: str             # how the start was placed, as the section join names it, or structural

    def to_mapping(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass(frozen=True)
class NarrativeBlock:
    narrative_id: str
    index: int              # position in the filing
    kind: str               # a data table appears with empty text, so prose keeps its place around it
    text: str
    section_key: str
    section_role: str
    heading_path: tuple[str, ...]
    document: str
    source_block_ids: tuple[str, ...]
    start: int              # the text stream of `document`, from the first source block to the last
    end: int

    def to_mapping(self) -> dict[str, Any]:
        return {**self.__dict__, "heading_path": list(self.heading_path), "source_block_ids": list(self.source_block_ids)}


@dataclass(frozen=True)
class NarrativeDocument:
    form: str
    ruleset: str
    status: str
    documents: tuple[str, ...]          # the names of the filing's documents read, primary first
    source_digests: tuple[str, ...]     # the digest of each source index, binding this output to its input
    sections: tuple[Section, ...]
    blocks: tuple[NarrativeBlock, ...]
    page_artifacts: int                 # page_artifact blocks left out of the passages
    notes: tuple[str, ...]
    digest: str

    def to_mapping(self) -> dict[str, Any]:
        return {**_content(self.form, self.ruleset, self.status, self.documents, self.source_digests, self.sections, self.blocks,
                           self.page_artifacts, self.notes), "digest": self.digest}


def _content(form, ruleset, status, documents, source_digests, sections, blocks, page_artifacts, notes) -> dict[str, Any]:
    return {"form": form, "ruleset": ruleset, "status": status, "documents": list(documents),
            "source_digests": list(source_digests), "sections": [s.to_mapping() for s in sections],
            "blocks": [b.to_mapping() for b in blocks], "page_artifacts": page_artifacts, "notes": list(notes)}


def _style(text: str, signals: Mapping[str, Any]) -> tuple:
    letters = [c for c in text if c.isalpha()]
    return (signals.get("font_size", ""), bool(signals.get("bold")), bool(signals.get("italic")),
            bool(signals.get("underline")), bool(letters) and all(c.isupper() for c in letters))


class _HeadingStack:
    """Heading hierarchy within a section, from styling alone. A style first seen below the current heading nests under
    it; a style already on the stack closes everything beneath it. No level is assumed from a font size or a wording."""

    def __init__(self, root: str) -> None:
        self.root = root
        self.stack: list[tuple[tuple, str]] = []

    def enter(self, text: str, style: tuple) -> None:
        for depth, (seen, _) in enumerate(self.stack):
            if seen == style:
                del self.stack[depth:]
                break
        self.stack.append((style, text))

    def path(self) -> tuple[str, ...]:
        return (self.root, *(text for _, text in self.stack))


def narrative(indexes: Sequence[SourceIndex], *, form: str, sections: Sequence[Section] = (), notes: Sequence[str] = (),
              lead_section: tuple[str, str] | None = None) -> NarrativeDocument:
    """`indexes` are one filing's documents, primary first. `sections` are the starts placed in them, each naming its
    document. `lead_section`, as (key, title), names the section of the primary document's passages before any section
    placed there, instead of front_matter; an exhibit read on its own uses it. Passage identifiers depend on neither.

    Raises:
        LinkgraphError: no document is given, or two have one name.
    """
    if not indexes:
        raise LinkgraphError("A filing needs at least one document.")
    names = [index.name for index in indexes]
    if len(names) != len(set(names)):
        raise LinkgraphError("Document names within a filing must be distinct.")
    blocks: list[NarrativeBlock] = []
    placed: list[Section] = []
    artifacts = 0
    for position, index in enumerate(indexes):
        own = sorted((s for s in sections if s.document == index.name), key=lambda s: s.start_order)
        if position == 0:
            default, default_title = lead_section or ("front_matter", "front_matter")
        else:
            default = default_title = "exhibit_other"
        if index.blocks and (not own or own[0].start_order > 0):
            first = index.blocks[0]
            own.insert(0, Section(default, None, None, default_title, index.name, first.block_id, first.order, "content", "structural"))
        placed += own
        starts = [section.start_order for section in own]
        pieces, left_out = group(index.blocks)
        artifacts += left_out
        stacks: dict[int, _HeadingStack] = {}
        seen: set[int] = set()
        for piece in pieces:
            at = max(0, bisect.bisect_right(starts, piece[0].order) - 1)
            section = own[at]
            stack = stacks.setdefault(at, _HeadingStack(section.title))
            # The first passage of a section is its own heading; a heading after it opens a level under it.
            if piece[0].kind == "heading" and at in seen:
                stack.enter(" ".join(block.text for block in piece), _style(piece[0].text, piece[0].signals))
            seen.add(at)
            ids = tuple(block.block_id for block in piece)
            blocks.append(NarrativeBlock(passage_id(RULESET, ids), len(blocks), piece[0].kind, " ".join(block.text for block in piece),
                                         section.key, section.role, stack.path(), index.name, ids, piece[0].start, piece[-1].end))
    status = "ok" if any(section.method != "structural" for section in placed) else "no_sections"
    arguments = (form, RULESET, status, tuple(names), tuple(index.digest for index in indexes), tuple(placed), tuple(blocks),
                 artifacts, tuple(notes))
    canonical = json.dumps(_content(*arguments), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return NarrativeDocument(*arguments, hashlib.sha256(canonical.encode("utf-8")).hexdigest())


def by_id(document: NarrativeDocument) -> dict[str, NarrativeBlock]:
    return {block.narrative_id: block for block in document.blocks}


def block_text(index: SourceIndex, block: SourceBlock) -> str:
    """A block's text, or for a data table, which keeps none, the text of its table's cells."""
    if block.text or block.table is None:
        return block.text
    table = next((table for table in index.tables if table.path == block.path), None)
    return "" if table is None else " ".join(cell.text for row in table.rows for cell in row if cell.text)


def problems(document: NarrativeDocument, indexes: Sequence[SourceIndex]) -> dict[str, list[str]]:
    """Checks that the narrative loses, repeats and misplaces nothing: every block that is not page furniture is in exactly
    one passage, in the document's order, each passage's text is its blocks' text, and each passage has a section."""
    found: dict[str, list[str]] = {"coverage": [], "text": [], "sections": []}
    keys = {section.key for section in document.sections}
    for index in indexes:
        blocks = {block.block_id: block for block in index.blocks}
        expected = [block.block_id for block in index.blocks if block.kind != "page_artifact"]
        used = [block_id for passage in document.blocks if passage.document == index.name for block_id in passage.source_block_ids]
        if used != expected:
            found["coverage"].append(f"{index.name}: {len(used)} blocks are in passages and {len(expected)} are not page furniture, or their order differs")
        for passage in document.blocks:
            if passage.document == index.name and all(i in blocks for i in passage.source_block_ids) \
                    and passage.text != " ".join(blocks[i].text for i in passage.source_block_ids):
                found["text"].append(f"passage {passage.index} is not the text of its blocks")
    found["sections"] = [f"passage {passage.index} is under {passage.section_key}, which is no section of the document"
                         for passage in document.blocks if passage.section_key not in keys]
    return found
