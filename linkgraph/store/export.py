"""Export the graph as knowable at a cutoff to GEXF 1.3, for Gephi.

    python -m linkgraph.store.export [--db PATH] --cutoff YYYY-MM-DD [--out FILE.gexf] [--include-owns]

Edges are the store's `snapshot(cutoff)`, so a later filing cannot change an earlier view. A relationship with only
negating evidence is left out. `owns` edges are left out unless asked for: the 2,500 Exhibit 21 subsidiaries swamp the
customer and supplier links. Communities come from label propagation, a deterministic stand-in for Leiden."""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from .load import DEFAULT_DB, STATE_SUFFIX
from .temporal import Store

GEXF_NS = "http://gexf.net/1.3"
MAX_ROUNDS = 100


@dataclass(frozen=True)
class Edge:
    source: str
    target: str
    type: str
    status: str
    evidence_count: int
    exposure: str | None
    last_confirmed_at: str | None


def parse_cutoff(text: str) -> datetime:
    """A bare date is the start of that day in UTC, so its own filings are not yet visible."""
    if len(text) == 10:
        return datetime.combine(date.fromisoformat(text), datetime.min.time(), timezone.utc)
    moment = datetime.fromisoformat(text)
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def edges(store: Store, cutoff: datetime, include_owns: bool = False) -> list[Edge]:
    ends = {row["id"]: row for row in store.db.execute("SELECT id, source, target, type FROM relationships")}
    out = []
    for state in store.snapshot(cutoff):
        row = ends[state.relationship_id]
        if state.status == "unknown" or (row["type"] == "owns" and not include_owns):
            continue
        # One filing often states a share and also names the firm elsewhere; the share is the more useful weight.
        quantified = [text for _, text in state.exposures if any(c.isdigit() for c in text)]
        exposure = (quantified or [text for _, text in state.exposures] or [None])[-1]
        out.append(Edge(row["source"], row["target"], row["type"], state.status, state.evidence_count, exposure,
                        state.last_confirmed_at))
    return out


def labels(store: Store, cutoff: datetime, nodes: set[str]) -> dict[str, str]:
    """A display name per node from evidence visible at the cutoff: a business's latest issuer name, otherwise the most
    common spelling of the counterparty. Falls back to the node id when the store has no assertion_sources table."""
    issuer: dict[str, str] = {}
    spelled: dict[str, Counter[str]] = defaultdict(Counter)
    if store.db.execute("SELECT 1 FROM sqlite_master WHERE name = 'assertion_sources'").fetchone():
        rows = store.db.execute(
            "SELECT r.source, r.target, s.role, s.issuer, s.counterparty FROM assertion_sources s "
            "JOIN assertions a ON a.id = s.assertion_id JOIN relationships r ON r.id = a.relationship_id "
            "JOIN documents d ON d.id = a.document_id WHERE d.available_at <= ? ORDER BY d.published_at, a.id",
            (cutoff.astimezone(timezone.utc).isoformat(timespec="seconds"),))
        for row in rows:
            issuer_node, other = ((row["target"], row["source"]) if row["role"] == "supplier"
                                  else (row["source"], row["target"]))
            issuer[issuer_node] = STATE_SUFFIX.sub("", row["issuer"])
            spelled[other][row["counterparty"]] += 1
    out = {}
    for node in nodes:
        if node in issuer:
            out[node] = issuer[node]
        elif spelled[node]:
            out[node] = min(spelled[node].items(), key=lambda item: (-item[1], item[0]))[0]
        else:
            out[node] = node.split(":", 1)[1]
    return out


def communities(nodes: set[str], links: list[Edge]) -> dict[str, int]:
    """Asynchronous label propagation on the undirected graph, visiting nodes in sorted order. A node keeps its label
    when it is among the most frequent around it, else takes the smallest such label, so the result is deterministic.
    Communities are numbered from 0 by size, largest first."""
    neighbours: dict[str, list[str]] = defaultdict(list)
    for link in links:
        neighbours[link.source].append(link.target)
        neighbours[link.target].append(link.source)
    label = {node: node for node in nodes}
    for _ in range(MAX_ROUNDS):
        changed = False
        for node in sorted(nodes):
            counts = Counter(label[n] for n in neighbours[node])
            if not counts:
                continue
            top = max(counts.values())
            best = sorted(name for name, count in counts.items() if count == top)
            if label[node] not in best:
                label[node], changed = best[0], True
        if not changed:
            break
    members: dict[str, list[str]] = defaultdict(list)
    for node, name in label.items():
        members[name].append(node)
    ranked = sorted(members.values(), key=lambda group: (-len(group), min(group)))
    return {node: index for index, group in enumerate(ranked) for node in group}


