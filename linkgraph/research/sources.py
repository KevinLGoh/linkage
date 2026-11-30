"""Market sources that read files the owner has put on disk, and the Corwin-Schultz spread estimate. Nothing here fetches.

**Daily bars** (`CsvBarsSource`): one CSV file in long format, one row per security and trading day, with a header line.
Blank cells are missing values. Columns, by header name, in any order:

- `security` (required): the security id, as a SecurityMap gives it.
- `date` (required): YYYY-MM-DD.
- `open`, `high`, `low`, `close` (required): prices as traded, unadjusted, in dollars.
- `volume` (required): shares traded.
- `market_cap` or `shares_outstanding` (one required): dollars at the close, or shares, multiplied by the close.
- `total_return`: the simple return from the security's previous row's close to this close, with distributions. Where
  the column is absent, the return is computed as `split_factor * (close + distribution) / previous close - 1`, so
  `distribution` is then required, a blank cell meaning none paid. `split_factor` is optional: new shares per old
  share on its ex-date, else 1, with `distribution` paid per new share. Where `total_return` is present, a blank cell in
  it stays missing; it is never computed.
- `delisting_return`: the return from the last close to the delisting value, given on the security's last row only.

The first row of a security has no return unless the file gives one. A day a security did not trade has no row, so the
next row's return spans the gap.

**Industries**: security id to its industry intervals, `(valid_from, valid_to, label)`, as `industries.industry_intervals`
derives them from SEC SIC codes and the French library's SIC definitions. Dates are inclusive, None is open. Each label
must be one of the benchmark's industries, such as the French file's `Chips`. Two industries for one security on one day
is an error.

**Benchmark returns** (`BenchmarkReturns`): daily market and industry returns, as `read_french` gives them.

**Delisting.** The source's `delisting_return` is compounded into the return of the security's last row. A security
whose last row comes before the last date in the bars file, judged on the whole file and not the loaded window, and
which has no `delisting_return`, gets the caller's `assumed_delisting_return` compounded instead, and the panel's
`source` names every security it was applied to. With no assumed value, none is applied and `source` says how many
securities ended without one. The assumed value reaches every such security, mergers included, though FEASIBILITY.md's
-30% is for performance delistings: give a merged security its own `delisting_return`, such as 0, to exempt it."""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np

from ..core.errors import LinkgraphError
from ..sources import pinned as pinned_files
from .contracts import INDUSTRY_UNKNOWN, Panel

FRENCH_MISSING = (-99.99, -999.0)


@dataclass(frozen=True)
class BenchmarkReturns:
    """Daily simple returns of the market and of each industry, as decimals. A missing value is NaN."""
    dates: tuple[date, ...]             # ascending
    market: np.ndarray                  # [days]
    industry: np.ndarray                # [days, industries]
    industries: tuple[str, ...]         # labels of the industry columns, in order

    def __post_init__(self) -> None:
        if list(self.dates) != sorted(set(self.dates)):
            raise LinkgraphError("benchmark: dates must be ascending and distinct")
        if self.market.shape != (len(self.dates),) or self.industry.shape != (len(self.dates), len(self.industries)):
            raise LinkgraphError("benchmark: arrays do not match its dates and industries")
        if len(set(self.industries)) != len(self.industries):
            raise LinkgraphError("benchmark: industry labels must be distinct")


@dataclass(frozen=True)
class FrenchBlock:
    """One table of a Kenneth French daily file, values still in percent with missing values as NaN."""
    title: str
    columns: tuple[str, ...]
    dates: tuple[date, ...]
    values: np.ndarray                  # [dates, columns]


def _french_date(text: str) -> date:
    if len(text) != 8 or not text.isdigit():
        raise LinkgraphError(f"french: {text!r} is not a daily YYYYMMDD date; only the daily files are read")
    return date(int(text[:4]), int(text[4:6]), int(text[6:]))


