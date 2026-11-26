"""Canonical document content: ordered, source-traceable blocks with no financial meaning."""

from .extractor import extract
from .models import RULESET, SourceSpan, TableInfo, UnstructuredBlock, UnstructuredDocument, Exclusion

__all__ = ["extract", "RULESET", "SourceSpan", "TableInfo", "UnstructuredBlock", "UnstructuredDocument", "Exclusion"]
