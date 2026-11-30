"""Phase 0 semiconductor corpus: survey the candidate anchors on EDGAR, then fetch their 10-Ks and EX-21s.

    python3 -m linkgraph.annotation.fetch_semis --survey     # each anchor's 10-K history; writes semis_survey.json
    python3 -m linkgraph.annotation.fetch_semis              # fetch or resume; pins in semis_manifest.json
    python3 -m linkgraph.annotation.fetch_semis --verify     # re-hash local bytes, no network
    python3 -m linkgraph.annotation.fetch_semis --all-years [--set prototype]   # every 10-K from 2009 to this year; semis_all_manifest.json
    python3 -m linkgraph.annotation.fetch_semis --verify --all-years
    python3 -m linkgraph.annotation.fetch_semis --survey --set prototype       # writes semis_prototype_survey.json

Filings go to annotation/filings/semis/, apart from the development split that tests/output_baseline.py reads. Pins work as
in fetch_corpus: a pinned document never moves, and different content on a later fetch is an error. The all-years manifest
takes a filing already pinned in semis_manifest.json with its slot and pins, so its bytes are read from disk, not fetched
again; semis_manifest.json itself is only written by the default mode. Output names filings and sizes only."""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from ..core.errors import LinkgraphError
from ..sources.sec import filings as index
from .fetch_corpus import HTML_NAME, SAFE_NAME, _fetch_documents, _listed_documents, _write_atomically

MANIFEST_NAME = "semis_manifest.json"
ALL_MANIFEST_NAME = "semis_all_manifest.json"
SURVEY_NAME = "semis_survey.json"
PROTOTYPE_SURVEY_NAME = "semis_prototype_survey.json"
SPLIT = "semis"
EXHIBIT_21 = re.compile(r"EX-21(\.|$)", re.IGNORECASE)
TEXT_NAME = re.compile(r".*\.txt", re.IGNORECASE)
# Spread over the study period. A firm with no 10-K filed in a target year takes the nearest one within YEAR_SLACK, and
# a firm that stopped filing also takes its last 10-K, so exits are in the corpus.
TARGET_YEARS = (2014, 2019, 2024)
YEAR_SLACK = 1
STUDY_START = 2009


def all_years(today: date | None = None) -> tuple[int, int]:
    """The calendar years, inclusive, whose original 10-Ks and 10-KTs the all-years mode fetches: the study start to the
    current year, so a new filing joins the next fetch. The manifest pins what a run fetched."""
    return STUDY_START, (today or date.today()).year


@dataclass(frozen=True)
class Anchor:
    key: str
    role: str
    identifier: str             # today's ticker, or a CIK as digits for a firm that no longer files
    expected_name: str          # checked against EDGAR's name, so a wrong CIK or reused ticker is caught


ANCHORS = (
    Anchor("nvidia", "designer", "NVDA", "NVIDIA"),
    Anchor("amd", "designer", "AMD", "ADVANCED MICRO DEVICES"),
    Anchor("qualcomm", "designer", "QCOM", "QUALCOMM"),
    Anchor("broadcom", "designer", "AVGO", "Broadcom"),
    Anchor("marvell", "designer", "MRVL", "Marvell"),
    Anchor("cirrus", "designer", "CRUS", "CIRRUS LOGIC"),
    Anchor("skyworks", "designer", "SWKS", "SKYWORKS"),
    # By CIK: QRVO is no longer in SEC's ticker file.
    Anchor("qorvo", "designer", "1604778", "Qorvo"),
    Anchor("intel", "manufacturer", "INTC", "INTEL"),
    Anchor("micron", "manufacturer", "MU", "MICRON"),
    Anchor("texas_instruments", "manufacturer", "TXN", "TEXAS INSTRUMENTS"),
    Anchor("microchip", "manufacturer", "MCHP", "MICROCHIP"),
    Anchor("applied_materials", "equipment", "AMAT", "APPLIED MATERIALS"),
    Anchor("lam", "equipment", "LRCX", "LAM RESEARCH"),
    Anchor("kla", "equipment", "KLAC", "KLA"),
    Anchor("ichor", "equipment", "ICHR", "Ichor"),
    Anchor("ultra_clean", "equipment", "UCTT", "Ultra Clean"),
    Anchor("amkor", "assembly_test", "AMKR", "AMKOR"),
    Anchor("xilinx", "acquired", "743988", "XILINX"),
    Anchor("maxim", "acquired", "743316", "MAXIM"),
    Anchor("cypress", "acquired", "791915", "CYPRESS"),
    Anchor("linear", "acquired", "791907", "LINEAR TECHNOLOGY"),
    Anchor("broadcom_corp", "acquired", "1054374", "BROADCOM CORP"),
    # Earlier registrants of today's Broadcom and Marvell, whose 10-Ks start only in 2018 and 2022. Each reorganisation
    # gave the business a new CIK, so its history before then is filed under these.
    Anchor("avago", "predecessor", "1441634", "Avago"),
    # EDGAR gives today's name, Broadcom Pte. Ltd., not the Broadcom Limited that filed these 10-Ks.
    Anchor("broadcom_ltd", "predecessor", "1649338", "Broadcom Pte"),
    Anchor("marvell_group", "predecessor", "1058057", "MARVELL TECHNOLOGY GROUP"),
)

