"""Which registrants are one business, and which businesses were kept apart for the holdout sheets."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

HELD_OUT = Path("labels") / "held_out_businesses.json"
# Registrants of one business, kept on the same side of the holdout split, as successions.py derives them from SEC's records.
# Read from its output, not through the module, so the extraction arms' code tags do not follow its imports.
BUSINESS = json.loads((Path(__file__).resolve().parent / "successions.json").read_text(encoding="utf-8"))["business"]


def business(anchor: str) -> str:
    return BUSINESS.get(anchor, anchor)


def _held_out() -> dict[str, Any]:
    return json.loads((Path(__file__).resolve().parent / HELD_OUT).read_text(encoding="utf-8"))


def holdout_businesses() -> set[str]:
    """The five businesses drawn for the holdout on 27 November 2026, as pinned in HELD_OUT. The pin, not a fresh draw, so
    a change to the anchor list or the business groups can never move a business across the split of the labelled sheets."""
    return set(_held_out()["holdout"])


def fresh_businesses() -> set[str]:
    """The prototype businesses that made the fresh holdout, as pinned in HELD_OUT."""
    return set(_held_out()["fresh"])
