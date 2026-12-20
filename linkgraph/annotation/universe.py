"""A candidate universe grown from one SIC code and the seed's own filings (audit B5), written for the owner to review.

    python3 -m linkgraph.annotation.universe --links semis_all_links.json [--sic CODE] [--submissions DIR] [--out FILE]

It is not the corpus: fetch_semis.ANCHORS and PROTOTYPE_ANCHORS stay the frozen record of the registrants fetched, and
nothing here is fetched or read by the default pipeline.

The seed is every registrant whose saved SEC submission history gives `SEED_SIC`. SEC's name files (company_tickers.json,
cik-lookup-data.txt) carry no SIC, so only a registrant with a saved history can enter the seed; a past registrant enters
through its saved history, so an acquired firm is not lost. The seed's filings then add every registrant they name as a
customer or supplier whose name resolves to exactly one CIK by resolve_semis's rules (B3), so equipment, materials and
storage firms come in because semiconductor filers name them, not because a list does. A SIC is SEC's code for the
registrant today: SEC keeps no history of it.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ..core.files import write_atomically
from ..reference.names import words
from .successions import SUBMISSIONS, read_histories

ROOT = Path(__file__).resolve().parent
UNIVERSE = ROOT / "semis_universe_candidates.json"

SEED_SIC = "3674"
"""Semiconductors and related devices. The seed's one code is a research decision, PLAN.md's semiconductor supply chain,
not data: every other member enters because the seed's filings name it. --sic seeds from another code."""
SIC = re.compile(r"\d{4}")

NAMED_ROLES = frozenset({"customer", "supplier"})

Resolver = Callable[[tuple[str, ...], Mapping[str, Any]], tuple[str, str]]


def seed(histories: Iterable[Mapping[str, Any]], sic: str = SEED_SIC) -> dict[str, Mapping[str, Any]]:
    """10-digit CIK to saved history, for each registrant SEC files under `sic`."""
    return {str(h["cik"]).zfill(10): h for h in histories if str(h.get("sic") or "") == sic}


def named_by(links: Mapping[str, Any], issuers: set[str]) -> dict[tuple[str, ...], dict[str, Any]]:
    """Each counterparty that an issuer in `issuers` names as a customer or supplier, keyed by its normalised name, in the
    shape resolve_semis.resolve reads, with the issuers that name it."""
    out: dict[tuple[str, ...], dict[str, Any]] = {}
    for filing in links.values():
        for link in filing.get("links", []):
            if link["role"] not in NAMED_ROLES or link.get("issuer_cik") not in issuers:
                continue
            key = words(link["counterparty"])
            if not key:
                continue
            entry = out.setdefault(key, {"variants": Counter(), "roles": set(), "first_filing": link["filing_date"],
                                         "named_by": set()})
            entry["variants"][link["counterparty"]] += 1
            entry["roles"].add(link["role"])
            entry["first_filing"] = min(entry["first_filing"], link["filing_date"])
            entry["named_by"].add((link["issuer"], link["issuer_cik"], link["role"]))
    return out


def candidate_universe(histories: Iterable[Mapping[str, Any]], links: Mapping[str, Any], resolve: Resolver,
                       sic: str = SEED_SIC) -> dict[str, Any]:
    """The seed and the registrants its links resolve to, one row each with why it is in, by CIK. `resolve` gives a
    counterparty's (CIK, registrant name), with an empty CIK where it does not resolve to exactly one."""
    histories = {str(h["cik"]).zfill(10): h for h in histories}
    seeded = seed(histories.values(), sic)
    rows: dict[str, dict[str, Any]] = {}

    def row(cik: str, name: str) -> dict[str, Any]:
        history = histories.get(cik) or {}
        return rows.setdefault(cik, {"cik": cik, "name": history.get("name") or name, "sic": history.get("sic") or None,
                                     "sic_description": history.get("sicDescription") or None, "why": []})

    for cik, history in seeded.items():
        row(cik, history.get("name", ""))["why"].append(f"seed: SIC {sic}")
    unresolved = 0
    for key, entry in sorted(named_by(links, set(seeded)).items()):
        cik, name = resolve(key, entry)
        if not cik:
            unresolved += 1
            continue
        found = row(cik, name)
        found["why"] += [f"named as {role} by {issuer} ({issuer_cik})" for issuer, issuer_cik, role in sorted(entry["named_by"])
                         if issuer_cik != cik]
    kept = [r for r in rows.values() if r["why"]]
    for r in kept:
        r["why"] = list(dict.fromkeys(r["why"]))
    return {"seed_sic": sic, "registrants": sorted(kept, key=lambda r: r["cik"]),
            "seed": len(seeded), "added": sum(1 for r in kept if r["cik"] not in seeded), "unresolved_names": unresolved}


def sec_resolver() -> Resolver:
    """resolve_semis's resolver over its saved SEC name files and histories, with past registrants as candidates."""
    from . import resolve_semis
    past = resolve_semis.past_registrants(resolve_semis._pool())
    names, listed = resolve_semis._candidate_names(past), resolve_semis._listed()

    def resolve(key: tuple[str, ...], entry: Mapping[str, Any]) -> tuple[str, str]:
        (found,) = resolve_semis.resolve({key: dict(entry)}, names, past, listed)
        return found["cik"], found["registrant"]
    return resolve


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--links", type=Path, required=True, help="a corpus_links output, such as semis_all_links.json")
    parser.add_argument("--submissions", type=Path, default=SUBMISSIONS, help="the folder of saved CIK##########.json histories")
    parser.add_argument("--sic", default=SEED_SIC, help="the SEC SIC code of the seed (default: %(default)s)")
    parser.add_argument("--out", type=Path, help=f"default: {UNIVERSE.name}, or universe_candidates_sic<CODE>.json for "
                                                  "another code, so the semiconductor candidates are never overwritten")
    args = parser.parse_args(argv)
    if not SIC.fullmatch(args.sic):
        parser.error(f"--sic {args.sic!r}: give the four digits of an SEC SIC code")
    out = args.out or (UNIVERSE if args.sic == SEED_SIC else ROOT / f"universe_candidates_sic{args.sic}.json")
    histories = read_histories(args.submissions)
    if not histories:
        raise SystemExit(f"No saved histories in {args.submissions}: run resolve_semis --fetch first")
    links = json.loads(args.links.read_text(encoding="utf-8"))
    universe = candidate_universe(histories, links, sec_resolver(), args.sic)
    write_atomically(out, (json.dumps(universe, indent=1) + "\n").encode())
    print(f"{universe['seed']} seed registrant(s) with SIC {universe['seed_sic']}, {universe['added']} added from their "
          f"links, {universe['unresolved_names']} name(s) not resolved to one CIK. For review: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
