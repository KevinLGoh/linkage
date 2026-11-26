"""The canonical data contract of documents/blocks/ (docs/foundation/DESIGN.md section 4). Mappings are returned, never
rendered; the digest is over the canonical JSON of the mapping, so it has no timestamps and no process state."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from ...core.refs import SourceRef

# A rule change that alters any output is a new ruleset, which changes every block_id visibly.
RULESET = "unstructured_v3"

BLOCK_TYPES = frozenset({"heading", "paragraph", "list_item", "footnote", "caption", "text", "table", "page_artifact"})
ROLES = frozenset({"primary_html", "exhibit"})
# Text that reached the tree and was left out, and markup that never reached it. Only the first kind counts in text
# conservation; the second is reported so that nothing vanishes silently.
TEXT_EXCLUSIONS = frozenset({"non_content", "ixbrl_header", "hidden"})
MARKUP_EXCLUSIONS = frozenset({"comment", "declaration", "unparsed_markup"})
EXCLUSION_REASONS = TEXT_EXCLUSIONS | MARKUP_EXCLUSIONS


def block_id(content_sha256: str, ruleset: str, start: int, end: int) -> str:
    """Stable while the filing's content and the ruleset are; an ordinal such as P317 would shift whenever the parser changes.
    Built on the content hash, because SEC's delivery changes the received bytes on every fetch."""
    return hashlib.sha256(f"{content_sha256}|{ruleset}|{start}|{end}".encode()).hexdigest()[:16]


@dataclass(frozen=True)
class SourceSpan:
    start: int              # byte offset into Document.content, inclusive
    end: int                # byte offset, exclusive
    dom_path: str

    def to_mapping(self) -> dict[str, Any]:
        return {"start": self.start, "end": self.end, "dom_path": self.dom_path}


@dataclass(frozen=True)
class TableInfo:
    rows: int
    columns: int
    text_characters: int    # non-whitespace characters inside the table: counted for conservation, never prose

    def to_mapping(self) -> dict[str, Any]:
        return {"rows": self.rows, "columns": self.columns, "text_characters": self.text_characters}


@dataclass(frozen=True)
class Exclusion:
    reason: str
    start: int | None       # None when the excluded element holds no text
    end: int | None
    characters: int

    def to_mapping(self) -> dict[str, Any]:
        return {"reason": self.reason, "start": self.start, "end": self.end, "characters": self.characters}


@dataclass(frozen=True)
class UnstructuredBlock:
    block_id: str
    order: int
    block_type: str
    text: str               # empty for a data table
    text_sha256: str
    span: SourceSpan
    signals: Mapping[str, Any]
    table: TableInfo | None = None

    def to_mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"block_id": self.block_id, "order": self.order, "block_type": self.block_type,
                               "text": self.text, "text_sha256": self.text_sha256, "span": self.span.to_mapping(),
                               "signals": dict(sorted(self.signals.items()))}
        if self.table is not None:
            out["table"] = self.table.to_mapping()
        return out


@dataclass(frozen=True)
class UnstructuredDocument:
    source: SourceRef       # records the bytes received, including SEC's delivery script
    content_sha256: str     # identifies the filing's content, without that script
    delivery_script_removed: bool
    ruleset: str
    encoding: str
    blocks: tuple[UnstructuredBlock, ...]
    excluded: tuple[Exclusion, ...]
    digest: str

    def to_mapping(self) -> dict[str, Any]:
        return {"source": self.source.to_mapping(), "content_sha256": self.content_sha256,
                "delivery_script_removed": self.delivery_script_removed, "ruleset": self.ruleset, "encoding": self.encoding,
                "blocks": [b.to_mapping() for b in self.blocks], "excluded": [e.to_mapping() for e in self.excluded],
                "digest": self.digest}


def stable_source(source: SourceRef) -> dict[str, Any]:
    """A source without what varies per fetch: the received bytes' hash and size."""
    return {"url": source.document.url, "name": source.name, "role": source.role,
            "filing": source.filing.to_mapping() if source.filing is not None else None}


def content_digest(source: SourceRef, content: str, ruleset: str, encoding: str, blocks: tuple[UnstructuredBlock, ...],
                   excluded: tuple[Exclusion, ...]) -> str:
    """Over the filing's content, not the response, so a second fetch of the same filing gives the same digest."""
    canonical = json.dumps({"source": stable_source(source), "content_sha256": content, "ruleset": ruleset, "encoding": encoding,
                            "blocks": [b.to_mapping() for b in blocks], "excluded": [e.to_mapping() for e in excluded]},
                           ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def frozen_signals(signals: Mapping[str, Any]) -> Mapping[str, Any]:
    return MappingProxyType(dict(signals))
