"""Run the entity and temporal checks (checks 3 and 4) on every assertion of a built graph and count outcomes.

    python -m linkgraph.checks.graph_checks --db linkgraph/annotation/graph/semis_all.sqlite [--out FILE] [--annotation DIR]
    python -m linkgraph.checks.graph_checks --db GRAPH --write          # also stores each outcome in the graph

By default the database is opened read-only. The corpus businesses' dated names are not stored in it, so they are rebuilt with
load.py's `issuer_names` from the graph's own documents and issuer names, the CIKs in the fetch manifests and the submission
histories saved under the annotation directory; the labelled sheets there are never read. What the semantic check's model
said of each claim's counterparty and status is read from the graph; no model is asked. With `--no-names`, the rules that
need names are not_checked. Prints, per check and relationship type, the counts of pass, fail and not_checked, then the count
of each rule's reason codes; `--out` also writes them, with every failure, as JSON.

`--write` then stores every outcome in the graph's `check_outcomes` table under each check's RULESET, in one transaction,
and prints the stored counts read back from the table. Outcomes are written once: a check whose outcomes the graph already
holds under the same ruleset is skipped, and the run fails when nothing new was written. It needs the dated names, so it
refuses `--no-names`. The writing is here, not in store/, because the checks import load.py."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from dataclasses import astuple
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Collection, Iterable, Mapping

from ..annotation import corpora
from ..store.load import ANNOTATION, TICKERS, issuer_names, pinned_filings, shared_first_words
from ..store.master import SUBMISSIONS
from ..store.temporal import CheckOutcome, has_table, write_check_outcomes
from . import entity, temporal
from .entity import OUTCOMES, Claim, NameIndex, Verdict

RULESETS = {"entity": entity.RULESET, "temporal": temporal.RULESET}

CLAIMS = ("SELECT a.id, a.document_id, r.source, r.target, r.type, a.kind, a.quote, a.role, a.source_status, a.method, "
          "a.raw_issuer, a.raw_counterparty, a.valid_from, a.valid_to, a.jurisdiction, d.published_at, d.available_at "
          "FROM assertions a JOIN relationships r ON r.id = a.relationship_id JOIN documents d ON d.id = a.document_id "
          "ORDER BY a.id")


def semantic_reasons(db: sqlite3.Connection) -> dict[int, tuple[str, ...]]:
    """Each assertion's reason codes from every semantic check run the graph stores."""
    if not has_table(db, "check_outcomes"):
        return {}
    found: dict[int, tuple[str, ...]] = {}
    for assertion, reasons in db.execute("SELECT assertion_id, reasons FROM check_outcomes WHERE check_name = 'semantic' ORDER BY id"):
        found[assertion] = (*found.get(assertion, ()), *json.loads(reasons))
    return found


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
                       submissions: Mapping[str, Mapping[str, Any]] | None = None,
                       forms: Mapping[str, str] | None = None,
                       filed_elsewhere: Mapping[str, Iterable[str]] | None = None,
                       shared: Collection[str] = frozenset()) -> NameIndex:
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
    registrants = {anchor: issuer_names(own, acceptance, submissions, filed_elsewhere, forms)
                   for anchor, own in by_anchor.items()}
    incorporated = {}
    for anchor, own in by_anchor.items():
        history = (submissions or {}).get(next((e["links"][0]["issuer_cik"] for e in own.values() if e["links"]), ""), {})
        incorporated[anchor] = history.get("stateOfIncorporationDescription") or history.get("stateOfIncorporation") or ""
    return NameIndex(issuer_names(slots, acceptance, submissions, filed_elsewhere, forms), registrants, incorporated, shared)


def annotation_inputs(root: Path) -> tuple[dict[str, str], dict[str, dict[str, Any]], dict[str, str]]:
    """Slot CIKs and forms from the fetch manifests, and saved submission histories by CIK."""
    ciks: dict[str, str] = {}
    forms: dict[str, str] = {}
    for path in corpora.saved_manifests(root):
        for slot, entry in json.loads(path.read_text(encoding="utf-8")).get("slots", {}).items():
            if entry.get("cik"):
                ciks.setdefault(slot, str(entry["cik"]).zfill(10))
            if entry.get("form"):
                forms.setdefault(slot, entry["form"])
    submissions = {path.stem.removeprefix("CIK"): json.loads(path.read_text(encoding="utf-8"))
                   for path in sorted((root / SUBMISSIONS).glob("CIK*.json"))}
    return ciks, submissions, forms


def verdicts(claim: Claim, names: NameIndex | None) -> tuple[Verdict, Verdict]:
    return entity.check(claim, names), temporal.check(claim)


def _dated(names: Iterable[Any]) -> list[tuple]:
    # An open date is None, which does not sort against a date string.
    return sorted(map(astuple, names), key=lambda row: [(value is not None, value or "") for value in row])


def names_sha256(names: NameIndex) -> str:
    """A digest of the dated names the entity check read, stored with its outcomes: the same ruleset on other names can
    give other outcomes."""
    content = {"names": _dated(names.names),
               "registrants": {anchor: _dated(held) for anchor, held in sorted(names.registrants.items())},
               "incorporated": dict(sorted(names.incorporated.items()))}
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode("utf-8")).hexdigest()


