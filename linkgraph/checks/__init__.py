"""Bring structured facts and narrative passages together as evidence for an agent to reason over. Deterministic: this identifies
and checks evidence, and never writes an answer, fetches anything or uses a model."""

from ..core.evidence_ids import fact_id
from .source import check_citations

__all__ = ["check_citations", "fact_id"]
