"""Benchmark corpus for the document foundation (docs/foundation/DESIGN.md section 9).

Resolves each slot to one real filing, fetches its documents through sources/sec/, and pins accession and
SHA-256 in annotation/manifest.json. The holdout is drawn from the slot list alone, before anything is fetched, so no
filing's content can influence the split. A pinned slot never moves: a later run re-fetches only what is missing and
refuses bytes that differ from the pin. Filing bytes stay out of git; the manifest is what is committed.

    SEC_USER_AGENT="..." python3 -m linkgraph.annotation.fetch_corpus            # fetch or resume
    python3 -m linkgraph.annotation.fetch_corpus --verify                  # re-hash local bytes, no network

Output names filings and sizes only, never document text, so running this does not inspect the holdout."""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from ..core.errors import LinkgraphError
from ..sources.sec import filings as index, transport
from ..sources.sec.delivery import content_sha256
from ..core.refs import sha256

MANIFEST_NAME = "manifest.json"
HOLDOUT_SEED = 20261104
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
HTML_NAME = re.compile(r".*\.html?", re.IGNORECASE)
EXHIBIT_13 = re.compile(r"EX-13(\.|$)", re.IGNORECASE)


@dataclass(frozen=True)
class Slot:
    slot: str
    stratum: str
    tickers: tuple[str, ...]            # ticker, or CIK as digits; tried in order, later entries are fallbacks
    form: str
    years: tuple[int, int] | None = None    # inclusive filing years; None means the newest filing
    amendment: bool = False
    require_ex13: bool = False


SLOTS = (
    Slot("large_apple", "large_10k", ("AAPL",), "10-K"),
    Slot("large_intel", "large_10k", ("INTC",), "10-K"),
    # By CIK: the XOM ticker now resolves to ExxonMobil Holdings Corp (CIK 2115436), which has not yet filed a 10-K.
    Slot("large_exxon", "large_10k", ("34088",), "10-K"),
    Slot("q_microsoft", "recent_10q", ("MSFT",), "10-Q"),
    Slot("q_jnj", "recent_10q", ("JNJ",), "10-Q"),
    Slot("fin_jpmorgan", "financial", ("JPM",), "10-K"),
    Slot("fin_travelers", "financial", ("TRV",), "10-K"),
    Slot("fin_realty_income", "financial", ("O",), "10-K"),
    Slot("small_daily_journal", "small", ("DJCO",), "10-K"),
    Slot("small_mexco", "small", ("MXC",), "10-K"),
    Slot("older_2012", "older", ("F", "GE"), "10-K", years=(2012, 2012)),
    Slot("older_2005", "older", ("BA", "MMM"), "10-K", years=(2005, 2005)),
    Slot("ex13_a", "ex13", ("WMT", "ABT"), "10-K", years=(2012, 2019), require_ex13=True),
    Slot("ex13_b", "ex13", ("PG", "SHW"), "10-K", years=(2012, 2019), require_ex13=True),
    # Development issuers only, so this slot cannot expose a holdout issuer's house style.
    Slot("amended_10ka", "unusual", ("MXC", "BA", "TRV", "INTC", "JPM"), "10-K", years=(2010, 9999), amendment=True),
    Slot("foreign_20f", "unusual", ("TSM", "TM"), "20-F"),
)

# The holdout for unstructured_v2. Issuers were named before the rules were final, and none appears in SLOTS. The first
# holdout, drawn from SLOTS by draw_holdout, tested unstructured_v1 once and is now development (manifest `seen_as_holdout`).
HOLDOUT_SLOTS = (
    Slot("v2_large_chevron", "large_10k", ("CVX",), "10-K"),
    Slot("v2_large_alphabet", "large_10k", ("GOOGL",), "10-K"),
    Slot("v2_q_pfizer", "recent_10q", ("PFE",), "10-Q"),
    Slot("v2_fin_bofa", "financial", ("BAC",), "10-K"),
    Slot("v2_fin_simon", "financial", ("SPG",), "10-K"),
    Slot("v2_small", "small", ("UG", "NATH", "CKX"), "10-K"),
    Slot("v2_older_2009", "older", ("IBM", "KO"), "10-K", years=(2009, 2009)),
    Slot("v2_ex13", "ex13", ("KMB", "HRL", "BDX"), "10-K", years=(2010, 2019), require_ex13=True),
    Slot("v2_foreign", "unusual", ("BP", "NVS", "SONY"), "20-F"),
)

