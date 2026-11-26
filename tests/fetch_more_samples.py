"""Fetch rarer sample filings: old 8-K items, old 8-K/As and plain-text exhibits.

    python -m tests.fetch_more_samples [--tickers AAPL,IBM] [--per-item 3] [--amendments 6] [--text 12]

Across a wider set of companies, and only from 8-Ks filed before 23 August 2004:
- up to --per-item 8-Ks for each of the old items 1, 3, 4, 6, 8, 10 and 11, chosen by SEC's own list of items;
- up to --amendments 8-K/As;
each with its index page, its primary document if it is HTML, and its EX-99 exhibits whether HTML or plain text.
From 10-Ks filed before 2002: up to --text plain-text EX-21 and EX-10 exhibits, each with its filing's index page.

Files go to linkgraph/annotation/filings/samples/more/, which git ignores, with manifest.json. Needs SEC_USER_AGENT, in
the shell or in .env. Prints counts only."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from linkgraph.annotation.fetch_corpus import parse_index_page
from linkgraph.core.errors import LinkgraphError
from linkgraph.sources.sec import transport
from linkgraph.sources.sec.delivery import content_sha256
from linkgraph.sources.sec.filings import filing_base_url, list_filings, resolve_entity

TICKERS = ("AAPL", "MSFT", "INTC", "IBM", "HPQ", "ORCL", "CSCO", "TXN", "MU", "AMD", "QCOM", "GE", "F", "T", "VZ", "XOM",
           "CVX", "COP", "JNJ", "PFE", "MRK", "BMY", "ABT", "KO", "PEP", "PG", "WMT", "TGT", "HD", "LOW", "MCD", "DIS",
           "BA", "CAT", "DE", "MMM", "HON", "LMT", "JPM", "BAC", "C", "WFC", "GS", "MS", "AXP", "AIG", "ALL", "TRV")
OLD_ITEMS = ("1", "3", "4", "6", "8", "10", "11")
NEW_8K_ITEMS = "2004-08-23"
OUT = Path(__file__).resolve().parents[1] / "linkgraph" / "annotation" / "filings" / "samples" / "more"
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.(html?|txt)", re.IGNORECASE)
_HTML = re.compile(r".*\.html?", re.IGNORECASE)
_TEXT = re.compile(r".*\.txt", re.IGNORECASE)


def _save(kind: str, filing: dict[str, Any], name: str, doc_type: str) -> dict[str, Any]:
    url = f"{filing_base_url(filing['cik'], filing['accession'])}/{name}"
    raw = transport.http_get(url)
    path = OUT / kind / f"{filing['ticker']}-{filing['accession']}" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return {"name": name, "type": doc_type, "url": url, "path": path.relative_to(OUT).as_posix(),
            "content_sha256": content_sha256(raw)}


def _filing(kind: str, filing: dict[str, Any], prefixes: tuple[str, ...], text_only: bool) -> dict[str, Any]:
    index = _save(kind, filing, f"{filing['accession']}-index.htm", "index")
    listed = parse_index_page((OUT / index["path"]).read_bytes())
    documents = []
    if not text_only and _HTML.fullmatch(filing["primary_document"] or ""):
        documents.append(_save(kind, filing, filing["primary_document"], filing["form"]))
    for d in listed:
        if (d["type"].upper().startswith(prefixes) and _NAME.fullmatch(d["name"]) and d["name"] != filing["primary_document"]
                and (not text_only or _TEXT.fullmatch(d["name"]))):
            documents.append(_save(kind, filing, d["name"], d["type"]))
    return {"ticker": filing["ticker"], "cik": filing["cik"], "accession": filing["accession"], "form": filing["form"],
            "filing_date": filing["filing_date"], "items": filing.get("items", ""), "index": index["path"],
            "documents": documents}


def _html(filing: dict[str, Any]) -> bool:
    return bool(_HTML.fullmatch(filing["primary_document"] or ""))


def _items(filing: dict[str, Any]) -> set[str]:
    return {i.strip() for i in filing.get("items", "").split(",") if i.strip()}


def fetch(tickers: list[str], per_item: int, amendments: int, text: int) -> dict[str, Any]:
    manifest: dict[str, Any] = {"8-K before 2004, rare items": [], "8-K/A before 2004": [], "text exhibits": [], "errors": []}
    wanted = {item: per_item for item in OLD_ITEMS}
    seen: set[str] = set()
    for ticker in tickers:
        try:
            cik = resolve_entity(ticker=ticker)["cik"]
            old = [dict(f, ticker=ticker) for f in list_filings(cik, forms=["8-K"], limit=0, include_amendments=True)
                   if f["filing_date"] < NEW_8K_ITEMS]
            for filing in old:
                hits = [i for i in _items(filing) if wanted.get(i, 0) > 0]
                if not filing["is_amendment"] and hits and filing["accession"] not in seen and _html(filing):
                    manifest["8-K before 2004, rare items"].append(_filing("8-K-old-rare", filing, ("EX-99",), False))
                    seen.add(filing["accession"])
                    for item in hits:
                        wanted[item] -= 1
            for filing in [f for f in old if f["is_amendment"] and _html(f)][:1]:
                if len(manifest["8-K/A before 2004"]) < amendments:
                    manifest["8-K/A before 2004"].append(_filing("8-K-A-old", filing, ("EX-99",), False))
            if len(manifest["text exhibits"]) < text:
                for filing in [dict(f, ticker=ticker) for f in list_filings(cik, forms=["10-K"], limit=0)
                               if f["filing_date"] < "2002-01-01"][:1]:
                    record = _filing("text-exhibits", filing, ("EX-21", "EX-10"), True)
                    if record["documents"]:
                        manifest["text exhibits"].append(record)
        except LinkgraphError as exc:
            manifest["errors"].append({"ticker": ticker, "error": str(exc)})
    manifest["items still wanted"] = {item: n for item, n in wanted.items() if n > 0}
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tickers", default=",".join(TICKERS))
    parser.add_argument("--per-item", type=int, default=3)
    parser.add_argument("--amendments", type=int, default=6)
    parser.add_argument("--text", type=int, default=12)
    args = parser.parse_args()
    manifest = fetch([t.strip().upper() for t in args.tickers.split(",") if t.strip()], args.per_item, args.amendments,
                     args.text)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for key in ("8-K before 2004, rare items", "8-K/A before 2004", "text exhibits"):
        filings = manifest[key]
        print(f"{key}: {len(filings)} filings, {sum(len(f['documents']) for f in filings)} documents")
    print(f"old items with fewer samples than asked: {manifest['items still wanted'] or 'none'}")
    print(f"errors: {len(manifest['errors'])}")
    for error in manifest["errors"]:
        print(f"  {error['ticker']}: {error['error']}")


if __name__ == "__main__":
    main()
