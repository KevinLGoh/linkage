"""Company master prototype (PLAN.md, Graph data model): the entities, securities, entity_identifiers and entity_aliases
tables for the semiconductor anchors, built from the fetch manifests and whatever name histories are saved. Offline.

    python3 -m linkgraph.store.master            # summary, from linkgraph/annotation/
    python3 -m linkgraph.store.master --json     # every record

One entity per business, so the registrants a business filed under in turn (Avago, Broadcom Limited, Broadcom Inc.) share
one. A CIK points to its entity only from that registrant's first 10-K to its last, or with no end while it still files;
between two registrants of a chain no CIK is valid, and a lookup there returns None rather than guessing. When the manifests
miss a registrant's first or last 10-K (the sampled manifest, or a window that starts after the first), that bound widens to
the whole year the survey gives, so the gaps shrink: with semis_manifest.json and the survey, Broadcom Limited's CIK holds
from 2016-01-01, and once the all-years manifest pins its first 10-K it holds from that December 2016 date. Dates are ISO
strings, bounds are inclusive, and a missing bound is open: an open bound means the date is unknown, not that the record
always held. Security history (CRSP-style PERMNOs, listings, ticker changes) is deferred; each entity has one placeholder."""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ..annotation import corpora
from .temporal import STALE_AFTER

ANNOTATION = Path(__file__).resolve().parent.parent / "annotation"
MANIFEST_NAMES = ("semis_manifest.json", "semis_all_manifest.json")
SURVEY_NAMES = ("semis_survey.json", "semis_prototype_survey.json")
SUBMISSIONS = Path("sec_names") / "submissions"
RESOLUTIONS = Path("labels") / "resolution_dev.csv"
STILL_FILING_WITHIN = STALE_AFTER
# EDGAR conformed names end in a state of incorporation: "QUALCOMM INC/DE", "LINEAR TECHNOLOGY CORP /CA/". "/ADR" stays: it
# marks a depositary's filer for an ADR facility, which is not the issuer.
STATE_SUFFIX = re.compile(r"\s*/(?!ADR/?\s*$)[A-Z]{2,3}/?\s*$")
SECURITY_NOTE = "placeholder: today's ticker only; CRSP-style security and listing history is deferred"


@dataclass(frozen=True)
class Entity:
    entity_id: str
    name: str
    kind: str                       # "anchor" (a business we fetch) or "counterparty" (resolved from a link)
    role: str
    registrant_ciks: tuple[str, ...]


@dataclass(frozen=True)
class Security:
    security_id: str
    entity_id: str
    ticker: str | None
    note: str = SECURITY_NOTE


@dataclass(frozen=True)
class Identifier:
    entity_id: str
    scheme: str                     # "cik" or "ticker"
    value: str
    valid_from: str | None
    valid_to: str | None
    source: str


@dataclass(frozen=True)
class Alias:
    entity_id: str
    name: str
    valid_from: str | None
    valid_to: str | None
    source: str
    seen_on: str | None = None      # a filing that used the name, which says nothing about its validity bounds


def _within(on: str, start: str | None, end: str | None) -> bool:
    return (start is None or start <= on) and (end is None or on <= end)


def _cik(value: str | int) -> str:
    return str(value).strip().zfill(10)


@dataclass
class Master:
    entities: list[Entity] = field(default_factory=list)
    securities: list[Security] = field(default_factory=list)
    identifiers: list[Identifier] = field(default_factory=list)
    aliases: list[Alias] = field(default_factory=list)

    def records(self) -> dict[str, list[dict[str, Any]]]:
        return {"entities": [asdict(e) for e in self.entities], "securities": [asdict(s) for s in self.securities],
                "entity_identifiers": [asdict(i) for i in self.identifiers], "entity_aliases": [asdict(a) for a in self.aliases]}

    def entity_for_cik(self, cik: str | int, on: str) -> str | None:
        """The entity the CIK identified on the date, or None outside every interval recorded for it."""
        found = {i.entity_id for i in self.identifiers
                 if i.scheme == "cik" and i.value == _cik(cik) and _within(on[:10], i.valid_from, i.valid_to)}
        if len(found) > 1:
            raise ValueError(f"CIK {cik} identifies {sorted(found)} on {on}")
        return next(iter(found), None)

    def aliases_on(self, on: str, entity_id: str | None = None) -> list[Alias]:
        """Names valid on the date, including names whose bounds are unknown (open)."""
        return [a for a in self.aliases
                if (entity_id is None or a.entity_id == entity_id) and _within(on[:10], a.valid_from, a.valid_to)]


@dataclass
class _Registrant:
    key: str
    cik: str
    role: str
    identifier: str
    name: str
    filings: dict[str, str] = field(default_factory=dict)       # accession to filing date
    first_year: int | None = None
    last_year: int | None = None


