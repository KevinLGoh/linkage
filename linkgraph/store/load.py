"""Load the semiconductor corpus links (semis_links.json) into the point-in-time store.

    python -m linkgraph.store.load [--db PATH] [--links FILE] [--manifest FILE] [--replace]

One document per 10-K slot, one relationship per (source, target, type) and one assertion per extracted link, so a link
repeated across filings or within one filing adds evidence, not edges. Until entity resolution exists, a corpus business is
`business:<key>` and any other counterparty is `name:<normalised words>`. Offline: it reads only the two JSON files."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from ..annotation.relations_sheet import business
from ..annotation.score_relations import same_firm, words
from .temporal import Store, available_from_acceptance

ANNOTATION = Path(__file__).resolve().parent.parent / "annotation"
DEFAULT_DB = ANNOTATION / "graph" / "semis.sqlite"
DEFAULT_LINKS = ANNOTATION / "semis_links.json"
DEFAULT_MANIFEST = ANNOTATION / "semis_manifest.json"

# A proposed link has no kind: `asserts` would read as active, and `negates` would claim a denial nobody made.
KIND = {"current": "asserts", "past": "asserts", "unclear": "asserts", "terminated": "terminates", "negated": "negates"}
# Within one filing, assertions are written in this order, so a termination in the same filing outranks the mention.
KIND_ORDER = {"asserts": 0, "terminates": 1, "negates": 2}
# EDGAR conformed names end in a state of incorporation ("QUALCOMM INC/DE", "LINEAR TECHNOLOGY CORP /CA/").
STATE_SUFFIX = re.compile(r"\s*/[A-Z]{2}/?\s*$")
FOOTNOTE = re.compile(r"\(\s*\d*\s*\)")

SOURCES_SCHEMA = """
CREATE TABLE IF NOT EXISTS assertion_sources (
    assertion_id INTEGER PRIMARY KEY REFERENCES assertions(id), slot TEXT NOT NULL, role TEXT NOT NULL,
    status TEXT NOT NULL, method TEXT NOT NULL, issuer TEXT NOT NULL, counterparty TEXT NOT NULL,
    narrative_id TEXT, jurisdiction TEXT, source_check INTEGER);
CREATE TRIGGER IF NOT EXISTS assertion_sources_fixed_u BEFORE UPDATE ON assertion_sources
    BEGIN SELECT RAISE(ABORT, 'assertion sources are written once'); END;
CREATE TRIGGER IF NOT EXISTS assertion_sources_fixed_d BEFORE DELETE ON assertion_sources
    BEGIN SELECT RAISE(ABORT, 'assertion sources are written once'); END;
"""


def issuer_words(name: str) -> tuple[str, ...]:
    return words(STATE_SUFFIX.sub("", name))


def entity_words(name: str) -> tuple[str, ...]:
    """Like `words` but keeping the legal form, so "NVIDIA GmbH" and "NVIDIA Ltd" stay two subsidiaries. Exhibit 21
    footnote markers such as "(13)" are dropped."""
    return tuple(re.sub(r"[^a-z0-9& ]", " ", FOOTNOTE.sub(" ", STATE_SUFFIX.sub("", name)).lower()).split())


class Resolver:
    """Maps a counterparty name to a node id. A customer or supplier is a corpus business when `same_firm` matches one
    of its issuer names; when several businesses match, only an identical normalised name decides, else it stays a name
    node. A subsidiary is a legal entity: it is a corpus business only when its name, legal form included, equals that
    business's issuer name and the business is not the parent itself."""

    def __init__(self, issuers: Iterable[tuple[str, str]]) -> None:
        names: dict[str, set[tuple[str, ...]]] = defaultdict(set)
        entities: dict[str, set[tuple[str, ...]]] = defaultdict(set)
        for issuer, key in issuers:
            if issuer_words(issuer):
                names[key].add(issuer_words(issuer))
                entities[key].add(entity_words(issuer))
        self.names, self.entities = dict(names), dict(entities)
        self.ambiguous: Counter[str] = Counter()

    def node(self, counterparty: str, role: str, parent: str) -> str | None:
        if role == "subsidiary":
            entity = entity_words(counterparty)
            if not entity or not words(counterparty):
                return None
            match = sorted(key for key, forms in self.entities.items() if entity in forms and key != parent)
            return f"business:{match[0]}" if len(match) == 1 else "name:" + "-".join(entity)
        name = words(counterparty)
        if not name:
            return None
        loose = sorted(key for key, forms in self.names.items() if any(same_firm(" ".join(name), " ".join(f)) for f in forms))
        exact = [key for key in loose if name in self.names[key]]
        if len(loose) == 1:
            return f"business:{loose[0]}"
        if len(loose) > 1:
            if len(exact) == 1:
                return f"business:{exact[0]}"
            self.ambiguous[" ".join(name)] += 1
        return "name:" + "-".join(name)


