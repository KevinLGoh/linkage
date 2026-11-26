"""Bring structured facts and narrative passages together as evidence for an agent to reason over. Deterministic: this selects,
identifies and checks evidence, and never writes an answer, fetches anything or uses a model."""

from .source import FACT_FIELDS, Selection, check_citations, fact_id, fact_record, select_facts

__all__ = ["FACT_FIELDS", "Selection", "check_citations", "fact_id", "fact_record", "select_facts"]