def gexf(links: list[Edge], names: dict[str, str], community: dict[str, int], cutoff: datetime) -> ET.ElementTree:
    root = ET.Element("gexf", {"xmlns": GEXF_NS, "version": "1.3"})
    meta = ET.SubElement(root, "meta")
    ET.SubElement(meta, "creator").text = "linkgraph.store.export"
    ET.SubElement(meta, "description").text = f"Company links knowable at {cutoff.isoformat()}"
    graph = ET.SubElement(root, "graph", {"mode": "static", "defaultedgetype": "directed"})
    for cls, fields in (("node", (("kind", "string"), ("sector", "string"), ("community", "integer"))),
                        ("edge", (("relation", "string"), ("status", "string"), ("evidence_count", "integer"),
                                  ("exposure", "string"), ("last_confirmed_at", "string")))):
        declared = ET.SubElement(graph, "attributes", {"class": cls})
        for name, kind in fields:
            ET.SubElement(declared, "attribute", {"id": name, "title": name, "type": kind})

    def values(parent: ET.Element, pairs: dict[str, object]) -> None:
        holder = ET.SubElement(parent, "attvalues")
        for key, value in pairs.items():
            if value is not None:
                ET.SubElement(holder, "attvalue", {"for": key, "value": str(value)})

    nodes = ET.SubElement(graph, "nodes")
    for node in sorted(names):
        issuer = node.startswith("business:")
        element = ET.SubElement(nodes, "node", {"id": node, "label": names[node]})
        values(element, {"kind": "issuer" if issuer else "counterparty", "sector": "semiconductors" if issuer else "unknown",
                         "community": community[node]})
    edges_element = ET.SubElement(graph, "edges")
    for index, link in enumerate(sorted(links, key=lambda e: (e.source, e.target, e.type))):
        # GEXF's own `type` attribute means directed or undirected, so the relationship type goes in `relation`. A
        # termination alone has no positive evidence; flooring its weight at 1 keeps it in weighted layouts.
        element = ET.SubElement(edges_element, "edge", {"id": str(index), "source": link.source, "target": link.target,
                                                        "label": link.type, "weight": str(max(1, link.evidence_count))})
        values(element, {"relation": link.type, "status": link.status, "evidence_count": link.evidence_count,
                         "exposure": link.exposure, "last_confirmed_at": link.last_confirmed_at})
    ET.indent(root)
    return ET.ElementTree(root)


def export(store: Store, cutoff: datetime, out: Path, include_owns: bool = False) -> tuple[list[Edge], dict[str, str], dict[str, int]]:
    links = edges(store, cutoff, include_owns)
    nodes = {n for link in links for n in (link.source, link.target)}
    names = labels(store, cutoff, nodes)
    community = communities(nodes, links)
    gexf(links, names, community, cutoff).write(out, encoding="utf-8", xml_declaration=True)
    return links, names, community


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--cutoff", required=True, help="YYYY-MM-DD (start of day, UTC) or an ISO time")
    parser.add_argument("--out", type=Path, help="default: semis_<cutoff>.gexf next to the database")
    parser.add_argument("--include-owns", action="store_true", help="also export Exhibit 21 ownership edges")
    args = parser.parse_args(argv)
    if not args.db.exists():
        print(f"{args.db} not found; build it with python -m linkgraph.store.load", file=sys.stderr)
        return 1
    cutoff = parse_cutoff(args.cutoff)
    out = args.out or args.db.parent / f"semis_{args.cutoff[:10]}{'_owns' if args.include_owns else ''}.gexf"
    links, names, community = export(Store(str(args.db)), cutoff, out, args.include_owns)
    print(f"cutoff {cutoff.isoformat()}: {len(names)} nodes, {len(links)} edges")
    print("edges: " + ", ".join(f"{k} {v}" for k, v in sorted(Counter((e.type, e.status) for e in links).items())))
    sizes = Counter(community.values())
    print(f"communities: {len(sizes)}")
    for index, size in sorted(sizes.items(), key=lambda item: (-item[1], item[0]))[:5]:
        members = sorted((n for n, c in community.items() if c == index), key=lambda n: (not n.startswith("business:"), n))
        print(f"  {index}: {size} nodes, e.g. {', '.join(names[n] for n in members[:6])}")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
