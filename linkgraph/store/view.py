"""Write the graph as knowable at a series of cutoffs to one self-contained HTML page: an interactive network with a time
slider, and for every link the quoted evidence visible at the chosen cutoff.

    python -m linkgraph.store.view [--db PATH] [--out FILE.html] [--cutoffs YYYY-MM-DD ...] [--include-owns]
                                   [--communities auto|leiden|louvain] [--manifest FILE.json ...]

Without `--cutoffs`, the cutoffs are 1 January of every year from the year the first filing became available to the year
after the last. The first sees nothing and the last sees every filing, so a year range from the first to the last spans
every filing. Each cutoff's edges, statuses, evidence counts and exposures are
`export.edges()` at that cutoff, and its evidence is the claims of that cutoff's `State`, so moving the slider back never
shows a later filing. Customer and supplier edges always appear; rivals and partners named in prose are in the page behind a
switch, and `owns` edges only with `--include-owns`. Communities are found, as in the Gephi export, on the customer and
supplier edges alone, at each cutoff; their colours carry over from the cutoff before by greatest overlap, so a colour
follows a community through time without using later data. The page's data and behaviour load nothing from the network;
its display headings use Saira from Google Fonts when available and otherwise fall back to the system sans serif."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .communities import detect
from .export import PROSE_TYPES, Edge, edges, labels, parse_cutoff
from .load import ANNOTATION, DEFAULT_DB
from .temporal import Store

PAGE = Path(__file__).with_name("viewer")
DEFAULT_MANIFESTS = (ANNOTATION / "semis_manifest.json", ANNOTATION / "semis_all_manifest.json")
COMMUNITY_TYPES = ("supplies_to",)


def default_cutoffs(store: Store) -> list[datetime]:
    first, last = store.db.execute("SELECT min(available_at), max(available_at) FROM documents").fetchone()
    if first is None:
        return []
    start, end = datetime.fromisoformat(first).year, datetime.fromisoformat(last).year + 1
    return [datetime(year, 1, 1, tzinfo=timezone.utc) for year in range(start, end + 1)]


def filings(manifests: Iterable[Path]) -> dict[str, dict[str, str]]:
    """Each document id's company, accession and primary document address, from the fetch manifests that exist. A slot in
    a later manifest replaces the same slot in an earlier one."""
    out: dict[str, dict[str, str]] = {}
    for path in manifests:
        if not path.exists():
            continue
        for slot, entry in json.loads(path.read_text(encoding="utf-8")).get("slots", {}).items():
            documents = entry.get("documents") or []
            primary = next((d for d in documents if str(d.get("type", "")).startswith("10-K")), documents[0] if documents else {})
            out[slot] = {key: value for key, value in (("company", entry.get("company")), ("accession", entry.get("accession")),
                                                         ("url", primary.get("url")), ("form", primary.get("type")))
                         if value}
    return out


def _carry_colours(community: dict[str, int], previous: dict[str, int], next_colour: int) -> tuple[dict[int, int], int]:
    """A colour for each community: the colour of the earlier community it shares most nodes with, if no larger community
    took that colour first, else a new one. Communities are visited by size, so the largest keeps its colour."""
    members: dict[int, list[str]] = {}
    for node, index in community.items():
        members.setdefault(index, []).append(node)
    taken: set[int] = set()
    colours = {}
    for index in sorted(members, key=lambda i: (-len(members[i]), i)):
        overlap = Counter(previous[n] for n in members[index] if n in previous)
        best = min((colour for colour in overlap if colour not in taken), key=lambda c: (-overlap[c], c), default=None)
        if best is None:
            best, next_colour = next_colour, next_colour + 1
        taken.add(best)
        colours[index] = best
    return colours, next_colour


def payload(store: Store, cutoffs: list[datetime], include_owns: bool = False, method: str = "auto",
            documents: dict[str, dict[str, str]] | None = None) -> dict[str, Any]:
    """Everything the page shows. Snapshots hold, per cutoff, the nodes and edges visible then; every quote, document and
    claim is stored once and named by id, and only those some snapshot cites are included."""
    types = {row[0] for row in store.db.execute("SELECT DISTINCT type FROM relationships")}
    snapshots, cited = [], set()
    previous: dict[str, int] = {}
    next_colour = 0
    for cutoff in sorted(cutoffs):
        states = {state.relationship_id: state for state in store.snapshot(cutoff)}
        links: list[Edge] = edges(store, cutoff, include_owns, include_prose=True)
        nodes = sorted({n for link in links for n in (link.source, link.target)})
        names = labels(store, cutoff, set(nodes))
        supply = [link for link in links if link.type in COMMUNITY_TYPES]
        community, found_by = detect({n for link in supply for n in (link.source, link.target)},
                                     [(link.source, link.target, max(1, link.evidence_count)) for link in supply], method)
        colours, next_colour = _carry_colours(community, previous, next_colour)
        colour_of = {node: colours[index] for node, index in community.items()}
        previous = colour_of
        rows = []
        for link in sorted(links, key=lambda e: (e.source, e.target, e.type)):
            state = states[link.relationship_id]
            cited.update(state.claims)
            rows.append({"id": link.relationship_id, "source": link.source, "target": link.target, "type": link.type,
                         "status": link.status, "evidence_count": link.evidence_count, "exposure": link.exposure,
                         "valid_from": state.valid_from, "valid_to": state.valid_to,
                         "last_confirmed_at": link.last_confirmed_at, "claims": list(state.claims)})
        snapshots.append({
            "cutoff": cutoff.astimezone(timezone.utc).isoformat(timespec="seconds"), "communities_by": found_by,
            "nodes": [{"id": node, "label": names[node], "kind": "issuer" if node.startswith("business:") else "counterparty",
                       "community": community.get(node), "colour": colour_of.get(node)} for node in nodes],
            "edges": rows})
    claims, used_documents = {}, set()
    for chunk in _chunks(sorted(cited), 500):
        marks = ",".join("?" * len(chunk))
        for row in store.db.execute(
                "SELECT a.id, a.document_id, a.kind, a.method, a.role, a.source_status, a.exposure, a.quote, a.source_check, "
                f"a.valid_from, a.valid_to, a.raw_issuer, a.raw_counterparty FROM assertions a WHERE a.id IN ({marks})", chunk):
            claims[row["id"]] = {key: row[key] for key in row.keys() if key != "id" and row[key] is not None}
            used_documents.add(row["document_id"])
    known = documents or {}
    docs = {}
    for row in store.db.execute("SELECT id, published_at, available_at FROM documents ORDER BY id"):
        if row["id"] in used_documents:
            docs[row["id"]] = {"published_at": row["published_at"], "available_at": row["available_at"], **known.get(row["id"], {})}
    return {"types": sorted(t for t in types if include_owns or t != "owns"),
            "prose_types": list(PROSE_TYPES), "community_types": list(COMMUNITY_TYPES), "include_owns": include_owns,
            "snapshots": snapshots, "claims": {str(k): v for k, v in sorted(claims.items())}, "documents": docs}


def _chunks(items: list[int], size: int) -> Iterable[list[int]]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


def page(data: dict[str, Any], title: str) -> str:
    """The template with its styles, script and data inlined. Every `<` in the data is written as `\\u003c`, so no quote
    from a filing can close or comment out the script element that holds it."""
    template = (PAGE / "index.html").read_text(encoding="utf-8")
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    parts = {"/*STYLES*/": (PAGE / "styles.css").read_text(encoding="utf-8"),
             "/*GRAPH*/": (PAGE / "graph.js").read_text(encoding="utf-8"),
             "/*SCRIPT*/": (PAGE / "app.js").read_text(encoding="utf-8"),
             "/*DATA*/": encoded, "<!--TITLE-->": title.replace("&", "&amp;").replace("<", "&lt;")}
    for marker, text in parts.items():
        if marker not in template:
            raise ValueError(f"viewer template lacks {marker}")
        template = template.replace(marker, text, 1)
    return template


def write(store: Store, cutoffs: list[datetime], out: Path, include_owns: bool = False, method: str = "auto",
          documents: dict[str, dict[str, str]] | None = None, title: str = "Company links") -> dict[str, Any]:
    data = payload(store, cutoffs, include_owns, method, documents)
    data["title"] = title
    data["generated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    out.write_text(page(data, title), encoding="utf-8")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out", type=Path, help="default: <database name>_view.html next to the database")
    parser.add_argument("--cutoffs", nargs="+", help="YYYY-MM-DD (start of day, UTC) or ISO times; default: each 1 January")
    parser.add_argument("--include-owns", action="store_true", help="also show Exhibit 21 ownership edges")
    parser.add_argument("--communities", choices=("auto", "leiden", "louvain"), default="auto",
                        help="auto: Leiden when igraph and leidenalg are installed, else Louvain (default: %(default)s)")
    parser.add_argument("--manifest", type=Path, nargs="*", default=list(DEFAULT_MANIFESTS),
                        help="fetch manifests that name each filing's accession and address (default: the semiconductor ones)")
    args = parser.parse_args(argv)
    if not args.db.exists():
        print(f"{args.db} not found; build it with python -m linkgraph.store.load", file=sys.stderr)
        return 1
    store = Store(str(args.db))
    cutoffs = [parse_cutoff(text) for text in args.cutoffs] if args.cutoffs else default_cutoffs(store)
    if not cutoffs:
        print(f"{args.db} holds no documents", file=sys.stderr)
        return 1
    out = args.out or args.db.with_name(f"{args.db.stem}_view.html")
    data = write(store, cutoffs, out, args.include_owns, args.communities, filings(args.manifest),
                 f"Company links · {args.db.stem}")
    for snapshot in data["snapshots"]:
        print(f"{snapshot['cutoff'][:10]}: {len(snapshot['nodes'])} nodes, {len(snapshot['edges'])} edges, "
              f"communities by {snapshot['communities_by']}")
    print(f"{len(data['claims'])} quoted claims from {len(data['documents'])} filings")
    print(f"wrote {out} ({out.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
