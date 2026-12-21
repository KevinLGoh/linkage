"""Export the graph as knowable at a cutoff to GEXF 1.3, for Gephi.

    python -m linkgraph.store.export [--db PATH] --cutoff YYYY-MM-DD [--out FILE.gexf] [--include-owns] [--include-prose-roles]
                                     [--communities auto|leiden|louvain] [--whole-graph] [--semantic [MODEL] | --no-semantic]

Edges are the store's `snapshot(cutoff)`, so a later filing cannot change an earlier view. A relationship with only
negating evidence, or only proposals, is left out. `owns` edges are left out unless asked for: the 2,500 Exhibit 21
subsidiaries swamp the customer and supplier links. Communities are found on the active and stale customer and supplier
links alone, whatever else is exported, by Leiden when igraph and leidenalg are installed, else by deterministic Louvain
(`communities.supply_communities`), on the 2-core unless `--whole-graph` is given; the method is printed and written
into the file's description. Unless
`--no-semantic` is given, an assertion the stored semantic check denies (`temporal.DENYING_REASONS`) is left out
before any state is derived, so statuses and evidence counts agree with the edges shown; unchecked assertions, those
judged wrong only in status and Exhibit 21 lines stay."""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from ..core.errors import LinkgraphError
from ..reference.names import legal_forms_of, words
from . import master as company_master
from .communities import supply_communities
from .load import DEFAULT_DB, letters
from .master import STATE_SUFFIX, Master
from .temporal import Semantic, Store, chosen_run, has_table

GEXF_NS = "http://gexf.net/1.3"


@dataclass(frozen=True)
class Edge:
    source: str
    target: str
    type: str
    status: str
    evidence_count: int
    exposure: str | None
    last_confirmed_at: str | None
    relationship_id: int | None = None


def parse_cutoff(text: str) -> datetime:
    """A bare date is the start of that day in UTC, so its own filings are not yet visible."""
    if len(text) == 10:
        return datetime.combine(date.fromisoformat(text), datetime.min.time(), timezone.utc)
    moment = datetime.fromisoformat(text)
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


# Rivals and partners named in prose describe the industry, not the supply chain, so they are shown only on request.
PROSE_TYPES = ("competes_with", "partners_with")


def edges(store: Store, cutoff: datetime, include_owns: bool = False, include_prose: bool = False,
          semantic: Semantic | None = None) -> list[Edge]:
    """The links shown at the cutoff; with `semantic`, from only the assertions that semantic check run does not deny."""
    ends = {row["id"]: row for row in store.db.execute("SELECT id, source, target, type FROM relationships")}
    out = []
    for state in store.snapshot(cutoff, semantic):
        row = ends[state.relationship_id]
        if state.status in ("unknown", "proposed") or (row["type"] == "owns" and not include_owns) \
                or (row["type"] in PROSE_TYPES and not include_prose):
            continue
        # One filing often states a share and also names the firm elsewhere; the share is the more useful weight.
        quantified = [text for _, text in state.exposures if any(c.isdigit() for c in text)]
        exposure = (quantified or [text for _, text in state.exposures] or [None])[-1]
        out.append(Edge(row["source"], row["target"], row["type"], state.status, state.evidence_count, exposure,
                        state.last_confirmed_at, state.relationship_id))
    return out


def labels(store: Store, cutoff: datetime, nodes: set[str]) -> dict[str, str]:
    """A display name per node from evidence visible at the cutoff: a business's latest issuer name, otherwise the most
    common spelling of the counterparty that is not another spelling with a description after it (`adds_a_description`).
    A firm GLEIF joined under several names takes a spelling of its legal name today once a filing has used that name.
    Falls back to the node id when no visible assertion records the raw names."""
    return names(store, cutoff, nodes)[0]


def adds_a_description(longer: str, shorter: str) -> bool:
    """Whether a spelling is the other one with a description written after it, "Maxtek and its affiliates" for "Maxtek" or
    "Intega, a subsidiary of Air Liquide" for "Intega". A legal form such as "plc" is part of the name, not a description."""
    extra = longer[len(shorter):]
    if longer == shorter or not longer.startswith(shorter) or extra[:1].isalnum():
        return False
    added = "".join(c if c.isalnum() else " " for c in extra).split()
    # A description is a phrase: one word, as in "SK hynix", is part of the name.
    return len(added) > 1 and any(word[0].isalpha() and word[0].islower() for word in added) and not legal_forms_of(extra.strip(" ,.()"))