# The 50-company prototype (PLAN.md, Data and universe): with ANCHORS, about 50 businesses. Kept apart from ANCHORS, whose
# business list fixes the relations holdout. None of these identifiers has been checked against EDGAR yet: the CIKs of
# acquired firms are from memory, and a ticker may now belong to a newer registrant with a short history. Run
# `--survey --set prototype` and read name_matches and first_year before fetching. Chosen for firms that tend to name
# customers or suppliers.
PROTOTYPE_ANCHORS = (
    Anchor("lattice", "designer", "LSCC", "LATTICE SEMICONDUCTOR"),
    Anchor("silicon_labs", "designer", "SLAB", "SILICON LABORATORIES"),
    Anchor("synaptics", "designer", "SYNA", "SYNAPTICS"),
    Anchor("rambus", "designer", "RMBS", "RAMBUS"),
    Anchor("maxlinear", "designer", "MXL", "MAXLINEAR"),
    Anchor("semtech", "designer", "SMTC", "SEMTECH"),
    Anchor("monolithic_power", "designer", "MPWR", "MONOLITHIC POWER"),
    Anchor("macom", "designer", "MTSI", "MACOM"),
    Anchor("analog_devices", "manufacturer", "ADI", "ANALOG DEVICES"),
    Anchor("onsemi", "manufacturer", "ON", "ON SEMICONDUCTOR"),
    Anchor("diodes", "manufacturer", "DIOD", "DIODES"),
    # By CIK: Cree renamed itself Wolfspeed in 2021 and was restructured in 2025.
    Anchor("wolfspeed", "manufacturer", "895419", "Wolfspeed"),
    Anchor("entegris", "materials", "ENTG", "ENTEGRIS"),
    Anchor("photronics", "materials", "PLAB", "PHOTRONICS"),
    Anchor("teradyne", "equipment", "TER", "TERADYNE"),
    Anchor("mks", "equipment", "MKSI", "MKS"),
    Anchor("onto", "equipment", "ONTO", "Onto Innovation"),
    Anchor("formfactor", "equipment", "FORM", "FORMFACTOR"),
    Anchor("axcelis", "equipment", "ACLS", "AXCELIS"),
    Anchor("western_digital", "memory_storage", "WDC", "WESTERN DIGITAL"),
    # By CIK: SNDK now belongs to the Sandisk spun out of Western Digital in 2025, a different registrant.
    Anchor("sandisk", "acquired", "1000180", "SANDISK"),
    Anchor("altera", "acquired", "768251", "ALTERA"),
    Anchor("atmel", "acquired", "872448", "ATMEL"),
    Anchor("fairchild", "acquired", "1036960", "FAIRCHILD SEMICONDUCTOR"),
    Anchor("microsemi", "acquired", "310568", "MICROSEMI"),
    # EDGAR gives today's name: Renesas bought Integrated Device Technology in 2019 and renamed the registrant.
    Anchor("idt", "acquired", "703361", "Renesas Electronics America"),
    Anchor("cavium", "acquired", "1175609", "CAVIUM"),
)
ANCHOR_SETS = {"core": ANCHORS, "prototype": PROTOTYPE_ANCHORS}
SURVEY_NAMES = {"core": SURVEY_NAME, "prototype": PROTOTYPE_SURVEY_NAME}


def _entity(anchor: Anchor) -> dict[str, str]:
    if anchor.identifier.isdigit():
        return index.resolve_entity(cik=anchor.identifier)
    return index.resolve_entity(ticker=anchor.identifier)


def _ten_ks(cik: str, transition: bool = False) -> list[dict[str, Any]]:
    """Original 10-Ks, and with `transition` also 10-KT reports, which cover the short year a fiscal-year change leaves."""
    forms = ["10-K", "10-KT"] if transition else ["10-K"]
    return [f for f in index.list_filings(cik, forms=forms, limit=0) if not f["is_amendment"]]


