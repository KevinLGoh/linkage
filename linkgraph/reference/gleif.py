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
abstains, as does one that matches none. A record GLEIF marks as a duplicate or annulled registration is left out. Successor and parent links join no names: a takeover is not the same entity.

`--fetch` also saves the parents GLEIF gives each matched LEI today, which the page shows as a company's current owner
(`current_owners`). They are not dated: GLEIF often starts a parent link on the day the subsidiary was founded, long before
it was bought.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import unicodedata
import urllib.parse
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Collection, Iterable, Mapping, Sequence

from ..core.errors import LinkgraphError
from ..sources import pinned, public
from .names import tokens

ROOT = Path(__file__).resolve().parent.parent / "annotation" / "gleif"
SEARCH = "https://api.gleif.org/api/v1/lei-records?filter[entity.names]={query}&page[size]={size}&page[number]={page}"
RECORDS = "https://api.gleif.org/api/v1/lei-records?filter[lei]={leis}&page[size]={size}"
PARENTS = "parents.json"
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


def readable(names: Sequence[str]) -> str:
    """The first of a firm's names written wholly in Latin letters, else its first: "LG ELECTRONICS INC." for "LG전자(주)"."""
    return next(filter(_latin, names), names[0])


def _latin(name: str) -> bool:
    return bool(tokens(name)) and all(unicodedata.name(c, "").startswith("LATIN") for c in name if c.isalpha())


def match(name: str, found: Mapping[str, Any] | None) -> dict[str, Any]:
    """The LEI `name` matches in its saved search, with its legal name today and how it was decided. A name with no Latin
    words matches nothing, and a duplicate or annulled registration is not a second candidate."""
    if found is None:
        return {"basis": NOT_FETCHED, "lei": None, "candidates": []}
    if found["too_wide"]:
        return {"basis": TOO_WIDE, "lei": None, "candidates": []}
    key = tokens(name)
    held = {record["lei"]: record["legal_name"] for record in found["records"]
            if key and record.get("registration") not in NOT_AN_ENTITY and any(tokens(n) == key for n in names_of(record))}
    leis = sorted(held)
    if len(leis) == 1:
        return {"basis": MATCHED, "lei": leis[0], "candidates": leis, "legal_name": held[leis[0]]}
    return {"basis": AMBIGUOUS if leis else NONE, "lei": None, "candidates": leis}


def current(name: str, folder: Path = ROOT) -> bool:
    """Whether the lookup saved for `name` was made with the query this module asks now."""
    saved_entry = pinned.entry(folder, file_of(name))
    return saved_entry is not None and saved_entry.get("url") == url_of(name)


def saved(name: str, folder: Path = ROOT) -> dict[str, Any] | None:
    """The lookup saved for `name`, or None when there is none made with the current query."""
    return json.loads(pinned.read(folder / file_of(name))) if current(name, folder) else None


def records_of(leis: Iterable[str], get: Callable[[str], bytes], pause: float) -> dict[str, dict[str, Any]]:
    """GLEIF's whole record of each LEI it holds, a page of them to a request."""
    wanted, out = sorted(set(leis)), {}
    for start in range(0, len(wanted), PAGE_SIZE):
        url = RECORDS.format(leis=",".join(wanted[start:start + PAGE_SIZE]), size=PAGE_SIZE)
        try:
            out.update({record["id"]: record for record in json.loads(get(url))["data"]})
        except (ValueError, KeyError, TypeError) as exc:
            raise LinkgraphError(f"{url} did not answer with LEI records ({exc})") from exc
        time.sleep(pause)
    return out


