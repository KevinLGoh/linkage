"""Each anchor's other forms: 10-Qs, 8-Ks, and a foreign issuer's 20-F, 40-F and 6-K, fetched and pinned as its 10-Ks are.

    python -m linkgraph.annotation.fetch_forms --list [--forms F ...] [--since YEAR] [--only KEY ...]   # counts; no documents
    python -m linkgraph.annotation.fetch_forms [--forms F ...] [--since YEAR] [--only KEY ...]          # fetch or resume

Both need SEC_USER_AGENT. A filing is an original with an HTML primary document, filed from `--since` (default the study's
first year) to this year. An 8-K or 6-K often carries its substance in an EX-99 exhibit, such as a press release, so those
are fetched with it; the exhibit's type is SEC's own label, not a list kept here. No 8-K item is chosen or left out: the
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
                          _save_manifest, all_years, exclusive)

FORMS_MANIFEST_NAME = "semis_forms_manifest.json"
DEFAULT_FORMS = ("10-Q", "8-K", "20-F", "40-F", "6-K")
CURRENT_REPORTS = frozenset({"8-K", "6-K"})


def all_anchors() -> list[Anchor]:
    """Every bundled anchor set, each anchor once: the filers of semis_all_manifest.json."""
    return list({a.key: a for anchors in ANCHOR_SETS.values() for a in anchors}.values())


def slot_of(key: str, filing: dict[str, Any]) -> str:
    return f"{key}_{filing['form'].lower().replace('-', '')}_{filing['accession']}"


def select(filings: Iterable[dict[str, Any]], forms: Iterable[str], years: tuple[int, int]) -> list[dict[str, Any]]:
    """The original filings of the forms with an HTML primary document filed in the years, oldest first."""
    wanted = {f.upper() for f in forms}
    return sorted((f for f in filings if f["form"].upper() in wanted and not f.get("is_amendment")
                   and HTML_NAME.fullmatch(f["primary_document"]) and years[0] <= int(f["filing_date"][:4]) <= years[1]),
                  key=lambda f: (f["filing_date"], f["accession"]))


def exhibits_99(cik: str, accession: str) -> list[dict[str, str]]:
    return [d for d in _listed_documents(cik, accession)
            if d["type"].upper().startswith("EX-99") and (HTML_NAME.fullmatch(d["name"]) or TEXT_NAME.fullmatch(d["name"]))]


def entry(anchor: Anchor, entity: dict[str, str], filing: dict[str, Any],
          exhibits: Callable[[str, str], list[dict[str, str]]] = exhibits_99) -> dict[str, Any]:
    documents = [{"name": filing["primary_document"], "type": filing["form"]}]
    if filing["form"].upper() in CURRENT_REPORTS:
        documents += exhibits(entity["cik"], filing["accession"])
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
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args(argv)
    anchors = [a for a in all_anchors() if not args.only or a.key in args.only]
    unknown = set(args.only or ()) - {a.key for a in anchors}
    if unknown:
        parser.error(f"no anchor with key {', '.join(sorted(unknown))}")
    years = (args.since, all_years()[1])
    if args.list:
        return count(anchors, args.forms, years)
    with exclusive(args.root, FORMS_MANIFEST_NAME):
        return fetch(args.root, anchors, args.forms, years)


if __name__ == "__main__":
    sys.exit(main())
