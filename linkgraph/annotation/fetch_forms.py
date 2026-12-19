"""Each anchor's other forms: 10-Qs, 8-Ks, and a foreign issuer's 20-F, 40-F and 6-K, fetched and pinned as its 10-Ks are.

    python -m linkgraph.annotation.fetch_forms --list [--forms F ...] [--since YEAR] [--only KEY ...]   # counts; no documents
    python -m linkgraph.annotation.fetch_forms [--forms F ...] [--since YEAR] [--only KEY ...] [--manifest FILE]

Both need SEC_USER_AGENT. A filing is an original with an HTML primary document, filed from `--since` (default the study's
first year) to this year. An 8-K or 6-K often carries its substance in an EX-99 exhibit, such as a press release, so those
are fetched with it, and a 40-F is fetched with every document, since it only wraps its exhibits; the exhibit's type is SEC's own label, not a list kept here. No 8-K item is chosen or left out: the
passage filter decides by what a passage says.

Pins work as in fetch_semis: a pinned document never moves, and different content on a later fetch is an error. Each run
lists the filings again, so a filing that failed, or one filed since, is picked up. A filing's slot is the anchor, the form
and the accession, so it never depends on what else was filed. The manifest is semis_forms_manifest.json, apart from the
10-Ks', so nothing read from those changes."""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Iterable

from ..core.errors import LinkgraphError
from ..sources.sec import filings as index
from .fetch_corpus import HTML_NAME, _listed_documents
from .fetch_semis import (ANCHOR_SETS, SPLIT, TEXT_NAME, Anchor, _check_name, _entity, _fetch_entry, _identifier, _load_manifest,
                          _save_manifest, all_years, exclusive, load_anchors)

FORMS_MANIFEST_NAME = "semis_forms_manifest.json"
DEFAULT_FORMS = ("10-Q", "8-K", "20-F", "40-F", "6-K")
CURRENT_REPORTS = frozenset({"8-K", "6-K"})
# A 40-F's primary document only wraps its annual information form, statements and MD&A. Filers number those exhibits as they
# choose (Magna gave them 1, 2 and 3 until 2025 and 99.1 to 99.3 from 2026, beside certifications), so every document is taken.
WRAPPERS = frozenset({"40-F"})


def all_anchors() -> list[Anchor]:
    """Every bundled anchor set, each anchor once: the filers of semis_all_manifest.json."""
    return list({a.key: a for anchors in ANCHOR_SETS.values() for a in anchors}.values())


def slot_of(key: str, filing: dict[str, Any]) -> str:
    # No underscore after the key: the graph's readers take a document's anchor as its id up to the last underscore.
    return f"{key}_{filing['form'].lower().replace('-', '')}-{filing['accession']}"


def select(filings: Iterable[dict[str, Any]], forms: Iterable[str], years: tuple[int, int]) -> list[dict[str, Any]]:
    """The original filings of the forms with an HTML primary document filed in the years, oldest first."""
    wanted = {f.upper() for f in forms}
    return sorted((f for f in filings if f["form"].upper() in wanted and not f.get("is_amendment")
                   and HTML_NAME.fullmatch(f["primary_document"]) and years[0] <= int(f["filing_date"][:4]) <= years[1]),
                  key=lambda f: (f["filing_date"], f["accession"]))


def readable_documents(cik: str, accession: str) -> list[dict[str, str]]:
    """Every HTML or plain-text document the filing's index lists, with SEC's type for each."""
    return [d for d in _listed_documents(cik, accession) if HTML_NAME.fullmatch(d["name"]) or TEXT_NAME.fullmatch(d["name"])]


def exhibits_of(filing: dict[str, Any], listed: list[dict[str, str]]) -> list[dict[str, str]]:
    """The exhibits read with the filing: a current report's EX-99 press releases, every other document of a 40-F, and none
    of any other form."""
    form = filing["form"].upper()
    # The index also lists the complete submission, every document again in one text file, with no type.
    others = [d for d in listed if d["type"].strip() and d["name"] != filing["primary_document"]]
    if form in CURRENT_REPORTS:
        return [d for d in others if d["type"].upper().startswith("EX-99")]
    return others if form in WRAPPERS else []