def fetch_parents(leis: Iterable[str], folder: Path = ROOT, *, repin: bool = False,
                  get: Callable[[str], bytes] = public.fetch, pause: float = PAUSE_SECONDS) -> int:
    """Save the direct and ultimate parent GLEIF gives each LEI not asked about yet, or every LEI with `repin`; returns how
    many were asked about. A parent link that is no longer active is left out."""
    # A parent saved with a name few readers can read is asked about again, as GLEIF may list another (`readable`).
    held = {} if repin else {lei: above for lei, above in saved_parents(folder).items()
                             if all(_latin(parent["name"]) for parent in above.values())}
    new = sorted(set(leis) - held.keys())
    if not new:
        return 0
    found: dict[str, dict[str, str]] = {lei: {} for lei in new}
    for lei, record in records_of(new, get, pause).items():
        for kind in ("direct", "ultimate"):
            url = ((record.get("relationships") or {}).get(f"{kind}-parent") or {}).get("links", {}).get("relationship-record")
            if url is None:
                continue
            try:
                link = json.loads(get(url))["data"]["attributes"]["relationship"]
                if link["status"] == "ACTIVE":
                    found[lei][kind] = link["endNode"]["id"]
            except (ValueError, KeyError, TypeError) as exc:
                raise LinkgraphError(f"{url} did not answer with a parent link ({exc})") from exc
            time.sleep(pause)
    names = {lei: readable(names_of(record)) for lei, record in
             ((lei, trimmed(record)) for lei, record in
              records_of({lei for parents in found.values() for lei in parents.values()}, get, pause).items())}
    out = {**held, **{lei: {kind: {"lei": parent, "name": names[parent]} for kind, parent in parents.items() if parent in names}
                      for lei, parents in found.items()}}
    raw = json.dumps(out, ensure_ascii=False, sort_keys=True, indent=0).encode("utf-8")
    pinned.record(folder, PARENTS, raw, RECORDS.format(leis="", size=PAGE_SIZE), repin=True)
    return len(new)


def saved_parents(folder: Path = ROOT) -> dict[str, dict[str, dict[str, str]]]:
    """By LEI, its `direct` and `ultimate` parent's LEI and name, for every LEI asked about; empty when none is saved."""
    return json.loads(pinned.read(folder / PARENTS)) if pinned.entry(folder, PARENTS) else {}


def parent_names(parents: Mapping[str, Mapping[str, Mapping[str, str]]]) -> dict[tuple[str, ...], str]:
    """The LEI of each saved parent by its legal name, for a company whose own name was not looked up or matched several
    LEIs. A name two parents share is left out."""
    named: dict[tuple[str, ...], set[str]] = defaultdict(set)
    for above in parents.values():
        for parent in above.values():
            named[tokens(parent["name"])].add(parent["lei"])
    return {name: next(iter(leis)) for name, leis in named.items() if name and len(leis) == 1}


def current_owners(leis: Mapping[str, Collection[str]], parents: Mapping[str, Mapping[str, Mapping[str, str]]]
                   ) -> dict[str, dict[str, str]]:
    """Each company's owner today, as its `name` and, when it is one of these companies, its `id`. `leis` gives the LEIs each
    company's names matched. The owner is the direct parent when that is one of the companies, else the ultimate one, so a
    holding company in between is passed over. When several companies hold the owner's LEI, only a single filer is taken. An LEI
    whose parent is the company itself says nothing, and a company whose other LEIs do not all give one owner has none."""
    holders: dict[str, set[str]] = defaultdict(set)
    for company, mine in leis.items():
        for lei in mine:
            holders[lei].add(company)

    def holder(lei: str) -> str:
        filers = {company for company in holders.get(lei, ()) if company.startswith("business:")}
        only = filers or holders.get(lei, set())
        return next(iter(only)) if len(only) == 1 else ""

    out = {}
    for company, mine in leis.items():
        found: list[tuple[str, str] | None] = []
        for lei in sorted(mine):
            known = parents.get(lei) or {}
            above = [known[kind] for kind in ("direct", "ultimate") if kind in known]
            if any(parent["lei"] in mine for parent in above):
                continue
            here = [(parent["name"], owner) for parent in above if (owner := holder(parent["lei"]))]
            found.append(here[0] if here else (above[-1]["name"], "") if above else None)
        if len(set(found)) == 1 and found[0] is not None:
            name, owner = found[0]
            out[company] = {"name": name, **({"id": owner} if owner else {})}
    return out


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
    if args.fetch:
        leis = {match["lei"] for match in found.values() if match["lei"]}
        print(f"{fetch_parents(leis, args.folder, repin=args.repin)} LEI(s) asked for their parents.")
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