def run(db: sqlite3.Connection, names: NameIndex | None,
        kept: list[tuple[int, Verdict]] | None = None) -> dict[str, Any]:
    """Every assertion through both checks: per check and relationship type, the outcome counts and each reason code's
    count by outcome, and the failures. Each assertion's verdicts are also added to `kept`, when given, for writing."""
    db.row_factory = sqlite3.Row
    outcomes: dict[str, dict[str, Counter[str]]] = defaultdict(lambda: defaultdict(Counter))
    reasons: dict[str, dict[str, Counter[str]]] = defaultdict(lambda: defaultdict(Counter))
    failures = []
    total = 0
    semantic = semantic_reasons(db)
    for row in db.execute(CLAIMS):
        claim = Claim.from_row({**dict(row), "semantic": semantic.get(row["id"], ())})
        total += 1
        for result in verdicts(claim, names):
            if kept is not None:
                kept.append((claim.id, result))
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


def outcomes_of(kept: Iterable[tuple[int, Verdict]], names: NameIndex, checked_at: datetime) -> list[CheckOutcome]:
    """The rows to store: one per assertion and check, under the check's RULESET."""
    digest, at = names_sha256(names), checked_at.astimezone(timezone.utc).isoformat(timespec="seconds")
    return [CheckOutcome(assertion, result.check, RULESETS[result.check], result.outcome, result.reasons,
                         inputs_sha256=digest if result.check == "entity" else None, checked_at=at)
            for assertion, result in kept]


def open_for_writing(path: Path) -> sqlite3.Connection:
    """A writable connection to an existing graph built by load.py; never creates a database.

    Raises:
        FileNotFoundError: there is no database at `path`.
        ValueError: the database is not a graph: it has no assertions table."""
    if not path.is_file():
        raise FileNotFoundError(path)
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys = ON")
    if not has_table(db, "assertions"):
        db.close()
        raise ValueError(f"{path} holds no graph")
    return db


def stored_counts(db: sqlite3.Connection) -> dict[str, dict[str, dict[str, dict[str, int]]]]:
    """The stored outcomes counted by check, ruleset, relationship type and outcome; empty without the table."""
    if not has_table(db, "check_outcomes"):
        return {}
    found: dict[str, dict[str, dict[str, dict[str, int]]]] = {}
    for check, ruleset, type, outcome, count in db.execute(
            "SELECT c.check_name, c.ruleset, r.type, c.outcome, COUNT(*) FROM check_outcomes c "
            "JOIN assertions a ON a.id = c.assertion_id JOIN relationships r ON r.id = a.relationship_id "
            "GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4"):
        by_type = found.setdefault(check, {}).setdefault(ruleset, {})
        by_type.setdefault(type, {o: 0 for o in OUTCOMES})[outcome] = count
    return found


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
    parser.add_argument("--write", action="store_true", help="also store every outcome in the graph, once per ruleset")
    args = parser.parse_args(None if argv is None else list(argv))
    if args.write and args.no_names:
        parser.error("--write stores outcomes under the entity ruleset, which needs the dated names; drop --no-names")
    db = open_read_only(args.db)
    names = None
    if not args.no_names:
        ciks, submissions, forms = annotation_inputs(args.annotation)
        names = store_issuer_names(db, ciks, submissions, forms, pinned_filings(args.annotation),
                                   shared_first_words(args.annotation / TICKERS.relative_to(ANNOTATION)))
        documents = [row[0] for row in db.execute("SELECT id FROM documents")]
        print(f"dated names: {len(names.names)} for {len(names.by_business)} businesses; "
              f"{sum(d not in ciks for d in documents)} of {len(documents)} documents without a CIK in the manifests; "
              f"{len(submissions)} submission histories")
    kept: list[tuple[int, Verdict]] | None = [] if args.write else None
    report = run(db, names, kept)
    db.close()
    print(summary(report))
    if args.out:
        args.out.write_text(json.dumps({"database": str(args.db), **report}, indent=1) + "\n", encoding="utf-8")
        print(f"\nwrote {args.out}")
    if args.write:
        rows = outcomes_of(kept or [], names, datetime.now(timezone.utc))
        writable = open_for_writing(args.db)
        written = 0
        with writable:
            # Each check on its own: a check whose ruleset is stored already is skipped, and a new ruleset of the
            # other is still written beside the old outcomes.
            for check in RULESETS:
                try:
                    written += write_check_outcomes(writable, [row for row in rows if row.check == check])
                except ValueError as error:
                    print(f"{check} not written: {error}", file=sys.stderr)
        if not written:
            writable.close()
            print("nothing written", file=sys.stderr)
            return 1
        print(f"\nstored {written} outcomes in {args.db}")
        for check, rulesets in stored_counts(writable).items():
            for ruleset, by_type in rulesets.items():
                for type, counts in by_type.items():
                    print(f"  {check:9} {ruleset:12} {type:16}" + "".join(f"{counts[o]:>13,}" for o in OUTCOMES))
        writable.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
