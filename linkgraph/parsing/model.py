"""The data contract of the source index. The digest is over the canonical JSON of the mapping, so it has no timestamps and
no process state."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

# A rule change that alters any output is a new index name, which changes every block_id visibly. v2 is v1 without two
# rules: the lines of SEC's envelope are no longer blocks, and a line is no longer a heading for opening with an item
# or note label. v1 can still be built, by name, to map its passage ids to v2's.
INDEX = "source_index_v2"
INDEX_V1 = "source_index_v1"

KINDS = frozenset({"heading", "paragraph", "list_item", "footnote", "caption", "text", "table", "page_artifact"})
# Text that is in the stream and was left out of the blocks, and markup that holds none of the stream. Only the first
# kind counts in text conservation; the second is reported so that nothing vanishes silently.
TEXT_EXCLUSIONS = frozenset({"non_content", "ixbrl_header", "hidden", "sec_envelope"})
MARKUP_EXCLUSIONS = frozenset({"comment", "declaration"})
EXCLUSION_REASONS = TEXT_EXCLUSIONS | MARKUP_EXCLUSIONS


def block_id(content_sha256: str, index: str, start: int, end: int) -> str:
    """Stable while the filing's content, the index name and the pinned parser are. Built on the content hash, because
    SEC's delivery changes the received bytes on every fetch."""
    return hashlib.sha256(f"{content_sha256}|{index}|{start}|{end}".encode()).hexdigest()[:16]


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
class SourceBlock:
    block_id: str
    order: int
    kind: str
    text: str               # empty for a data table
    text_sha256: str
    start: int              # character offset into the document's text stream, inclusive
    end: int
    path: str               # the element that holds the block's first text; for display, since `start` locates it
    signals: Mapping[str, Any]
    table: TableInfo | None = None

    def to_mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"block_id": self.block_id, "order": self.order, "kind": self.kind, "text": self.text,
                               "text_sha256": self.text_sha256, "start": self.start, "end": self.end, "path": self.path,
                               "signals": dict(sorted(self.signals.items()))}
        if self.table is not None:
            out["table"] = self.table.to_mapping()
        return out


@dataclass(frozen=True)
class Anchor:
    name: str               # the value of an id, or of a name on an <a>
    attribute: str          # id or name
    position: int           # where its element opens in the text stream
    hidden: bool            # inside text left out of the blocks, as the facts of an Inline XBRL header are

    def to_mapping(self) -> dict[str, Any]:
        return {"name": self.name, "attribute": self.attribute, "position": self.position, "hidden": self.hidden}


@dataclass(frozen=True)
class Link:
    target: str             # the href as written
    start: int              # the text stream between the link's tags
    end: int
    hidden: bool

    def to_mapping(self) -> dict[str, Any]:
        return {"target": self.target, "start": self.start, "end": self.end, "hidden": self.hidden}


@dataclass(frozen=True)
class Cell:
    text: str
    start: int | None       # None for a cell with no text
    end: int | None
    colspan: int
    rowspan: int
    header: bool            # a <th>
    hidden_characters: int  # text the filing sets in the cell and does not show, such as a label under display:none

    def to_mapping(self) -> dict[str, Any]:
        return {"text": self.text, "start": self.start, "end": self.end, "colspan": self.colspan, "rowspan": self.rowspan,
                "header": self.header, "hidden_characters": self.hidden_characters}


@dataclass(frozen=True)
class SourceTable:
    """Every table of the document, layout or data, as its markup sets it out. Whether it is a data table is the blocks'
    to say: a data table's block carries this table's path."""
    order: int
    start: int              # the text stream between the table's tags
    end: int
    path: str
    depth: int              # tables it is set inside
    rows: tuple[tuple[Cell, ...], ...]

    def to_mapping(self) -> dict[str, Any]:
        return {"order": self.order, "start": self.start, "end": self.end, "path": self.path, "depth": self.depth,
                "rows": [[cell.to_mapping() for cell in row] for row in self.rows]}


@dataclass(frozen=True)
class SourceIndex:
    name: str               # the document's name within its filing; not part of the digest
    content_sha256: str     # identifies the filing's content, without SEC's delivery script
    delivery_script_removed: bool
    index: str
    parser: str             # the pinned parser the offsets hold under
    encoding: str
    characters: int         # length of the text stream
    blocks: tuple[SourceBlock, ...]
    excluded: tuple[Exclusion, ...]
    anchors: tuple[Anchor, ...]
    links: tuple[Link, ...]
    tables: tuple[SourceTable, ...]
    digest: str

    def to_mapping(self) -> dict[str, Any]:
        return {"name": self.name, "delivery_script_removed": self.delivery_script_removed,
                **_content(self.content_sha256, self.index, self.parser, self.encoding, self.characters, self.blocks, self.excluded,
                           self.anchors, self.links, self.tables),
                "digest": self.digest}


def _content(content_sha256: str, index: str, parser: str, encoding: str, characters: int, blocks: tuple[SourceBlock, ...],
             excluded: tuple[Exclusion, ...], anchors: tuple[Anchor, ...], links: tuple[Link, ...],
             tables: tuple[SourceTable, ...]) -> dict[str, Any]:
    return {"content_sha256": content_sha256, "index": index, "parser": parser, "encoding": encoding, "characters": characters,
            "blocks": [b.to_mapping() for b in blocks], "excluded": [e.to_mapping() for e in excluded],
            "anchors": [a.to_mapping() for a in anchors], "links": [x.to_mapping() for x in links],
            "tables": [t.to_mapping() for t in tables]}


def content_digest(*args: Any) -> str:
    """Over the filing's content, not the response, so a second fetch of the same filing gives the same digest."""
    canonical = json.dumps(_content(*args), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def frozen_signals(signals: Mapping[str, Any]) -> Mapping[str, Any]:
    return MappingProxyType(dict(signals))
