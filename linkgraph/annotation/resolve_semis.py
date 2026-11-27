"""Phase 0 entity resolution test (FEASIBILITY.md item 7): resolve each counterparty named in semis_links.json to one SEC
registrant, or abstain.

    python3 -m linkgraph.annotation.resolve_semis --fetch     # needs SEC_USER_AGENT: SEC's name lists, then registrants' histories
    python3 -m linkgraph.annotation.resolve_semis             # offline: writes labels/resolution_dev.csv to be judged
    python3 -m linkgraph.annotation.resolve_semis --score     # the judged sheet, then its rows resolved again by this code

Candidates are registrants with a ticker today (company_tickers.json) and the corpus's own registrants, and with
--past-registrants also registrants whose saved submission history shows an annual report, each under every name SEC lists
for it, current and former (cik-lookup-data.txt). SEC names are compared without their state of incorporation
("QUALCOMM INC/DE"). A mention resolves only when exactly one candidate went by its name on the filing date, from the
registrant's submission history, or when `ALIASES` names one registrant for it on that date; otherwise it abstains. Holdout
businesses' mentions are left out of the sheet."""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ..sources.sec import transport
from ..store.master import STILL_FILING_WITHIN, registrant_names
from .fetch_semis import ALL_MANIFEST_NAME, MANIFEST_NAME
from .score_relations import LEGAL, words

ROOT = Path(__file__).resolve().parent
NAMES = ROOT / "sec_names"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
LOOKUP_URL = "https://www.sec.gov/Archives/edgar/cik-lookup-data.txt"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
SHEET = ROOT / "labels" / "resolution_dev.csv"
COLUMNS = ("mention", "mentions", "roles", "first_filing", "cik", "registrant", "basis", "candidates", "verdict", "notes")
VERDICTS = {"right", "wrong", "should_abstain", "should_resolve"}
# EDGAR conformed names end in a state of incorporation: "QUALCOMM INC/DE", "LINEAR TECHNOLOGY CORP /CA/". "/ADR" stays: it
# marks a depositary's filer for an ADR facility, which is not the issuer.
STATE_SUFFIX = re.compile(r"\s*/(?!ADR/?\s*$)[A-Z]{2,3}/?\s*$")
ANNUAL_REPORTS = {"10-K", "10-K405", "10-KT", "20-F", "40-F"}


@dataclass(frozen=True)
class Alias:
    """A name that matches no SEC name of its registrant, valid on ISO dates from `valid_from` to `valid_to` inclusive (None is
    open), so a business that changed CIK maps each date to the registrant of that date."""
    name: str
    cik: str
    registrant: str
    valid_from: str | None = None
    valid_to: str | None = None

    def holds_on(self, on: str) -> bool:
        return (self.valid_from is None or self.valid_from <= on) and (self.valid_to is None or on <= self.valid_to)


