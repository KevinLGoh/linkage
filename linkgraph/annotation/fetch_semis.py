"""Phase 0 semiconductor corpus: survey the candidate anchors on EDGAR, then fetch their 10-Ks and EX-21s.

    python3 -m linkgraph.annotation.fetch_semis --survey     # each anchor's 10-K history; writes semis_survey.json
    python3 -m linkgraph.annotation.fetch_semis              # fetch or resume; pins in semis_manifest.json
    python3 -m linkgraph.annotation.fetch_semis --verify     # re-hash local bytes, no network

Filings go to annotation/filings/semis/, apart from the development split that tests/output_baseline.py reads. Pins work as
in fetch_corpus: a pinned document never moves, and different content on a later fetch is an error. Output names filings
and sizes only."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.errors import LinkgraphError
from ..sources.sec import filings as index
from .fetch_corpus import HTML_NAME, SAFE_NAME, _fetch_documents, _listed_documents, _write_atomically

MANIFEST_NAME = "semis_manifest.json"
SURVEY_NAME = "semis_survey.json"
SPLIT = "semis"
EXHIBIT_21 = re.compile(r"EX-21(\.|$)", re.IGNORECASE)
TEXT_NAME = re.compile(r".*\.txt", re.IGNORECASE)
# Spread over the study period. A firm with no 10-K filed in a target year takes the nearest one within YEAR_SLACK, and
# a firm that stopped filing also takes its last 10-K, so exits are in the corpus.
TARGET_YEARS = (2014, 2019, 2024)
YEAR_SLACK = 1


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


def _entity(anchor: Anchor) -> dict[str, str]:
    if anchor.identifier.isdigit():
        return index.resolve_entity(cik=anchor.identifier)
    return index.resolve_entity(ticker=anchor.identifier)


def _ten_ks(cik: str) -> list[dict[str, Any]]:
    return [f for f in index.list_filings(cik, forms=["10-K"], limit=0) if not f["is_amendment"]]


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


def survey(root: Path) -> int:
    rows, failed = [], 0
    for anchor in ANCHORS:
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
    _write_atomically(root / SURVEY_NAME, (json.dumps(rows, indent=1) + "\n").encode())
    print(f"\n{len(rows) - failed} of {len(rows)} anchors surveyed. Survey: {root / SURVEY_NAME}")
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


def _exhibit_21(cik: str, accession: str) -> list[dict[str, str]]:
    return [d for d in _listed_documents(cik, accession)
            if EXHIBIT_21.match(d["type"]) and (HTML_NAME.fullmatch(d["name"]) or TEXT_NAME.fullmatch(d["name"]))]


def _entries(anchor: Anchor) -> list[dict[str, Any]]:
    entity = _entity(anchor)
    out = []
    for filing in choose_filings(_ten_ks(entity["cik"])):
        documents = [{"name": filing["primary_document"], "type": filing["form"]}, *_exhibit_21(entity["cik"], filing["accession"])]
        out.append({
            "slot": f"{anchor.key}_{filing['filing_date'][:4]}", "anchor": anchor.key, "role": anchor.role, "split": SPLIT,
            "identifier": anchor.identifier, "cik": entity["cik"], "company": entity["company_name"],
            "accession": filing["accession"], "form": filing["form"], "filing_date": filing["filing_date"],
            "report_date": filing["report_date"], "acceptance_datetime": filing.get("acceptance_datetime"),
            "is_inline_xbrl": filing["is_inline_xbrl"], "documents": documents,
        })
    return out


def _load_manifest(root: Path) -> dict[str, Any]:
    path = root / MANIFEST_NAME
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"schema": 1, "slots": {}}


def _save_manifest(root: Path, manifest: dict[str, Any]) -> None:
    _write_atomically(root / MANIFEST_NAME, (json.dumps(manifest, indent=1, sort_keys=True) + "\n").encode())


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


def verify(root: Path) -> int:
    from ..sources.sec.delivery import content_sha256
    manifest = _load_manifest(root)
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--survey", action="store_true", help="list each anchor's 10-K history; fetches no documents")
    mode.add_argument("--verify", action="store_true", help="re-hash local bytes against the manifest; no network")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args(argv)
    if args.survey:
        return survey(args.root)
    return verify(args.root) if args.verify else fetch(args.root)


if __name__ == "__main__":
    sys.exit(main())
