"""ISO 20275 Entity Legal Forms, from GLEIF: each legal form's names and abbreviations, and the country that uses it.

    python -m linkgraph.reference.legal_forms [--out DIR] [--repin]

GLEIF's API leaves the abbreviations out, so the list is GLEIF's published code-list file, the newest one its page (`PAGE`)
links to, saved as one file pinned by digest (`sources.pinned`); the pipeline reads that file and nothing else. Fetching
again checks the pinned version, and `--repin` takes the newest. `reference.names` strips these forms from the end of a
name. The scorers keep the frozen `annotation/score_relations.LEGAL` on purpose, so recorded scores stay comparable.
"""

from __future__ import annotations

import argparse
import csv
import functools
import io
import json
import re
import sys
import urllib.parse
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from ..core.errors import LinkgraphError
from ..sources import pinned, public
from . import DATA

PAGE = "https://www.gleif.org/en/lei-data/code-lists/iso-20275-entity-legal-forms-code-list"
# A link to a CSV file, and the date its name starts with.
DATED_CSV = re.compile(r"""href=["']([^"']*/(\d{4}-\d{2}-\d{2})[^"'/]*\.csv)["']""", re.IGNORECASE)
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
    """One form as `records_of` builds it from the code list's rows.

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


def records_of(csv_bytes: bytes) -> list[dict[str, Any]]:
    """The code list's rows, one per form and language, as one record per form in the shape `parse` reads, sorted by code
    so an unchanged list saves to the same bytes. The placeholder code with no country (8888) is left out.

    Raises:
        LinkgraphError: the file lacks a column this reads.
    """
    rows = list(csv.DictReader(io.StringIO(csv_bytes.decode("utf-8-sig"))))
    columns = ("ELF Code", "Country Code (ISO 3166-1)", "Entity Legal Form name Local name",
               "Entity Legal Form name Transliterated name (per ISO 01-140-10)", "Abbreviations Local language",
               "Abbreviations transliterated")
    missing = [c for c in columns if rows and c not in rows[0]]
    if not rows or missing:
        raise LinkgraphError(f"the file is not the code list as read here: missing columns {missing or list(columns)}")
    code_of, country_of, local, transliterated, abbreviations, transliterated_abbreviations = columns
    forms: dict[str, dict[str, Any]] = {}
    for row in rows:
        code, country = row[code_of].strip(), row[country_of].strip()
        if not code or not country:
            continue
        form = forms.setdefault(code, {"type": "entity-legal-forms", "id": code,
                                       "attributes": {"code": code, "countryCode": country, "names": []}})
        form["attributes"]["names"].append({"localName": row[local] or None, "transliteratedName": row[transliterated] or None,
                                            "localAbbreviations": row[abbreviations],
                                            "transliteratedAbbreviations": row[transliterated_abbreviations]})
    return [forms[code] for code in sorted(forms)]


def newest(page: bytes) -> str:
    """The address of the latest code list GLEIF's page links to.

    Raises:
        LinkgraphError: the page links to no dated CSV file.
    """
    found = [(date, link) for link, date in DATED_CSV.findall(page.decode("utf-8", errors="replace"))]
    if not found:
        raise LinkgraphError(f"{PAGE} links to no dated CSV file, so the code list was not found")
    return urllib.parse.urljoin(PAGE, max(found)[1])


def save(folder: Path, *, repin: bool = False, get: Callable[[str], bytes] = public.fetch) -> dict[str, Any]:
    """Fetch the list and pin it in `folder` as one file: the version already pinned there, or the newest when there is
    none or `repin` is set. It is pinned only after checking that every record parses and some carry
    abbreviations, so a misread response is never pinned.

    Raises:
        LinkgraphError: the response is not as `parse` reads it, or the file is pinned with other bytes and `repin` is not set.
    """
    pin = pinned.entry(folder, FILE)
    url = pin["url"] if pin and not repin else newest(get(PAGE))
    records = records_of(get(url))
    forms = [parse(record) for record in records]
    if not any(form.abbreviations for form in forms):
        raise LinkgraphError(f"none of the {len(forms)} legal forms from {url} has an abbreviation: the response was misread")
    raw = json.dumps({"data": records}, ensure_ascii=False, sort_keys=True, indent=0).encode("utf-8")
    return pinned.record(folder, FILE, raw, url, repin=repin)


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
    corporate: frozenset[tuple[str, ...]] = frozenset()     # one-word forms the list writes for "Inc"


def table_of(forms: Iterable[LegalForm]) -> Table:
    countries: dict[tuple[str, ...], set[str]] = defaultdict(set)
    abbreviations: set[tuple[str, ...]] = set()
    beside_inc: Counter[tuple[str, ...]] = Counter()
    for form in forms:
        mine = set().union(*map(spellings, form.abbreviations))
        abbreviations |= mine
        beside_inc.update(mine if ("inc",) in mine else ())
        for text in (*form.names, *form.abbreviations):
            for key in spellings(text):
                countries[key].add(form.country)
    return Table({key: frozenset(c) for key, c in countries.items()}, frozenset(abbreviations), frozenset(countries),
                 max(map(len, countries), default=0),
                 frozenset(key for key, uses in beside_inc.items() if len(key) == 1 and 4 * uses >= beside_inc["inc",]))


@functools.cache
def _table(folder: Path) -> Table:
    path = folder / FILE
    if not path.exists():
        raise LinkgraphError(f"{path} is missing: the ISO 20275 legal forms are read from it. Fetch it with `{FETCH_COMMAND}`")
    return table_of(parse(record) for record in json.loads(pinned.read(path))["data"])


def table() -> Table:
    """The pinned list, read once.

    Raises:
        LinkgraphError: the file is missing, unpinned, or no longer matches its pin.
    """
    # Keyed by the folder, as a path built afresh for every name would be hashed afresh too.
    return _table(FOLDER)


def abbreviations() -> frozenset[tuple[str, ...]]:
    """Every legal-form abbreviation as name words: ("inc",), ("co", "ltd"), ("s", "a") and ("sa",)."""
    return table().abbreviations


def corporate() -> frozenset[tuple[str, ...]]:
    """The words the list lets a company write for "Inc.", as at least a quarter of the forms with that abbreviation do:
    "Corporation", "Limited", "Company". They say nothing of the firm, unlike the "Bank", "Trust" or "Association" of a
    name."""
    return table().corporate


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
