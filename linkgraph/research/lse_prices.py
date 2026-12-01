"""Fetch the daily price inputs of the registrants the research needs from LSE Data, each file pinned by its hash.

    python -m linkgraph.research.lse_prices --ciks FILE --from 2016-12-01 --to 2025-12-31 --out DIR [--repin]

FILE names one CIK a line, bare or as `cik:<10 digits>`. For each, in order:
1. Its listing: the rows of the provider's company profiles (`company_profiles.csv`, today's snapshot) whose `cik` it
   is, funds and ETFs left out. A CIK with no listing, or with several (share classes), gets none: a price series is
   never chosen for it. The listing's symbol is then looked up in the US stocks catalogue, and only one instrument
   (`pair_id`, which never changes with a rename) is taken; two, such as a reused ticker, are an abstention too.
2. Its splits and dividends (`factors_<pair_id>.json`): amounts as paid, not adjusted for splits.
3. Its 30-minute candles over the dates, as published (`as_published=1`), not split-adjusted
   (`candles_<pair_id>_<from>_<to>.csv`). Thirty-minute candles, not daily ones: the provider's daily candle spans
   04:00 to 20:00 New York, so its open and close are not the regular session's. `lse_bars` keeps 09:30 to 16:00.

The listings and every abstention go in `listings.json`. A file already pinned is not fetched again, so a run stopped by
the daily row allowance is finished by running it again; `--repin` fetches everything again and takes revised bytes.
`--to` must be a closed date: a day still trading would change under its pin.

On the free plan the history reaches ten years back from today, so it cannot reach TRAIN's start (spec.py); a request
before it is refused by the API with `history-limit`. Nothing here runs without the owner's own key (`sources.lse`)."""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..core.errors import LinkgraphError
from ..sources import lse, pinned

MARKET = "us_stocks"
TIMEFRAME = "30m"
PROFILES = "company_profiles.csv"
LISTINGS = "listings.json"


def read_ciks(path: Path) -> list[str]:
    ciks = []
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip().removeprefix("cik:")
        if text:
            if not text.isdigit():
                raise LinkgraphError(f"{path}: {line!r} is not a CIK")
            ciks.append(text.zfill(10))
    return list(dict.fromkeys(ciks))


def candles_name(pair_id: int, start: date, end: date) -> str:
    return f"candles_{pair_id}_{start}_{end}.csv"


def factors_name(pair_id: int) -> str:
    return f"factors_{pair_id}.json"


def _fetched(out: Path, name: str, repin: bool) -> bool:
    return not repin and pinned.entry(out, name) is not None


def profiles(out: Path, repin: bool) -> list[dict[str, str]]:
    if not _fetched(out, PROFILES, repin):
        params = {"dataset": "company_profiles", "format": "csv"}
        pinned.record(out, PROFILES, lse.export("reference/export", params), lse.url("reference/export", params), repin=repin)
    return list(csv.DictReader(io.StringIO(pinned.read(out / PROFILES).decode("utf-8"))))


def symbols_by_cik(rows: Iterable[dict[str, str]]) -> dict[str, list[str]]:
    """Each CIK's listed symbols, funds and ETFs left out."""
    found: dict[str, list[str]] = {}
    for row in rows:
        cik = (row.get("cik") or "").strip()
        if cik.isdigit() and row.get("is_etf") not in ("1", "True") and row.get("is_fund") not in ("1", "True"):
            found.setdefault(cik.zfill(10), []).append(row["symbol"])
    return {cik: sorted(set(symbols)) for cik, symbols in found.items()}


def listing(cik: str, symbols: Sequence[str]) -> dict[str, Any]:
    """The one instrument of the CIK, or the reason it has none."""
    if len(symbols) != 1:
        return {"cik": cik, "pair_id": None, "reason": f"{len(symbols)} listings", "symbols": list(symbols)}
    pairs = lse.get_json("pairs", {"market": MARKET, "symbol": symbols[0]}).get("pairs", [])
    if len(pairs) != 1:
        return {"cik": cik, "pair_id": None, "reason": f"{len(pairs)} instruments for the symbol", "symbols": list(symbols)}
    pair = pairs[0]
    return {"cik": cik, "pair_id": int(pair["pair_id"]), "symbol": pair["symbol"], "name": pair.get("name"),
            "listed_date": pair.get("listed_date"), "delisted_date": pair.get("delisted_date"), "reason": None}


def fetch(ciks: Sequence[str], start: date, end: date, out: Path, *, repin: bool = False) -> dict[str, Any]:
    """Fetch and pin every input; the listings, with counts of what was fetched, skipped and had no rows."""
    if end >= datetime.now(timezone.utc).date():
        raise LinkgraphError(f"--to {end} is not a closed day; give one before today")
    if start > end:
        raise LinkgraphError(f"--from {start} is after --to {end}")
    by_cik = symbols_by_cik(profiles(out, repin))
    known = {} if repin or pinned.entry(out, LISTINGS) is None else {
        row["cik"]: row for row in json.loads(pinned.read(out / LISTINGS))["listings"]}
    rows, counts = [], {"fetched": 0, "already pinned": 0, "no rows": 0}
    for cik in ciks:
        row = known.get(cik) or listing(cik, by_cik.get(cik, []))
        rows.append(row)
        if row["pair_id"] is None:
            continue
        pair_id = row["pair_id"]
        if not _fetched(out, factors_name(pair_id), repin):
            params = {"market": MARKET, "pair_id": pair_id}
            pinned.record(out, factors_name(pair_id), lse.get("factors", params)[0], lse.url("factors", params), repin=repin)
        name = candles_name(pair_id, start, end)
        if _fetched(out, name, repin):
            counts["already pinned"] += 1
            continue
        params = {"market": MARKET, "pair_id": pair_id, "timeframe": TIMEFRAME, "from": start.isoformat(),
                  "to": end.isoformat(), "format": "csv", "as_published": 1}
        try:
            raw = lse.export("export", params)
        except LinkgraphError as exc:
            if "data-unavailable" not in str(exc):
                raise
            row["reason"] = "no candles in the dates"
            counts["no rows"] += 1
            continue
        pinned.record(out, name, raw, lse.url("export", params), repin=repin)
        counts["fetched"] += 1
    written = {"from": start.isoformat(), "to": end.isoformat(), "timeframe": TIMEFRAME, "listings": rows}
    pinned.record(out, LISTINGS, json.dumps(written, indent=1).encode("utf-8"), "derived: profiles and pairs", repin=True)
    return {"listings": rows, **counts}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ciks", required=True, type=Path, help="one CIK a line")
    parser.add_argument("--from", dest="start", required=True, type=date.fromisoformat)
    parser.add_argument("--to", dest="end", required=True, type=date.fromisoformat)
    parser.add_argument("--out", required=True, type=Path, help="a directory outside the repository's tracked files")
    parser.add_argument("--repin", action="store_true", help="fetch every file again and take revised bytes")
    args = parser.parse_args(argv)
    try:
        result = fetch(read_ciks(args.ciks), args.start, args.end, args.out, repin=args.repin)
    except LinkgraphError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    without = [row for row in result["listings"] if row["pair_id"] is None or row["reason"]]
    print(f"{len(result['listings'])} registrants; {result['fetched']} fetched, {result['already pinned']} already pinned, "
          f"{result['no rows']} with no candles; {len(without)} without a price series")
    for row in without:
        print(f"  cik:{row['cik']}  {row['reason']}  {' '.join(row.get('symbols', []))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
