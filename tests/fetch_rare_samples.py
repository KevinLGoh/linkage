"""Fetch the rarest sample 8-Ks: old items 3, 8 and 11, and 8-Ks whose item labels are out of order.

    python -m tests.fetch_rare_samples [--tickers PCG,UAL] [--items 3,8,11] [--per-item 3] [--scan 60] [--latest 25] [--keep 15]

- Across a wide set of companies, including some that went through bankruptcy before 2004: up to --per-item 8-Ks filed
  before 23 August 2004 for each of --items, chosen by SEC's own list of items, each with its index page.
- For the first --scan companies: their latest --latest 8-Ks are read, and up to --keep whose decimal item labels do not
  appear in ascending order are saved, each with its index page. The order test is a rough text scan; it picks
  candidates, it does not decide anything.

Files go to linkgraph/annotation/filings/samples/rare/, which git ignores, with manifest.json. Needs SEC_USER_AGENT, in
the shell or in .env. Prints counts only."""

from __future__ import annotations

import argparse
import html
import json
import re
from pathlib import Path
from typing import Any

from linkgraph.core.errors import LinkgraphError
from linkgraph.sources.sec import transport
from linkgraph.sources.sec.delivery import content_sha256
from linkgraph.sources.sec.filings import filing_base_url, list_filings, resolve_entity

TICKERS = ("PCG", "EIX", "UAL", "AAL", "DAL", "LUV", "OC", "AWI", "CNO", "NRG", "AES", "XRX", "RAD", "CMS", "WMB", "HAL",
           "GT", "X", "AA", "NAV", "DUK", "SO", "D", "EXC", "XEL", "ED", "AEP", "ETR", "PEG", "SRE", "AAPL", "MSFT", "INTC",
           "IBM", "HPQ", "ORCL", "CSCO", "TXN", "MU", "AMD", "QCOM", "ADBE", "AMAT", "ADI", "GE", "F", "T", "VZ", "XOM",
           "CVX", "COP", "OXY", "SLB", "JNJ", "PFE", "MRK", "BMY", "ABT", "LLY", "AMGN", "KO", "PEP", "PG", "CL", "KMB",
           "WMT", "TGT", "HD", "LOW", "MCD", "DIS", "CMCSA", "BA", "CAT", "DE", "MMM", "HON", "LMT", "NOC", "GD", "RTX",
           "UNP", "CSX", "NSC", "FDX", "UPS", "JPM", "BAC", "C", "WFC", "GS", "MS", "AXP", "AIG", "ALL", "TRV", "MET",
           "PRU", "USB", "PNC", "BK", "SCHW", "CVS", "WBA", "KR", "SYY", "NKE", "TJX", "GPS", "M", "JWN", "KSS", "BBY",
           "EBAY", "AMZN", "YHOO", "MO", "PM", "GIS", "K", "HSY", "CPB", "SJM", "HRL", "TSN", "ADM", "BG", "IP", "WY",
           "DOW", "DD", "EMN", "PPG", "SHW", "ECL", "APD", "NEM", "FCX", "NUE", "MAS", "WHR", "HAS", "MAT", "EK", "MOT")
OLD_ITEMS = ("3", "8", "11")
NEW_8K_ITEMS = "2004-08-23"
OUT = Path(__file__).resolve().parents[1] / "linkgraph" / "annotation" / "filings" / "samples" / "rare"
_HTML = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.html?", re.IGNORECASE)
_LABEL = re.compile(r"\bitem\s+(\d)\.(\d\d)\b", re.IGNORECASE)


def _save(kind: str, filing: dict[str, Any], name: str, doc_type: str, raw: bytes | None = None) -> dict[str, Any]:
    url = f"{filing_base_url(filing['cik'], filing['accession'])}/{name}"
    raw = transport.http_get(url) if raw is None else raw
    path = OUT / kind / f"{filing['ticker']}-{filing['accession']}" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return {"name": name, "type": doc_type, "url": url, "path": path.relative_to(OUT).as_posix(),
            "content_sha256": content_sha256(raw)}


