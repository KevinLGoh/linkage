"""Fetch sample filings for testing 8-K item labels and exhibit loading.

    python -m tests.fetch_samples [--tickers AAPL,MSFT] [--eight-ks 4] [--ex99 2] [--amendments 1] [--old 2] [--ex10 3]

For each company:
- its latest 8-Ks, with each one's index page and up to --ex99 HTML exhibits of type EX-99*;
- up to --amendments of its latest 8-K/As, the same way;
- up to --old HTML 8-Ks filed before 23 August 2004, when 8-K items were numbered 1 to 12, the same way;
- from its latest 10-K, the index page, the HTML documents of type EX-21* and up to --ex10 of type EX-10*.

Files go to linkgraph/annotation/filings/samples/, which git ignores, with a manifest.json that keeps SEC's own list of
items for each 8-K. Needs SEC_USER_AGENT, in the shell or in .env. Prints counts only."""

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

TICKERS = ("AAPL", "MSFT", "NVDA", "INTC", "JNJ", "XOM", "JPM", "WMT", "BA", "PFE", "KO", "CAT")
OUT = Path(__file__).resolve().parents[1] / "linkgraph" / "annotation" / "filings" / "samples"
NEW_8K_ITEMS = "2004-08-23"
_HTML = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.html?", re.IGNORECASE)


def _save(kind: str, ticker: str, filing: dict[str, Any], name: str, doc_type: str) -> dict[str, Any]:
    url = f"{filing_base_url(filing['cik'], filing['accession'])}/{name}"
    raw = transport.http_get(url)
    path = OUT / kind / f"{ticker}-{filing['accession']}" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return {"name": name, "type": doc_type, "url": url, "path": path.relative_to(OUT).as_posix(),
            "content_sha256": content_sha256(raw)}


def _record(ticker: str, filing: dict[str, Any], documents: list[dict[str, Any]], index: str | None) -> dict[str, Any]:
    return {"ticker": ticker, "cik": filing["cik"], "accession": filing["accession"], "form": filing["form"],
            "filing_date": filing["filing_date"], "items": filing.get("items", ""), "index": index, "documents": documents}


def _with_exhibits(kind: str, ticker: str, filing: dict[str, Any], prefixes: dict[str, int],
                   primary: bool) -> dict[str, Any]:
    """The filing's index page, its primary document if asked, and up to the given number of HTML exhibits per prefix."""
    index_name = f"{filing['accession']}-index.htm"
    index = _save(kind, ticker, filing, index_name, "index")
    documents = [_save(kind, ticker, filing, filing["primary_document"], filing["form"])] if primary else []
    listed = parse_index_page((OUT / index["path"]).read_bytes())
    for prefix, cap in prefixes.items():
        wanted = [d for d in listed if d["type"].upper().startswith(prefix) and _HTML.fullmatch(d["name"])
                  and d["name"] != filing["primary_document"]]
        documents += [_save(kind, ticker, filing, d["name"], d["type"]) for d in wanted[:cap]]
    return _record(ticker, filing, documents, index["path"])


def _html(filing: dict[str, Any]) -> bool:
    return bool(_HTML.fullmatch(filing["primary_document"] or ""))


def fetch(tickers: list[str], eight_ks: int, ex99: int, amendments: int, old: int, ex10: int) -> dict[str, Any]:
    manifest: dict[str, Any] = {"8-K": [], "8-K/A": [], "8-K before 2004": [], "exhibits": [], "errors": []}
    for ticker in tickers:
        try:
            cik = resolve_entity(ticker=ticker)["cik"]
            for filing in [f for f in list_filings(cik, forms=["8-K"], limit=eight_ks) if _html(f)]:
                manifest["8-K"].append(_with_exhibits("8-K", ticker, filing, {"EX-99": ex99}, True))
            if amendments:
                found = [f for f in list_filings(cik, forms=["8-K"], limit=0, include_amendments=True)
                         if f["is_amendment"] and _html(f)]
                for filing in found[:amendments]:
                    manifest["8-K/A"].append(_with_exhibits("8-K-A", ticker, filing, {"EX-99": ex99}, True))
            if old:
                found = [f for f in list_filings(cik, forms=["8-K"], limit=0)
                         if f["filing_date"] < NEW_8K_ITEMS and _html(f)]
                for filing in found[:old]:
                    manifest["8-K before 2004"].append(_with_exhibits("8-K-old", ticker, filing, {"EX-99": ex99}, True))
            for filing in list_filings(cik, forms=["10-K"], limit=1):
                manifest["exhibits"].append(_with_exhibits("exhibits", ticker, filing, {"EX-21": 9, "EX-10": ex10}, False))
        except LinkgraphError as exc:
            manifest["errors"].append({"ticker": ticker, "error": str(exc)})
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tickers", default=",".join(TICKERS))
    parser.add_argument("--eight-ks", type=int, default=4)
    parser.add_argument("--ex99", type=int, default=2)
    parser.add_argument("--amendments", type=int, default=1)
    parser.add_argument("--old", type=int, default=2)
    parser.add_argument("--ex10", type=int, default=3)
    args = parser.parse_args()
    manifest = fetch([t.strip().upper() for t in args.tickers.split(",") if t.strip()],
                     args.eight_ks, args.ex99, args.amendments, args.old, args.ex10)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for key in ("8-K", "8-K/A", "8-K before 2004", "exhibits"):
        filings = manifest[key]
        print(f"{key}: {len(filings)} filings, {sum(len(f['documents']) for f in filings)} documents")
    print(f"errors: {len(manifest['errors'])}")
    for error in manifest["errors"]:
        print(f"  {error['ticker']}: {error['error']}")


if __name__ == "__main__":
    main()