def survey_anchor(anchor: Anchor) -> dict[str, Any]:
    entity = _entity(anchor)
    ten_ks = _ten_ks(entity["cik"])
    other = {f["form"] for f in index.list_filings(entity["cik"], forms=["20-F", "40-F"], limit=0)}
    years = sorted({int(f["filing_date"][:4]) for f in ten_ks})
    return {
        "key": anchor.key, "role": anchor.role, "identifier": anchor.identifier, "cik": entity["cik"],
        "edgar_name": entity["company_name"],
        "name_matches": anchor.expected_name.lower() in entity["company_name"].lower(),
        "ten_k_count": len(ten_ks), "first_year": years[0] if years else None, "last_year": years[-1] if years else None,
        "html_ten_ks": sum(1 for f in ten_ks if HTML_NAME.fullmatch(f["primary_document"])),
        "foreign_forms": sorted(other),
    }


def survey(root: Path, anchors: tuple[Anchor, ...] = ANCHORS, name: str = SURVEY_NAME) -> int:
    rows, failed = [], 0
    for anchor in anchors:
        try:
            row = survey_anchor(anchor)
        except LinkgraphError as exc:
            failed += 1
            row = {"key": anchor.key, "role": anchor.role, "identifier": anchor.identifier, "error": str(exc)}
            print(f"FAILED  {anchor.key:18} {exc}", flush=True)
        else:
            flag = "" if row["name_matches"] else "  NAME MISMATCH"
            print(f"ok      {anchor.key:18} {row['cik']} {row['ten_k_count']:3} 10-Ks "
                  f"{row['first_year']}-{row['last_year']} {row['edgar_name']}{flag}", flush=True)
        rows.append(row)
    _write_atomically(root / name, (json.dumps(rows, indent=1) + "\n").encode())
    print(f"\n{len(rows) - failed} of {len(rows)} anchors surveyed. Survey: {root / name}")
    return 1 if failed else 0


