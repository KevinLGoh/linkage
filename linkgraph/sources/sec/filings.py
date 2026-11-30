"""SEC filing index.

Entity resolution, filing listing and selection, and filing folders. The index reads `http_get_json` through the
transport's module object (`_transport.http_get_json`), so patching `sources.sec.transport.http_get_json` controls every
index reader exactly as patching `core.http_get_json` did (patch-seam amendment, 2026-09-24)."""

from __future__ import annotations

import logging
import re
from html.parser import HTMLParser
from typing import Any, Iterator, Sequence

from ...core.errors import LinkgraphError
from . import transport as _transport

TICKER_URL = "https://www.sec.gov/files/company_tickers.json"
log = logging.getLogger("linkgraph.sources.sec")


# ---------------------------------------------------------------- identity

def normalise_cik(cik: str | int) -> str:
    digits = re.sub(r"\D", "", str(cik))
    if not digits:
        raise LinkgraphError(f"Not a CIK: {cik!r}")
    return digits.zfill(10)


def resolve_entity(ticker: str | None = None, cik: str | None = None) -> dict[str, str]:
    """Resolve a ticker or CIK to {'cik', 'ticker', 'company_name'}."""
    if ticker:
        want = ticker.strip().upper()
        for row in _transport.http_get_json(TICKER_URL, keep_parsed=True).values():
            if str(row["ticker"]).upper() == want:
                return {
                    "cik": normalise_cik(row["cik_str"]),
                    "ticker": str(row["ticker"]).upper(),
                    "company_name": row["title"],
                }
        raise LinkgraphError(f"Ticker {ticker!r} not found in SEC company_tickers.json")
    if cik:
        c = normalise_cik(cik)
        try:
            sub = _transport.http_get_json(f"https://data.sec.gov/submissions/CIK{c}.json")
            return {
                "cik": c,
                "ticker": (sub.get("tickers") or [""])[0],
                "company_name": sub.get("name", ""),
            }
        except LinkgraphError as error:
            log.warning("CIK %s: SEC's submissions file could not be read, so its ticker and name are left blank: %s", c, error)
            return {"cik": c, "ticker": "", "company_name": ""}
    raise LinkgraphError("Provide either a ticker or a CIK.")


# ---------------------------------------------------------------- filings

def filing_base_url(cik: str, accession: str) -> str:
    return (
        f"https://www.sec.gov/Archives/edgar/data/{int(normalise_cik(cik))}/"
        f"{accession.replace('-', '')}"
    )


# What a filing's row is made from, and what a page that lacks the column reads as all the way down.
_COLUMNS = {"form": "", "accessionNumber": "", "primaryDocument": "", "filingDate": "", "reportDate": "",
            "acceptanceDateTime": "", "isXBRL": 0, "isInlineXBRL": 0, "items": "", "size": "", "primaryDocDescription": ""}


def _years_apart(accession: Any) -> Any:
    """A sort key for the older pages of a filing list, lowest for the pages likeliest to hold this accession number:
    0 for a page whose dates cover the year in the number, 1 for one that covers the year after, 2 for the rest. The
    middle two digits are the year the number was given out, and a filing sent in on the last evening of a year is dated
    in the next one. This only decides the order: a page it puts last is still read if the others do not have the
    filing."""
    numbered = re.fullmatch(r"\d{10}-(\d\d)-\d{6}", accession) if isinstance(accession, str) else None
    if not numbered:
        return lambda page: 0
    year = int(numbered.group(1)) + (1900 if int(numbered.group(1)) > 90 else 2000)     # EDGAR's first filings are from 1993

    def apart(page: Any) -> int:
        try:
            first, last = int(str(page["filingFrom"])[:4]), int(str(page["filingTo"])[:4])
        except (KeyError, TypeError, ValueError):
            return 2
        return 0 if first <= year <= last else 1 if first <= year + 1 <= last else 2
    return apart


def _pages(c: str, accession: Any = None) -> Iterator[tuple[int, dict[str, list[Any]]]]:
    """The pages of a company's filing list, each as (number of filings, columns), and each read only when it is asked
    for. The company's own file comes first and holds its newest filings, 1,000 of them for a company that files often.
    The pages it names hold the older ones. A company with 4,000 filings has three pages, and one that files every day
    has dozens, so a reader that has found what it wants stops asking. With an accession, the older pages come in the
    order that is likeliest to find it."""
    sub = _transport.http_get_json(f"https://data.sec.gov/submissions/CIK{c}.json")
    older = sub["filings"].get("files", [])
    warned: set[str] = set()

    def columns(chunk: dict[str, Any]) -> tuple[int, dict[str, list[Any]]]:
        n = len(chunk.get("accessionNumber", []))
        read = {}
        for name, default in _COLUMNS.items():
            values = chunk.get(name)
            if isinstance(values, list) and len(values) == n:
                read[name] = values
                continue
            read[name] = [default] * n
            # A field SEC renamed or dropped would otherwise read as blank in every row, with nothing said.
            if n and name not in warned:
                warned.add(name)
                log.warning("CIK %s: SEC's filing list has no %s for each of its %d filings, so it reads as %r",
                            c, name, n, default)
        return n, read

    yield columns(sub["filings"]["recent"])
    for extra in sorted(older, key=_years_apart(accession)):
        yield columns(_transport.http_get_json(f"https://data.sec.gov/submissions/{extra['name']}"))


