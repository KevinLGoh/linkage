"""Blocks to passages: the pieces the source split across a page joined again, and page furniture left out.

The joining rule is that of narrative_v3, carried over unchanged, but applied to the whole document and not inside each
section. So a passage's identity depends on the blocks alone, and whatever later names the sections cannot change it."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any, Sequence

from .model import SourceBlock, SourceIndex

RULESET = "passages_v1"

_SENTENCE_END = '.:;?!)"”’'
_MERGEABLE = {"paragraph", "text"}
_OPEN_HEADING = re.compile(r"\b(?:of|and|the|in|for|to|on|with|or|at|by)$", re.IGNORECASE)


def passage_id(ruleset: str, block_ids: Sequence[str]) -> str:
    """Stable while the blocks and the ruleset are."""
    return hashlib.sha256(f"{ruleset}|{'|'.join(block_ids)}".encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Passage:
    passage_id: str
    index: int              # position in the document
    kind: str               # its first block's; a data table has empty text, so prose keeps its place around it
    text: str
    block_ids: tuple[str, ...]
    start: int              # the text stream from the first block to the last
    end: int

    def to_mapping(self) -> dict[str, Any]:
        return {"passage_id": self.passage_id, "index": self.index, "kind": self.kind, "text": self.text,
                "block_ids": list(self.block_ids), "start": self.start, "end": self.end}


def _continues(previous: list[SourceBlock], block: SourceBlock, crossed_artifact: bool) -> bool:
    """Only with evidence on both sides: a sentence left open and a continuation starting in lower case, with nothing but
    page furniture between them. A table between two pieces keeps them apart."""
    last = previous[-1]
    if last.kind in _MERGEABLE and block.kind in _MERGEABLE:
        return crossed_artifact and last.text[-1] not in _SENTENCE_END and block.text[0].islower()
    # A heading the source broke across two lines: "...RESULTS OF" then "OPERATIONS".
    return (not crossed_artifact and last.kind == "heading" and block.kind == "heading"
            and bool(_OPEN_HEADING.search(last.text)) and len(block.text) <= 80)


def group(blocks: Sequence[SourceBlock]) -> tuple[list[list[SourceBlock]], int]:
    """The blocks of each passage in order, and the number of page artifacts left out."""
    pieces: list[list[SourceBlock]] = []
    artifacts = 0
    crossed_artifact = False
    for block in blocks:
        if block.kind == "page_artifact":
            artifacts += 1
            crossed_artifact = True
            continue
        if pieces and _continues(pieces[-1], block, crossed_artifact):
            pieces[-1].append(block)
        else:
            pieces.append([block])
        crossed_artifact = False
    return pieces, artifacts


def passages(index: SourceIndex) -> tuple[Passage, ...]:
    pieces, _ = group(index.blocks)
    return tuple(Passage(passage_id(RULESET, [b.block_id for b in piece]), position, piece[0].kind, " ".join(b.text for b in piece),
                         tuple(b.block_id for b in piece), piece[0].start, piece[-1].end)
                 for position, piece in enumerate(pieces))
