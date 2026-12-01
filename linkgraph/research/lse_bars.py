"""Turn the pinned LSE Data and SEC files into the daily-bars CSV that `sources.CsvBarsSource` reads.

    python -m linkgraph.research.lse_bars --prices DIR --shares DIR --bars FILE

Each registrant with a price series (`lse_prices`) gets one row a session, under its `cik:` security id:
- open, high, low, close and volume. From daily candles, the provider's own: the whole day, 04:00 to 20:00 New York, so
  the open is the first pre-market trade and the close the last after-hours one. From 30-minute candles, the regular
  session: those that start from 09:30 to 15:30 New York, so an early close ends with its last candle, and the open is
  the session's first trade, not the opening auction's price.
- `split_factor`, new shares per old, from the splits that took effect that day, and `distribution`, the cash dividends
  that went ex that day, as paid. With prices as published, `total_return` is `split_factor * (close + distribution) /
  previous close - 1`, as `CsvBarsSource` would compute it, written here so that a day can be left without one. The
  provider also records spin-offs as factors; where it gives one as a value factor this is the spin-off's total
  return, but one it recorded inverted (IDT's Rafael spin-off, 27 March 2018, as a 1-for-2 reverse split) would read as
  a 67% loss. So a factor the day's own move contradicts, an open over the previous close more than `CONTRADICTED`
  times away from 1 / `split_factor`, leaves that day's return missing, and the day is named.
- `shares_outstanding` from the latest cover-page count filed before the day (`shares`), blank where none is known.

A registrant is left out, and named, when its dividends cannot be read whole: the provider reports them unlinked or
unavailable, in another unit than USD, or cut to the newest 500 with older ones inside the window. No delisting
return exists in the source, so the bars are not survivorship-free: pass `survivorship_free=False` and an assumed
delisting return to `CsvBarsSource`, and report `source(...)` with every result, as the licence asks for a citation."""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import sys
from collections import defaultdict
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence
from zoneinfo import ZoneInfo

from ..core.errors import LinkgraphError
from ..sources import lse, pinned
from .lse_prices import LISTINGS, candles_name, factors_name
from .securities import security_id
from .shares import SharesOutstanding, shares_name

NEW_YORK = ZoneInfo("America/New_York")
OPEN, CLOSE = time(9, 30), time(16, 0)
COLUMNS = ("security", "date", "open", "high", "low", "close", "volume", "split_factor", "distribution",
           "total_return", "shares_outstanding")
# A true split moves the open by its own ratio within a normal day's move; a factor further off than this is not one.
CONTRADICTED = 1.5


def sessions(candles_csv: str) -> dict[date, dict[str, float]]:
    """The regular session of each New York day, from 30-minute candles timed in UTC."""
    days: dict[date, list[tuple[datetime, dict[str, str]]]] = defaultdict(list)
    for row in csv.DictReader(io.StringIO(candles_csv)):
        start = datetime.fromisoformat(row["time"]).replace(tzinfo=timezone.utc).astimezone(NEW_YORK)
        if OPEN <= start.time() < CLOSE:
            days[start.date()].append((start, row))
    bars = {}
    for day, held in sorted(days.items()):
        held.sort(key=lambda pair: pair[0])
        rows = [row for _, row in held]
        bars[day] = {"open": float(rows[0]["open"]), "close": float(rows[-1]["close"]),
                     "high": max(float(r["high"]) for r in rows), "low": min(float(r["low"]) for r in rows),
                     "volume": sum(float(r["volume"]) for r in rows)}
    return bars


def daily(candles_csv: str) -> dict[date, dict[str, float]]:
    """The provider's daily candles, by the session date it gives each."""
    return {date.fromisoformat(row["date"]): {name: float(row[name]) for name in ("open", "high", "low", "close", "volume")}
            for row in csv.DictReader(io.StringIO(candles_csv))}


READERS = {"1d": daily, "30m": sessions}
SESSIONS = {"1d": "the provider's daily candles, 04:00 to 20:00 New York, pre-market and after-hours included",
            "30m": "regular-session bars, 09:30 to 16:00 New York, from 30-minute candles"}


