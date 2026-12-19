"""Choose the wave's registrants from the source-checked mentions in the baseline graph."""

from __future__ import annotations

import json
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from ..core.errors import LinkgraphError
from ..extract import verify
from ..research import securities
from ..store import temporal
from . import fetch_histories, fetch_semis, match_judge
from .wave_retries import RETRY_DELAYS


def manifest_slots(root: Path, names: tuple[str, ...]) -> dict[str, dict]:
    return {slot: entry for name in names for slot, entry in fetch_semis._load_manifest(root, name)["slots"].items()}


def check_baseline(graph: Path, filers: dict[str, str], checksums: list[str],
                   verdict_checksums: list[str], model: str) -> None:
    store = securities.open_graph(graph)
    try:
        temporal.chosen_run(store.db, f"{model}@{verify.PROMPT_VERSION}")
        documents = {row[0] for row in store.db.execute("SELECT id FROM documents")}
        digests = {row[0] for row in store.db.execute("SELECT DISTINCT links_sha256 FROM document_extractions")}
        checked = {row[0] for row in store.db.execute(
            "SELECT DISTINCT inputs_sha256 FROM check_outcomes WHERE check_name = 'semantic' "
            "AND model = ? AND prompt_version = ?", (model, verify.PROMPT_VERSION))}
        if documents != set(filers) or digests != set(checksums) or checked != set(verdict_checksums):
            raise SystemExit("The baseline graph does not match the completed annual, 8-K and 10-Q inputs.")
    finally:
        store.db.close()


def checked_mentions(graph: Path, filers: dict[str, str], model: str) -> tuple[dict, dict]:
    """The dated, source-checked non-ownership mentions that survive the graph's semantic filter."""
    store = securities.open_graph(graph)
    try:
        semantic = temporal.chosen_run(store.db, f"{model}@{verify.PROMPT_VERSION}")
        dated = temporal.has_table(store.db, "assertion_names")
        rows = store.db.execute(
            "SELECT r.source, r.target, d.id, d.available_at, d.published_at, a.source_status, "
            f"{'n.name' if dated else 'NULL'} FROM assertions a "
            "JOIN relationships r ON r.id = a.relationship_id JOIN documents d ON d.id = a.document_id "
            f"{'LEFT JOIN assertion_names n ON n.assertion_id = a.id ' if dated else ''}"
            "WHERE r.type != 'owns' AND a.source_check = 1 AND a.kind != 'negates' "
            + temporal._NOT_DENIED, (*semantic, *temporal.DENYING_REASONS))
        mentions, owners = defaultdict(set), defaultdict(set)
        for source, target, slot, available, published, status, name in rows:
            if slot not in filers:
                raise ValueError(f"{slot}: no filer in the baseline manifests")
            for node in (source, target):
                if node.startswith(securities.NAMED):
                    when = datetime.fromisoformat(available)
                    mentions[node].add((when, published[:10], name or node, status in securities.HISTORICAL))
                    owners[node, when].add(filers[slot])
        return {node: sorted(seen) for node, seen in mentions.items()}, dict(owners)
    finally:
        store.db.close()


def refresh_histories(mentions: dict) -> list[str]:
    from .resolve_semis import _matchable

    keys = {_matchable(tuple(name.removeprefix("name:").split("-")))
            for seen in mentions.values() for _, _, name, _ in seen if name.startswith("name:")}
    candidates, outside = fetch_histories.registrants(keys)
    missing = fetch_histories.without_history({**candidates, **outside})
    print(f"{len(missing):,} candidate SEC histories to fetch.", flush=True)
    for attempt in range(3):
        failed = []
        for cik in missing:
            try:
                fetch_histories.save(cik)
            except FileExistsError:
                pass
            except (LinkgraphError, ValueError) as error:
                print(f"History {cik}: {error}", flush=True)
                failed.append(cik)
        missing = failed
        if not missing:
            break
        if attempt < 2:
            time.sleep(RETRY_DELAYS[attempt])
    return missing


def select_wave(graph: Path, mentions: dict, owners: dict, existing: set[str]) -> list[dict]:
    """Rank by distinct filers, preserving the resolver's dated identity and abstentions. A match whose saved answer says
    the filing means another company is left out, so the wave never fetches that registrant for it."""
    lives = securities.filing_lives()
    found = securities.resolved_mentions(mentions)
    store = securities.open_graph(graph)
    try:
        # Read over every mention, as they were asked: the source-checked ones alone can start at a later filing.
        checked = match_judge.check(store, securities.resolved_mentions(securities.name_nodes(store)))
    finally:
        store.db.close()
    if checked.awaiting:
        print(f"{checked.awaiting} registrant matches have not been checked against their passages.", file=sys.stderr)
    mapped = securities.RegistrantMap({}, checked.applied_to(found), lives, securities.judged_wrong())
    filers = defaultdict(set)
    for node, when in owners:
        security = mapped.name_security_at(node, when)
        if security:
            cik = security.removeprefix("cik:")
            if cik not in existing:
                filers[cik].update(owners[node, when])
    ranked = []
    for cik, seen in sorted(filers.items(), key=lambda item: (-len(item[1]), item[0])):
        history = json.loads(fetch_histories.history_path(cik).read_text())
        if history.get("name"):
            ranked.append({"key": f"wave1_{cik}", "role": "counterparty", "cik": cik,
                           "expected_name": history["name"], "named_by": len(seen)})
    return ranked
