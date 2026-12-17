"""Compare two graph builds that differ by the inclusion of quarterly and current reports."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from ..store import Store
from ..store.temporal import chosen_run

RELATIONSHIP = "r.source, r.target, r.type, r.scope"


def assertions(store: Store) -> dict:
    return {(row["document_id"], row["ordinal"]): tuple(row)[2:] for row in store.db.execute(
        f"SELECT a.document_id, a.ordinal, {RELATIONSHIP}, a.kind, a.source_check FROM assertions a "
        "JOIN relationships r ON r.id = a.relationship_id")}


def snapshot(store: Store, cutoff: datetime, semantic: tuple[str, str] | None) -> dict:
    relationships = {row[0]: tuple(row)[1:] for row in store.db.execute(f"SELECT r.id, {RELATIONSHIP} FROM relationships r")}
    claims = {row[0]: (row[1], row[2]) for row in store.db.execute("SELECT id, document_id, ordinal FROM assertions")}
    return {relationships[state.relationship_id]: (
        state.status, state.valid_from, state.valid_to, state.last_confirmed_at,
        tuple(sorted(claims[claim] for claim in state.claims)),
        tuple(sorted((claims[claim], exposure) for claim, exposure in state.exposures)))
        for state in store.snapshot(cutoff, semantic)}


def snapshot_delta(before: dict, after: dict) -> dict:
    added = after.keys() - before.keys()
    shared = before.keys() & after.keys()
    transitions = Counter(f"{before[key][0]} to {after[key][0]}" for key in shared if before[key][0] != after[key][0])
    return {"baseline": len(before), "combined": len(after), "added": len(added),
            "added_by_type": dict(sorted(Counter(key[2] for key in added).items())),
            "removed": len(before.keys() - after.keys()),
            "changed": sum(before[key] != after[key] for key in shared),
            "status_transitions": dict(sorted(transitions.items()))}


def compare(baseline: Store, combined: Store, forms: dict[str, str], semantic: str | None) -> dict:
    original = {row[0] for row in baseline.db.execute("SELECT id FROM documents")}
    available = dict(combined.db.execute("SELECT id, available_at FROM documents"))
    added = available.keys() - original
    if added != forms.keys() or not added or original - available.keys():
        raise ValueError("the combined graph must contain the baseline filings and exactly the supplied new-form slots")
    first = datetime.fromisoformat(min(available[slot] for slot in added))
    latest = datetime.fromisoformat(max(available.values()))
    before, after = assertions(baseline), assertions(combined)
    old_relationships = {a[:4] for a in before.values()}
    by_form = {}
    for form in sorted(set(forms.values())):
        evidence = [a for (slot, _), a in after.items() if forms.get(slot) == form]
        relations = {a[:4] for a in evidence}
        by_form[form] = {"filings": sum(value == form for value in forms.values()), "assertions": len(evidence),
                         "assertions_failing_source_check": sum(a[5] == 0 for a in evidence),
                         "relationships_with_evidence": len(relations),
                         "relationships_new_to_baseline": len(relations - old_relationships),
                         "assertions_by_kind": dict(sorted(Counter(a[4] for a in evidence).items()))}
    selected = chosen_run(baseline.db, semantic) if semantic else None
    if selected:
        chosen_run(combined.db, semantic)
    snapshots = {}
    for label, cutoff in (("before_first_form", first - timedelta(seconds=1)), ("after_last_filing", latest)):
        modes = {"raw": None}
        if selected:
            modes["semantic"] = selected
        snapshots[label] = {"cutoff": cutoff.isoformat(), **{
            mode: snapshot_delta(snapshot(baseline, cutoff, run), snapshot(combined, cutoff, run))
            for mode, run in modes.items()}}
    return {
        "baseline_filings": len(original), "combined_filings": len(available),
        "baseline_assertions": len(before), "combined_assertions": len(after),
        "baseline_assertions_missing": len(before.keys() - after.keys()),
        "baseline_assertions_changed": sum(before[key] != after[key] for key in before.keys() & after.keys()),
        "baseline_filing_assertions_added": sum(key[0] in original for key in after.keys() - before.keys()),
        "relationships_in_new_form_evidence": len({a[:4] for (slot, _), a in after.items() if slot in added}),
        "by_form": by_form, "snapshots": snapshots,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("combined", type=Path)
    parser.add_argument("forms_manifest", type=Path)
    parser.add_argument("--semantic", help="also compare the view filtered by MODEL@PROMPT")
    args = parser.parse_args()
    forms = {slot: entry["form"] for slot, entry in json.loads(args.forms_manifest.read_text(encoding="utf-8"))["slots"].items()}
    baseline = Store(f"{args.baseline.resolve().as_uri()}?mode=ro", uri=True)
    with closing(baseline.db):
        combined = Store(f"{args.combined.resolve().as_uri()}?mode=ro", uri=True)
        with closing(combined.db):
            print(json.dumps(compare(baseline, combined, forms, args.semantic), indent=2))


if __name__ == "__main__":
    main()
