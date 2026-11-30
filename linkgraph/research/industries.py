"""Each registrant's industry among the Kenneth French Data Library's 49, from its SEC SIC code and the library's own SIC
definitions (audit G1). Nothing is typed by hand: the ranges come from the library's file, pinned by hash, and each code
from the registrant's saved SEC submission history.

    python -m linkgraph.research.industries --out DIR        # fetch and pin the 49-industry SIC definitions

SEC's submissions give a registrant's SIC as it is today, and SEC publishes no dated history of it (PLAN.md), so a firm
that changed industry is placed in its current one on every date. A code in none of the ranges has no industry: it is
left unknown, not put in Other. Most of the semiconductor corpus is SIC 3674, which falls in one industry, so this removes
the hand typing without adding industries to predict.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ..core.errors import LinkgraphError
from ..sources import pinned, public
from .fetch_market import FRENCH, unzip_one
from .securities import security_id

SIC_DEFINITIONS = "Siccodes49.zip"
"""The library's archive of the 49-industry SIC definitions. The name follows the library's naming of its other files and
has not been fetched yet: confirm it on the library's Detail for 49 Industry Portfolios page at the first fetch."""
SIC_DEFINITIONS_FILE = "french_49_industries_sic.txt"

_INDUSTRY = re.compile(r"^\s*(\d{1,2})\s+(\S+)\s+(\S.*?)\s*$")
_RANGE = re.compile(r"^\s*(\d{4})-(\d{4})\b")


@dataclass(frozen=True)
class Industry:
    number: int
    label: str                          # the short name the returns file uses as its column header, such as Chips
    name: str
    ranges: tuple[tuple[int, int], ...]


def parse_sic_definitions(text: str) -> tuple[Industry, ...]:
    """The industries of a French SIC definitions file, in file order: a line of number, short label and name, then one
    line per inclusive SIC range. Written to the published layout; not yet run on a real download.

    Raises:
        LinkgraphError: a range comes before any industry, or the file holds no industry with a range.
    """
    industries: list[Industry] = []
    current: list[Any] | None = None
    for line in text.splitlines():
        if (found := _RANGE.match(line)) is not None:
            if current is None:
                raise LinkgraphError(f"french SIC definitions: range {found.group(0).strip()!r} before any industry")
            current[3].append((int(found.group(1)), int(found.group(2))))
        elif (found := _INDUSTRY.match(line)) is not None:
            if current is not None:
                industries.append(Industry(current[0], current[1], current[2], tuple(current[3])))
            current = [int(found.group(1)), found.group(2).strip(), found.group(3), []]
    if current is not None:
        industries.append(Industry(current[0], current[1], current[2], tuple(current[3])))
    if not any(industry.ranges for industry in industries):
        raise LinkgraphError("french SIC definitions: no industry with a SIC range was read")
    return tuple(industries)


def read_sic_definitions(path: Path, *, pinned_file: bool = True) -> tuple[Industry, ...]:
    """The definitions in a fetched file, which must match its pin unless `pinned_file` is turned off, as for made-up files
    in tests.

    Raises:
        LinkgraphError: the file is not pinned or no longer matches its pin, or does not parse.
    """
    raw = pinned.read(path) if pinned_file else path.read_bytes()
    return parse_sic_definitions(raw.decode("latin-1"))


def industry_of(sic: str | int | None, industries: Sequence[Industry]) -> str | None:
    """The label of the first industry, in file order, whose ranges hold the code; None for no code or a code in no range.
    First in file order is an assumption about how the library resolves a code two industries list."""
    if sic in (None, ""):
        return None
    code = int(sic)
    return next((i.label for i in industries if any(low <= code <= high for low, high in i.ranges)), None)


def industry_intervals(histories: Iterable[Mapping[str, Any]], industries: Sequence[Industry]
                       ) -> dict[str, list[tuple[date | None, date | None, str]]]:
    """Security id (`cik:<10 digits>`) to its industry, open on both ends since SEC dates no SIC, for each saved registrant
    whose code falls in an industry. The form `CsvBarsSource` takes."""
    out = {}
    for history in histories:
        label = industry_of(history.get("sic"), industries)
        if label is not None:
            out[security_id(str(history["cik"]))] = [(None, None, label)]
    return out


def fetch_sic_definitions(out: Path, *, repin: bool = False) -> dict[str, Any]:
    """Fetch the definitions and pin them in out/manifest.json. A file pinned with other bytes is refused unless `repin`."""
    url = FRENCH + SIC_DEFINITIONS
    return pinned.record(out, SIC_DEFINITIONS_FILE, unzip_one(public.fetch(url), SIC_DEFINITIONS), url, repin=repin)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch the French library's 49-industry SIC definitions, pinned by hash.")
    parser.add_argument("--out", required=True, type=Path, help="the directory the file and manifest.json go in")
    parser.add_argument("--repin", action="store_true", help="take a revised file in place of the pinned one")
    args = parser.parse_args(argv)
    try:
        entry = fetch_sic_definitions(args.out, repin=args.repin)
        industries = read_sic_definitions(args.out / SIC_DEFINITIONS_FILE)
    except LinkgraphError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"{SIC_DEFINITIONS_FILE}  {entry['bytes']:,} bytes  sha256 {entry['sha256'][:16]}  {len(industries)} industries")
    return 0


if __name__ == "__main__":
    sys.exit(main())