def _row(c: str, archive: str, columns: dict[str, list[Any]], i: int) -> dict[str, Any]:
    form = str(columns["form"][i])
    accession = str(columns["accessionNumber"][i])
    base = archive + accession.replace("-", "")
    primary = str(columns["primaryDocument"][i])
    return {
        "cik": c,
        "accession": accession,
        "form": form,
        "form_family": form.upper().split("/")[0],
        "is_amendment": "/A" in form.upper(),
        "filing_date": str(columns["filingDate"][i]),
        "report_date": str(columns["reportDate"][i]),
        "acceptance_datetime": str(columns["acceptanceDateTime"][i]),
        "is_xbrl": bool(columns["isXBRL"][i]),
        "is_inline_xbrl": bool(columns["isInlineXBRL"][i]),
        "items": str(columns["items"][i]),
        "size": columns["size"][i],
        "primary_document": primary,
        "primary_doc_description": str(columns["primaryDocDescription"][i]),
        "filing_index_url": f"{base}/",
        "primary_document_url": f"{base}/{primary}" if primary else "",
    }


def list_filings(
    cik: str,
    forms: Sequence[str] | None = None,
    limit: int = 20,
    include_amendments: bool = False,
) -> list[dict[str, Any]]:
    """
    List filings, newest first, carrying the XBRL flags the router needs.

    form matching is by family: asking for "10-K" matches "10-K" always and
    "10-K/A" only when include_amendments is true. This matters because a
    10-K/A often amends one exhibit and contains no financial statements, so
    silently treating it as "the latest 10-K" points the agent at the wrong
    document.

    Every page of the list is read, because the answer is drawn from all of it. To find one filing whose accession
    number is known, find_filing reads less.
    """
    c = normalise_cik(cik)
    archive = filing_base_url(c, "")
    families = {f.upper().split("/")[0] for f in forms} if forms else None
    out: list[dict[str, Any]] = []

    for _, columns in list(_pages(c)):
        for i, form in enumerate(columns["form"]):
            form = str(form).upper()
            if families is not None and form.split("/")[0] not in families:
                continue
            if "/A" in form and not include_amendments:
                continue
            out.append(_row(c, archive, columns, i))

    out.sort(key=lambda r: (r["filing_date"], r["accession"]), reverse=True)
    return out[:limit] if limit else out


def find_filing(cik: str, accession: str) -> dict[str, Any] | None:
    """The filing with this accession number, as list_filings gives it, or None if the company's list does not have it.

    The pages are read one at a time and the reading stops at the page that has the filing. list_filings read every
    page and built every row to answer this, on each call: 15 ms for a company with 4,000 filings, and for one that
    files daily a second or more, with one request to SEC for each page whenever the copies kept had gone out of date.
    Most filings asked for are recent, so most are found in the first page."""
    c = normalise_cik(cik)
    for _, columns in _pages(c, accession):
        found = [i for i, number in enumerate(columns["accessionNumber"]) if str(number) == accession]
        if found:
            # A number listed twice in one page: the later-dated row, as the sorted list would put it first.
            rows = [_row(c, filing_base_url(c, ""), columns, i) for i in found]
            return max(rows, key=lambda r: r["filing_date"])
    return None


def resolve_filing(
    cik: str,
    form: str = "10-K",
    report_date: str | None = None,
    include_amendments: bool = False,
) -> dict[str, Any]:
    """
    Pick one filing and attach any amendments to it rather than substituting them.

    The agent sees "original 10-K filed 2025-10-31, amended 2026-01-15" and can
    decide, instead of being handed the amendment by accident.
    """
    listed = list_filings(cik, [form], limit=0, include_amendments=True)      # read once: it was read twice
    originals = [f for f in listed if not f["is_amendment"]]
    if report_date:
        originals = [f for f in originals if f["report_date"] == report_date]
    if not originals:
        raise LinkgraphError(f"No original {form} filings found for CIK {cik}")

    chosen = originals[0]
    amendments = [
        f
        for f in listed
        if f["is_amendment"] and f["report_date"] == chosen["report_date"]
    ]
    chosen = dict(chosen)
    chosen["amendments"] = amendments
    if include_amendments and amendments:
        newest = max(amendments, key=lambda f: f["filing_date"])
        newest = dict(newest)
        newest["amends"] = chosen["accession"]
        newest["amendments"] = []
        return newest
    return chosen


def filing_directory(cik: str, accession: str) -> list[dict[str, Any]]:
    """List the files inside a filing folder, via the folder's index.json."""
    base = filing_base_url(cik, accession)
    data = _transport.http_get_json(f"{base}/index.json")
    items = data.get("directory", {}).get("item", [])
    return [
        {
            "name": it.get("name", ""),
            "type": it.get("type", ""),
            "size": it.get("size", ""),
            "url": f"{base}/{it.get('name', '')}",
        }
        for it in items
    ]


def lookup_filing(entity: dict[str, str], accession: str | None, form: str,
                  report_date: str | None, include_amendments: bool) -> dict[str, Any]:
    if accession:
        found = find_filing(entity["cik"], accession)
        if found is None:
            raise LinkgraphError(f"Accession {accession} not found for CIK {entity['cik']}")
        return found
    return resolve_filing(entity["cik"], form, report_date, include_amendments)


class _IndexPage(HTMLParser):
    """The document table of a filing's -index.htm page, as rows of cell text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._depth = 0
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table" and (self._depth or "tablefile" in (dict(attrs).get("class") or "").lower()):
            self._depth += 1
        elif self._depth and tag == "tr":
            self._row = []
        elif self._row is not None and tag in ("td", "th"):
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self._depth:
            self._depth -= 1
        elif tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def index_page_rows(raw: bytes) -> list[list[str]]:
    """The rows of the document table on a filing's -index.htm page, as lists of cell text."""
    page = _IndexPage()
    page.feed(raw.decode("utf-8", "replace"))
    page.close()
    return page.rows