def parse_french_daily(text: str) -> tuple[FrenchBlock, ...]:
    """Every table in a Kenneth French Data Library daily CSV file, in file order.

    Written to the published layout: free text lines, then for each table an optional title line, a column line that
    starts with a comma, and rows of a YYYYMMDD date and percent values. -99.99 and -999 mean missing. Not yet run on a
    real download.

    Raises:
        LinkgraphError: a table has no rows, a row's width differs from its column line, or a date is not daily.
    """
    blocks: list[FrenchBlock] = []
    title, columns, rows = "", None, []

    def close_block() -> None:
        if columns is None:
            return
        if not rows:
            raise LinkgraphError(f"french: table {title!r} has no rows")
        values = np.array([row[1] for row in rows], dtype=float)
        values[np.isin(values, FRENCH_MISSING)] = np.nan
        blocks.append(FrenchBlock(title, columns, tuple(row[0] for row in rows), values))

    last_text = ""
    for line in text.splitlines():
        cells = [cell.strip() for cell in line.rstrip("\r\n").split(",")]
        first = cells[0]
        if len(cells) > 1 and first == "" and any(cells[1:]):
            close_block()
            title, columns, rows = last_text, tuple(cells[1:]), []
        elif columns is not None and first[:1].isdigit():
            if len(cells) - 1 != len(columns):
                raise LinkgraphError(f"french: row {first} has {len(cells) - 1} values for {len(columns)} columns")
            rows.append((_french_date(first), [float(cell) for cell in cells[1:]]))
        else:
            if columns is not None and rows:
                close_block()
                columns, rows = None, []
            if line.strip():
                last_text = line.strip()
    close_block()
    return tuple(blocks)


def read_french(factors: Path, industries: Path, *, pinned: bool = True) -> BenchmarkReturns:
    """Market and industry returns from the French daily factors file and an industry portfolios file.

    The market return is Mkt-RF plus RF. The industries come from the value-weighted table, chosen by its title. Both
    are converted from percent to decimals and aligned on the union of their dates, missing where a file has no row.
    Unless `pinned` is turned off, as for made-up files in tests, each file must match the manifest it was fetched with.

    Raises:
        LinkgraphError: a file is not pinned or no longer matches its pin, or lacks the expected table or columns.
    """
    def text(path: Path) -> str:
        raw = pinned_files.read(path) if pinned else path.read_bytes()
        return raw.decode("utf-8", errors="replace")
    factor_blocks = parse_french_daily(text(factors))
    found = [block for block in factor_blocks if {"Mkt-RF", "RF"} <= set(block.columns)]
    if not found:
        raise LinkgraphError(f"french: {factors.name} has no table with Mkt-RF and RF")
    market_block = found[0]
    weighted = [block for block in parse_french_daily(text(industries))
                if "value weighted" in block.title.lower()]
    if not weighted:
        raise LinkgraphError(f"french: {industries.name} has no value-weighted table")
    industry_block = weighted[0]

    days = tuple(sorted(set(market_block.dates) | set(industry_block.dates)))
    row = {day: i for i, day in enumerate(days)}
    market = np.full(len(days), np.nan)
    excess, free = market_block.columns.index("Mkt-RF"), market_block.columns.index("RF")
    market[[row[d] for d in market_block.dates]] = (market_block.values[:, excess] + market_block.values[:, free]) / 100
    industry = np.full((len(days), len(industry_block.columns)), np.nan)
    industry[[row[d] for d in industry_block.dates]] = industry_block.values / 100
    return BenchmarkReturns(days, market, industry, industry_block.columns)


def _number(text: str | None) -> float:
    return float(text) if text not in (None, "") else math.nan


def _day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise LinkgraphError(f"bars: {text!r} is not a YYYY-MM-DD date") from None


