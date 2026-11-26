"""Join pieces the source split across a page. Only with evidence on both sides: a sentence left open and a continuation
starting in lower case, with nothing but page furniture between them. A table between two pieces keeps them apart."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

from ..blocks.models import UnstructuredBlock

_SENTENCE_END = '.:;?!)"”’'
_MERGEABLE = {"paragraph", "text"}
_OPEN_HEADING = re.compile(r"\b(?:of|and|the|in|for|to|on|with|or|at|by)$", re.IGNORECASE)


@dataclass
class Piece:
    blocks: list[UnstructuredBlock] = field(default_factory=list)
    artifact_between: bool = False

    @property
    def text(self) -> str:
        return " ".join(b.text for b in self.blocks)

    @property
    def kind(self) -> str:
        return self.blocks[0].block_type


def group(blocks: Iterable[UnstructuredBlock]) -> tuple[list[Piece], int]:
    """Pieces in order, and the number of page artifacts left out."""
    pieces: list[Piece] = []
    artifacts = 0
    crossed_artifact = False
    for block in blocks:
        if block.block_type == "page_artifact":
            artifacts += 1
            crossed_artifact = True
            continue
        previous = pieces[-1] if pieces else None
        if previous is not None and _continues(previous, block, crossed_artifact):
            previous.blocks.append(block)
        else:
            pieces.append(Piece([block]))
        crossed_artifact = False
    return pieces, artifacts


def _continues(previous: Piece, block: UnstructuredBlock, crossed_artifact: bool) -> bool:
    last = previous.blocks[-1]
    if last.block_type in _MERGEABLE and block.block_type in _MERGEABLE:
        return crossed_artifact and last.text[-1] not in _SENTENCE_END and block.text[0].islower()
    # A heading the source broke across two lines: "...RESULTS OF" then "OPERATIONS".
    return (not crossed_artifact and last.block_type == "heading" and block.block_type == "heading"
            and bool(_OPEN_HEADING.search(last.text)) and len(block.text) <= 80)
