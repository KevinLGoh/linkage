"""Narrative organisation of a filing: sections, heading hierarchy and readable passages over the blocks of documents/blocks/."""

from .extractor import extract_narrative
from .models import RULESET, NarrativeBlock, NarrativeDocument, Section

__all__ = ["extract_narrative", "RULESET", "NarrativeBlock", "NarrativeDocument", "Section"]
