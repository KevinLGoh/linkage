"""Place edgartools' sections on the blocks of the source index.

A section edgartools names is placed by evidence in the index, in this order: the anchor its contents page links to;
its opening text, found in the blocks near that anchor; the opening text alone. The place is always a block of the index.
edgartools' own tree and positions are never used, and its text only serves to find the block.

This is the method of section_join_v2, which placed the same sections on the old parser's blocks to audit them. Here the
result is the document's sections. A section that cannot be placed is left out and listed, and its passages stay under
the section before it: every passage is still read whatever is placed.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ..parsing.document import Section, block_text
from ..parsing.model import SourceIndex
from .edgartools import SectionHints

MAPPER = "section_join_v3"      # a change to the matching below is a new mapper, since it changes sections for the same inputs
HEAD = 24                       # letters and digits of a section's opening text that must match a block's
NEAR = (-6, 16)                 # blocks before and after the anchor's block searched for that text
MINIMUM_OPENING = 8

# Names edgartools gives a section in place of its item number.
_FRIENDLY = {"business": "1", "risk_factors": "1A", "mda": "7", "financial_statements": "8", "properties": "2",
             "legal_proceedings": "3", "market_risk": "7A", "controls_procedures": "9A"}
# Forms whose items are numbered within parts, and forms whose items carry a point, as an 8-K's Item 5.02.
PART_SCOPED = frozenset({"10-Q", "10-Q/A"})
CURRENT_REPORTS = frozenset({"8-K", "8-K/A"})
SIGNATURES = "signatures"
# Placed with less evidence than an anchor confirmed by text or a text found once.
WEAK = frozenset({"anchor_only", "duplicate_anchor_only", "text_ambiguous"})


def alnum(text: str) -> str:
    return "".join(c for c in text if c.isalnum())


def item_of(name: str, form: str) -> str | None:
    """The item a section name stands for: "7", "1A", "II-1A" for a 10-Q, "5.02" for an 8-K. None for a section that is no
    item, such as signatures."""
    lowered = name.lower()
    undotted = re.fullmatch(r"item_(\d)(\d\d)", lowered)           # edgartools writes an 8-K's Item 5.02 as item_502
    if undotted:
        return f"{undotted.group(1)}.{undotted.group(2)}"
    match = re.search(r"item[_ ](\d{1,2}[a-c]?)(?:[_.](\d\d))?\b", lowered)
    part = re.search(r"part[_ ]([iv]+)", lowered)
    if match:
        item = match.group(1).upper() + (f".{match.group(2)}" if match.group(2) else "")
        return f"{part.group(1).upper()}-{item}" if (part and form.upper() in PART_SCOPED) else item
    return _FRIENDLY.get(lowered)


def section_key(item: str, form: str) -> tuple[str, str | None, str]:
    """The key, part and item of an item as `item_of` spells it: item_7a, part_ii_item_1a for a 10-Q, item_5_02 for an 8-K."""
    part, _, number = item.rpartition("-")
    if part:
        return f"part_{part.lower()}_item_{number.lower()}", part, number
    if form.upper() in CURRENT_REPORTS:
        return f"item_{item.replace('.', '_')}", None, item
    return f"item_{item.lower()}", None, item


@dataclass(frozen=True)
class SectionRow:
    """One section edgartools names, and the block it was placed on."""
    external_section: str
    key: str | None                     # the section key it stands for; None for a name that is no item and not the signatures
    detection_method: str
    anchor_id: str | None
    anchor_matches: int | None          # anchors of the index that carry the name
    mapping_method: str                 # how it was placed, or unresolved, repeated or not_an_item
    block_order: int | None

    def to_mapping(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass(frozen=True)
class SectionJoin:
    mapper: str
    source: str
    source_version: str
    source_dependencies: Mapping[str, str | None]
    form: str
    document: str
    content_sha256: str
    index: str
    rows: tuple[SectionRow, ...]
    sections: tuple[Section, ...]       # the sections placed, in block order
    warnings: tuple[Mapping[str, Any], ...]
    digest: str

    def to_mapping(self) -> dict[str, Any]:
        return {**_content(self.mapper, self.source, self.source_version, self.source_dependencies, self.form, self.document,
                           self.content_sha256, self.index, self.rows, self.sections, self.warnings), "digest": self.digest}


def _content(mapper, source, source_version, source_dependencies, form, document, content_sha256, index, rows, sections,
             warnings) -> dict[str, Any]:
    return {"mapper": mapper, "source": source, "source_version": source_version,
            "source_dependencies": dict(source_dependencies), "form": form, "document": document,
            "content_sha256": content_sha256, "index": index, "rows": [row.to_mapping() for row in rows],
            "sections": [section.to_mapping() for section in sections], "warnings": [dict(w) for w in warnings]}


def join(index: SourceIndex, hints: SectionHints) -> SectionJoin:
    """The sections of one document: each section in `hints`, which are edgartools' for the text `index` was parsed
    from, placed on a block of `index`."""
    blocks = index.blocks
    form = hints.form
    squeezed = [alnum(block_text(index, block)) for block in blocks]
    ends = [block.end for block in blocks]
    anchors: dict[str, list[int]] = {}
    for anchor in index.anchors:
        if not anchor.hidden and blocks:
            at = min(bisect.bisect_right(ends, anchor.position), len(blocks) - 1)
            if at not in anchors.setdefault(anchor.name, []):
                anchors[anchor.name].append(at)

    def opening(position: int) -> str:
        return "".join(squeezed[position:position + 6])[:HEAD * 3]

    def confirm(head: str, around: int | None) -> list[int]:
        """Blocks whose text, run on into the next few, opens with the section's opening text."""
        if len(head) < MINIMUM_OPENING:
            return []
        candidates = range(len(blocks)) if around is None else range(max(0, around + NEAR[0]), min(len(blocks), around + NEAR[1]))
        return [i for i in candidates if squeezed[i] and opening(i).startswith(head[:HEAD])]

    rows: list[SectionRow] = []
    placed: dict[str, tuple[int, str, str | None, str]] = {}     # key to block order, method, part, item
    for hint in hints.hints:
        item = item_of(hint.name, form)
        if item is not None:
            key, part, number = section_key(item, form)
        elif hint.name.lower() == SIGNATURES:
            key, part, number = SIGNATURES, None, None
        else:
            rows.append(SectionRow(hint.name, None, hint.detection_method, hint.anchor_id, None, "not_an_item", None))
            continue
        if key in placed and hint.detection_method != "toc":
            rows.append(SectionRow(hint.name, key, hint.detection_method, hint.anchor_id, None, "repeated", None))
            continue        # a second, weaker detection of a section already placed
        at_anchors = anchors.get(hint.anchor_id, []) if hint.anchor_id else []
        final, method = None, "unresolved"
        if at_anchors:
            duplicate = "" if len(at_anchors) == 1 else "duplicate_"
            # The first anchor the opening text confirms; with none, the first anchor.
            confirmed = ((block, confirm(hint.opening, block)) for block in at_anchors)
            anchor_block, near = next(((block, found) for block, found in confirmed if found), (at_anchors[0], []))
            if near:
                # Of two blocks as near, the one after the anchor, which a section's text follows.
                final, method = min(near, key=lambda i: (abs(i - anchor_block), i < anchor_block)), f"{duplicate}anchor_text_confirmed"
            else:
                final, method = anchor_block, f"{duplicate}anchor_only"
        else:
            anywhere = confirm(hint.opening, None)
            if len(anywhere) == 1:
                final, method = anywhere[0], "text_unique"
            elif anywhere:
                final, method = anywhere[-1], "text_ambiguous"      # the last is past the contents page
        rows.append(SectionRow(hint.name, key, hint.detection_method, hint.anchor_id,
                               len(at_anchors) if hint.anchor_id else None, method, final))
        if final is not None:
            placed[key] = (final, method, part, number)

    sections = tuple(Section(key, part, number, blocks[order].text or key, index.name, blocks[order].block_id, order, "content", method)
                     for key, (order, method, part, number) in sorted(placed.items(), key=lambda entry: entry[1][0]))
    warnings: list[dict[str, Any]] = []
    for row in rows:
        if row.mapping_method == "unresolved":
            warnings.append({"code": "section_unresolved", "external_section": row.external_section, "key": row.key,
                             "detail": "edgartools names this section, and neither its anchor nor its opening text was found in the index"})
        elif row.mapping_method in WEAK:
            warnings.append({"code": "section_placed_weakly", "external_section": row.external_section, "key": row.key,
                             "method": row.mapping_method, "block_order": row.block_order,
                             "detail": "placed by its anchor alone, or by a text found more than once"})
    shared = Counter(section.start_order for section in sections)
    for section in sections:
        if shared[section.start_order] > 1:
            warnings.append({"code": "sections_start_together", "key": section.key, "block_order": section.start_order,
                             "detail": "several sections were placed on this one block, so all but the last are empty"})
    fields = (MAPPER, hints.source, hints.version, dict(hints.dependencies), form, index.name, index.content_sha256, index.index,
              tuple(rows), sections, tuple(warnings))
    canonical = json.dumps(_content(*fields), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return SectionJoin(*fields, hashlib.sha256(canonical.encode("utf-8")).hexdigest())


def summary(joins: Sequence[SectionJoin]) -> dict[str, Any]:
    """Counts over many joins, for a report."""
    rows = [row for joined in joins for row in joined.rows]
    return {"documents": len(joins), "documents_with_no_section": sum(not joined.sections for joined in joins),
            "sections_named": sum(row.key is not None and row.mapping_method != "repeated" for row in rows),
            "sections_placed": sum(len(joined.sections) for joined in joins),
            "mapping_methods": dict(sorted(Counter(row.mapping_method for row in rows).items())),
            "warnings": dict(sorted(Counter(w["code"] for joined in joins for w in joined.warnings).items()))}
