"""Shares outstanding by date, from the cover page of each SEC filing: the size filter's input, known when it was filed.

    python -m linkgraph.research.shares --ciks FILE --out DIR [--repin]

A price source's market capitalisation today would be look-ahead in every past month, so the share count comes from the
`dei:EntityCommonStockSharesOutstanding` facts of SEC's company facts (https://data.sec.gov/api/xbrl/companyfacts/), each
with the day it was filed. The facts are saved as `shares_<cik>.json`, pinned by hash. A registrant with several share
classes tags the count by class, which company facts leaves out, so it has none and its market capitalisation stays
missing: the size filter then leaves it out, and nothing is guessed. Needs SEC_USER_AGENT, as every SEC fetch does."""

from __future__ import annotations

import argparse
import json
import sys
from bisect import bisect_left
from datetime import date
from pathlib import Path
from typing import Any, Sequence

from ..core.errors import LinkgraphError
from ..sources import pinned
from ..sources.sec import transport
from .lse_prices import read_ciks

FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"


def shares_name(cik: str) -> str:
    return f"shares_{cik}.json"


def cover_facts(company_facts: dict[str, Any]) -> list[dict[str, Any]]:
    """The cover-page share counts, each with its `end`, `filed`, `form` and `val`, by filing day."""
    units = company_facts.get("facts", {}).get("dei", {}).get("EntityCommonStockSharesOutstanding", {}).get("units", {})
    rows = [{key: fact[key] for key in ("end", "filed", "form", "val")} for fact in units.get("shares", [])
            if all(key in fact for key in ("end", "filed", "val"))]
    return sorted({(r["filed"], r["end"], r["val"]): r for r in rows}.values(), key=lambda r: (r["filed"], r["end"]))


def fetch(ciks: Sequence[str], out: Path, *, repin: bool = False) -> dict[str, int]:
    counts = {"fetched": 0, "already pinned": 0, "none": 0}
    for cik in ciks:
        name = shares_name(cik)
        if not repin and pinned.entry(out, name) is not None:
            counts["already pinned"] += 1
            continue
        address = FACTS_URL.format(cik=cik)
        try:
            facts = cover_facts(transport.http_get_json(address))
        except LinkgraphError as exc:
            if not str(exc).startswith("Not found"):
                raise
            facts = []
        counts["fetched" if facts else "none"] += 1
        pinned.record(out, name, json.dumps(facts, indent=1).encode("utf-8"), address + " (cover-page share counts)",
                      repin=repin)
    return counts


class SharesOutstanding:
    """A registrant's share count on a day: the latest one filed before that day, so a filing is read the day after."""

    def __init__(self, facts: Sequence[dict[str, Any]]) -> None:
        ordered = sorted(facts, key=lambda r: (r["filed"], r["end"]))
        self._filed = [date.fromisoformat(r["filed"]) for r in ordered]
        self._values = [float(r["val"]) for r in ordered]

    @classmethod
    def read(cls, out: Path, cik: str) -> "SharesOutstanding":
        return cls(json.loads(pinned.read(out / shares_name(cik))))

    def on(self, day: date) -> float | None:
        position = bisect_left(self._filed, day)
        return self._values[position - 1] if position else None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ciks", required=True, type=Path, help="one CIK a line")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--repin", action="store_true")
    args = parser.parse_args(argv)
    try:
        counts = fetch(read_ciks(args.ciks), args.out, repin=args.repin)
    except LinkgraphError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"{counts['fetched']} fetched, {counts['already pinned']} already pinned, {counts['none']} with no cover-page count")
    return 0


if __name__ == "__main__":
    sys.exit(main())
