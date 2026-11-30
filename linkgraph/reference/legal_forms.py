"""ISO 20275 Entity Legal Forms, from GLEIF: each legal form's names and abbreviations, and the country that uses it.

    python -m linkgraph.reference.legal_forms [--out DIR] [--repin]

GLEIF's API serves only the current list, so it is fetched once, every page, and saved as one file pinned by digest
(`sources.pinned`); the pipeline reads that file and nothing else. `reference.names` strips these forms from the end of a
name. The scorers keep the frozen `annotation/score_relations.LEGAL` on purpose, so recorded scores stay comparable.
"""

from __future__ import annotations

import argparse
import functools
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from ..core.errors import LinkgraphError
from ..sources import pinned, public
from . import DATA

URL = "https://api.gleif.org/api/v1/entity-legal-forms"
PAGE_SIZE = 200
FOLDER = DATA
FILE = "iso20275_entity_legal_forms.json"
FETCH_COMMAND = "python -m linkgraph.reference.legal_forms"
US = "US"


@dataclass(frozen=True)
class LegalForm:
    code: str
    country: str
    names: tuple[str, ...]
    abbreviations: tuple[str, ...]


def _listed(value: Any) -> list[str]:
    values = value if isinstance(value, list) else str(value or "").split(";")
    return [v.strip() for v in values if v and v.strip()]


def parse(record: dict[str, Any]) -> LegalForm:
    """One record of the API's `data` array. The field names are those of GLEIF's JSON:API resource as understood when this
    was written, unverified against a real response until the first fetch, which `save` refuses if they do not fit.

    Raises:
        LinkgraphError: the record lacks the code, the country or the names.
    """
    try:
        attributes = record["attributes"]
        code, country, entries = attributes["code"], attributes["countryCode"], attributes["names"]
        names = [n for e in entries for n in (e.get("localName"), e.get("transliteratedName")) if n]
        abbreviations = [a for e in entries for key in ("localAbbreviations", "transliteratedAbbreviations")
                         for a in _listed(e.get(key))]
    except (KeyError, TypeError, AttributeError) as exc:
        raise LinkgraphError(f"an entity legal form record is not in the expected shape ({exc!r}): {str(record)[:200]}") from exc
    return LegalForm(str(code), str(country).upper(), tuple(names), tuple(abbreviations))


def fetch_records(get: Callable[[str], bytes] = public.fetch) -> list[dict[str, Any]]:
    """Every record, page by page through `links.next`, sorted by id so an unchanged list saves to the same bytes.

    Raises:
        LinkgraphError: a record repeats, or the pages hold fewer or more records than the API says it has.
    """
    url: str | None = f"{URL}?page[size]={PAGE_SIZE}&page[number]=1"
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    total = None
    while url and url not in seen:
        seen.add(url)
        page = json.loads(get(url))
        if not page.get("data"):
            break
        records.extend(page["data"])
        total = ((page.get("meta") or {}).get("pagination") or {}).get("total", total)
        url = (page.get("links") or {}).get("next")
    ids = [str(record.get("id")) for record in records]
    if len(set(ids)) != len(ids):
        raise LinkgraphError(f"{URL} listed {len(ids) - len(set(ids))} record(s) twice across its pages")
    if total is not None and len(records) != total:
        raise LinkgraphError(f"{URL} says it has {total} records, and its pages held {len(records)}")
    return sorted(records, key=lambda record: str(record.get("id")))


def save(folder: Path, *, repin: bool = False, get: Callable[[str], bytes] = public.fetch) -> dict[str, Any]:
    """Fetch the list and pin it in `folder` as one file, after checking that every record parses and some carry
    abbreviations, so a misread response is never pinned.

    Raises:
        LinkgraphError: the response is not as `parse` reads it, or the file is pinned with other bytes and `repin` is not set.
    """
    records = fetch_records(get)
    forms = [parse(record) for record in records]
    if not any(form.abbreviations for form in forms):
        raise LinkgraphError(f"none of the {len(forms)} legal forms from {URL} has an abbreviation: the response was misread")
    raw = json.dumps({"data": records}, ensure_ascii=False, sort_keys=True, indent=0).encode("utf-8")
    return pinned.record(folder, FILE, raw, URL, repin=repin)


def spellings(text: str) -> set[tuple[str, ...]]:
    """A form as name words, with its punctuation read as spaces and as nothing, so "N.V." gives ("n", "v") and ("nv",). A
    form with a letter outside a-z gives none: name words drop such letters, so "OÜ" would become "o" and strip any name
    ending in that word."""
    lowered = text.lower()
    if any(c.isalnum() and not c.isascii() for c in lowered):
        return set()
    return {key for key in (tuple(re.sub(r"[^a-z0-9& ]", " ", lowered).split()),
                            tuple(re.sub(r"[^a-z0-9& ]", "", lowered).split())) if key}


@dataclass(frozen=True)
class Table:
    countries: dict[tuple[str, ...], frozenset[str]]        # every name and abbreviation, to the countries using it
    abbreviations: frozenset[tuple[str, ...]]
    endings: frozenset[tuple[str, ...]]
    longest: int                                            # words in the longest ending


def table_of(forms: Iterable[LegalForm]) -> Table:
    countries: dict[tuple[str, ...], set[str]] = defaultdict(set)
    abbreviations: set[tuple[str, ...]] = set()
    for form in forms:
        for abbreviation in form.abbreviations:
            abbreviations |= spellings(abbreviation)
        for text in (*form.names, *form.abbreviations):
            for key in spellings(text):
                countries[key].add(form.country)
    return Table({key: frozenset(c) for key, c in countries.items()}, frozenset(abbreviations), frozenset(countries),
                 max(map(len, countries), default=0))


@functools.cache
def _table(path: Path) -> Table:
    if not path.exists():
        raise LinkgraphError(f"{path} is missing: the ISO 20275 legal forms are read from it. Fetch it with `{FETCH_COMMAND}`")
    return table_of(parse(record) for record in json.loads(pinned.read(path))["data"])


def table() -> Table:
    """The pinned list, read once.

    Raises:
        LinkgraphError: the file is missing, unpinned, or no longer matches its pin.
    """
    return _table(FOLDER / FILE)


def abbreviations() -> frozenset[tuple[str, ...]]:
    """Every legal-form abbreviation as name words: ("inc",), ("co", "ltd"), ("s", "a") and ("sa",)."""
    return table().abbreviations


def endings() -> frozenset[tuple[str, ...]]:
    """What a name may end in as its legal form: every abbreviation and every full name of a form ("Corporation")."""
    return table().endings


def family(form: Sequence[str]) -> str | None:
    """"us" when every legal form carrying this name or abbreviation is American, "foreign" when none is, and None when
    both are, or it is no legal form."""
    countries = table().countries.get(tuple(form))
    if not countries:
        return None
    if countries == {US}:
        return "us"
    return None if US in countries else "foreign"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=FOLDER, help="the directory the file and manifest.json go in")
    parser.add_argument("--repin", action="store_true", help="take a revised list in place of the pinned one")
    args = parser.parse_args(argv)
    try:
        entry = save(args.out, repin=args.repin)
    except LinkgraphError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"{FILE}  {entry['bytes']:,} bytes  sha256 {entry['sha256'][:16]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