def edge(link: dict[str, Any], issuer_node: str, counterparty_node: str) -> tuple[str, str, str]:
    """(source, target, type): supplies_to runs from supplier to customer, owns from parent to subsidiary."""
    if link["role"] == "customer":
        return issuer_node, counterparty_node, "supplies_to"
    if link["role"] == "supplier":
        return counterparty_node, issuer_node, "supplies_to"
    if link["role"] == "subsidiary":
        return issuer_node, counterparty_node, "owns"
    raise ValueError(f"unknown role {link['role']!r}")


def load(store: Store, slots: dict[str, dict[str, Any]], acceptance: dict[str, str], ingested_at: datetime) -> Counter[str]:
    """Write one document per slot and one assertion per loadable link; returns counts of what was written and skipped.
    `slots` has the shape of semis_links.json and `acceptance` maps each slot to EDGAR's acceptanceDateTime (UTC)."""
    store.db.executescript(SOURCES_SCHEMA)
    links = [link for slot in sorted(slots) for link in slots[slot]["links"]]
    resolver = Resolver((link["issuer"], business(link["anchor"])) for link in links)
    counts: Counter[str] = Counter()
    for slot in sorted(slots):
        published = datetime.fromisoformat(acceptance[slot].replace("Z", "+00:00"))
        available = {link["available_at"] for link in slots[slot]["links"]}
        if len(available) > 1:
            raise ValueError(f"{slot}: links disagree on available_at: {sorted(available)}")
        available_at = datetime.fromisoformat(available.pop()) if available else available_from_acceptance(acceptance[slot])
        store.document(slot, published, available_at, ingested_at, availability_observed=False)
        counts["documents"] += 1
        rows = []
        for link in slots[slot]["links"]:
            kind = KIND.get(link["status"])
            if kind is None:
                counts[f"skipped {link['status']}"] += 1
                continue
            parent = business(link["anchor"])
            counterparty = resolver.node(link["counterparty"], link["role"], parent)
            if counterparty is None:
                counts["skipped unnamed"] += 1
                continue
            source, target, type = edge(link, f"business:{parent}", counterparty)
            if source == target:
                counts["skipped self-link"] += 1
                continue
            rows.append((KIND_ORDER[kind], kind, source, target, type, link))
        for _, kind, source, target, type, link in sorted(rows, key=lambda row: row[0]):
            relationship = store.relationship(source, target, type)
            assertion = store.assert_(relationship, slot, kind, link["quote"], exposure=link.get("exposure") or None)
            store.db.execute("INSERT INTO assertion_sources VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                             (assertion, slot, link["role"], link["status"], link["source"], link["issuer"],
                              link["counterparty"], link.get("narrative_id") or None, link.get("jurisdiction"),
                              None if link.get("source_check") is None else int(link["source_check"])))
            counts[f"assertions {kind}"] += 1
    counts["relationships"] = store.db.execute("SELECT COUNT(*) FROM relationships").fetchone()[0]
    counts["ambiguous names"] = sum(resolver.ambiguous.values())
    store.db.commit()
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--links", type=Path, default=DEFAULT_LINKS)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--replace", action="store_true", help="delete an existing database first; it is never appended to")
    parser.add_argument("--ingested-at", type=datetime.fromisoformat, help="ISO time with zone; default: now")
    args = parser.parse_args(argv)
    if args.db.exists():
        if not args.replace:
            print(f"{args.db} exists; documents are written once, so pass --replace to rebuild it", file=sys.stderr)
            return 1
        args.db.unlink()
    args.db.parent.mkdir(parents=True, exist_ok=True)
    slots = json.loads(args.links.read_text())
    manifest = json.loads(args.manifest.read_text())["slots"]
    acceptance = {slot: manifest[slot]["acceptance_datetime"] for slot in slots}
    store = Store(str(args.db))
    counts = load(store, slots, acceptance, args.ingested_at or datetime.now(timezone.utc).replace(microsecond=0))
    print(f"links read: {sum(len(s['links']) for s in slots.values())}")
    for key in sorted(counts):
        print(f"{key}: {counts[key]}")
    print(f"wrote {args.db}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