class CsvBarsSource:
    """A MarketSource over a daily-bars CSV file, industry intervals and benchmark returns, in the layout of this module.

    The caller states whether the bars hold delisted securities; the reader cannot tell and never guesses."""

    def __init__(self, bars: Path, industries: Mapping[str, Sequence[tuple[date | None, date | None, str]]],
                 benchmark: BenchmarkReturns, *, survivorship_free: bool, source: str,
                 assumed_delisting_return: float | None = None) -> None:
        self.bars, self.industries, self.benchmark = Path(bars), industries, benchmark
        self.survivorship_free, self.source = survivorship_free, source
        self.assumed_delisting_return = assumed_delisting_return

    def _rows(self) -> dict[str, list[dict[str, str]]]:
        with self.bars.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            header = set(reader.fieldnames or ())
            missing = {"security", "date", "open", "high", "low", "close", "volume"} - header
            if missing:
                raise LinkgraphError(f"bars: missing columns {sorted(missing)}")
            if not header & {"market_cap", "shares_outstanding"}:
                raise LinkgraphError("bars: needs market_cap or shares_outstanding")
            if "total_return" not in header and "distribution" not in header:
                raise LinkgraphError("bars: needs total_return, or distribution to compute it")
            by_security: dict[str, list[dict[str, str]]] = {}
            for row in reader:
                by_security.setdefault(row["security"], []).append(row)
        for security, rows in by_security.items():
            rows.sort(key=lambda row: row["date"])
            if len({row["date"] for row in rows}) != len(rows):
                raise LinkgraphError(f"bars: {security} has two rows for one date")
        return by_security

    def _industry_intervals(self) -> dict[str, list[tuple[date | None, date | None, int]]]:
        column = {label: i for i, label in enumerate(self.benchmark.industries)}
        intervals: dict[str, list[tuple[date | None, date | None, int]]] = {}
        for security, labelled in self.industries.items():
            for valid_from, valid_to, label in labelled:
                if label not in column:
                    raise LinkgraphError(f"industries: {label!r} is not an industry of the benchmark returns")
                intervals.setdefault(security, []).append((valid_from, valid_to, column[label]))
        return intervals

    def load(self, start: date, end: date) -> Panel:
        """The panel of every trading day in the bars file from `start` to `end`, inclusive.

        Raises:
            LinkgraphError: the files break the layout, or no bar falls between `start` and `end`.
        """
        by_security = self._rows()
        file_end = max(_day(rows[-1]["date"]) for rows in by_security.values())
        days = tuple(sorted({d for rows in by_security.values() for row in rows
                             if start <= (d := _day(row["date"])) <= end}))
        if not days:
            raise LinkgraphError(f"bars: no rows from {start} to {end}")
        securities = tuple(sorted(s for s, rows in by_security.items()
                                  if any(start <= _day(row["date"]) <= end for row in rows)))
        row_of, column_of = {d: i for i, d in enumerate(days)}, {s: j for j, s in enumerate(securities)}
        shape = (len(days), len(securities))
        fields = {name: np.full(shape, np.nan) for name in
                  ("total_return", "open", "close", "high", "low", "volume", "market_cap")}
        assumed, unassumed = [], []
        for security in securities:
            j, previous_close = column_of[security], math.nan
            rows = by_security[security]
            for position, row in enumerate(rows):
                close = _number(row["close"])
                if "total_return" in row:
                    value = _number(row["total_return"])
                else:
                    split, paid = _number(row.get("split_factor")), _number(row["distribution"])
                    split, paid = (1.0 if math.isnan(split) else split), (0.0 if math.isnan(paid) else paid)
                    value = split * (close + paid) / previous_close - 1 if previous_close > 0 else math.nan
                previous_close = close
                day = _day(row["date"])
                if position == len(rows) - 1:
                    delisting = _number(row.get("delisting_return"))
                    if math.isnan(delisting) and day < file_end and start <= day <= end:
                        if self.assumed_delisting_return is None:
                            unassumed.append(security)
                        else:
                            delisting = self.assumed_delisting_return
                            assumed.append(security)
                    if not math.isnan(delisting):
                        value = (1 + value) * (1 + delisting) - 1
                if day not in row_of:
                    continue
                i = row_of[day]
                fields["total_return"][i, j] = value
                for name in ("open", "high", "low", "volume"):
                    fields[name][i, j] = _number(row[name])
                fields["close"][i, j] = close
                cap = _number(row.get("market_cap"))
                fields["market_cap"][i, j] = cap if not math.isnan(cap) else close * _number(row.get("shares_outstanding"))

        industry = np.full(shape, INDUSTRY_UNKNOWN, dtype=int)
        calendar = np.array(days, dtype="datetime64[D]")
        for security, intervals in self._industry_intervals().items():
            if security not in column_of:
                continue
            assigned = industry[:, column_of[security]]
            for begin, finish, code in intervals:
                inside = np.ones(len(days), dtype=bool)
                if begin is not None:
                    inside &= calendar >= np.datetime64(begin)
                if finish is not None:
                    inside &= calendar <= np.datetime64(finish)
                clash = inside & (assigned != INDUSTRY_UNKNOWN) & (assigned != code)
                if clash.any():
                    raise LinkgraphError(f"industries: {security} has two industries on {days[int(np.argmax(clash))]}")
                assigned[inside] = code

        bench_row = {d: i for i, d in enumerate(self.benchmark.dates)}
        market = np.array([self.benchmark.market[bench_row[d]] if d in bench_row else np.nan for d in days])
        industry_return = np.full((len(days), len(self.benchmark.industries)), np.nan)
        for i, day in enumerate(days):
            if day in bench_row:
                industry_return[i] = self.benchmark.industry[bench_row[day]]

        notes = [self.source]
        if assumed:
            notes.append(f"assumed delisting return {self.assumed_delisting_return:+.2%} applied to {len(assumed)} "
                         f"securities with none in the source: {', '.join(assumed)}")
        if unassumed:
            notes.append(f"{len(unassumed)} securities delisted with no delisting return and none assumed: "
                         f"{', '.join(unassumed)}")
        return Panel(days, securities, industry=industry, industry_return=industry_return, market_return=market,
                     source="; ".join(notes), survivorship_free=self.survivorship_free, **fields)