# The holdout for narrative_v1, fetched only when that ruleset is frozen. None of these issuers appears above. Citigroup is
# here deliberately: it maps items to page ranges in a cross-reference index, as Intel does.
HOLDOUT_SLOTS_U3 = (
    Slot("u3_large_home_depot", "large_10k", ("HD",), "10-K"),
    Slot("u3_large_unitedhealth", "large_10k", ("UNH",), "10-K"),
    Slot("u3_fin_citigroup", "financial", ("C",), "10-K"),
    Slot("u3_utility_nextera", "other_10k", ("NEE",), "10-K"),
    Slot("u3_q_amazon", "recent_10q", ("AMZN",), "10-Q"),
    Slot("u3_q_goldman", "recent_10q", ("GS",), "10-Q"),
    Slot("u3_small", "small", ("ELA", "CVR", "BRT"), "10-K"),
    Slot("u3_older_2007", "older", ("DE", "UPS"), "10-K", years=(2007, 2007)),
    Slot("u3_ex13", "ex13", ("GPC", "LOW", "NUE"), "10-K", years=(2010, 2019), require_ex13=True),
)

# The holdout for narrative_v2, weighted toward what failed: filings that point elsewhere for their content.
HOLDOUT_SLOTS_N2 = (
    Slot("n2_ex13_a", "ex13", ("RTX", "PH", "TFC"), "10-K", years=(2010, 2019), require_ex13=True),
    Slot("n2_ex13_b", "ex13", ("FITB", "NTRS", "STT"), "10-K", years=(2010, 2019), require_ex13=True),
    Slot("n2_ex13_c", "ex13", ("WFC", "USB", "PNC"), "10-K", years=(2012, 2020), require_ex13=True),
    Slot("n2_older", "older", ("CAT", "HON", "EMR"), "10-K", years=(2008, 2008)),
    Slot("n2_index", "financial", ("MS",), "10-K"),
    Slot("n2_large", "large_10k", ("COST",), "10-K"),
    Slot("n2_energy", "other_10k", ("COP",), "10-K"),
    Slot("n2_q_a", "recent_10q", ("INTU",), "10-Q"),
    Slot("n2_q_b", "recent_10q", ("NKE",), "10-Q"),
    Slot("n2_small", "small", ("ARTW", "CIX", "SIF"), "10-K"),
)

# U8: fresh issuers, in no earlier slot, run once through the release checks. They carry no labels, so they test invariants, not accuracy.
FRESH_SLOTS_U8 = (
    Slot("u8_large_a", "large_10k", ("KO",), "10-K"),
    Slot("u8_large_b", "large_10k", ("PG",), "10-K"),
    Slot("u8_financial", "financial", ("MET",), "10-K"),
    Slot("u8_reit", "financial", ("AMT",), "10-K"),
    Slot("u8_utility", "other_10k", ("DUK",), "10-K"),
    Slot("u8_energy", "other_10k", ("SLB",), "10-K"),
    Slot("u8_q_a", "recent_10q", ("ORCL",), "10-Q"),
    Slot("u8_q_b", "recent_10q", ("V",), "10-Q"),
    Slot("u8_small", "small", ("ACU", "ESCA", "CVR"), "10-K"),
    Slot("u8_older", "older", ("GE", "MMM"), "10-K", years=(2010, 2010)),
    Slot("u8_ex13", "ex13", ("PH", "FITB", "STT", "USB", "PNC"), "10-K", years=(2010, 2020), require_ex13=True),
    Slot("u8_foreign", "foreign", ("SAP", "NVS"), "20-F"),
)

# Ten filings fetched on 2026-11-06 for the one-time holdout of unstructured_v4, a fix for the page-furniture rule that was
# not released. Now labelled and measured by the repeated-lines benchmark. The slots lean
# toward filings where lines repeat: Part III by reference, segment subheadings, several registrants in one filing, and older
# markup with running headers. No ticker here is in any slot above, even as a fallback, and none is in two of these slots.
HOLDOUT_SLOTS_V4 = (
    Slot("v4_large_a", "large_10k", ("DIS", "MRK"), "10-K"),
    Slot("v4_large_b", "large_10k", ("PEP", "CSCO"), "10-K"),
    Slot("v4_fin_insurer", "financial", ("ALL", "CB", "PGR"), "10-K"),
    Slot("v4_fin_bank", "financial", ("COF", "AXP", "SCHW"), "10-K"),
    Slot("v4_utility", "other_10k", ("SO", "D", "EXC"), "10-K"),
    Slot("v4_q_a", "recent_10q", ("ADBE", "CRM"), "10-Q"),
    Slot("v4_q_b", "recent_10q", ("SBUX", "MCD"), "10-Q"),
    Slot("v4_older", "older", ("LMT", "VZ", "JCI"), "10-K", years=(2006, 2006)),
    # The first four candidates had no HTML EX-13 in these years, so the slot did not resolve and nothing of theirs was
    # fetched. The rest were added after that, before any holdout document had been read.
    Slot("v4_ex13", "ex13", ("CLX", "DOV", "ITW", "SYY", "BK", "MKC", "CMA", "HBAN", "FHN", "MDT", "ECL", "GWW"), "10-K",
         years=(2010, 2019), require_ex13=True),
    Slot("v4_foreign", "foreign", ("SHEL", "AZN", "UL"), "20-F"),
)

