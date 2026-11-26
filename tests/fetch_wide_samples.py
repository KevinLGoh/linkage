"""Fetch samples from a wide set of companies: old 8-Ks reporting item 8, and 8-Ks with an exhibit index after the signatures.

    python -m tests.fetch_wide_samples [--skip 0] [--companies 600] [--out wide] [--items 8] [--per-item 5] [--index-companies 80] [--per-company 4] [--keep 20]

- The companies are --companies of SEC's company_tickers.json, one ticker per company, after the first --skip.
- From their 8-Ks filed before 23 August 2004: up to --per-item for each of --items, chosen by SEC's own list of items,
  each with its index page and HTML primary document.
- From the first --index-companies of them: up to --per-company 8-Ks filed from 2005 to 2015, spread over those years,
  are read, and up to --keep whose text has an exhibit index after the signatures are saved with their index pages. The
  test is a rough text scan; it picks candidates, it does not decide anything.

Files go to linkgraph/annotation/filings/samples/<--out>/, which git ignores, with manifest.json. Needs SEC_USER_AGENT, in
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
from linkgraph.sources.sec.filings import TICKER_URL, filing_base_url, list_filings

NEW_8K_ITEMS = "2004-08-23"
SAMPLES = Path(__file__).resolve().parents[1] / "linkgraph" / "annotation" / "filings" / "samples"
OUT = SAMPLES / "wide"
_HTML = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.html?", re.IGNORECASE)
_INDEX_TITLE = re.compile(r"\b(exhibit\s+index|index\s+to\s+exhibits)\b")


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


def companies(count: int, skip: int = 0) -> list[tuple[str, str]]:
    """(ticker, cik) for `count` companies in SEC's ticker file after the first `skip`, one ticker each."""
    seen: dict[str, str] = {}
    for row in transport.http_get_json(TICKER_URL, keep_parsed=True).values():
        cik = str(row["cik_str"]).zfill(10)
        if cik not in seen:
            seen[cik] = str(row["ticker"]).upper()
        if len(seen) >= skip + count:
            break
    return [(ticker, cik) for cik, ticker in seen.items()][skip:]


def index_after_signatures(raw: bytes) -> bool:
    text = html.unescape(re.sub(rb"<[^>]+>", b" ", raw).decode("utf-8", "replace")).lower()
    signatures = text.rfind("signature")
    return signatures >= 0 and bool(_INDEX_TITLE.search(text, signatures))


def _spread(filings: list[dict[str, Any]], count: int) -> list[dict[str, Any]]:
    if len(filings) <= count:
        return filings
    step = len(filings) / count
    return [filings[int(i * step)] for i in range(count)]


def fetch(count: int, items: tuple[str, ...], per_item: int, index_companies: int, per_company: int, keep: int,
          skip: int = 0) -> dict[str, Any]:
    manifest: dict[str, Any] = {"8-K before 2004, item search": [], "8-K with an exhibit index": [], "errors": []}
    wanted = {item: per_item for item in items}
    scanned = 0
    for position, (ticker, cik) in enumerate(companies(count, skip)):
        if not any(wanted.values()) and (position >= index_companies or len(manifest["8-K with an exhibit index"]) >= keep):
            break
        try:
            listed = [dict(f, ticker=ticker) for f in list_filings(cik, forms=["8-K"], limit=0)]
            for filing in listed:
                found = {i.strip() for i in filing.get("items", "").split(",")} & {i for i, n in wanted.items() if n}
                if filing["filing_date"] < NEW_8K_ITEMS and found and _html(filing):
                    manifest["8-K before 2004, item search"].append(_record("old", filing))
                    for item in found:
                        wanted[item] -= 1
            if position < index_companies and len(manifest["8-K with an exhibit index"]) < keep:
                window = [f for f in listed if "2005-01-01" <= f["filing_date"] < "2016-01-01" and _html(f)]
                for filing in _spread(window, per_company):
                    raw = transport.http_get(f"{filing_base_url(filing['cik'], filing['accession'])}/{filing['primary_document']}")
                    scanned += 1
                    if index_after_signatures(raw) and len(manifest["8-K with an exhibit index"]) < keep:
                        manifest["8-K with an exhibit index"].append(_record("index", filing, raw))
        except LinkgraphError as exc:
            manifest["errors"].append({"ticker": ticker, "error": str(exc)})
    manifest["items still wanted"] = {item: n for item, n in wanted.items() if n > 0}
    manifest["8-Ks scanned for an exhibit index"] = scanned
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--skip", type=int, default=0)
    parser.add_argument("--companies", type=int, default=600)
    parser.add_argument("--out", default="wide")
    parser.add_argument("--items", default="8")
    parser.add_argument("--per-item", type=int, default=5)
    parser.add_argument("--index-companies", type=int, default=80)
    parser.add_argument("--per-company", type=int, default=4)
    parser.add_argument("--keep", type=int, default=20)
    args = parser.parse_args()
    global OUT
    OUT = SAMPLES / args.out
    manifest = fetch(args.companies, tuple(i.strip() for i in args.items.split(",") if i.strip()), args.per_item,
                     args.index_companies, args.per_company, args.keep, args.skip)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for key in ("8-K before 2004, item search", "8-K with an exhibit index"):
        print(f"{key}: {len(manifest[key])} filings")
    print(f"8-Ks scanned for an exhibit index: {manifest['8-Ks scanned for an exhibit index']}")
    print(f"items with fewer samples than asked: {manifest['items still wanted'] or 'none'}")
    print(f"errors: {len(manifest['errors'])}")


if __name__ == "__main__":
    main()
