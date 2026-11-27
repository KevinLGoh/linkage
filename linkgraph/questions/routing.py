"""Which branch of the question layer a question belongs to, by one small rule on its words.

A question is structured when it names a financial statement line, asks for a measure of it (an amount, a change or a ratio),
and asks for no reason. Anything else is narrative. "What were net sales in 2025?" is structured; "Why did gross margin
change?" is narrative, because it asks why, though it names a line and a change. The rule reads words only, so a question can be
put on the wrong side; it decides only what the result says about calculation, never which evidence is returned."""

from __future__ import annotations

import re
from typing import Any

NARRATIVE = "narrative"
STRUCTURED = "structured"

LINE_ITEMS = (
    "revenue", "revenues", "net sales", "sales", "net revenue", "net revenues", "net income", "net loss", "net earnings",
    "earnings per share", "eps", "gross margin", "gross margins", "gross profit", "operating income", "operating loss",
    "operating expenses", "operating margin", "cost of sales", "cost of revenue", "cost of goods sold",
    "research and development", "r&d", "selling general and administrative", "sg&a", "total assets", "total liabilities",
    "shareholders' equity", "stockholders' equity", "shareholders equity", "stockholders equity", "cash and cash equivalents",
    "cash", "cash flow", "cash flows", "free cash flow", "capital expenditures", "capex", "depreciation", "amortization",
    "dividends", "dividend", "share repurchases", "long term debt", "debt", "inventories", "inventory",
    "accounts receivable", "income taxes", "income tax", "provision for income taxes", "effective tax rate", "tax rate",
    "interest expense", "shares outstanding",
)
MEASURE_CUES = (
    "how much", "how many", "by how much", "what was", "what were", "amount", "total", "figure", "value", "change", "changed",
    "increase", "increased", "decrease", "decreased", "grow", "grew", "growth", "decline", "declined", "rise", "rose", "fall",
    "fell", "ratio", "percent", "percentage", "%", "compared", "compare",
)
NARRATIVE_CUES = (
    "why", "explain", "explains", "explanation", "reason", "reasons", "cause", "caused", "causes", "drove", "driven", "driver",
    "drivers", "factors", "describe", "discuss", "what led", "how come", "due to", "attributed", "attributable",
)


def _normalised(question: str) -> str:
    text = question.casefold().replace("’", "'").replace("-", " ").replace("%", " % ")
    return " " + " ".join(re.findall(r"[a-z0-9&'%]+", text)) + " "


def _found(text: str, phrases: tuple[str, ...]) -> list[str]:
    return [p for p in phrases if f" {p} " in text]


def classify(question: str) -> tuple[str, dict[str, Any]]:
    """The route, and the cues that decided it, so the decision can be read and disputed."""
    text = _normalised(question)
    basis = {"line_items": _found(text, LINE_ITEMS), "measure_cues": _found(text, MEASURE_CUES),
             "narrative_cues": _found(text, NARRATIVE_CUES)}
    structured = bool(basis["line_items"]) and bool(basis["measure_cues"]) and not basis["narrative_cues"]
    return (STRUCTURED if structured else NARRATIVE), basis
