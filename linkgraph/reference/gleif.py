"""The LEI of each business a name_entities run names, from GLEIF's register, matched by exact legal name or abstained.

    python -m linkgraph.reference.gleif --entities FILE --fetch      # needs the network: saves GLEIF's records per name
    python -m linkgraph.reference.gleif --entities FILE              # offline: matches and reports

A model names each counterparty's business by its legal name on the filing date (`annotation/name_entities`). Spellings of
one legal name still differ ("Co., Ltd." and "Company Limited"), and a renamed business has a new one, so names alone
cannot always meet. GLEIF gives each legal entity one LEI, and lists its legal name, its names in other languages and
scripts, and its earlier legal names, so a name matched to an LEI meets every other name of that entity.

For each named business, `--fetch` asks GLEIF for the records carrying its name and saves every record found, page by page,
pinned by digest (`sources.pinned`), so the match is repeated from disk and changes only when the lookup is fetched again
with `--repin`. A search with more than `MAX_RECORDS` records is not saved whole and abstains. A name matches a record
when its words, legal form kept, equal those of the record's legal name or any of its other or transliterated names, so
"X Inc." never meets "X GmbH". A name that matches exactly one LEI is that LEI; one that matches several is ambiguous and
abstains, as does one that matches none. A record GLEIF marks as a duplicate or annulled registration is left out. Successor and parent links are not followed: a takeover is not the same entity.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import urllib.parse
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ..core.errors import LinkgraphError
from ..sources import pinned, public
from .names import tokens

ROOT = Path(__file__).resolve().parent.parent / "annotation" / "gleif"
SEARCH = "https://api.gleif.org/api/v1/lei-records?filter[entity.names]={query}&page[size]={size}&page[number]={page}"
PAGE_SIZE = 200                 # GLEIF's largest page
MAX_RECORDS = 2000              # a search wider than this names nothing in particular
PAUSE_SECONDS = 1.0             # GLEIF asks for at most 60 requests a minute
# GLEIF's registration statuses for an LEI that never stood for an entity of its own: a second LEI of one, or one issued
# in error.
NOT_AN_ENTITY = frozenset({"DUPLICATE", "ANNULLED"})
MATCHED, AMBIGUOUS, NONE, TOO_WIDE, NOT_FETCHED = "matched", "ambiguous", "none", "too wide", "not fetched"


def file_of(name: str) -> str:
    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:24] + ".json"


def trimmed(record: Mapping[str, Any]) -> dict[str, Any]:
    """What matching reads of one LEI record: its names, status and jurisdiction."""
    entity = record["attributes"]["entity"]
    return {"lei": record["attributes"]["lei"], "legal_name": entity["legalName"]["name"],
            "other_names": [{"name": n["name"], "type": n.get("type")} for n in entity.get("otherNames") or []],
            "transliterated_names": [{"name": n["name"], "type": n.get("type")}
                                     for n in entity.get("transliteratedOtherNames") or []],
            "status": entity.get("status"), "jurisdiction": entity.get("jurisdiction"),
            "registration": (record["attributes"].get("registration") or {}).get("status")}


def url_of(name: str, page: int = 1) -> str:
    # GLEIF reads a comma in a filter as a list of values, so "X, Inc." would also ask for every "Inc.".
    return SEARCH.format(query=urllib.parse.quote(name.replace(",", " ")), size=PAGE_SIZE, page=page)


def search(name: str, get: Callable[[str], bytes] = public.fetch, pause: float = PAUSE_SECONDS) -> dict[str, Any]:
    """Every record GLEIF's full-text search finds for `name`, or none with `too_wide` set when it finds more than
    `MAX_RECORDS`.

    Raises:
        LinkgraphError: a reply is not a page of LEI records.
    """
    records: list[dict[str, Any]] = []
    published, page, total = None, 1, 0
    while True:
        url = url_of(name, page)
        try:
            reply = json.loads(get(url))
            total = reply["meta"]["pagination"]["total"]
            published = reply["meta"].get("goldenCopy", {}).get("publishDate")
            found = [trimmed(record) for record in reply["data"]]
        except (ValueError, KeyError, TypeError) as exc:
            raise LinkgraphError(f"{url} did not answer with LEI records ({exc})") from exc
        if total > MAX_RECORDS:
            return {"name": name, "published": published, "total": total, "too_wide": True, "records": []}
        records += found
        if not found or len(records) >= total:
            return {"name": name, "published": published, "total": total, "too_wide": False, "records": records}
        page += 1
        time.sleep(pause)


def fetch(names: Iterable[str], folder: Path = ROOT, *, repin: bool = False, get: Callable[[str], bytes] = public.fetch,
          pause: float = PAUSE_SECONDS) -> int:
    """Save GLEIF's records for each name not saved yet or saved from another query, or for every name with `repin`;
    returns how many were fetched. A stopped fetch carries on from where it stopped when run again."""
    fetched = 0
    for name in sorted(set(names)):
        # A lookup made with another query answers another question, so it is replaced rather than refused as a revision.
        stale = not current(name, folder)
        if not repin and not stale:
            continue
        found = search(name, get, pause)
        raw = json.dumps(found, ensure_ascii=False, sort_keys=True, indent=0).encode("utf-8")
        pinned.record(folder, file_of(name), raw, url_of(name), repin=repin or pinned.entry(folder, file_of(name)) is not None)
        fetched += 1
        time.sleep(pause)
    return fetched


def names_of(record: Mapping[str, Any]) -> list[str]:
    return [record["legal_name"], *(n["name"] for n in record["other_names"]), *(n["name"] for n in record["transliterated_names"])]


def match(name: str, found: Mapping[str, Any] | None) -> dict[str, Any]:
    """The LEI `name` matches in its saved search, with how it was decided. A name with no Latin words matches nothing,
    and a duplicate or annulled registration is not a second candidate."""
    if found is None:
        return {"basis": NOT_FETCHED, "lei": None, "candidates": []}
    if found["too_wide"]:
        return {"basis": TOO_WIDE, "lei": None, "candidates": []}
    key = tokens(name)
    leis = sorted({record["lei"] for record in found["records"]
                   if key and record.get("registration") not in NOT_AN_ENTITY and any(tokens(n) == key for n in names_of(record))})
    if len(leis) == 1:
        return {"basis": MATCHED, "lei": leis[0], "candidates": leis}
    return {"basis": AMBIGUOUS if leis else NONE, "lei": None, "candidates": leis}


def current(name: str, folder: Path = ROOT) -> bool:
    """Whether the lookup saved for `name` was made with the query this module asks now."""
    saved_entry = pinned.entry(folder, file_of(name))
    return saved_entry is not None and saved_entry.get("url") == url_of(name)


def saved(name: str, folder: Path = ROOT) -> dict[str, Any] | None:
    """The lookup saved for `name`, or None when there is none made with the current query."""
    return json.loads(pinned.read(folder / file_of(name))) if current(name, folder) else None


def entity_names(run: Mapping[str, Any]) -> set[str]:
    """The businesses a name_entities run names, and those its passes named for a link they did not agree on."""
    return {named["entity"] for answers in run["entities"].values() for answer in answers.values()
            for named in (answer, *answer.get("candidates", [])) if named["entity"]}


def matched(names: Iterable[str], folder: Path = ROOT) -> dict[str, dict[str, Any]]:
    return {name: match(name, saved(name, folder)) for name in sorted(set(names))}


def merges(matches: Mapping[str, Mapping[str, Any]], key: Callable[[str], tuple[str, ...]]) -> dict[str, list[str]]:
    """By LEI, the names matched to it that `key` would keep apart as nodes."""
    by_lei: dict[str, list[str]] = defaultdict(list)
    for name, found in matches.items():
        if found["lei"]:
            by_lei[found["lei"]].append(name)
    return {lei: sorted(names) for lei, names in sorted(by_lei.items()) if len({key(name) for name in names}) > 1}


def main(argv: list[str] | None = None) -> int:
    from .names import words
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--entities", type=Path, required=True, help="a name_entities run")
    parser.add_argument("--folder", type=Path, default=ROOT)
    parser.add_argument("--fetch", action="store_true", help="save GLEIF's records for names not saved yet")
    parser.add_argument("--repin", action="store_true", help="with --fetch, fetch every name again and take what changed")
    args = parser.parse_args(argv)
    names = entity_names(json.loads(args.entities.read_text(encoding="utf-8")))
    if args.fetch:
        print(f"{fetch(names, args.folder, repin=args.repin)} name(s) fetched from GLEIF.")
    found = matched(names, args.folder)
    bases = Counter(m["basis"] for m in found.values())
    print(f"{len(found)} business name(s): {json.dumps(dict(sorted(bases.items())))}")
    for name, m in found.items():
        if m["basis"] == AMBIGUOUS:
            print(f"  ambiguous: {name} -> {', '.join(m['candidates'])}")
    joined = merges(found, words)
    print(f"{len(joined)} LEI(s) join names that are separate nodes today:")
    for lei, names in joined.items():
        print(f"  {lei}: {' | '.join(names)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