# Each alias was a should_resolve row of labels/resolution_dev.csv (owner's verdicts, 27 November 2026) with no SEC name of
# its registrant to match. Its CIK is the one the sheet judged right for the firm's fuller name ("sheet:"), else the one
# company_tickers.json lists for its ticker ("ticker:"). No alias comes from the mentions of the holdout or fresh-holdout
# firms. Filer-local short forms ("Applied", "Lam", "ON", "Arrow") are left out.
ALIASES = (
    # sheet: "Taiwan Semiconductor Manufacturing Company Limited"
    Alias("TSMC", "0001046179", "TAIWAN SEMICONDUCTOR MANUFACTURING CO LTD"),
    # sheet: "United Microelectronics Corporation"
    Alias("UMC", "0001033767", "UNITED MICROELECTRONICS CORP"),
    # sheet: "GlobalFoundries", right in 2014, before the registrant's first filing
    Alias("GF", "0001709048", "GLOBALFOUNDRIES Inc."),
    # ticker: ASML
    Alias("ASML", "0000937966", "ASML HOLDING NV"),
    # sheet: "Cisco Systems"
    Alias("Cisco", "0000858877", "CISCO SYSTEMS, INC."),
    # sheet: "HP", right in 2014, when EDGAR named the registrant HEWLETT PACKARD CO
    Alias("HP", "0000047217", "HP INC"),
    # sheet: "Marvell Technology Group". The saved histories date the handover: Marvell Technology, Inc. filed its 8-K12B
    # as successor on 2021-04-20.
    Alias("Marvell", "0001058057", "MARVELL TECHNOLOGY GROUP LTD", valid_to="2021-04-19"),
    Alias("Marvell", "0001835632", "Marvell Technology, Inc.", valid_from="2021-04-20"),
    # ticker: STM
    Alias("ST Microelectronics", "0000932787", "STMicroelectronics N.V."),
    # Avnet's components distribution group; sheet: "Avnet"
    Alias("Avnet Electronics", "0000008858", "AVNET INC"),
    # sheet: "Silicon Motion Technology Corporation"
    Alias("Silicon Motion", "0001329394", "Silicon Motion Technology CORP"),
    # sheet: "SK hynix Inc", right in 2019, before the registrant's first filing
    Alias("Hynix", "0002120882", "SK hynix Inc."),
    # Tower Semiconductor's trade name from 2010 to 2020; ticker: TSEM
    Alias("TowerJazz", "0000928876", "TOWER SEMICONDUCTOR LTD"),
    # ticker: STX; cik-lookup-data.txt also lists SEAGATE TECHNOLOGY PLC under this CIK
    Alias("Seagate", "0001137789", "Seagate Technology Holdings plc"),
    # ticker: ERIC
    Alias("Ericsson", "0000717826", "ERICSSON LM TELEPHONE CO"),
    # ticker: AMZN
    Alias("Amazon", "0001018724", "AMAZON COM INC"),
    # ticker: HON. Before AlliedSignal acquired it and took its name on 1999-12-01 (public record, no history saved),
    # Honeywell was HONEYWELL INC, CIK 48305.
    Alias("Honeywell", "0000773840", "HONEYWELL INTERNATIONAL INC", valid_from="1999-12-01"),
)


def _matchable(key: tuple[str, ...]) -> tuple[str, ...]:
    """A `words` key without "Incorporated" or a dotted legal form ("N.V."), which `words` keeps but SEC names write as INC or
    NV, so "Diodes Incorporated" meets "DIODES INC /DEL/" and "NXP Semiconductors NV" meets "NXP SEMICONDUCTORS N.V."."""
    key = tuple(w for w in key if w != "incorporated")
    dotted_form = len(key) > 2 and all(len(w) == 1 for w in key[-2:]) and "".join(key[-2:]) in LEGAL
    return key[:-2] if dotted_form else key


def registrant_words(name: str) -> tuple[str, ...]:
    """The key a mention or an SEC name is matched under."""
    return _matchable(words(STATE_SUFFIX.sub("", name)))


def _alias_index(aliases: Iterable[Alias]) -> dict[tuple[str, ...], list[Alias]]:
    index: dict[tuple[str, ...], list[Alias]] = defaultdict(list)
    for alias in aliases:
        index[registrant_words(alias.name)].append(alias)
    return dict(index)


def _listed() -> set[str]:
    """Registrants with a ticker today."""
    tickers = json.loads((NAMES / "company_tickers.json").read_text(encoding="utf-8"))
    return {str(row["cik_str"]).zfill(10) for row in tickers.values()}


def _pool() -> set[str]:
    """Today's ticker registrants and the corpus's own."""
    manifest = json.loads((ROOT / MANIFEST_NAME).read_text(encoding="utf-8"))["slots"]
    return _listed() | {e["cik"] for e in manifest.values()}


def _sec_names(keep: Callable[[str, tuple[str, ...]], bool]) -> dict[tuple[str, ...], set[str]]:
    names: dict[tuple[str, ...], set[str]] = defaultdict(set)
    with (NAMES / "cik-lookup-data.txt").open(encoding="latin-1") as handle:
        for line in handle:
            name, _, rest = line.rstrip("\n").rpartition(":")[0].rpartition(":")
            cik, key = rest.zfill(10), registrant_words(name)
            if key and keep(cik, key):
                names[key].add(cik)
    return names


