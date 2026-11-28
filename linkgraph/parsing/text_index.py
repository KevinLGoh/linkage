"""The source index of a plain-text document, such as an exhibit filed before about 2001: one block for each line that
holds text, placed by character offsets into the decoded text.

Nothing is interpreted. A typed table stays lines; reading one into columns stopped with the old plain-text rules."""

from __future__ import annotations

import hashlib

from .lines import normalise
from .model import SourceBlock, SourceIndex, block_id, content_digest, frozen_signals
from .tree import decode

TEXT_INDEX = "text_index_v1"
PARSER = "none"


def build_text_index(raw: bytes, name: str) -> SourceIndex:
    """The index of one plain-text document as received. The text stream is the decoded text itself, so a block's
    offsets are exact."""
    content_hash = hashlib.sha256(raw).hexdigest()
    text, encoding = decode(raw)
    blocks: list[SourceBlock] = []
    position = 0
    for line in text.split("\n"):
        shown = normalise(line)
        if shown:
            start = position + len(line) - len(line.lstrip())
            end = position + len(line.rstrip())
            blocks.append(SourceBlock(block_id(content_hash, TEXT_INDEX, start, end), len(blocks), "text", shown,
                                      hashlib.sha256(shown.encode("utf-8")).hexdigest(), start, end, "", frozen_signals({})))
        position += len(line) + 1
    arguments = (content_hash, TEXT_INDEX, PARSER, encoding, len(text), tuple(blocks), (), (), (), ())
    return SourceIndex(name, content_hash, False, *arguments[1:], content_digest(*arguments))