def names(store: Store, cutoff: datetime, nodes: set[str]) -> tuple[dict[str, str], dict[str, list[str]]]:
    """`labels`, and every other name the evidence visible at the cutoff gives each node, its issuer names and others'
    spellings of it, most used first."""
    issuer: dict[str, str] = {}
    spelled: dict[str, Counter[str]] = defaultdict(Counter)
    renamed: dict[str, Counter[str]] = defaultdict(Counter)
    current = dict(store.db.execute("SELECT node, name FROM current_names")) if has_table(store.db, "current_names") else {}
    dated, kept = ("n.name", "LEFT JOIN assertion_names n ON n.assertion_id = a.id ") if current else ("NULL", "")
    rows = store.db.execute(
        f"SELECT r.source, r.target, a.role, a.raw_issuer, a.raw_counterparty, {dated} AS dated FROM assertions a "
        f"JOIN relationships r ON r.id = a.relationship_id JOIN documents d ON d.id = a.document_id {kept}"
        "WHERE d.available_at <= ? AND a.role IS NOT NULL AND a.raw_issuer IS NOT NULL AND a.raw_counterparty IS NOT NULL "
        "ORDER BY d.published_at, a.ordinal, a.id", (cutoff.astimezone(timezone.utc).isoformat(timespec="seconds"),))
    for row in rows:
        # A supplier supplies the issuer and a parent owns it, so on those edges the issuer is the target.
        issuer_node, other = (row["target"], row["source"]) if row["role"] in ("supplier", "parent") else (row["source"], row["target"])
        issuer[issuer_node] = STATE_SUFFIX.sub("", row["raw_issuer"])
        spelled[issuer_node][issuer[issuer_node]] += 1
        spelled[other][row["raw_counterparty"]] += 1
        # A filing's spelling counts only where it was read as today's firm: "HP" was short for Hewlett-Packard at first.
        if other in current and row["dated"] and letters(current[other]) == letters(row["dated"]) \
                == "".join(words(row["raw_counterparty"])):
            renamed[other][row["raw_counterparty"]] += 1
    out, others = {}, {}
    for node in nodes:
        ranked, today = ([name for name, _ in sorted(found[node].items(), key=lambda item: (-item[1], item[0]))]
                         for found in (spelled, renamed))
        if node in issuer:
            out[node] = issuer[node]
        elif today:
            out[node] = today[0]
        elif ranked:
            out[node] = next((name for name in ranked if not any(adds_a_description(name, other) for other in ranked)),
                             ranked[0])
        else:
            out[node] = node.split(":", 1)[1]
        others[node] = [name for name in ranked if name != out[node]]
    return out, others


def known_as(master: Master, submissions: Mapping[str, Mapping[str, Any]], cutoff: datetime
             ) -> dict[str, tuple[list[str], list[str]]]:
    """Each corpus business node's tickers and EDGAR names usable at the cutoff. A ticker counts only while
    its registrant's CIK holds, from the master or, when the master has none, from that registrant's saved submission
    history. Both sources hold only today's tickers, so within that span a ticker may be newer than the cutoff. A name
    counts once its known start is on or before the cutoff; a name with no known start is left out."""
    on = cutoff.astimezone(timezone.utc).date().isoformat()

    def holds(start: str | None, end: str | None) -> bool:
        return start is not None and start <= on and (end is None or on <= end)

    out = {}
    for entity in master.entities:
        if entity.kind != "anchor":
            continue
        mine = [i for i in master.identifiers if i.entity_id == entity.entity_id and holds(i.valid_from, i.valid_to)]
        tickers = [i.value for i in mine if i.scheme == "ticker"]
        if not tickers:
            for span in (i for i in mine if i.scheme == "cik"):
                tickers += [str(t).upper() for t in (submissions.get(span.value) or {}).get("tickers") or []][:2]
        named = [STATE_SUFFIX.sub("", a.name) for a in master.aliases if a.entity_id == entity.entity_id
                 and a.source.startswith("SEC submissions") and a.valid_from is not None and a.valid_from <= on]
        if tickers or named:
            out[f"business:{entity.entity_id}"] = (list(dict.fromkeys(tickers)), list(dict.fromkeys(named)))
    return out


