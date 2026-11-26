"""The canonical data contract of documents/passages/. Deterministic: the digest covers the canonical JSON and no process state.
Every passage names the unstructured blocks it came from, which carry byte spans into the SEC document."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from ...core.refs import FilingId, SourceRef
from ..blocks.models import stable_source

RULESET = "narrative_v3"

PASSAGE_KINDS = frozenset({"heading", "paragraph", "list_item", "footnote", "caption", "text", "table"})
SECTION_ROLES = frozenset({"content", "pointer"})
SECTION_METHODS = frozenset({"item_heading", "pointer_resolved", "title_fallback", "structural"})
STATUSES = frozenset({"ok", "unsupported_form"})


def narrative_id(ruleset: str, source_block_ids: tuple[str, ...]) -> str:
    """Stable while the source blocks and the ruleset are."""
    return hashlib.sha256(f"{ruleset}|{'|'.join(source_block_ids)}".encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Section:
    key: str                # item_7, part_ii_item_1a, item_2_02 (8-K), item_5 (8-K before August 2004), front_matter,
                            # exhibit_other, signatures, or exhibit_21 for an exhibit read on its own
    part: str | None
    item: str | None
    title: str
    document: str           # document name within the filing
    start_block_id: str
    start_order: int
    role: str               # content, or pointer when the text only says where the content is
    method: str
    pointer_text: str | None = None

    def to_mapping(self) -> dict[str, Any]:
        return {"key": self.key, "part": self.part, "item": self.item, "title": self.title, "document": self.document,
                "start_block_id": self.start_block_id, "start_order": self.start_order, "role": self.role,
                "method": self.method, "pointer_text": self.pointer_text}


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
    start: int              # byte span in `document`, from the first source block to the last
    end: int

    def to_mapping(self) -> dict[str, Any]:
        return {"narrative_id": self.narrative_id, "index": self.index, "kind": self.kind, "text": self.text,
                "section_key": self.section_key, "section_role": self.section_role,
                "heading_path": list(self.heading_path), "document": self.document,
                "source_block_ids": list(self.source_block_ids), "start": self.start, "end": self.end}


@dataclass(frozen=True)
class NarrativeDocument:
    filing: FilingId | None
    form: str
    ruleset: str
    status: str             # unsupported_form keeps every passage but assigns no items
    sources: tuple[SourceRef, ...]      # record the bytes received
    source_digests: tuple[str, ...]     # the digest of each UnstructuredDocument, binding this output to its input
    sections: tuple[Section, ...]
    blocks: tuple[NarrativeBlock, ...]
    page_artifacts: int     # unstructured page_artifact blocks left out of the passages
    notes: tuple[str, ...]
    digest: str

    def to_mapping(self) -> dict[str, Any]:
        return {**content_mapping(self.filing, self.form, self.ruleset, self.status, self.sources, self.source_digests,
                                  self.sections, self.blocks, self.page_artifacts, self.notes),
                "sources": [s.to_mapping() for s in self.sources], "digest": self.digest}


def content_mapping(filing, form, ruleset, status, sources, source_digests, sections, blocks, page_artifacts,
                    notes) -> dict[str, Any]:
    return {"filing": filing.to_mapping() if filing is not None else None, "form": form, "ruleset": ruleset,
            "status": status, "sources": [stable_source(s) for s in sources], "source_digests": list(source_digests),
            "sections": [s.to_mapping() for s in sections], "blocks": [b.to_mapping() for b in blocks],
            "page_artifacts": page_artifacts, "notes": list(notes)}


def content_digest(*args: Any) -> str:
    canonical = json.dumps(content_mapping(*args), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
