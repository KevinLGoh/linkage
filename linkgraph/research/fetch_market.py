"""Fetch the free supporting data the research reads, and pin each file by its hash.

    python -m linkgraph.research.fetch_market french --out DIR        # daily factors and 49 industry portfolios
    python -m linkgraph.research.fetch_market fred --out DIR          # the 3-month Treasury bill rate, DTB3
    python -m linkgraph.research.fetch_market figi --out DIR NVDA AMD # today's identifiers of US tickers

Each run writes its files into DIR and adds them to DIR/manifest.json with the address, the time and the SHA-256, so a
later run of the research can say exactly which download it read. A file is replaced only by a new download of the same
name, and the manifest then holds the new hash.

None of these is a price source. The French files give the market and industry returns the target is measured against,
and a risk-free rate; FRED gives a risk-free rate from its own source; OpenFIGI gives the identifiers a ticker has
today, not those it had on a past date, so it cannot place a ticker in history by itself.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import sys
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from ..core.errors import LinkgraphError
from ..sources import public

FRENCH = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
FRENCH_FILES = {"french_factors_daily.csv": "F-F_Research_Data_Factors_daily_CSV.zip",
                "french_49_industries_daily.csv": "49_Industry_Portfolios_daily_CSV.zip"}
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id="
FRED_SERIES = "DTB3"
OPENFIGI = "https://api.openfigi.com/v3/mapping"
OPENFIGI_KEY = "OPENFIGI_API_KEY"
# Jobs in one request, as OpenFIGI allows without a key and with one.
FIGI_JOBS = {False: 10, True: 100}
MAX_UNZIPPED_BYTES = 500_000_000
MANIFEST = "manifest.json"


def _record(out: Path, name: str, raw: bytes, url: str) -> dict[str, Any]:
    """Write one file and its line of the manifest, the file first and whole, so a failed write leaves the old pair."""
    out.mkdir(parents=True, exist_ok=True)
    partial = out / f".{name}.partial"
    partial.write_bytes(raw)
    os.replace(partial, out / name)
    entry = {"url": url, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
             "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    path = out / MANIFEST
    manifest = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    manifest[name] = entry
    partial = out / f".{MANIFEST}.partial"
    partial.write_text(json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(partial, path)
    return entry


def unzip_one(raw: bytes, source: str) -> bytes:
    """The one file of a zip archive, as the French library packs each CSV.

    Raises:
        LinkgraphError: the bytes are no archive, or it holds no file or several, or one too large to be a CSV of returns.
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        # What came instead is shown, since a site answers a wrong address with a page as readily as with an error.
        raise LinkgraphError(f"{source} is not a zip archive: it is {len(raw):,} bytes and starts {raw[:60]!r}") from exc
    members = [member for member in archive.infolist() if not member.is_dir()]
    if len(members) != 1:
        raise LinkgraphError(f"{source} holds {len(members)} files, and one was expected")
    if members[0].file_size > MAX_UNZIPPED_BYTES:
        raise LinkgraphError(f"{source} unpacks to {members[0].file_size:,} bytes, so it is not read")
    return archive.read(members[0])


def fetch_french(out: Path) -> dict[str, Any]:
    """The daily factors and the 49 industry portfolios, as `research.sources.read_french` reads them."""
    return {name: _record(out, name, unzip_one(public.fetch(FRENCH + packed), packed), FRENCH + packed)
            for name, packed in FRENCH_FILES.items()}


def read_fred(path: Path) -> dict[date, float]:
    """A FRED series file: each day's value, in the series' own units. A day FRED marks with a point or leaves blank,
    as a holiday, is left out.

    Raises:
        LinkgraphError: the file is not a date column and one value column.
    """
    rows = list(csv.reader(path.read_text(encoding="utf-8").splitlines()))
    if not rows or len(rows[0]) != 2 or rows[0][0].strip().lower() not in {"observation_date", "date"}:
        raise LinkgraphError(f"fred: {path.name} does not start with a date column and one series")
    values: dict[date, float] = {}
    for number, row in enumerate(rows[1:], 2):
        if len(row) != 2:
            raise LinkgraphError(f"fred: {path.name} line {number} has {len(row)} cells")
        if row[1].strip() not in {"", "."}:
            try:
                values[date.fromisoformat(row[0].strip())] = float(row[1])
            except ValueError as exc:
                raise LinkgraphError(f"fred: {path.name} line {number} is not a date and a number") from exc
    return values


def fetch_fred(out: Path, series: str = FRED_SERIES) -> dict[str, Any]:
    if not series.isalnum():
        raise LinkgraphError(f"fred: {series!r} is not a series id")
    name = f"fred_{series.lower()}.csv"
    entry = _record(out, name, public.fetch(FRED + series), FRED + series)
    read_fred(out / name)       # a page in place of the series must not be pinned as data
    return {name: entry}


def figi_of(tickers: Sequence[str], *, exchange: str = "US") -> dict[str, list[dict[str, Any]]]:
    """What OpenFIGI lists today under each ticker on `exchange`: no entry is an empty list.

    Raises:
        LinkgraphError: OpenFIGI answers with an error for a ticker, or with other than one answer for each.
    """
    key = os.environ.get(OPENFIGI_KEY)
    found: dict[str, list[dict[str, Any]]] = {}
    for at in range(0, len(tickers), FIGI_JOBS[bool(key)]):
        asked = list(tickers[at:at + FIGI_JOBS[bool(key)]])
        jobs = [{"idType": "TICKER", "idValue": ticker, "exchCode": exchange} for ticker in asked]
        raw = public.fetch(OPENFIGI, body=jobs, headers={"X-OPENFIGI-APIKEY": key} if key else None)
        try:
            answers = json.loads(raw)
        except ValueError as exc:
            raise LinkgraphError("openfigi: the answer is not JSON") from exc
        if not isinstance(answers, list) or len(answers) != len(asked):
            raise LinkgraphError(f"openfigi: {len(asked)} tickers were asked and the answer does not hold one entry for each")
        for ticker, answer in zip(asked, answers):
            if "error" in answer:
                raise LinkgraphError(f"openfigi: {ticker}: {answer['error']}")
            found[ticker] = list(answer.get("data", []))
    return found


def fetch_figi(out: Path, tickers: Sequence[str]) -> dict[str, Any]:
    found = figi_of(sorted(set(tickers)))
    raw = json.dumps(found, indent=1, sort_keys=True).encode("utf-8")
    return {"openfigi_tickers.json": _record(out, "openfigi_tickers.json", raw, OPENFIGI)}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch the free supporting data the research reads, pinned by hash.")
    parser.add_argument("source", choices=("french", "fred", "figi"))
    parser.add_argument("tickers", nargs="*", help="for figi: the US tickers to look up")
    parser.add_argument("--out", required=True, type=Path, help="the directory the files and manifest.json go in")
    parser.add_argument("--series", default=FRED_SERIES, help="for fred: the series id (default: %(default)s)")
    args = parser.parse_args(argv)
    if args.source == "figi" and not args.tickers:
        parser.error("figi needs at least one ticker")
    try:
        written = (fetch_french(args.out) if args.source == "french" else fetch_fred(args.out, args.series) if args.source == "fred"
                   else fetch_figi(args.out, args.tickers))
    except LinkgraphError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for name, entry in written.items():
        print(f"{name}  {entry['bytes']:,} bytes  sha256 {entry['sha256'][:16]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