# Always development: too few of each to hold one back, and U1 needs them visible.
DEVELOPMENT_ONLY = {"unusual"}


def draw_holdout(slots: tuple[Slot, ...] = SLOTS, seed: int = HOLDOUT_SEED) -> set[str]:
    """How the first holdout was drawn: one slot from each stratum, from the slot list and the seed alone. Kept as a record."""
    rng = random.Random(seed)
    strata = sorted({s.stratum for s in slots} - DEVELOPMENT_ONLY)
    return {rng.choice(sorted(s.slot for s in slots if s.stratum == stratum)) for stratum in strata}


# ---------------------------------------------------------------- filing index page

class _IndexPageReader(HTMLParser):
    """Rows of the document table on a filing's -index.htm page, as lists of cell text."""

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


def parse_index_page(raw: bytes) -> list[dict[str, str]]:
    """Document name and SEC type for each listed document. An unsafe name is refused, never written to disk."""
    reader = _IndexPageReader()
    reader.feed(raw.decode("utf-8", "replace"))
    reader.close()
    out: list[dict[str, str]] = []
    header: list[str] | None = None
    for row in reader.rows:
        lowered = [cell.lower() for cell in row]
        if "document" in lowered and "type" in lowered:
            header = lowered
            continue
        if header is None or len(row) != len(header):
            continue
        # The primary document's cell can read "name.htm iXBRL".
        name = (row[header.index("document")].split() or [""])[0]
        if not name:
            continue
        if not SAFE_NAME.fullmatch(name):
            raise LinkgraphError(f"Unsafe document name in filing index: {name!r}")
        out.append({"name": name, "type": row[header.index("type")]})
    return out


def _listed_documents(cik: str, accession: str) -> list[dict[str, str]]:
    base = index.filing_base_url(cik, accession)
    return parse_index_page(transport.http_get(f"{base}/{accession}-index.htm"))


# ---------------------------------------------------------------- slot resolution

def _candidates(slot: Slot, cik: str) -> list[dict[str, Any]]:
    filings = index.list_filings(cik, forms=[slot.form], limit=0, include_amendments=slot.amendment)
    out = []
    for filing in filings:
        if filing["is_amendment"] != slot.amendment:
            continue
        if not HTML_NAME.fullmatch(filing["primary_document"]):
            continue
        if slot.years and not slot.years[0] <= int(filing["filing_date"][:4]) <= slot.years[1]:
            continue
        out.append(filing)
    return out


def resolve_slot(slot: Slot) -> dict[str, Any]:
    """The newest filing satisfying the slot, with the documents to fetch. Raises LinkgraphError if none does."""
    tried: list[str] = []
    for ticker in slot.tickers:
        try:
            entity = index.resolve_entity(cik=ticker) if ticker.isdigit() else index.resolve_entity(ticker=ticker)
            candidates = _candidates(slot, entity["cik"])
        except LinkgraphError as exc:
            tried.append(f"{ticker}: {exc}")
            continue
        if not candidates:
            tried.append(f"{ticker}: no matching filing")
            continue
        for filing in candidates:
            documents = [{"name": filing["primary_document"], "type": filing["form"]}]
            if slot.require_ex13:
                try:
                    exhibits = [d for d in _listed_documents(entity["cik"], filing["accession"])
                                if EXHIBIT_13.match(d["type"]) and HTML_NAME.fullmatch(d["name"])]
                except LinkgraphError as exc:
                    tried.append(f"{ticker} {filing['accession']}: {exc}")
                    continue
                if not exhibits:
                    continue
                documents += exhibits
            return {
                "ticker": ticker,
                "cik": entity["cik"],
                "company": entity["company_name"],
                "accession": filing["accession"],
                "form": filing["form"],
                "filing_date": filing["filing_date"],
                "report_date": filing["report_date"],
                "is_inline_xbrl": filing["is_inline_xbrl"],
                "documents": documents,
            }
        tried.append(f"{ticker}: no filing with an HTML EX-13 in {slot.years}")
    raise LinkgraphError("; ".join(tried) or "no tickers")


# ---------------------------------------------------------------- bytes on disk

