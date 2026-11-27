"""Phase 0 entity resolution test (FEASIBILITY.md item 7): resolve each counterparty named in semis_links.json to one SEC
registrant, or abstain.

    python3 -m linkgraph.annotation.resolve_semis --fetch     # needs SEC_USER_AGENT: SEC's name lists, then matched and corpus registrants
    python3 -m linkgraph.annotation.resolve_semis             # offline: writes labels/resolution_dev.csv to be judged
    python3 -m linkgraph.annotation.resolve_semis --score     # precision and abstention from the judged sheet

Candidates are registrants with a ticker today (company_tickers.json) and the corpus's own registrants, each under every name
SEC lists for it, current and former (cik-lookup-data.txt). A mention resolves only when its normalised name matches the
names of exactly one candidate; otherwise it abstains. A match on a former name counts only if that name was in use on the
filing date, from the registrant's submission history. Holdout businesses' mentions are left out of the sheet."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from ..sources.sec import transport
from .fetch_semis import ALL_MANIFEST_NAME, MANIFEST_NAME
from .score_relations import words

ROOT = Path(__file__).resolve().parent
NAMES = ROOT / "sec_names"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
LOOKUP_URL = "https://www.sec.gov/Archives/edgar/cik-lookup-data.txt"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
SHEET = ROOT / "labels" / "resolution_dev.csv"
COLUMNS = ("mention", "mentions", "roles", "first_filing", "cik", "registrant", "basis", "candidates", "verdict", "notes")
VERDICTS = {"right", "wrong", "should_abstain", "should_resolve"}


def _candidate_names() -> dict[tuple[str, ...], set[str]]:
    """Normalised name to the CIKs that have used it, over candidate registrants only."""
    tickers = json.loads((NAMES / "company_tickers.json").read_text(encoding="utf-8"))
    manifest = json.loads((ROOT / MANIFEST_NAME).read_text(encoding="utf-8"))["slots"]
    universe = {str(row["cik_str"]).zfill(10) for row in tickers.values()} | {e["cik"] for e in manifest.values()}
    names: dict[tuple[str, ...], set[str]] = defaultdict(set)
    with (NAMES / "cik-lookup-data.txt").open(encoding="latin-1") as handle:
        for line in handle:
            name, _, rest = line.rstrip("\n").rpartition(":")[0].rpartition(":")
            cik = rest.zfill(10)
            if cik in universe and words(name):
                names[words(name)].add(cik)
    # The parser has not yet met SEC's file. If it misreads the format, every mention would look unresolvable, so the
    # corpus's own registrants, which are certainly in the file, must all be found.
    found = set().union(*names.values()) if names else set()
    missing = sorted({e["cik"] for e in manifest.values()} - found)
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


def name_in_use(cik: str, key: tuple[str, ...], on: str) -> bool | None:
    """Whether the registrant used this name on the date: True for its current name or a former name covering the date, None
    when its history has not been fetched."""
    sub = _submissions(cik)
    if sub is None:
        return None
    if words(sub.get("name", "")) == key:
        return True
    for former in sub.get("formerNames", []):
        if words(former.get("name", "")) == key and former.get("from", "")[:10] <= on <= (former.get("to") or "9999")[:10]:
            return True
    return False


def resolve(found: dict[tuple[str, ...], dict[str, Any]], names: dict[tuple[str, ...], set[str]]) -> list[dict[str, Any]]:
    rows = []
    for key, entry in sorted(found.items(), key=lambda kv: -sum(kv[1]["variants"].values())):
        ciks = sorted(names.get(key, ()))
        cik, basis = "", "no candidate"
        if len(ciks) == 1:
            in_use = name_in_use(ciks[0], key, entry["first_filing"])
            cik, basis = (ciks[0], "unique name") if in_use is not False else ("", "name not in use on the filing date")
        elif ciks:
            basis = "several candidates"
        sub = _submissions(cik) if cik else None
        rows.append({"mention": entry["variants"].most_common(1)[0][0], "mentions": sum(entry["variants"].values()),
                     "roles": "/".join(sorted(entry["roles"])), "first_filing": entry["first_filing"], "cik": cik,
                     "registrant": (sub or {}).get("name", ""), "basis": basis, "candidates": len(ciks), "verdict": "", "notes": ""})
    return rows


def fetch() -> int:
    (NAMES / "submissions").mkdir(parents=True, exist_ok=True)
    for url, name in ((TICKERS_URL, "company_tickers.json"), (LOOKUP_URL, "cik-lookup-data.txt")):
        (NAMES / name).write_bytes(transport.http_get(url, use_cache=False))
        print(f"saved {name}", flush=True)
    names = _candidate_names()
    found = mentions()
    matched = {next(iter(ciks)) for key, ciks in names.items() if key in found and len(ciks) == 1}
    # The corpus registrants' own histories date the names the graph loader matches them under (store/load.py).
    corpus = {entry["cik"] for name in (MANIFEST_NAME, ALL_MANIFEST_NAME) if (ROOT / name).exists()
              for entry in json.loads((ROOT / name).read_text(encoding="utf-8"))["slots"].values()}
    wanted = sorted(matched | corpus)
    for cik in wanted:
        (NAMES / "submissions" / f"CIK{cik}.json").write_bytes(transport.http_get(SUBMISSIONS_URL.format(cik=cik)))
    print(f"saved the submission histories of {len(matched)} matched and {len(corpus - matched)} other corpus registrant(s)")
    return 0


def score() -> int:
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
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fetch", action="store_true")
    mode.add_argument("--score", action="store_true")
    args = parser.parse_args(argv)
    if args.fetch:
        return fetch()
    if args.score:
        return score()
    if not (NAMES / "cik-lookup-data.txt").exists():
        raise SystemExit("Run with --fetch first: SEC's name lists are not saved yet.")
    if SHEET.exists():
        raise SystemExit(f"{SHEET} exists and may hold verdicts; move it away to write it again")
    rows = resolve(mentions(), _candidate_names())
    with SHEET.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} mentions: {Counter(r['basis'] for r in rows)}. Judge them in {SHEET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