def _record(kind: str, filing: dict[str, Any], raw: bytes | None = None) -> dict[str, Any]:
    index = _save(kind, filing, f"{filing['accession']}-index.htm", "index")
    primary = _save(kind, filing, filing["primary_document"], filing["form"], raw)
    return {"ticker": filing["ticker"], "cik": filing["cik"], "accession": filing["accession"], "form": filing["form"],
            "filing_date": filing["filing_date"], "items": filing.get("items", ""), "index": index["path"],
            "documents": [primary]}


def _html(filing: dict[str, Any]) -> bool:
    return bool(_HTML.fullmatch(filing["primary_document"] or ""))


def out_of_order(raw: bytes) -> bool:
    """Whether the first mention of each decimal item label is not in ascending order, in the visible text."""
    text = html.unescape(re.sub(rb"<[^>]+>", b" ", raw).decode("utf-8", "replace"))
    first: list[tuple[int, int]] = []
    for match in _LABEL.finditer(text):
        item = (int(match.group(1)), int(match.group(2)))
        if item not in first:
            first.append(item)
    return first != sorted(first)


def fetch(tickers: list[str], items: tuple[str, ...], per_item: int, scan: int, latest: int, keep: int) -> dict[str, Any]:
    manifest: dict[str, Any] = {"8-K before 2004, rarest items": [], "8-K out of order": [], "errors": []}
    wanted = {item: per_item for item in items}
    scanned = 0
    for position, ticker in enumerate(tickers):
        try:
            cik = resolve_entity(ticker=ticker)["cik"]
            if any(wanted.values()):
                for filing in list_filings(cik, forms=["8-K"], limit=0):
                    found = {i.strip() for i in filing.get("items", "").split(",")} & {i for i, n in wanted.items() if n}
                    if filing["filing_date"] < NEW_8K_ITEMS and found and _html(filing):
                        manifest["8-K before 2004, rarest items"].append(_record("old", dict(filing, ticker=ticker)))
                        for item in found:
                            wanted[item] -= 1
            if position < scan and len(manifest["8-K out of order"]) < keep:
                for filing in [f for f in list_filings(cik, forms=["8-K"], limit=latest) if _html(f)]:
                    filing = dict(filing, ticker=ticker)
                    raw = transport.http_get(f"{filing_base_url(filing['cik'], filing['accession'])}/{filing['primary_document']}")
                    scanned += 1
                    if out_of_order(raw) and len(manifest["8-K out of order"]) < keep:
                        manifest["8-K out of order"].append(_record("order", filing, raw))
        except LinkgraphError as exc:
            manifest["errors"].append({"ticker": ticker, "error": str(exc)})
    manifest["items still wanted"] = {item: n for item, n in wanted.items() if n > 0}
    manifest["8-Ks scanned for order"] = scanned
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tickers", default=",".join(TICKERS))
    parser.add_argument("--items", default=",".join(OLD_ITEMS))
    parser.add_argument("--per-item", type=int, default=3)
    parser.add_argument("--scan", type=int, default=60)
    parser.add_argument("--latest", type=int, default=25)
    parser.add_argument("--keep", type=int, default=15)
    args = parser.parse_args()
    manifest = fetch([t.strip().upper() for t in args.tickers.split(",") if t.strip()],
                     tuple(i.strip() for i in args.items.split(",") if i.strip()), args.per_item, args.scan, args.latest, args.keep)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for key in ("8-K before 2004, rarest items", "8-K out of order"):
        print(f"{key}: {len(manifest[key])} filings")
    print(f"8-Ks scanned for order: {manifest['8-Ks scanned for order']}")
    print(f"old items with fewer samples than asked: {manifest['items still wanted'] or 'none'}")
    print(f"errors: {len(manifest['errors'])}")
    for error in manifest["errors"]:
        print(f"  {error['ticker']}: {error['error']}")


if __name__ == "__main__":
    main()