def _filing_span(sub: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """The registrant's first filing date and its last annual report's, from the saved history."""
    filings = sub.get("filings") or {}
    recent = filings.get("recent") or {}
    dates = [*recent.get("filingDate", []), *(f.get("filingFrom", "") for f in filings.get("files", []))]
    annual = [on for form, on in zip(recent.get("form", []), recent.get("filingDate", [])) if form in ANNUAL_REPORTS]
    return min((d for d in dates if d), default=None), max(annual, default=None)


def past_registrants(pool: set[str]) -> set[str]:
    """Registrants outside `pool` whose saved history shows an annual report: firms that have deregistered or since changed
    CIK. Only a reporting company counts, so an investment fund or a person sharing a firm's name never does."""
    out = set()
    for path in sorted((NAMES / "submissions").glob("CIK*.json")):
        cik = path.stem.removeprefix("CIK")
        if cik not in pool and _filing_span(json.loads(path.read_text(encoding="utf-8")))[1]:
            out.add(cik)
    return out


def _candidate_names(past: Iterable[str] = ()) -> dict[tuple[str, ...], set[str]]:
    """Normalised name to the CIKs that have used it, over candidate registrants only: the pool and `past`."""
    corpus = {e["cik"] for e in json.loads((ROOT / MANIFEST_NAME).read_text(encoding="utf-8"))["slots"].values()}
    universe = _pool() | set(past)
    names = _sec_names(lambda cik, _: cik in universe)
    # The parser has not yet met SEC's file. If it misreads the format, every mention would look unresolvable, so the
    # corpus's own registrants, which are certainly in the file, must all be found.
    found = set().union(*names.values()) if names else set()
    missing = sorted(corpus - found)
    if missing:
        raise SystemExit(f"cik-lookup-data.txt was not read as expected: {len(missing)} corpus registrant(s) missing, such as {missing[0]}")
    return names


def mentions() -> dict[tuple[str, ...], dict[str, Any]]:
    links = json.loads((ROOT / "semis_links.json").read_text(encoding="utf-8"))
    out: dict[tuple[str, ...], dict[str, Any]] = {}
    for filing in links.values():
        if filing["holdout"]:
            continue
        # Subsidiaries are the issuer's own entities, which almost never trade; the test is of the firms it deals with.
        for link in (l for l in filing["links"] if l["role"] != "subsidiary"):
            key = words(link["counterparty"])
            if not key:
                continue
            entry = out.setdefault(key, {"variants": Counter(), "roles": set(), "first_filing": link["filing_date"]})
            entry["variants"][link["counterparty"]] += 1
            entry["roles"].add(link["role"])
            entry["first_filing"] = min(entry["first_filing"], link["filing_date"])
    return out


def _submissions(cik: str) -> dict[str, Any] | None:
    path = NAMES / "submissions" / f"CIK{cik}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def name_in_use(cik: str, key: tuple[str, ...], on: str, past: bool = False, listed: bool = False) -> bool | None:
    """Whether the registrant went by this name on the date, None when its history has not been fetched. Each name holds over
    its own dates (`registrant_names`: the current one from the end of the latest former one). Unless the registrant has a
    ticker today (`listed`), which keeps a firm that stopped reporting but still trades (Hitachi), no name holds later than
    `STILL_FILING_WITHIN` after its last annual report: a firm that was acquired is not meant by later mentions. A past
    registrant's names also hold only from its first filing."""
    sub = _submissions(cik)
    if sub is None:
        return None
    first, last_annual = _filing_span(sub)
    if past and (first is None or on < first):
        return False
    if not listed and last_annual and on > (date.fromisoformat(last_annual) + STILL_FILING_WITHIN).isoformat():
        return False
    return any(registrant_words(name) == key and (since is None or since <= on) and (until is None or on <= until)
               for name, since, until, _ in registrant_names(sub.get("name", ""), sub))


def resolve(found: dict[tuple[str, ...], dict[str, Any]], names: dict[tuple[str, ...], set[str]],
            past: set[str] | frozenset[str] = frozenset(), listed: set[str] | frozenset[str] = frozenset(),
            aliases: Iterable[Alias] = ALIASES) -> list[dict[str, Any]]:
    """One sheet row per mention. `past` holds the candidates outside today's tickers and the corpus (`past_registrants`),
    `listed` those with a ticker today (`_listed`)."""
    by_alias = _alias_index(aliases)
    rows = []
    for key, entry in sorted(found.items(), key=lambda kv: -sum(kv[1]["variants"].values())):
        on, match = entry["first_filing"], _matchable(key)
        ciks = sorted(names.get(match, ()))
        dated = {c for c in ciks if name_in_use(c, match, on, c in past, c in listed) is not False}
        aliased = {a.cik for a in by_alias.get(match, ()) if a.holds_on(on)}
        chosen = dated | aliased
        cik, basis = "", "no candidate"
        if len(chosen) == 1:
            cik = next(iter(chosen))
            basis = "unique name" if cik in dated else "alias"
        elif chosen:
            basis = "several candidates"
        elif ciks:
            basis = "name not in use on the filing date"
        sub = _submissions(cik) if cik else None
        registrant = (sub or {}).get("name") or next((a.registrant for a in by_alias.get(match, ()) if a.cik == cik), "")
        rows.append({"mention": entry["variants"].most_common(1)[0][0], "mentions": sum(entry["variants"].values()),
                     "roles": "/".join(sorted(entry["roles"])), "first_filing": entry["first_filing"], "cik": cik,
                     "registrant": registrant, "basis": basis, "candidates": len(set(ciks) | aliased), "verdict": "",
                     "notes": ""})
    return rows


def fetch() -> int:
    (NAMES / "submissions").mkdir(parents=True, exist_ok=True)
    for url, name in ((TICKERS_URL, "company_tickers.json"), (LOOKUP_URL, "cik-lookup-data.txt")):
        (NAMES / name).write_bytes(transport.http_get(url, use_cache=False))
        print(f"saved {name}", flush=True)
    names = _candidate_names()
    keys = {_matchable(key) for key in mentions()}
    matched = {next(iter(ciks)) for key, ciks in names.items() if key in keys and len(ciks) == 1}
    # The corpus registrants' own histories date the names the graph loader matches them under (store/load.py).
    corpus = {entry["cik"] for name in (MANIFEST_NAME, ALL_MANIFEST_NAME) if (ROOT / name).exists()
              for entry in json.loads((ROOT / name).read_text(encoding="utf-8"))["slots"].values()}
    # Registrants outside the pool that have used a mentioned name: their histories say whether they are past registrants
    # and when they went by it.
    pool = _pool()
    outside = set().union(*_sec_names(lambda cik, key: key in keys and cik not in pool).values())
    wanted = sorted(matched | corpus | outside)
    for cik in wanted:
        (NAMES / "submissions" / f"CIK{cik}.json").write_bytes(transport.http_get(SUBMISSIONS_URL.format(cik=cik)))
    print(f"saved the submission histories of {len(matched)} matched, {len(corpus - matched)} other corpus and "
          f"{len(outside - matched - corpus)} outside registrant(s) with a mentioned name")
    return 0


def rescored(rows: Iterable[Mapping[str, str]], resolved: Mapping[str, str]) -> dict[str, list[Mapping[str, str]]]:
    """The judged rows grouped by what resolving them again (`resolved`: mention to CIK, "" to abstain) does to their verdict.
    A verdict holds while the CIK is unchanged; a CIK on a should_abstain row is wrong; a newly resolved CIK on any other
    row waits for the owner's verdict."""
    out: dict[str, list[Mapping[str, str]]] = defaultdict(list)
    for row in rows:
        verdict, old, new = row["verdict"].strip(), row["cik"], resolved[row["mention"]]
        if new == old:
            group = {"right": "right", "wrong": "wrong", "should_abstain": "abstained", "should_resolve": "missed"}[verdict]
        elif not new:
            group = {"right": "missed", "wrong": "abstained"}.get(verdict, "missed")
        elif verdict == "should_abstain":
            group = "wrong"
        else:
            group = "to judge"
        out[group].append(row)
    return dict(out)


def score(with_past: bool = False) -> int:
    with SHEET.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    judged = [r for r in rows if r["verdict"].strip()]
    bad = [r["mention"] for r in judged if r["verdict"].strip() not in VERDICTS]
    if bad:
        print(f"verdicts must be one of {sorted(VERDICTS)}: {bad[:5]}")
        return 1
    resolved = [r for r in judged if r["cik"]]
    right = sum(r["verdict"] == "right" for r in resolved)
    resolvable = [r for r in judged if r["verdict"] in ("right", "should_resolve") or (r["cik"] and r["verdict"] == "wrong")]
    print(f"{len(judged)} of {len(rows)} mentions judged.")
    print(f"precision {right}/{len(resolved)}; coverage of resolvable mentions {right}/{len(resolvable)}; "
          f"abstentions {sum(not r['cik'] for r in judged)}/{len(judged)}")
    if not (NAMES / "cik-lookup-data.txt").exists():
        return 0
    found = {words(r["mention"]): {"variants": Counter({r["mention"]: int(r["mentions"] or 1)}),
                                   "roles": set(r["roles"].split("/")), "first_filing": r["first_filing"]} for r in judged}
    past = past_registrants(_pool()) if with_past else set()
    again = {r["mention"]: r for r in resolve(found, _candidate_names(past), past, _listed())}
    groups = rescored(judged, {mention: r["cik"] for mention, r in again.items()})
    count = Counter({group: len(members) for group, members in groups.items()})
    right, wrong, pending = count["right"], count["wrong"], count["to judge"]
    print(f"\nResolved again by this code{' with past registrants' if with_past else ''}: {right} right, {wrong} wrong, "
          f"{pending} to judge, {count['missed']} that should resolve and do not, {count['abstained']} abstained.")
    print(f"coverage {right}/{len(resolvable)} confirmed, {right + pending}/{len(resolvable)} if every row to judge is right; "
          f"precision {right}/{right + wrong} confirmed")
    for row in groups.get("to judge", []):
        new = again[row["mention"]]
        print(f"  to judge: {row['mention']!r} ({row['first_filing']}, was {row['verdict']}) -> {new['cik']} "
              f"{new['registrant']} [{new['basis']}]")
    for row in groups.get("wrong", []):
        if row["verdict"] == "should_abstain":
            print(f"  against should_abstain: {row['mention']!r} ({row['first_filing']}) -> {again[row['mention']]['cik']}")
    for row in groups.get("missed", []):
        if row["verdict"] == "right":
            print(f"  no longer resolved: {row['mention']!r} ({row['first_filing']}), was {row['cik']} "
                  f"[{again[row['mention']]['basis']}]")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fetch", action="store_true")
    mode.add_argument("--score", action="store_true")
    # Off by default: on the judged sheet, the past registrants whose histories are saved resolve only rows the owner judged
    # should_abstain.
    parser.add_argument("--past-registrants", action="store_true",
                        help="also match registrants outside today's tickers and the corpus whose saved history shows "
                             "an annual report")
    args = parser.parse_args(argv)
    if args.fetch:
        return fetch()
    if args.score:
        return score(args.past_registrants)
    if not (NAMES / "cik-lookup-data.txt").exists():
        raise SystemExit("Run with --fetch first: SEC's name lists are not saved yet.")
    if SHEET.exists():
        raise SystemExit(f"{SHEET} exists and may hold verdicts; move it away to write it again")
    past = past_registrants(_pool()) if args.past_registrants else set()
    rows = resolve(mentions(), _candidate_names(past), past, _listed())
    with SHEET.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} mentions: {Counter(r['basis'] for r in rows)}. Judge them in {SHEET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