def corwin_schultz(high: np.ndarray, low: np.ndarray, close: np.ndarray | None = None) -> np.ndarray:
    """The bid-ask spread estimated from each pair of consecutive days' highs and lows, as a fraction of price.

    Corwin, S. A. and Schultz, P. (2012), "A Simple Way to Estimate Bid-Ask Spreads from Daily High and Low Prices",
    Journal of Finance 67(2), 719-760:
    beta = ln(H_t/L_t)^2 + ln(H_t+1/L_t+1)^2, gamma = ln(max(H_t, H_t+1)/min(L_t, L_t+1))^2,
    alpha = (sqrt(2 beta) - sqrt(beta)) / (3 - 2 sqrt 2) - sqrt(gamma / (3 - 2 sqrt 2)),
    S = 2 (e^alpha - 1) / (1 + e^alpha). As in the paper, a negative two-day estimate is set to zero, and with `close` the
    second day's range is shifted by the overnight gap where it lies wholly above or below the first day's close.

    Arrays run over days along their first axis; the result has one row fewer, the estimate for days t and t+1 in row
    t. A month's spread is the mean of its rows. NaN in, NaN out."""
    high, low = np.asarray(high, dtype=float), np.asarray(low, dtype=float)
    later_high, later_low = high[1:].copy(), low[1:].copy()
    if close is not None:
        earlier_close = np.asarray(close, dtype=float)[:-1]
        up = np.where(later_low > earlier_close, later_low - earlier_close, 0.0)
        down = np.where(later_high < earlier_close, earlier_close - later_high, 0.0)
        later_high, later_low = later_high - up + down, later_low - up + down
    with np.errstate(invalid="ignore", divide="ignore"):
        beta = np.log(high[:-1] / low[:-1]) ** 2 + np.log(later_high / later_low) ** 2
        gamma = np.log(np.fmax(high[:-1], later_high) / np.fmin(low[:-1], later_low)) ** 2
        denominator = 3 - 2 * math.sqrt(2)
        alpha = (np.sqrt(2 * beta) - np.sqrt(beta)) / denominator - np.sqrt(gamma / denominator)
        spread = 2 * (np.exp(alpha) - 1) / (1 + np.exp(alpha))
    nan = np.isnan(beta) | np.isnan(gamma)
    return np.where(nan, np.nan, np.maximum(spread, 0.0))
