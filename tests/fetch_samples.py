"""Fetch sample filings for testing 8-K item labels and Exhibit 21 and 10 loading.

    python -m tests.fetch_samples [--tickers AAPL,MSFT] [--eight-ks 4] [--ex10 3]

For each company: its latest 8-Ks (primary documents) and, from its latest 10-K, the HTML documents of type EX-21* and
up to --ex10 of type EX-10*. Files go to linkgraph/annotation/filings/samples/, which git ignores, with a manifest.json
that keeps SEC's own list of items for each 8-K. Needs SEC_USER_AGENT, in the shell or in .env. Prints counts only."""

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
_HTML = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.html?", re.IGNORECASE)


def _save(kind: str, ticker: str, filing: dict[str, Any], name: str, doc_type: str) -> dict[str, Any]:
    url = f"{filing_base_url(filing['cik'], filing['accession'])}/{name}"
    raw = transport.http_get(url)
    path = OUT / kind / f"{ticker}-{filing['accession']}" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return {"name": name, "type": doc_type, "url": url, "path": path.relative_to(OUT).as_posix(),
            "content_sha256": content_sha256(raw)}


def _record(ticker: str, filing: dict[str, Any], documents: list[dict[str, Any]]) -> dict[str, Any]:
    return {"ticker": ticker, "cik": filing["cik"], "accession": filing["accession"], "form": filing["form"],
            "filing_date": filing["filing_date"], "items": filing.get("items", ""), "documents": documents}


def fetch(tickers: list[str], eight_ks: int, ex10: int) -> dict[str, Any]:
    manifest: dict[str, Any] = {"8-K": [], "exhibits": [], "errors": []}
    for ticker in tickers:
        try:
            entity = resolve_entity(ticker=ticker)
            for filing in list_filings(entity["cik"], forms=["8-K"], limit=eight_ks):
                if _HTML.fullmatch(filing["primary_document"] or ""):
                    manifest["8-K"].append(_record(ticker, filing, [_save("8-K", ticker, filing, filing["primary_document"], "8-K")]))
            for filing in list_filings(entity["cik"], forms=["10-K"], limit=1):
                base = filing_base_url(filing["cik"], filing["accession"])
                listed = parse_index_page(transport.http_get(f"{base}/{filing['accession']}-index.htm"))
                wanted = [d for d in listed if d["type"].upper().startswith("EX-21") and _HTML.fullmatch(d["name"])]
                wanted += [d for d in listed if d["type"].upper().startswith("EX-10") and _HTML.fullmatch(d["name"])][:ex10]
                documents = [_save("exhibits", ticker, filing, d["name"], d["type"]) for d in wanted]
                manifest["exhibits"].append(_record(ticker, filing, documents))
        except LinkgraphError as exc:
            manifest["errors"].append({"ticker": ticker, "error": str(exc)})
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tickers", default=",".join(TICKERS))
    parser.add_argument("--eight-ks", type=int, default=4)
    parser.add_argument("--ex10", type=int, default=3)
    args = parser.parse_args()
    manifest = fetch([t.strip().upper() for t in args.tickers.split(",") if t.strip()], args.eight_ks, args.ex10)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    exhibits = sum(len(f["documents"]) for f in manifest["exhibits"])
    print(f"8-Ks: {len(manifest['8-K'])}, exhibit documents: {exhibits}, errors: {len(manifest['errors'])}")
    for error in manifest["errors"]:
        print(f"  {error['ticker']}: {error['error']}")


if __name__ == "__main__":
    main()