def _registrants(manifests: Iterable[Mapping[str, Any]], surveys: Iterable[Iterable[Mapping[str, Any]]]) -> dict[str, _Registrant]:
    out: dict[str, _Registrant] = {}
    for manifest in manifests:
        for entry in manifest.get("slots", {}).values():
            if not entry.get("filing_date") or not entry.get("cik"):
                continue
            reg = out.setdefault(entry["anchor"], _Registrant(entry["anchor"], _cik(entry["cik"]), entry.get("role", ""),
                                                              str(entry.get("identifier", "")), entry.get("company", "")))
            reg.filings[entry["accession"]] = entry["filing_date"]
    for rows in surveys:
        for row in rows:
            if "error" in row or not row.get("cik"):
                continue
            reg = out.setdefault(row["key"], _Registrant(row["key"], _cik(row["cik"]), row.get("role", ""),
                                                         str(row.get("identifier", "")), row.get("edgar_name", "")))
            reg.first_year, reg.last_year = row.get("first_year"), row.get("last_year")
    return out


def _cik_interval(reg: _Registrant, newest_date: str | None, newest_year: int | None) -> tuple[str | None, str | None, str]:
    if reg.filings:
        first, last = min(reg.filings.values()), max(reg.filings.values())
        if reg.last_year is not None and newest_year is not None:
            ongoing = reg.last_year >= newest_year - 1
        else:
            ongoing = newest_date is not None and date.fromisoformat(last) >= date.fromisoformat(newest_date) - STILL_FILING_WITHIN
        # A manifest that samples years, or starts after the registrant's first 10-K, misses its first or last; the survey's
        # years then bound the interval, widened to whole years.
        widened = False
        if reg.first_year is not None and reg.first_year < int(first[:4]):
            first, widened = f"{reg.first_year}-01-01", True
        if not ongoing and reg.last_year is not None and reg.last_year > int(last[:4]):
            last, widened = f"{reg.last_year}-12-31", True
        source = "first and last 10-K filing dates in the manifests"
        return first, None if ongoing else last, source + ("; a bound widened to the survey's 10-K years" if widened else "")
    if reg.first_year is None or reg.last_year is None:
        return None, None, "survey, no 10-K years"
    ongoing = newest_year is not None and reg.last_year >= newest_year - 1
    return f"{reg.first_year}-01-01", None if ongoing else f"{reg.last_year}-12-31", "survey 10-K years; dates widened to whole years"


def registrant_names(current: str, submission: Mapping[str, Any] | None) -> list[tuple[str, str | None, str | None, str]]:
    """(name, valid_from, valid_to, source) for each name a registrant has used. Without its saved submission history only
    the current name is known, with open bounds; with it, the current name holds from the end of the latest former name."""
    if submission is None:
        return [(current, None, None, "EDGAR's current name; dates unknown until the submission history is saved")]
    former = [(f["name"], (f.get("from") or "")[:10] or None, (f.get("to") or "")[:10] or None, "SEC submissions formerNames")
              for f in submission.get("formerNames", []) if f.get("name")]
    since = max((to for _, _, to, _ in former if to), default=None)
    return [(submission.get("name") or current, since, None, "SEC submissions current name"), *former]


def _registrant_aliases(entity_id: str, reg: _Registrant, submission: Mapping[str, Any] | None) -> list[Alias]:
    return [Alias(entity_id, *named) for named in registrant_names(reg.name, submission)]


def build(manifests: Iterable[Mapping[str, Any]], surveys: Iterable[Iterable[Mapping[str, Any]]] = (),
          submissions: Mapping[str, Mapping[str, Any]] | None = None, resolutions: Iterable[Mapping[str, str]] = (),
          business_of: Callable[[str], str] = lambda key: key) -> Master:
    """The master from parsed inputs. `submissions` maps a 10-digit CIK to its saved EDGAR submission history; `resolutions`
    are rows of labels/resolution_dev.csv, of which only verdict 'right' is used; `business_of` groups anchor keys."""
    submissions = {_cik(k): v for k, v in (submissions or {}).items()}
    registrants = _registrants(manifests, surveys)
    dates = [d for r in registrants.values() for d in r.filings.values()]
    years = [r.last_year for r in registrants.values() if r.last_year is not None]
    newest_date, newest_year = max(dates, default=None), max(years, default=None)
    master = Master()
    by_entity: dict[str, list[_Registrant]] = {}
    for reg in registrants.values():
        by_entity.setdefault(business_of(reg.key), []).append(reg)
    for entity_id, regs in sorted(by_entity.items()):
        intervals = {r.key: _cik_interval(r, newest_date, newest_year) for r in regs}
        regs.sort(key=lambda r: (intervals[r.key][0] or "", r.key))
        latest = max(regs, key=lambda r: (intervals[r.key][1] or "9999", intervals[r.key][0] or ""))
        own = next((r for r in regs if r.key == entity_id), latest)
        master.entities.append(Entity(entity_id, latest.name, "anchor", own.role, tuple(r.cik for r in regs)))
        tickers = [r.identifier for r in regs if r.identifier and not r.identifier.isdigit()]
        master.securities.append(Security(f"{entity_id}:primary", entity_id, tickers[0] if tickers else None))
        for reg in regs:
            master.identifiers.append(Identifier(entity_id, "cik", reg.cik, *intervals[reg.key]))
            if reg.identifier and not reg.identifier.isdigit():
                # Today's ticker, held only while its own registrant files, so a ticker another company held before
                # never names this one. Within that span it may still be newer than a date asked about.
                master.identifiers.append(Identifier(entity_id, "ticker", reg.identifier.upper(), *intervals[reg.key][:2],
                                                     "today's ticker from SEC's ticker file, dated by its registrant's 10-Ks; "
                                                     "listing history deferred"))
            master.aliases.extend(_registrant_aliases(entity_id, reg, submissions.get(reg.cik)))
    _fold_resolutions(master, resolutions, submissions)
    master.aliases = list(dict.fromkeys(master.aliases))
    return master


