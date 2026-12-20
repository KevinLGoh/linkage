"""One relationship an extractor read from a passage, before any check."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Candidate:
    counterparty: str
    role: str                 # customer, supplier, subsidiary, parent, competitor or partner, as ANNOTATION.md defines them
    status: str
    exposure: str
    quote: str