def registrant_known(registrants: Mapping[str, str], submissions: Mapping[str, Mapping[str, Any]], cutoff: datetime
                     ) -> dict[str, tuple[list[str], list[str]]]:
    """`known_as` for nodes outside the corpus: each node's tickers and EDGAR names from the saved submission history of
    the registrant it maps to (`registrants`, node to `cik:` id). As there, tickers are today's, and a name counts once
    its known start is on or before the cutoff. The current name starts when the last former name ends, and with none it always counts."""
    on = cutoff.astimezone(timezone.utc).date().isoformat()
    out = {}
    for node, security in registrants.items():
        history = submissions.get(security.removeprefix("cik:")) or {}
        former = history.get("formerNames") or []
        named = [f["name"] for f in former if (f.get("from") or "9")[:10] <= on]
        current_from = max((f.get("to") or "" for f in former), default="")[:10]
        if history.get("name") and current_from <= on:
            named.insert(0, history["name"])
        tickers = [str(t).upper() for t in history.get("tickers") or []][:2]
        if tickers or named:
            out[node] = (tickers, list(dict.fromkeys(STATE_SUFFIX.sub("", n) for n in named)))
    return out


def industries(master: Master, submissions: Mapping[str, Mapping[str, Any]], cutoff: datetime) -> dict[str, tuple[str, str]]:
    """Each corpus business node's SIC code and description, from the saved submission history of one of its registrants:
    the one whose CIK held at the cutoff, else the latest to start before it, else the first; past one with no saved SIC, the
    next in that order. A business with none is absent. EDGAR's history holds only today's SIC, so a reassigned code shows
    its present value at every cutoff."""
    on = cutoff.astimezone(timezone.utc).date().isoformat()
    out = {}
    for entity in master.entities:
        if entity.kind != "anchor":
            continue
        spans = [i for i in master.identifiers if i.scheme == "cik" and i.entity_id == entity.entity_id]
        started = sorted((i for i in spans if (i.valid_from or "") <= on), key=lambda i: i.valid_from or "", reverse=True)
        holding = [i for i in started if i.valid_to is None or on <= i.valid_to]
        later = sorted((i for i in spans if i not in started), key=lambda i: i.valid_from or "")
        for span in (*holding, *started, *later):
            history = submissions.get(span.value) or {}
            if str(history.get("sic") or "").strip():
                out[f"business:{entity.entity_id}"] = (str(history["sic"]).strip(), history.get("sicDescription") or "")
                break
    return out


def communities(links: list[Edge], method: str = "auto", peel: bool = True) -> tuple[dict[str, int], str]:
    """Communities of the present supply links and the method that found them (`communities.supply_communities`), numbered
    from 0 by size, largest first. A node with no active or stale supply link has none."""
    return supply_communities(links, method, peel)