def entry(anchor: Anchor, entity: dict[str, str], filing: dict[str, Any],
          documents_of: Callable[[str, str], list[dict[str, str]]] = readable_documents) -> dict[str, Any]:
    documents = [{"name": filing["primary_document"], "type": filing["form"]}]
    if filing["form"].upper() in CURRENT_REPORTS | WRAPPERS:
        documents += exhibits_of(filing, documents_of(entity["cik"], filing["accession"]))
    return {"slot": slot_of(anchor.key, filing), "anchor": anchor.key, "role": anchor.role, "split": SPLIT,
            "identifier": _identifier(anchor, entity), "cik": entity["cik"], "company": entity["company_name"],
            "accession": filing["accession"], "form": filing["form"], "filing_date": filing["filing_date"],
            "report_date": filing["report_date"], "acceptance_datetime": filing.get("acceptance_datetime"),
            "is_inline_xbrl": filing["is_inline_xbrl"], "documents": documents}


def listed(anchor: Anchor, forms: Iterable[str], years: tuple[int, int]) -> tuple[dict[str, str], list[dict[str, Any]]]:
    entity = _entity(anchor)
    _check_name(anchor, entity)
    forms = tuple(forms)
    return entity, select(index.list_filings(entity["cik"], forms=list(forms), limit=0), forms, years)


def count(anchors: Iterable[Anchor], forms: Iterable[str], years: tuple[int, int]) -> int:
    """Each anchor's filings by form, and the totals, without fetching any document."""
    totals: Counter[str] = Counter()
    failed = 0
    for anchor in anchors:
        try:
            _, filings = listed(anchor, forms, years)
        except LinkgraphError as exc:
            failed += 1
            print(f"FAILED  {anchor.key:18} {exc}", flush=True)
            continue
        found = Counter(f["form"].upper() for f in filings)
        totals.update(found)
        print(f"{anchor.key:24} " + "  ".join(f"{form} {found[form]}" for form in sorted(found)), flush=True)
    print(f"\nAll anchors, {years[0]} to {years[1]}: " + "  ".join(f"{form} {totals[form]}" for form in sorted(totals)))
    return 1 if failed else 0


def fetch(root: Path, anchors: Iterable[Anchor], forms: Iterable[str], years: tuple[int, int],
          name: str = FORMS_MANIFEST_NAME) -> int:
    manifest = _load_manifest(root, name)
    failed = total = 0
    for anchor in anchors:
        try:
            entity, filings = listed(anchor, forms, years)
        except LinkgraphError as exc:
            failed += 1
            print(f"FAILED  {anchor.key:18} {exc}", flush=True)
            continue
        for filing in filings:
            total += 1
            slot = slot_of(anchor.key, filing)
            known = manifest["slots"].get(slot)
            try:
                chosen = known if known and known.get("status") == "ok" else entry(anchor, entity, filing)
            except LinkgraphError as exc:
                failed += 1
                print(f"FAILED  {slot:24} {exc}", flush=True)
                continue
            failed += not _fetch_entry(root, chosen)
            manifest["slots"][slot] = chosen
            _save_manifest(root, manifest, name)
    print(f"\n{total - failed} of {total} filings ok. Manifest: {root / name}")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--list", action="store_true", help="count each anchor's filings by form; fetches no documents")
    parser.add_argument("--forms", nargs="+", default=list(DEFAULT_FORMS), help="forms to take (default: %(default)s)")
    parser.add_argument("--since", type=int, default=all_years()[0], help="first filing year (default: %(default)s)")
    parser.add_argument("--only", nargs="+", metavar="KEY", help="only these anchors, by key")
    parser.add_argument("--anchors", type=Path, metavar="FILE", help="an anchor file to take in place of the bundled sets")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--manifest", default=FORMS_MANIFEST_NAME, help="manifest under --root (default: %(default)s)")
    args = parser.parse_args(argv)
    if Path(args.manifest).name != args.manifest:
        parser.error("--manifest must be a filename under --root")
    try:
        pool = list(load_anchors(args.anchors)) if args.anchors else all_anchors()
    except LinkgraphError as exc:
        parser.error(str(exc))
    anchors = [a for a in pool if not args.only or a.key in args.only]
    unknown = set(args.only or ()) - {a.key for a in anchors}
    if unknown:
        parser.error(f"no anchor with key {', '.join(sorted(unknown))}")
    years = (args.since, all_years()[1])
    if args.list:
        return count(anchors, args.forms, years)
    with exclusive(args.root, args.manifest):
        return fetch(args.root, anchors, args.forms, years, name=args.manifest)


if __name__ == "__main__":
    sys.exit(main())
