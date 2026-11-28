"""The source index that replaces documents/blocks: lxml on the original bytes, the block rules carried over, and every
block located in the document's text stream. Nothing reads it yet; PARSER_PLAN.md says what comes next."""

from .index import build_index
from .model import INDEX, SourceBlock, SourceIndex

__all__ = ["INDEX", "SourceBlock", "SourceIndex", "build_index"]