def gexf(links: list[Edge], names: dict[str, str], community: dict[str, int], cutoff: datetime,
         method: str = "", industry: Mapping[str, tuple[str, str]] | None = None) -> ET.ElementTree:
    """`industry` maps a node to its SIC code and description (`industries`); a node outside it has sector `unknown`."""
    industry = industry or {}
    root = ET.Element("gexf", {"xmlns": GEXF_NS, "version": "1.3"})
    meta = ET.SubElement(root, "meta")
    ET.SubElement(meta, "creator").text = "linkgraph.store.export"
    ET.SubElement(meta, "description").text = (f"Company links knowable at {cutoff.isoformat()}"
                                               + (f"; communities by {method}" if method else ""))
    graph = ET.SubElement(root, "graph", {"mode": "static", "defaultedgetype": "directed"})
    for cls, fields in (("node", (("kind", "string"), ("sector", "string"), ("sic", "string"), ("community", "integer"))),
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
        sic, description = industry.get(node, (None, None))
        element = ET.SubElement(nodes, "node", {"id": node, "label": names[node]})
        values(element, {"kind": "issuer" if node.startswith("business:") else "counterparty",
                         "sector": description or "unknown", "sic": sic, "community": community.get(node)})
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


def export(store: Store, cutoff: datetime, out: Path, include_owns: bool = False, include_prose: bool = False,
           method: str = "auto", semantic: Semantic | None = None, industry: Mapping[str, tuple[str, str]] | None = None,
           peel: bool = True) -> tuple[list[Edge], dict[str, str], dict[str, int], str]:
    links = edges(store, cutoff, include_owns, include_prose, semantic)
    nodes = {n for link in links for n in (link.source, link.target)}
    names = labels(store, cutoff, nodes)
    community, found_by = communities(links, method, peel)
    gexf(links, names, community, cutoff, found_by, industry).write(out, encoding="utf-8", xml_declaration=True)
    return links, names, community, found_by


def add_semantic_options(parser: argparse.ArgumentParser) -> None:
    """The filter is on unless --no-semantic turns it off."""
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--semantic", nargs="?", const="", default="", metavar="MODEL",
                       help="the stored semantic check run whose denied links are hidden, by its MODEL or MODEL@PROMPT; "
                            "needed only if the graph stores several")
    group.add_argument("--no-semantic", dest="semantic", action="store_const", const=None,
                       help="show every link, those the semantic check denies included")


def chosen_semantic(store: Store, wanted: str | None) -> Semantic | None:
    """`chosen_run` for a command line.

    Raises:
        SystemExit: no run, or more than one, matches."""
    try:
        return chosen_run(store.db, wanted)
    except LinkgraphError as error:
        raise SystemExit(f"{error}; --no-semantic shows every link unfiltered") from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--cutoff", required=True, help="YYYY-MM-DD (start of day, UTC) or an ISO time")
    parser.add_argument("--out", type=Path, help="default: semis_<cutoff>.gexf next to the database")
    parser.add_argument("--include-owns", action="store_true", help="also export Exhibit 21 ownership edges")
    parser.add_argument("--include-prose-roles", action="store_true", help="also export competitor and partner edges")
    parser.add_argument("--communities", choices=("auto", "leiden", "louvain"), default="auto",
                        help="auto: Leiden when igraph and leidenalg are installed, else Louvain (default: %(default)s)")
    parser.add_argument("--whole-graph", action="store_true",
                        help="find communities on the whole present supply graph, not on its 2-core with leaves attached after")
    add_semantic_options(parser)
    args = parser.parse_args(argv)
    if not args.db.exists():
        print(f"{args.db} not found; build it with python -m linkgraph.store.load", file=sys.stderr)
        return 1
    cutoff = parse_cutoff(args.cutoff)
    store = Store(str(args.db))
    semantic = chosen_semantic(store, args.semantic) if args.semantic is not None else None
    suffix = ("_owns" if args.include_owns else "") + ("_prose" if args.include_prose_roles else "") \
        + ("_semantic" if semantic else "")
    out = args.out or args.db.parent / f"semis_{args.cutoff[:10]}{suffix}.gexf"
    industry = industries(company_master.load(), company_master.submission_histories(), cutoff)
    links, names, community, found_by = export(store, cutoff, out, args.include_owns, args.include_prose_roles,
                                               args.communities, semantic, industry, not args.whole_graph)
    print(f"cutoff {cutoff.isoformat()}: {len(names)} nodes, {len(links)} edges")
    print("edges: " + ", ".join(f"{k} {v}" for k, v in sorted(Counter((e.type, e.status) for e in links).items())))
    sizes = Counter(community.values())
    print(f"communities: {len(sizes)}, by {found_by}; {len(names) - len(community)} nodes have no active or stale supply link")
    for index, size in sorted(sizes.items(), key=lambda item: (-item[1], item[0]))[:5]:
        members = sorted((n for n, c in community.items() if c == index), key=lambda n: (not n.startswith("business:"), n))
        print(f"  {index}: {size} nodes, e.g. {', '.join(names[n] for n in members[:6])}")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
