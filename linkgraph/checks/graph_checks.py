"""Run the deterministic entity and temporal checks (checks 3 and 4) on every assertion of a built graph and count outcomes.

    python -m linkgraph.checks.graph_checks --db linkgraph/annotation/graph/semis_all.sqlite [--out FILE] [--annotation DIR]

The database is opened read-only. The corpus businesses' dated names are not stored in it, so they are rebuilt with load.py's
`issuer_names` from the graph's own documents and issuer names, the CIKs in the fetch manifests and the submission histories
saved under the annotation directory; the labelled sheets there are never read. With `--no-names`, the rules that need names
are not_checked. Prints, per check and relationship type, the counts of pass, fail and not_checked, then the count of each
rule's reason codes; `--out` also writes them, with every failure, as JSON."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..store.load import ANNOTATION, issuer_names
from ..store.master import MANIFEST_NAMES, SUBMISSIONS
from . import entity, temporal
from .entity import OUTCOMES, Claim, NameIndex, Verdict

CLAIMS = ("SELECT a.id, a.document_id, r.source, r.target, r.type, a.kind, a.quote, a.role, a.source_status, a.method, "
          "a.raw_issuer, a.raw_counterparty, a.valid_from, a.valid_to, a.jurisdiction, d.published_at, d.available_at "
          "FROM assertions a JOIN relationships r ON r.id = a.relationship_id JOIN documents d ON d.id = a.document_id "
          "ORDER BY a.id")


def open_read_only(path: Path) -> sqlite3.Connection:
    """A connection that cannot write: SQLite's read-only URI mode, so a built graph is never changed.

    Raises:
        FileNotFoundError: there is no database at `path`; read-only mode never creates one."""
    if not path.is_file():
        raise FileNotFoundError(path)
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


def store_issuer_names(db: sqlite3.Connection, ciks: Mapping[str, str] | None = None,
                       submissions: Mapping[str, Mapping[str, Any]] | None = None) -> NameIndex:
    """The dated names load.py matched counterparties against, rebuilt from the graph: one slot per document, its issuer the
    raw issuer of its assertions and its date the publication date. `ciks` maps a slot to its 10-digit CIK, which finds its
    submission history; a slot without one keeps its current name, dated only by its 10-Ks."""
    db.row_factory = sqlite3.Row
    issuer = {row["document_id"]: row["raw_issuer"] for row in
              db.execute("SELECT document_id, raw_issuer FROM assertions WHERE raw_issuer IS NOT NULL ORDER BY id DESC")}
    slots: dict[str, dict[str, Any]] = {}
    acceptance: dict[str, str] = {}
    for row in db.execute("SELECT id, published_at FROM documents"):
        slot = row["id"]
        slots[slot] = {"links": [{"anchor": slot.rsplit("_", 1)[0], "issuer": issuer[slot],
                                  "issuer_cik": (ciks or {}).get(slot, "")}] if slot in issuer else []}
        acceptance[slot] = row["published_at"]
    if not slots:
        return NameIndex([])
    by_anchor: dict[str, dict[str, Any]] = defaultdict(dict)
    for slot, entry in slots.items():
        by_anchor[slot.rsplit("_", 1)[0]][slot] = entry
    # One registrant at a time, so each keeps only its own names; its dates on its own filings are the same either way.
    registrants = {anchor: issuer_names(own, acceptance, submissions) for anchor, own in by_anchor.items()}
    incorporated = {}
    for anchor, own in by_anchor.items():
        history = (submissions or {}).get(next((e["links"][0]["issuer_cik"] for e in own.values() if e["links"]), ""), {})
        incorporated[anchor] = history.get("stateOfIncorporationDescription") or history.get("stateOfIncorporation") or ""
    return NameIndex(issuer_names(slots, acceptance, submissions), registrants, incorporated)


def annotation_inputs(root: Path) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    """Slot CIKs from the fetch manifests and the saved submission histories, by 10-digit CIK. Either may be empty."""
    ciks: dict[str, str] = {}
    for name in MANIFEST_NAMES:
        path = root / name
        if path.is_file():
            for slot, entry in json.loads(path.read_text(encoding="utf-8")).get("slots", {}).items():
                if entry.get("cik"):
                    ciks.setdefault(slot, str(entry["cik"]).zfill(10))
    submissions = {path.stem.removeprefix("CIK"): json.loads(path.read_text(encoding="utf-8"))
                   for path in sorted((root / SUBMISSIONS).glob("CIK*.json"))}
    return ciks, submissions


def verdicts(claim: Claim, names: NameIndex | None) -> tuple[Verdict, Verdict]:
    return entity.check(claim, names), temporal.check(claim)


def run(db: sqlite3.Connection, names: NameIndex | None) -> dict[str, Any]:
    """Every assertion through both checks: per check and relationship type, the outcome counts and each reason code's
    count by outcome, and the failures."""
    db.row_factory = sqlite3.Row
    outcomes: dict[str, dict[str, Counter[str]]] = defaultdict(lambda: defaultdict(Counter))
    reasons: dict[str, dict[str, Counter[str]]] = defaultdict(lambda: defaultdict(Counter))
    failures = []
    total = 0
    for row in db.execute(CLAIMS):
        claim = Claim.from_row(row)
        total += 1
        for result in verdicts(claim, names):
            outcomes[result.check][claim.type][result.outcome] += 1
            for finding in result.findings:
                reasons[result.check][claim.type][f"{finding.rule} {finding.outcome} {finding.reason}"] += 1
            if result.outcome == entity.FAIL:
                failures.append({"assertion": claim.id, "document": claim.document_id, "type": claim.type, "kind": claim.kind,
                                 "counterparty": claim.raw_counterparty, "check": result.check, "reasons": list(result.reasons)})
    return {"assertions": total,
            "checks": {check: {type: {"outcomes": {o: outcomes[check][type][o] for o in OUTCOMES},
                                      "reasons": dict(sorted(reasons[check][type].items()))}
                               for type in sorted(outcomes[check])} for check in ("entity", "temporal")},
            "failures": failures}


def summary(report: Mapping[str, Any]) -> str:
    lines = [f"{report['assertions']} assertions"]
    for check, by_type in report["checks"].items():
        types = list(by_type)
        lines += ["", f"{check} check", f"  {'type':16}" + "".join(f"{o:>13}" for o in OUTCOMES)]
        for type in types:
            lines.append(f"  {type:16}" + "".join(f"{by_type[type]['outcomes'][o]:>13,}" for o in OUTCOMES))
        all_reasons = sorted({r for type in types for r in by_type[type]["reasons"]})
        lines += ["", f"  {'rule outcome reason':70}" + "".join(f"{t[:13]:>14}" for t in types)]
        for reason in all_reasons:
            lines.append(f"  {reason:70}" + "".join(f"{by_type[t]['reasons'].get(reason, 0):>14,}" for t in types))
    return "\n".join(lines)


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, required=True, help="a graph built by linkgraph.store.load; opened read-only")
    parser.add_argument("--out", type=Path, help="also write the counts and every failure as JSON")
    parser.add_argument("--annotation", type=Path, default=ANNOTATION, help="where the manifests and submission histories are")
    parser.add_argument("--no-names", action="store_true", help="do not rebuild dated names; their rules are not_checked")
    args = parser.parse_args(None if argv is None else list(argv))
    db = open_read_only(args.db)
    names = None
    if not args.no_names:
        ciks, submissions = annotation_inputs(args.annotation)
        names = store_issuer_names(db, ciks, submissions)
        documents = [row[0] for row in db.execute("SELECT id FROM documents")]
        print(f"dated names: {len(names.names)} for {len(names.by_business)} businesses; "
              f"{sum(d not in ciks for d in documents)} of {len(documents)} documents without a CIK in the manifests; "
              f"{len(submissions)} submission histories")
    report = run(db, names)
    print(summary(report))
    if args.out:
        args.out.write_text(json.dumps({"database": str(args.db), **report}, indent=1) + "\n", encoding="utf-8")
        print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