def _fold_resolutions(master: Master, rows: Iterable[Mapping[str, str]], submissions: Mapping[str, Mapping[str, Any]]) -> None:
    """A mention judged right becomes an alias of the entity its CIK identifies; a CIK outside the anchors becomes a
    counterparty entity, whose CIK has no known dates."""
    known = {i.value: i.entity_id for i in master.identifiers if i.scheme == "cik"}
    source = "resolution_dev.csv, verdict right"
    for row in rows:
        if (row.get("verdict") or "").strip() != "right" or not (row.get("cik") or "").strip():
            continue
        cik, mention, seen = _cik(row["cik"]), (row.get("mention") or "").strip(), (row.get("first_filing") or None)
        if cik not in known:
            entity_id = f"cik{cik}"
            registrant = (row.get("registrant") or "").strip() or mention
            master.entities.append(Entity(entity_id, registrant, "counterparty", "", (cik,)))
            master.identifiers.append(Identifier(entity_id, "cik", cik, None, None, "resolved counterparty; dates unknown"))
            reg = _Registrant(entity_id, cik, "", "", registrant)
            master.aliases.extend(_registrant_aliases(entity_id, reg, submissions.get(cik)))
            known[cik] = entity_id
        if mention:
            master.aliases.append(Alias(known[cik], mention, None, None, source, seen))


def submission_histories(root: Path = ANNOTATION) -> dict[str, dict[str, Any]]:
    """The saved EDGAR submission histories under an annotation directory, by 10-digit CIK; none when none are saved."""
    folder = root / SUBMISSIONS
    if not folder.is_dir():
        return {}
    return {path.stem.removeprefix("CIK"): json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.glob("CIK*.json"))}


def load(root: Path = ANNOTATION, business_of: Callable[[str], str] | None = None, with_corpora: bool = True) -> Master:
    """The master from the files under an annotation directory. Every input but a manifest may be absent. With
    `with_corpora`, the registrants of every other industry's corpus (annotation/corpora.py) join the semiconductor ones,
    which only adds names and codes a graph can look its own nodes up by; without, the master is the semiconductor one."""
    def read(name: str) -> Any:
        path = root / name
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None

    if business_of is None:
        # Imported here: relations_sheet pulls in the extractors, which the store does not otherwise need.
        from ..annotation.relations_sheet import business as business_of
    others = corpora.manifest_names(root) if with_corpora else ()
    manifests = [m for m in map(read, (*MANIFEST_NAMES, *others)) if m]
    surveys = [s for s in map(read, (*SURVEY_NAMES, *(corpora.survey_names(root) if with_corpora else ()))) if s]
    submissions = submission_histories(root)
    resolutions: list[dict[str, str]] = []
    if (root / RESOLUTIONS).is_file():
        with (root / RESOLUTIONS).open(newline="", encoding="utf-8") as handle:
            resolutions = list(csv.DictReader(handle))
    return build(manifests, surveys, submissions, resolutions, business_of)


def summary(master: Master, root: Path = ANNOTATION) -> str:
    kinds = Counter(e.kind for e in master.entities)
    schemes = Counter(i.scheme for i in master.identifiers)
    lines = [f"{len(master.entities)} entities ({kinds['anchor']} anchor businesses, {kinds['counterparty']} counterparties), "
             f"{len(master.securities)} security placeholders, {schemes['cik']} CIKs, {schemes['ticker']} tickers, "
             f"{len(master.aliases)} aliases"]
    lines += [f"  aliases from {source}: {n}" for source, n in sorted(Counter(a.source for a in master.aliases).items())]
    for name in (*MANIFEST_NAMES, *SURVEY_NAMES, str(SUBMISSIONS), str(RESOLUTIONS)):
        if not (root / name).exists():
            lines.append(f"  absent: {name}")
    lines.append("")
    for entity in master.entities:
        if entity.kind != "anchor":
            continue
        chain = ", ".join(f"{i.value.lstrip('0')} {i.valid_from or '?'}..{i.valid_to or ''}"
                          for i in master.identifiers if i.entity_id == entity.entity_id and i.scheme == "cik")
        lines.append(f"{entity.entity_id:20} {entity.role:15} {chain}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ANNOTATION, help="annotation directory (default: %(default)s)")
    parser.add_argument("--json", action="store_true", help="print every record as JSON")
    args = parser.parse_args(argv)
    master = load(args.root)
    print(json.dumps(master.records(), indent=1) if args.json else summary(master, args.root))
    return 0


if __name__ == "__main__":
    sys.exit(main())