def choose_filings(ten_ks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One HTML 10-K per target year (nearest within the slack, earlier year on a tie), plus the last if it is older than
    the newest target year."""
    usable = [f for f in ten_ks if HTML_NAME.fullmatch(f["primary_document"])]
    by_year: dict[int, dict[str, Any]] = {}
    for filing in sorted(usable, key=lambda f: f["filing_date"]):
        by_year.setdefault(int(filing["filing_date"][:4]), filing)
    chosen: dict[str, dict[str, Any]] = {}
    for target in TARGET_YEARS:
        for year in sorted(range(target - YEAR_SLACK, target + YEAR_SLACK + 1), key=lambda y: (abs(y - target), y)):
            if year in by_year:
                chosen[by_year[year]["accession"]] = by_year[year]
                break
    if usable:
        last = max(usable, key=lambda f: f["filing_date"])
        if int(last["filing_date"][:4]) < TARGET_YEARS[-1] - YEAR_SLACK:
            chosen[last["accession"]] = last
    return sorted(chosen.values(), key=lambda f: f["filing_date"])


def select_all_years(ten_ks: list[dict[str, Any]], years: tuple[int, int] | None = None) -> list[dict[str, Any]]:
    """Every original 10-K with an HTML primary document filed in the years (by default all_years()), oldest first."""
    years = years or all_years()
    return sorted((f for f in ten_ks if not f.get("is_amendment") and HTML_NAME.fullmatch(f["primary_document"])
                   and years[0] <= int(f["filing_date"][:4]) <= years[1]),
                  key=lambda f: (f["filing_date"], f["accession"]))


def assign_slots(key: str, filings: list[dict[str, Any]], pinned: dict[str, str]) -> dict[str, str]:
    """Accession to slot. A pinned accession keeps its slot; the rest take `<key>_<filing year>`, and a second 10-K filed in
    the same calendar year (a fiscal-year change, or a late filing) takes `<key>_<year>b`, then `c`, in filing order."""
    if len(set(pinned.values())) != len(pinned):
        raise LinkgraphError(f"{key}: two pinned filings share a slot")
    out = {f["accession"]: pinned[f["accession"]] for f in filings if f["accession"] in pinned}
    taken = set(pinned.values())
    for filing in filings:
        if filing["accession"] in out:
            continue
        base = f"{key}_{filing['filing_date'][:4]}"
        slot = next(base + suffix for suffix in ("", *"bcdefghij") if base + suffix not in taken)
        out[filing["accession"]] = slot
        taken.add(slot)
    return out


def _exhibit_21(cik: str, accession: str) -> list[dict[str, str]]:
    return [d for d in _listed_documents(cik, accession)
            if EXHIBIT_21.match(d["type"]) and (HTML_NAME.fullmatch(d["name"]) or TEXT_NAME.fullmatch(d["name"]))]


def _entry(anchor: Anchor, entity: dict[str, str], filing: dict[str, Any], slot: str) -> dict[str, Any]:
    documents = [{"name": filing["primary_document"], "type": filing["form"]}, *_exhibit_21(entity["cik"], filing["accession"])]
    return {
        "slot": slot, "anchor": anchor.key, "role": anchor.role, "split": SPLIT,
        "identifier": anchor.identifier, "cik": entity["cik"], "company": entity["company_name"],
        "accession": filing["accession"], "form": filing["form"], "filing_date": filing["filing_date"],
        "report_date": filing["report_date"], "acceptance_datetime": filing.get("acceptance_datetime"),
        "is_inline_xbrl": filing["is_inline_xbrl"], "documents": documents,
    }


def _entries(anchor: Anchor) -> list[dict[str, Any]]:
    entity = _entity(anchor)
    return [_entry(anchor, entity, filing, f"{anchor.key}_{filing['filing_date'][:4]}")
            for filing in choose_filings(_ten_ks(entity["cik"]))]


def _load_manifest(root: Path, name: str = MANIFEST_NAME) -> dict[str, Any]:
    path = root / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"schema": 1, "slots": {}}


def _save_manifest(root: Path, manifest: dict[str, Any], name: str = MANIFEST_NAME) -> None:
    _write_atomically(root / name, (json.dumps(manifest, indent=1, sort_keys=True) + "\n").encode())


def _fetch_entry(root: Path, entry: dict[str, Any]) -> bool:
    if not all(SAFE_NAME.fullmatch(d["name"]) for d in entry["documents"]):
        raise LinkgraphError(f"Unsafe document name in {entry['slot']}")
    try:
        _fetch_documents(root, entry)
    except LinkgraphError as exc:
        entry["status"] = "failed"
        entry["reason"] = str(exc)
        print(f"FAILED  {entry['slot']:24} {exc}", flush=True)
        return False
    entry["status"] = "ok"
    entry.pop("reason", None)
    size = sum(d["size"] for d in entry["documents"])
    print(f"ok      {entry['slot']:24} {entry['filing_date']} {len(entry['documents'])} doc(s) {size / 1e6:6.1f} MB", flush=True)
    return True


def fetch(root: Path) -> int:
    manifest = _load_manifest(root)
    failed = total = 0
    for anchor in ANCHORS:
        pinned = [e for e in manifest["slots"].values() if e.get("anchor") == anchor.key and e.get("status") == "ok"]
        try:
            entries = pinned or _entries(anchor)
        except LinkgraphError as exc:
            failed += 1
            print(f"FAILED  {anchor.key:18} {exc}", flush=True)
            continue
        for entry in entries:
            total += 1
            if not all(SAFE_NAME.fullmatch(d["name"]) for d in entry["documents"]):
                raise LinkgraphError(f"Unsafe document name in {entry['slot']}")
            try:
                _fetch_documents(root, entry)
                entry["status"] = "ok"
                size = sum(d["size"] for d in entry["documents"])
                print(f"ok      {entry['slot']:24} {entry['filing_date']} {len(entry['documents'])} doc(s) "
                      f"{size / 1e6:6.1f} MB", flush=True)
            except LinkgraphError as exc:
                failed += 1
                entry["status"] = "failed"
                entry["reason"] = str(exc)
                print(f"FAILED  {entry['slot']:24} {exc}", flush=True)
            manifest["slots"][entry["slot"]] = entry
            _save_manifest(root, manifest)
    print(f"\n{total - failed} of {total} filings ok. Manifest: {root / MANIFEST_NAME}")
    return 1 if failed else 0


def fetch_all_years(root: Path, anchors: tuple[Anchor, ...] = ANCHORS) -> int:
    """Every 10-K and 10-KT of all_years() for each anchor, pinned in ALL_MANIFEST_NAME. Each run lists the anchor's filings again, so a
    filing that failed, or one filed since, is picked up; a filing pinned in either manifest keeps its slot and its pins."""
    sampled = {e["accession"]: e for e in _load_manifest(root)["slots"].values() if e.get("status") == "ok"}
    manifest = _load_manifest(root, ALL_MANIFEST_NAME)
    failed = total = 0
    for anchor in anchors:
        try:
            entity = _entity(anchor)
            if anchor.expected_name.lower() not in entity["company_name"].lower():
                raise LinkgraphError(f"EDGAR name {entity['company_name']!r} does not contain {anchor.expected_name!r}")
            filings = select_all_years(_ten_ks(entity["cik"], transition=True))
        except LinkgraphError as exc:
            failed += 1
            print(f"FAILED  {anchor.key:18} {exc}", flush=True)
            continue
        known = {e["accession"]: e for e in manifest["slots"].values() if e.get("anchor") == anchor.key}
        reused = {a: e for a, e in sampled.items() if e.get("anchor") == anchor.key}
        pinned = {a: e["slot"] for a, e in reused.items()} | {a: e["slot"] for a, e in known.items()}
        if any(reused[a]["slot"] != known[a]["slot"] for a in reused.keys() & known.keys()):
            raise LinkgraphError(f"{anchor.key}: a filing has different slots in {MANIFEST_NAME} and {ALL_MANIFEST_NAME}")
        slots = assign_slots(anchor.key, filings, pinned)
        for filing in filings:
            accession = filing["accession"]
            total += 1
            try:
                if accession in known and known[accession].get("status") == "ok":
                    entry = known[accession]
                elif accession in reused:
                    entry = copy.deepcopy(reused[accession])
                else:
                    entry = _entry(anchor, entity, filing, slots[accession])
            except LinkgraphError as exc:
                failed += 1
                print(f"FAILED  {slots[accession]:24} {exc}", flush=True)
                continue
            failed += not _fetch_entry(root, entry)
            manifest["slots"][entry["slot"]] = entry
            _save_manifest(root, manifest, ALL_MANIFEST_NAME)
    print(f"\n{total - failed} of {total} filings ok. Manifest: {root / ALL_MANIFEST_NAME}")
    return 1 if failed else 0


def verify(root: Path, name: str = MANIFEST_NAME) -> int:
    from ..sources.sec.delivery import content_sha256
    manifest = _load_manifest(root, name)
    bad = checked = 0
    for entry in manifest["slots"].values():
        for document in entry.get("documents", []):
            checked += 1
            path = root / document.get("path", "")
            if entry.get("status") != "ok" or not path.is_file() or content_sha256(path.read_bytes()) != document["content_sha256"]:
                print(f"PROBLEM {entry['slot']} {document['name']}")
                bad += 1
    print(f"{checked} document(s) checked, {bad} problem(s).")
    return 1 if bad or not checked else 0


@contextmanager
def exclusive(root: Path, name: str):
    """Hold a lock while a fetch writes the named manifest. Two fetches at once would write the same temporary files and
    overwrite each other's manifest saves, so a second one is refused."""
    lock = root / f".{name}.lock"
    try:
        handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise SystemExit(f"Another fetch is writing {name} ({lock} exists). Wait for it to finish. If none is running, "
                         "delete that file and run again.") from None
    try:
        os.write(handle, f"{os.getpid()}\n".encode())
        os.close(handle)
        yield
    finally:
        lock.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--survey", action="store_true", help="list each anchor's 10-K history; fetches no documents")
    mode.add_argument("--verify", action="store_true", help="re-hash local bytes against the manifest; no network")
    parser.add_argument("--all-years", action="store_true",
                        help=f"every 10-K filed from {STUDY_START} to this year, in {ALL_MANIFEST_NAME}; with --verify, check that manifest")
    parser.add_argument("--set", choices=sorted(ANCHOR_SETS), default="core",
                        help="anchor set for --survey and --all-years; prototype is unverified until surveyed")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args(argv)
    if args.survey:
        if args.set == "prototype":
            print("The prototype anchors are unverified: check name_matches and first_year before fetching.\n", flush=True)
        return survey(args.root, ANCHOR_SETS[args.set], SURVEY_NAMES[args.set])
    if args.verify:
        return verify(args.root, ALL_MANIFEST_NAME if args.all_years else MANIFEST_NAME)
    if args.all_years:
        with exclusive(args.root, ALL_MANIFEST_NAME):
            return fetch_all_years(args.root, ANCHOR_SETS[args.set])
    if args.set != "core":
        parser.error(f"{MANIFEST_NAME} holds the core set only; use --all-years for --set {args.set}")
    with exclusive(args.root, MANIFEST_NAME):
        return fetch(args.root)


if __name__ == "__main__":
    sys.exit(main())