def _write_atomically(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(data)
    os.replace(temporary, path)


def _save_manifest(root: Path, manifest: dict[str, Any]) -> None:
    _write_atomically(root / MANIFEST_NAME, (json.dumps(manifest, indent=1, sort_keys=True) + "\n").encode())


def _load_manifest(root: Path) -> dict[str, Any]:
    path = root / MANIFEST_NAME
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"schema": 1, "holdout_seed": HOLDOUT_SEED, "slots": {}}


def _fetch_documents(root: Path, entry: dict[str, Any]) -> None:
    """Fetch what is missing. Pins compare content: SEC's delivery script makes every response's raw bytes different, so a
    filing could otherwise never be fetched twice. A pin is never replaced: different content is an error."""
    base = index.filing_base_url(entry["cik"], entry["accession"])
    for document in entry["documents"]:
        if not SAFE_NAME.fullmatch(document["name"]):
            raise LinkgraphError(f"Unsafe document name: {document['name']!r}")
        path = root / "filings" / entry["split"] / entry["slot"] / document["name"]
        pinned = document.get("content_sha256") or document.get("sha256")
        if path.exists():
            raw = path.read_bytes()
        else:
            raw = transport.http_get(f"{base}/{document['name']}", use_cache=False)
        digest = content_sha256(raw)
        if pinned and digest != pinned:
            raise LinkgraphError(f"{document['name']}: SHA-256 {digest} differs from the pinned {pinned}")
        if not path.exists():
            _write_atomically(path, raw)
        # The first response's raw hash and size stay as the record; content_sha256 is the identity.
        document.update(sha256=document.get("sha256") or sha256(raw), size=document.get("size") or len(raw),
                        content_sha256=digest, url=f"{base}/{document['name']}", path=path.relative_to(root).as_posix())


def fetch(root: Path) -> int:
    manifest = _load_manifest(root)
    if manifest["holdout_seed"] != HOLDOUT_SEED:
        raise LinkgraphError(f"Manifest seed {manifest['holdout_seed']} is not {HOLDOUT_SEED}; the split must not change.")
    splits = {slot.slot: "holdout" for slot in HOLDOUT_SLOTS} | {slot.slot: "holdout_u3" for slot in HOLDOUT_SLOTS_U3} \
        | {slot.slot: "holdout_n2" for slot in HOLDOUT_SLOTS_N2} | {slot.slot: "fresh_u8" for slot in FRESH_SLOTS_U8} \
        | {slot.slot: "holdout_v4" for slot in HOLDOUT_SLOTS_V4}
    slots = (*SLOTS, *HOLDOUT_SLOTS, *HOLDOUT_SLOTS_U3, *HOLDOUT_SLOTS_N2, *FRESH_SLOTS_U8, *HOLDOUT_SLOTS_V4)
    failed = 0
    for slot in slots:
        entry = manifest["slots"].get(slot.slot)
        split = splits.get(slot.slot, "development")
        try:
            if entry is None or entry.get("status") != "ok":
                entry = {**resolve_slot(slot), "slot": slot.slot, "stratum": slot.stratum, "split": split}
            _fetch_documents(root, entry)
            entry["status"] = "ok"
            size = sum(d["size"] for d in entry["documents"])
            print(f"ok      {slot.slot:22} {split:11} {entry['ticker']:5} {entry['form']:7} {entry['filing_date']} "
                  f"{len(entry['documents'])} doc(s) {size / 1e6:6.1f} MB", flush=True)
        except LinkgraphError as exc:
            failed += 1
            pinned = entry is not None and entry.get("status") == "ok"
            if not pinned:
                entry = {"slot": slot.slot, "stratum": slot.stratum, "split": split, "status": "unresolved",
                         "reason": str(exc)}
            print(f"FAILED  {slot.slot:22} {split:11} {exc}", flush=True)
        manifest["slots"][slot.slot] = entry
        _save_manifest(root, manifest)
    print(f"\n{len(slots) - failed} of {len(slots)} slots ok. Manifest: {root / MANIFEST_NAME}")
    return 1 if failed else 0


def verify(root: Path) -> int:
    """Re-hash every pinned document without touching the network."""
    manifest = _load_manifest(root)
    bad = checked = 0
    for entry in manifest["slots"].values():
        if entry.get("status") != "ok":
            print(f"UNRESOLVED {entry['slot']}")
            bad += 1
            continue
        for document in entry["documents"]:
            checked += 1
            path = root / document["path"]
            if not path.is_file() or content_sha256(path.read_bytes()) != document.get("content_sha256", document["sha256"]):
                print(f"MISMATCH {document['path']}")
                bad += 1
    print(f"{checked} document(s) checked, {bad} problem(s).")
    return 1 if bad or not checked else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--verify", action="store_true", help="re-hash local bytes against the manifest; no network")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args(argv)
    return verify(args.root) if args.verify else fetch(args.root)


if __name__ == "__main__":
    sys.exit(main())