def corporate_actions(factors: dict[str, Any], start: date) -> tuple[dict[date, float], dict[date, float]]:
    """Split factors and dividends paid, by day.

    Raises:
        LinkgraphError: the dividends cannot be read whole from `start` on.
    """
    splits: dict[date, float] = defaultdict(lambda: 1.0)
    for split in factors.get("splits", []):
        splits[date.fromisoformat(split["date"])] *= float(split["volume_factor"])
    held = factors.get("dividends") or {}
    status = held.get("status")
    if status == "none":
        return dict(splits), {}
    if status != "ok":
        raise LinkgraphError(f"dividends {status or 'missing'}")
    if held.get("unit") != "USD":
        raise LinkgraphError(f"dividends in {held.get('unit')}, not USD")
    rows = held.get("rows", [])
    if held.get("truncated") and rows and min(date.fromisoformat(r["ex_date"]) for r in rows) > start:
        raise LinkgraphError("dividends cut to the newest 500, older ones inside the window")
    paid: dict[date, float] = defaultdict(float)
    for row in rows:
        if row.get("amount") is not None:
            paid[date.fromisoformat(row["ex_date"])] += float(row["amount"])
    return dict(splits), dict(paid)


def contradicted(split: float, open_price: float, previous_close: float) -> bool:
    """Whether a split factor disagrees with the day's own move, the open against the previous close."""
    return abs(math.log(open_price / previous_close * split)) > math.log(CONTRADICTED)


def bars(prices: Path, shares: Path) -> tuple[list[dict[str, Any]], list[tuple[str, str]], list[tuple[str, date]]]:
    """The rows of every registrant with a price series, each one left out with its reason, and each day whose split
    factor its own prices contradict."""
    listed = json.loads(pinned.read(prices / LISTINGS))
    start, end = date.fromisoformat(listed["from"]), date.fromisoformat(listed["to"])
    timeframe = listed.get("timeframe", "30m")
    read = READERS[timeframe]
    rows, left_out, unsplit = [], [], []
    for entry in listed["listings"]:
        pair_id, cik = entry["pair_id"], entry["cik"]
        if pair_id is None or entry.get("reason"):
            left_out.append((cik, entry.get("reason") or "no listing"))
            continue
        try:
            splits, paid = corporate_actions(json.loads(pinned.read(prices / factors_name(pair_id))), start)
        except LinkgraphError as exc:
            left_out.append((cik, str(exc)))
            continue
        counts = (SharesOutstanding.read(shares, cik) if pinned.entry(shares, shares_name(cik))
                  else SharesOutstanding([]))
        previous = math.nan
        for day, bar in read(pinned.read(prices / candles_name(pair_id, timeframe, start, end)).decode("utf-8")).items():
            count, split, cash = counts.on(day), splits.get(day, 1.0), paid.get(day, 0.0)
            value: float | str = split * (bar["close"] + cash) / previous - 1 if previous > 0 else ""
            if day in splits and previous > 0 and contradicted(split, bar["open"], previous):
                value = ""
                unsplit.append((cik, day))
            previous = bar["close"]
            rows.append({"security": security_id(cik), "date": day.isoformat(), **bar,
                         "split_factor": splits.get(day, ""), "distribution": paid.get(day, ""), "total_return": value,
                         "shares_outstanding": "" if count is None else count})
    return rows, left_out, unsplit


def source(prices: Path) -> str:
    """The citation the licence asks for, with the days the files were fetched and what the prices are."""
    fetched = sorted({entry["fetched_at"][:10] for name in json.loads((prices / pinned.MANIFEST).read_text())
                      if (entry := pinned.entry(prices, name))})
    timeframe = json.loads(pinned.read(prices / LISTINGS)).get("timeframe", "30m")
    return (f"{lse.CITATION}, accessed {fetched[0]} to {fetched[-1]}; the provider's own prices, not official exchange "
            f"prices, from sources it does not publish; {SESSIONS[timeframe]}")


def write(rows: Iterable[dict[str, Any]], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--prices", required=True, type=Path, help="the directory lse_prices wrote")
    parser.add_argument("--shares", required=True, type=Path, help="the directory shares wrote")
    parser.add_argument("--bars", required=True, type=Path, help="the CSV to write")
    args = parser.parse_args(argv)
    try:
        rows, left_out, unsplit = bars(args.prices, args.shares)
    except LinkgraphError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    write(rows, args.bars)
    print(f"{len(rows):,} rows of {len({row['security'] for row in rows})} registrants; {len(left_out)} left out")
    for cik, reason in left_out:
        print(f"  cik:{cik}  {reason}")
    print(f"{len(unsplit)} days whose split factor their prices contradict, left without a return")
    for cik, day in unsplit:
        print(f"  cik:{cik}  {day}")
    print(source(args.prices))
    return 0


if __name__ == "__main__":
    sys.exit(main())
