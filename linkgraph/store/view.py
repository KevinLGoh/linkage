"""Write the graph as knowable at a series of cutoffs to one self-contained HTML page: an interactive network with a time
slider, and for every link the quoted evidence visible at the chosen cutoff.

    python -m linkgraph.store.view [PAGE | --list-pages] [--db PATH] [--out FILE.html]
                                   [--cutoffs YYYY-MM-DD ...] [--include-owns]
                                   [--communities auto|leiden|louvain] [--whole-graph] [--manifest FILE.json ...] [--jobs N]
                                   [--semantic [MODEL] | --no-semantic]

Without `--cutoffs`, the cutoffs are 1 January of every year from the year the first filing became available to the year
after the last. The first sees nothing and the last sees every filing, so a year range from the first to the last spans
every filing. Each cutoff's edges, statuses, evidence counts and exposures are
`export.edges()` at that cutoff, and its evidence is the claims of that cutoff's `State`, so moving the slider back never
shows a later filing. Customer and supplier edges always appear; rivals and partners named in prose are in the page behind a
switch, and `owns` edges only with `--include-owns`, behind the same switch. The data is compressed, and each part is read
only when the view needs it (`view_pack.py`). Communities are found, as in the Gephi export, on the active and
stale customer and supplier edges alone, afresh at each cutoff; a community takes the colour of its most central company,
which keeps that colour while it stays in the graph, so a colour follows a company through time without using later data,
and each community records which earlier ones its members came from. Each is described by its filers' SEC industries, its most connected members and its central
links. Each claim links to its own document on sec.gov with a text
fragment that opens the filing at its quote (`fragments.py`), checked against the saved copy named in the manifests; the
filings are read in `--jobs` processes. The assertions the stored semantic check denies are left out, as in the Gephi
export, unless `--no-semantic` is given. The page loads nothing from the network; its
heading font, Outfit, is built in.

The page itself is a React app in `frontend/`, built once to a single HTML file with `npm install && npm run build`
there; this module fills that file's title and data and needs no Node to do so."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from . import fragments
from ..core.errors import LinkgraphError
from ..reference import gleif
from ..reference.names import legal_forms_of, without_legal_form, words
from ..annotation import corpora
from . import master as company_master
from .company_reference import filing_profile, load_logos, sec_reference
from .communities import PRESENT_STATUSES, SUPPLY_TYPES, describe, present_supply_pairs, supply_communities
from .export import (Edge, add_semantic_options, chosen_semantic, edges, industries, known_as, names, parse_cutoff,
                     registrant_known)
from .load import ANNOTATION, DEFAULT_DB, SUCCESSIONS
from .temporal import STALE_AFTER, Semantic, State, Store, read_unnamed
from .view_pack import pack

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
BUILT = FRONTEND / "dist" / "index.html"
VIEW_SUFFIX = "_view.html"
SEMANTIC_VIEW_SUFFIX = "_semantic_view.html"
COMMUNITY_TYPES = SUPPLY_TYPES
PAGE_TITLE = "Linkage: company links from SEC filings"
# `--start` with this opens the page on the whole network.
WHOLE_NETWORK = "network"
# A few other names are enough to find a company by; the label is always searched.
MAX_ALIASES = 5
MAX_SPELLINGS = 6
# The files `resolve_semis.fetch` saves, without which no name resolves to a registrant.
SEC_NAME_LISTS = ("company_tickers.json", "cik-lookup-data.txt")
# Reading each filing's HTML is the slow part; it is CPU-bound, so it runs in processes.
DEFAULT_JOBS = min(8, os.cpu_count() or 1)
# The length of PALETTE in frontend/src/data.ts, which must stay in step with it.
PALETTE_SIZE = 12


def default_cutoffs(store: Store) -> list[datetime]:
    first, last = store.db.execute("SELECT min(available_at), max(available_at) FROM documents").fetchone()
    if first is None:
        return []
    start, end = datetime.fromisoformat(first).year, datetime.fromisoformat(last).year + 1
    return [datetime(year, 1, 1, tzinfo=timezone.utc) for year in range(start, end + 1)]


def filings(manifests: Iterable[Path]) -> dict[str, dict[str, Any]]:
    """Each document id's company, accession and primary document address, from the fetch manifests that exist, with
    every document of the filing: its type, address and saved copy (`path`, absolute, never written into the page). A slot
    in a later manifest replaces the same slot in an earlier one."""
    out: dict[str, dict[str, Any]] = {}
    for path in manifests:
        if not path.exists():
            continue
        for slot, entry in json.loads(path.read_text(encoding="utf-8")).get("slots", {}).items():
            documents = entry.get("documents") or []
            form = entry.get("form") or "10-K"
            primary = next((d for d in documents if (d.get("type") or "").startswith(form)), documents[0] if documents else {})
            out[slot] = {key: value for key, value in (("company", entry.get("company")), ("accession", entry.get("accession")),
                                                         ("url", primary.get("url")), ("form", primary.get("type")))
                         if value}
            out[slot]["files"] = [{"type": d.get("type", ""), "url": d.get("url"), "path": str(path.parent / d["path"]) if d.get("path") else None}
                                  for d in documents if d.get("url")]
    return out


def _sec(url: str | None) -> bool:
    return isinstance(url, str) and url.startswith("https://www.sec.gov/")


def _place_filing(task: tuple[str, str, list[tuple[int, str, str | None]], list[tuple[int, str, str | None]]]
                  ) -> tuple[str, list[tuple[int, int, str | None, bool | None]], str | None]:
    """One filing's claims placed in its documents: for each claim, the document index, the text directive and whether it
    was checked; or the error that stopped the filing. Runs in a worker process, so it takes and returns plain values."""
    document, form, files, held = task
    texts: dict[str, tuple[str, str] | None] = {}

    def text_of(path: str | None) -> tuple[str, str] | None:
        if path not in texts:
            try:
                text = fragments.document_text(Path(path).read_text(encoding="utf-8", errors="replace")) if path else None
            except OSError:
                text = None
            texts[path] = None if text is None else (text, text.lower())
        return texts[path]

    try:
        out = []
        for claim_id, quote, method in held:
            preferred = "EX-21" if method == "ex21" else form
            order = sorted(files, key=lambda file: (not file[1].startswith(preferred), file[0]))
            if method == "xbrl":
                # An XBRL claim quotes a member name, which is not text on the page; its link opens the filing itself.
                out.append((claim_id, order[0][0], None, None))
                continue
            placed = None
            for index, _, path in order:
                read = text_of(path)
                if read is not None:
                    found = fragments.place(quote, *read)
                    if found.located:
                        placed = (index, found)
                        break
            if placed is None:
                placed = (order[0][0], fragments.place(quote, ""))
            out.append((claim_id, placed[0], placed[1].selector.directive(), placed[1].located))
        return document, out, None
    except Exception as error:  # one unreadable filing must not stop the others; the caller reports it
        return document, [], f"{type(error).__name__}: {error}"


def place_claims(claims: dict[int, dict[str, Any]], known: dict[str, dict[str, Any]], jobs: int = 1) -> list[str]:
    """Give each claim the filing document its quote is in (`file`, an index into its filing's `files`) and the text
    directive that opens it there (`fragment`, with `located` false when no selector was checked against the saved copy).
    An Exhibit 21 row is looked for in the EX-21 first, anything else in the primary filing first. Filings run in `jobs` processes,
    one task each, and results are applied by claim id, so the output does not depend on `jobs`. Returns each filing that
    failed, with its error; its claims keep no link."""
    by_document: dict[str, list[tuple[int, str, str | None]]] = {}
    for claim_id, claim in sorted(claims.items()):
        by_document.setdefault(claim["document_id"], []).append((claim_id, claim["quote"], claim.get("method")))
    tasks = []
    for document, held in sorted(by_document.items()):
        filing = known.get(document, {})
        files = [(i, str(f.get("type", "")), f.get("path")) for i, f in enumerate(filing.get("files", []))
                 if _sec(f.get("url"))]
        if files:
            tasks.append((document, filing.get("form") or "10-K", files, held))
    failures = []
    results = None
    if jobs > 1 and len(tasks) > 1:
        try:
            with ProcessPoolExecutor(max_workers=jobs) as pool:
                results = list(pool.map(_place_filing, tasks, chunksize=4))
        except (OSError, NotImplementedError) as error:
            # Some sandboxes refuse the semaphores a process pool needs; the work is the same in one process.
            failures.append(f"worker processes unavailable ({type(error).__name__}: {error}); ran in one process")
    if results is None:
        results = [_place_filing(task) for task in tasks]
    for document, placed, error in results:
        if error:
            failures.append(f"{document}: {error}")
        for claim_id, file, directive, located in placed:
            claims[claim_id]["file"] = file
            if directive is not None:
                claims[claim_id]["fragment"], claims[claim_id]["located"] = directive, located
    return failures


def _fold(name: str) -> str:
    """A name's letters and digits without "the" or the legal forms at its end, which the page's search ignores too."""
    words = "".join(c if c.isalnum() else " " for c in name.casefold()).split()
    return "".join(without_legal_form([w for w in words if w != "the"]) or words)


def legal_forms_in(nodes: Iterable[Mapping[str, Any]]) -> list[str]:
    """The legal forms the nodes' names end in, by the ISO 20275 list, so the page's search can leave them out."""
    names = {name for node in nodes for name in (node["label"], *node.get("aliases", []))}
    return sorted({" ".join(form) for name in names for form in legal_forms_of(name)})


def aliases_of(label: str, tickers: Iterable[str], named: Iterable[str]) -> list[str]:
    """Up to `MAX_ALIASES` other names to search a company by, tickers first. A name that adds nothing to its label or to
    one already kept, by letters and digits alone, without legal forms, or as a prefix either way, is dropped, since
    searching the label already finds it. A ticker is dropped only when it is the same, since an exact ticker match
    ("ON") ranks above the many names it begins."""
    kept: list[str] = []
    folded = [_fold(label)]
    for ticker, name in (*((True, t) for t in tickers), *((False, n) for n in named)):
        key = _fold(name)
        if key and not any(key == other or not ticker and (key.startswith(other) or other.startswith(key))
                           for other in folded if other):
            kept.append(name)
            folded.append(key)
        if len(kept) == MAX_ALIASES:
            break
    return kept


def spellings_of(label: str, spelled: Iterable[str]) -> tuple[list[str], int]:
    """The first `MAX_SPELLINGS` other ways the filings write a company's name, most used first, for the page to show, and
    how many more there are. Unlike `aliases_of`, a spelling that begins with the label stays, since it shows how a filing
    wrote the name; only one that differs from the label or a kept spelling in case or punctuation alone is dropped."""
    def key(name: str) -> str:
        return "".join(c for c in name.casefold() if c.isalnum())

    seen, kept = {key(label)}, []
    for name in spelled:
        if key(name) and key(name) not in seen:
            seen.add(key(name))
            kept.append(name)
    return kept[:MAX_SPELLINGS], max(0, len(kept) - MAX_SPELLINGS)


class CentralColours:
    """Gives each community the colour of its most central company. A company is given a colour the first time it is a
    community's most central member and keeps it, at every later cutoff where it is central, until it leaves the graph.
    The page shows colour `c` as palette entry `c % PALETTE_SIZE`. A colour number is never given twice, so lineage can
    name a community by its colour, but palette entries are reused: a new colour takes an entry no community at this
    cutoff shows, and, while it can, none still held by a company in the graph, then the one shown longest ago. With more
    held colours than entries, two central companies can hold one entry; when both lead a community at one cutoff, the
    larger community keeps it and the other company is given a new colour."""

    def __init__(self) -> None:
        self.held: dict[str, int] = {}
        self.last_shown: dict[int, int] = {}
        self.cutoffs_seen = 0
        self.next_colour = 0

    def assign(self, central: Mapping[int, str], sizes: Mapping[int, int], present: Iterable[str]) -> dict[int, int]:
        present = set(present)
        self.held = {company: colour for company, colour in self.held.items() if company in present}
        colours: dict[int, int] = {}
        shown: set[int] = set()
        fresh = []
        for index in sorted(central, key=lambda i: (-sizes[i], i)):
            colour = self.held.get(central[index])
            if colour is None or colour % PALETTE_SIZE in shown:
                fresh.append(index)
                continue
            colours[index] = colour
            shown.add(colour % PALETTE_SIZE)
        leading = set(central.values())
        for index in fresh:
            reserved = {colour % PALETTE_SIZE for company, colour in self.held.items() if company not in leading}
            free = set(range(PALETTE_SIZE)) - shown or set(range(PALETTE_SIZE))
            entry = min(free - reserved or free, key=lambda e: (self.last_shown.get(e, -1), e))
            colour = self.next_colour + (entry - self.next_colour) % PALETTE_SIZE
            self.next_colour = colour + 1
            self.held[central[index]] = colours[index] = colour
            shown.add(entry)
        for entry in shown:
            self.last_shown[entry] = self.cutoffs_seen
        self.cutoffs_seen += 1
        return colours


def _lineage(members: dict[int, list[str]], colours: dict[int, int], previous: dict[str, int]) -> dict[int, dict[str, Any]]:
    """Where each community's members were at the cutoff before: `from`, each earlier colour and how many members it gave,
    most first; `new`, how many were in no earlier community; and `split_with`, the other communities now holding members of
    the earlier community this one drew most from, so a split shows on every part and a merger as several `from` colours."""
    drawn = {index: Counter(previous[n] for n in nodes if n in previous) for index, nodes in members.items()}
    out = {}
    for index, nodes in members.items():
        sources = sorted(drawn[index].items(), key=lambda item: (-item[1], item[0]))
        main = sources[0][0] if sources else None
        split = sorted(((colours[other], drawn[other][main]) for other in members if other != index and drawn[other][main]),
                       key=lambda item: (-item[1], item[0])) if main is not None else []
        out[index] = {"from": [list(item) for item in sources], "new": sum(1 for n in nodes if n not in previous),
                      "split_with": [list(item) for item in split]}
    return out


def payload(store: Store, cutoffs: list[datetime], include_owns: bool = False, method: str = "auto",
            documents: dict[str, dict[str, Any]] | None = None, jobs: int = 1, semantic: Semantic | None = None,
            industry: Callable[[datetime], Mapping[str, tuple[str, str]]] | None = None, peel: bool = True,
            known: Callable[[datetime], Mapping[str, tuple[list[str], list[str]]]] | None = None,
            registrants: Callable[[datetime], Mapping[str, str]] | None = None,
            submissions: Mapping[str, Mapping[str, Any]] | None = None,
            parents: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None) -> dict[str, Any]:
    """Everything the page shows; with `semantic`, from only the assertions that semantic check run does not deny. Snapshots
    hold, per cutoff, the nodes and edges visible then, but never ownership: `include_owns` adds that as `owns`, with its own
    claims and, per cutoff, its edges and the nodes only they reach. Every quote, document and claim is stored once and named
    by id, and only those some snapshot cites are included. `failures` names each filing
    whose quotes could not be placed. `industry` gives each filer's SIC code and description at a cutoff (`industries`)
    to describe communities with; without it they are described by their members alone. `peel` is as in
    `supply_communities`. Each node's `aliases`, left out when it has none, are the other names it can be searched by at
    that cutoff, its `full_name` the name with its legal form where the label leaves that out, and its `spellings` and `more_spellings` the other ways the filings write its name (`spellings_of`): `known` gives tickers and EDGAR names (`known_as`), and the evidence visible then gives the rest. The first
    reference ticker, when available, is also written separately for display. `registrants`
    maps a counterparty node to the SEC registrant it is at a cutoff (`cik:` id), written as its `cik`, so the page can tell a
    registrant whose filings are not loaded from a company that is not one. `parents`, GLEIF's by LEI
    (`gleif.saved_parents`), gives `owners`: each company's owner today, whatever the cutoff (`gleif.current_owners`)."""
    types = {row[0] for row in store.db.execute("SELECT DISTINCT type FROM relationships")}
    snapshots, cited, owned, owned_cited = [], set(), [], set()
    previous: dict[str, int] = {}
    palette = CentralColours()
    for cutoff in sorted(cutoffs):
        states = {state.relationship_id: state for state in store.snapshot(cutoff, semantic)}
        visible = edges(store, cutoff, include_owns, include_prose=True, semantic=semantic)
        links = [link for link in visible if link.type != "owns"]
        owns = [link for link in visible if link.type == "owns"]
        nodes = sorted(_ends(links))
        only_owned = sorted(_ends(owns) - set(nodes))
        label, spelled, full = names(store, cutoff, {*nodes, *only_owned})
        other_names = known(cutoff) if known else {}
        cik_of = registrants(cutoff) if registrants else {}
        community, found_by = supply_communities(links, method, peel)
        sectors = {node: description for node, (_, description) in (industry(cutoff) if industry else {}).items() if description}
        described = describe(community, present_supply_pairs(links), sectors)
        colours = palette.assign({index: summary["central"][0] for index, summary in described.items()},
                                 {index: summary["size"] for index, summary in described.items()}, nodes)
        colour_of = {node: colours[index] for node, index in community.items()}
        members: dict[int, list[str]] = {}
        for node, index in sorted(community.items()):
            members.setdefault(index, []).append(node)
        lineage = _lineage(members, colours, previous)
        previous = colour_of
        link_id = {}
        for link in sorted(links, key=lambda e: (e.source, e.target, e.type)):
            if link.type in COMMUNITY_TYPES and link.status in PRESENT_STATUSES:
                link_id.setdefault(tuple(sorted((link.source, link.target))), link.relationship_id)
        groups = []
        for index, summary in sorted(described.items()):
            groups.append({"id": index, "colour": colours[index], **summary,
                           "links": [link_id[tuple(pair)] for pair in summary["links"]], **lineage[index]})
        rows = _rows(links, states)
        cited.update(claim for row in rows for claim in row["claims"])
        if include_owns:
            # Kept apart from the snapshot, so the page without it is the same page, down to its communities' colours.
            owned.append({"nodes": [_node(node, label[node], None, None, other_names.get(node), spelled[node], cik_of.get(node),
                                          full.get(node)) for node in only_owned], "edges": _rows(owns, states)})
            owned_cited.update(claim for row in owned[-1]["edges"] for claim in row["claims"])
        snapshots.append({
            "cutoff": cutoff.astimezone(timezone.utc).isoformat(timespec="seconds"), "communities_by": found_by,
            "communities": groups, "nodes": [_node(node, label[node], community.get(node), colour_of.get(node),
                                                    other_names.get(node), spelled[node], cik_of.get(node),
                                                    full.get(node)) for node in nodes],
            "edges": rows})
    claims, used_documents = {}, set()
    for chunk in _chunks(sorted(cited | owned_cited), 500):
        marks = ",".join("?" * len(chunk))
        for row in store.db.execute(
                "SELECT a.id, a.document_id, a.kind, a.method, a.role, a.source_status, a.exposure, a.quote, a.source_check, "
                f"a.valid_from, a.valid_to, a.raw_issuer, a.raw_counterparty FROM assertions a WHERE a.id IN ({marks})", chunk):
            claims[row["id"]] = {key: row[key] for key in row.keys() if key != "id" and row[key] is not None}
            used_documents.add(row["document_id"])
    known = documents or {}
    failures = place_claims(claims, known, jobs)
    # The record of unnamed customers and suppliers: the page lists, under each filer, those filed by the cutoff it shows.
    unnamed = [{key: value for key, value in vars(found).items() if value is not None and key not in ("model", "prompt_version")}
               for found in read_unnamed(store.db, semantic)]
    used_documents.update(found["document_id"] for found in unnamed)
    docs = {}
    for row in store.db.execute("SELECT id, published_at, available_at FROM documents ORDER BY id"):
        if row["id"] in used_documents:
            filing = {key: value for key, value in known.get(row["id"], {}).items() if key != "files"}
            if "files" in known.get(row["id"], {}):
                # Local paths stay out of the page: only each document's type and address are written.
                filing["files"] = [{"type": f["type"], "url": f["url"]} for f in known[row["id"]]["files"]]
            cover = filing_profile(known.get(row["id"], {}))
            if cover:
                filing["profile"] = cover
            docs[row["id"]] = {"published_at": row["published_at"], "available_at": row["available_at"], **filing}
    used_ciks = {node["cik"] for snapshot in [*snapshots, *owned] for node in snapshot["nodes"] if "cik" in node}
    references = {cik: fields for cik in sorted(used_ciks)
                  if (fields := sec_reference((submissions or {}).get(cik, {})))}
    shown = {node["id"] for snapshot in snapshots for node in snapshot["nodes"]}
    owners = gleif.current_owners({node: leis for node, leis in store.leis().items() if node in shown}, parents or {})
    by_id = {str(k): v for k, v in sorted(claims.items())}
    return {"types": sorted(t for t in types if include_owns or t != "owns"),
            "community_types": list(COMMUNITY_TYPES), "snapshots": snapshots,
            "legal_forms": legal_forms_in(node for snapshot in [*snapshots, *owned] for node in snapshot["nodes"]),
            "claims": {k: v for k, v in by_id.items() if int(k) in cited}, "documents": docs, "failures": failures, "unnamed": unnamed,
            **({"owns": {"snapshots": owned, "claims": {k: v for k, v in by_id.items() if int(k) in owned_cited}}}
               if include_owns else {}),
            **({"company_reference": references} if references else {}),
            **({"owners": owners} if owners else {}),
            "stale_after_days": STALE_AFTER.days}


def _ends(links: Iterable[Edge]) -> set[str]:
    return {node for link in links for node in (link.source, link.target)}


def _rows(links: Iterable[Edge], states: Mapping[int, State]) -> list[dict[str, Any]]:
    """Each link as the page holds it, with the claims visible at its cutoff."""
    rows = []
    for link in sorted(links, key=lambda e: (e.source, e.target, e.type)):
        state = states[link.relationship_id]
        rows.append({"id": link.relationship_id, "source": link.source, "target": link.target, "type": link.type,
                     "status": link.status, "evidence_count": link.evidence_count, "exposure": link.exposure,
                     "valid_from": state.valid_from, "valid_to": state.valid_to,
                     "last_confirmed_at": link.last_confirmed_at, "claims": list(state.claims)})
    return rows


def registrants_of(store: Store, parents: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None) -> Callable[[datetime], dict[str, str]] | None:
    """Each name node's SEC registrant at a cutoff, from the research SecurityMap (`research/securities.py`), which reads
    only files under `linkgraph/annotation/`; None when SEC's name lists are not saved there, as in a fresh checkout. A
    cutoff's answer is kept, as `known` and the payload both ask for it."""
    # Imported here: the research package imports the store, so a module-level import would be circular.
    from ..annotation import resolve_semis
    from ..research import securities

    if not all((resolve_semis.NAMES / name).is_file() for name in SEC_NAME_LISTS):
        return None

    found = securities.checked_mentions(store)
    # A firm of several names that another group owns is not the registrant one of them resolves to: Arrow's Richardson
    # RFPD, once "Richardson Electronics", which is also another company's name.
    for node, owner in gleif.current_owners(store.leis(), parents or {}).items():
        names_of = {mention.name or node for mention in found.get(node, ())}
        if len(names_of) > 1 and not any(name.removeprefix("name:").split("-")[0] == words(owner["name"])[0] for name in names_of):
            del found[node]
    registrant_map = securities.RegistrantMap({}, found, securities.filing_lives())
    cache: dict[datetime, dict[str, str]] = {}

    def at(cutoff: datetime) -> dict[str, str]:
        if cutoff not in cache:
            cache[cutoff] = {node: cik for node in registrant_map.name_nodes()
                             if (cik := registrant_map.name_security_at(node, cutoff))}
        return cache[cutoff]
    return at


def successions_of(master: company_master.Master, path: Path = SUCCESSIONS) -> dict[str, dict[str, str]]:
    """Each filer another took over, by node: the successor's node and name, and the date of the filing that says so. They come
    from the reorganisation filings `annotation/successions.py` reads that two registrants could have preceded: the one that
    is another business's, as Broadcom Corporation was when Avago took its name."""
    if not path.exists():
        return {}
    business = {i.value: i.entity_id for i in master.identifiers if i.scheme == "cik"}
    out = {}
    for event in json.loads(path.read_text(encoding="utf-8"))["ambiguous"]:
        successor = business.get(event["successor_cik"])
        for candidate in event["candidates"] if successor else ():
            gone = business.get(candidate["cik"])
            if gone and gone != successor and candidate.get("deregistration"):
                out[f"business:{gone}"] = {"id": f"business:{successor}", "date": event["filing_date"]}
    return out


def _node(node: str, label: str, community: int | None, colour: int | None,
          known: tuple[list[str], list[str]] | None, spelled: list[str], cik: str | None,
          full: str | None = None) -> dict[str, Any]:
    issuer = node.startswith("business:")
    out = {"id": node, "label": label, "kind": "issuer" if issuer else "counterparty", "community": community, "colour": colour}
    if full:
        out["full_name"] = full
    tickers, names = known or ([], [])
    aliases = aliases_of(label, tickers, [*names, *spelled])
    if aliases:
        out["aliases"] = aliases
    spellings, more = spellings_of(label, (name for name in spelled if name != full))
    if spellings:
        out["spellings"] = spellings
    if more:
        out["more_spellings"] = more
    if tickers:
        out["ticker"] = tickers[0]
    if cik:
        out["cik"] = cik.removeprefix("cik:")
    return out


def _chunks(items: list[int], size: int) -> Iterable[list[int]]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


def unbuilt(template: Path) -> str:
    return f"{template} not found; build the viewer with `npm install && npm run build` in {FRONTEND}"


def page(data: dict[str, Any], title: str, template: Path = BUILT) -> str:
    """The built viewer with its title and compressed data (`view_pack`) filled in. Every `<` in the data is written as
    `\\u003c`, so no quote from a filing can close or comment out the script element that holds it.

    Raises:
        FileNotFoundError: the viewer has not been built.
        ValueError: the template does not hold each marker exactly once.
    """
    if not template.exists():
        raise FileNotFoundError(unbuilt(template))
    html = template.read_text(encoding="utf-8")
    encoded = json.dumps(pack(data), ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    # The data goes in first: with every `<` escaped it cannot hold the title marker, while a title could hold `/*DATA*/`.
    parts = {"/*DATA*/": encoded, "<!--TITLE-->": title.replace("&", "&amp;").replace("<", "&lt;")}
    for marker in parts:
        if html.count(marker) != 1:
            raise ValueError(f"{template} holds {marker} {html.count(marker)} times, not once")
    for marker, text in parts.items():
        html = html.replace(marker, text, 1)
    return html


def most_linked_filer(snapshot: Mapping[str, Any], since: str = "") -> str | None:
    """The filer with the most active and stale customer and supplier links confirmed since then, which the page draws first."""
    filers = {node["id"] for node in snapshot["nodes"] if node["kind"] == "issuer"}
    links = Counter(node for edge in snapshot["edges"] if edge["type"] in COMMUNITY_TYPES and edge["status"] in PRESENT_STATUSES
                    and (edge["last_confirmed_at"] or "") >= since
                    for node in (edge["source"], edge["target"]) if node in filers)
    return min(links, key=lambda node: (-links[node], node), default=None)


def write(store: Store, cutoffs: list[datetime], out: Path, include_owns: bool = False, method: str = "auto",
          documents: dict[str, dict[str, Any]] | None = None, title: str = PAGE_TITLE, jobs: int = 1,
          semantic: Semantic | None = None, industry: Callable[[datetime], Mapping[str, tuple[str, str]]] | None = None,
          peel: bool = True, template: Path = BUILT,
          known: Callable[[datetime], Mapping[str, tuple[list[str], list[str]]]] | None = None,
          registrants: Callable[[datetime], Mapping[str, str]] | None = None,
          submissions: Mapping[str, Mapping[str, Any]] | None = None, logo_catalogue: Path | None = None,
          parents: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None, start: str | None = None,
          successions: Mapping[str, Mapping[str, str]] | None = None) -> dict[str, Any]:
    """`start` is the company the page opens on, or `WHOLE_NETWORK`; without it, the filer with the most links."""
    data = payload(store, cutoffs, include_owns, method, documents, jobs, semantic, industry, peel, known, registrants, submissions,
                   parents)
    last = {node["id"]: node["label"] for snapshot in data["snapshots"] for node in snapshot["nodes"]}
    if taken := {gone: {**found, "name": last[found["id"]]} for gone, found in (successions or {}).items()
                 if gone in last and found["id"] in last}:
        data["successions"] = taken
    if logo_catalogue is not None:
        companies: dict[str, set[str]] = {}
        for snapshot in [*data["snapshots"], *data.get("owns", {}).get("snapshots", [])]:
            for node in snapshot["nodes"]:
                ciks = companies.setdefault(node["id"], set())
                if "cik" in node:
                    ciks.add(node["cik"])
        logos, warnings = load_logos(logo_catalogue, companies, documents or {})
        if logos:
            data["company_logos"] = logos
        data["failures"].extend(warnings)
    # The page opens on the filings between its first and last cutoffs.
    since = data["snapshots"][0]["cutoff"] if len(data["snapshots"]) > 1 else ""
    opening = start or most_linked_filer(data["snapshots"][-1], since) if data["snapshots"] else None
    if opening and opening != WHOLE_NETWORK:
        if not any(node["id"] == opening for node in data["snapshots"][-1]["nodes"]):
            raise LinkgraphError(f"{opening} is not a company in the last cutoff, so the page cannot open on it")
        data["start"] = opening
    data["generated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    out.write_text(page(data, title, template), encoding="utf-8")
    return data


def _database_for_page(page: Path) -> Path:
    suffix = SEMANTIC_VIEW_SUFFIX if page.name.endswith(SEMANTIC_VIEW_SUFFIX) else VIEW_SUFFIX
    return page.with_name(f"{page.name.removesuffix(suffix)}.sqlite")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("page", nargs="?", metavar="PAGE", help="viewer filename in the graph directory")
    selection.add_argument("--list-pages", action="store_true", help="list existing viewer pages with a matching database")
    parser.add_argument("--build-frontend", action="store_true", help="build the frontend before exporting the page")
    parser.add_argument("--db", type=Path, help="graph database (default: semis.sqlite in the graph directory)")
    parser.add_argument("--out", type=Path, help="default: <database name>_view.html next to the database")
    parser.add_argument("--cutoffs", nargs="+", help="YYYY-MM-DD (start of day, UTC) or ISO times; default: each 1 January")
    parser.add_argument("--include-owns", action="store_true",
                        help="also hold Exhibit 21 ownership, which the page loads only when that link type is shown")
    parser.add_argument("--communities", choices=("auto", "leiden", "louvain"), default="auto",
                        help="auto: Leiden when igraph and leidenalg are installed, else Louvain (default: %(default)s)")
    parser.add_argument("--whole-graph", action="store_true",
                        help="find communities on the whole present supply graph, not on its 2-core with leaves attached after")
    parser.add_argument("--manifest", type=Path, nargs="*",
                        help="fetch manifests that name each filing's accession and address (default: every *_manifest.json "
                             "in the annotation folder)")
    parser.add_argument("--jobs", type=int, default=DEFAULT_JOBS,
                        help="processes that read the filings to place each quote (default: %(default)s)")
    parser.add_argument("--company-logos", type=Path,
                        help="JSON catalogue of filing-sourced company logos (default: show each company's initials)")
    parser.add_argument("--start", metavar="COMPANY", help=f"company the page opens on, such as business:nvidia, or {WHOLE_NETWORK} "
                                                           "for the whole network (default: the filer with the most links)")
    add_semantic_options(parser)
    unspecified_semantic = object()
    parser.set_defaults(semantic=unspecified_semantic)
    args = parser.parse_args(argv)
    if args.list_pages:
        for page_path in sorted(DEFAULT_DB.parent.glob(f"*{VIEW_SUFFIX}")):
            if page_path.is_file() and _database_for_page(page_path).is_file():
                print(page_path.name)
        return 0
    semantic_page = False
    if args.page is not None:
        if Path(args.page).name != args.page or not args.page.endswith(VIEW_SUFFIX):
            parser.error("PAGE must be a viewer filename ending in _view.html; use --list-pages to see existing pages")
        if args.db is not None or args.out is not None:
            parser.error("PAGE selects the database and output; omit --db and --out")
        args.out = DEFAULT_DB.with_name(args.page)
        args.db = _database_for_page(args.out)
        semantic_page = args.page.endswith(SEMANTIC_VIEW_SUFFIX)
    else:
        args.db = args.db or DEFAULT_DB
    wanted_semantic = args.semantic
    if wanted_semantic is unspecified_semantic:
        wanted_semantic = "" if semantic_page or args.page is None else None
    if args.page is not None and semantic_page != (wanted_semantic is not None):
        parser.error("use --semantic only with a _semantic_view.html page and --no-semantic only with an unfiltered page")
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    if not args.db.exists():
        print(f"{args.db} not found; build it with python -m linkgraph.store.load", file=sys.stderr)
        return 1
    if args.build_frontend:
        result = subprocess.run(["npm", "run", "build"], cwd=FRONTEND, check=False)
        if result.returncode:
            return result.returncode
    if not BUILT.exists():
        print(unbuilt(BUILT), file=sys.stderr)
        return 1
    store = Store(str(args.db))
    semantic = chosen_semantic(store, wanted_semantic) if wanted_semantic is not None else None
    if semantic_page and semantic is None:
        parser.error("the selected page needs a stored semantic check run")
    cutoffs = [parse_cutoff(text) for text in args.cutoffs] if args.cutoffs else default_cutoffs(store)
    if not cutoffs:
        print(f"{args.db} holds no documents", file=sys.stderr)
        return 1
    suffix = SEMANTIC_VIEW_SUFFIX if semantic else VIEW_SUFFIX
    out = args.out or args.db.with_name(f"{args.db.stem}{suffix}")
    manifests = corpora.saved_manifests(ANNOTATION) if args.manifest is None else args.manifest
    master, submissions = company_master.load(), company_master.submission_histories()
    parents = gleif.saved_parents()
    registrants = registrants_of(store, parents)
    if registrants is None:
        print("warning: SEC's name lists are not saved, so no counterparty is marked as a registrant; save them with "
              "python -m linkgraph.annotation.resolve_semis --fetch", file=sys.stderr)

    def known(at: datetime) -> dict[str, tuple[list[str], list[str]]]:
        found = registrant_known(registrants(at), submissions, at) if registrants else {}
        return {**found, **known_as(master, submissions, at)}

    def company_ciks(at: datetime) -> dict[str, str]:
        on = at.astimezone(timezone.utc).date().isoformat()
        matches: dict[str, set[str]] = {}
        for ident in master.identifiers:
            if ident.scheme == "cik" and ident.valid_from and ident.valid_from <= on <= (ident.valid_to or "9999"):
                matches.setdefault(f"business:{ident.entity_id}", set()).add(ident.value)
        anchors = {node: next(iter(ciks)) for node, ciks in matches.items() if len(ciks) == 1}
        return {**(registrants(at) if registrants else {}), **anchors}

    data = write(store, cutoffs, out, args.include_owns, args.communities, filings(manifests),
                 PAGE_TITLE, args.jobs, semantic, lambda at: industries(master, submissions, at),
                 not args.whole_graph, BUILT, known, company_ciks, submissions, args.company_logos,
                 parents, args.start, successions_of(master))
    for snapshot in data["snapshots"]:
        print(f"{snapshot['cutoff'][:10]}: {len(snapshot['nodes'])} nodes, {len(snapshot['edges'])} edges, "
              f"communities by {snapshot['communities_by']}")
    claims = [*data["claims"].values(), *data.get("owns", {}).get("claims", {}).values()]
    print(f"{len(claims)} quoted claims from {len(data['documents'])} filings")
    placed = [claim for claim in claims if "fragment" in claim]
    print(f"passage links: {sum(1 for claim in placed if claim['located'])} checked, "
          f"{sum(1 for claim in placed if not claim['located'])} unchecked, "
          f"{sum(1 for claim in claims if 'file' in claim and 'fragment' not in claim)} to the filing only")
    unlisted = sum("url" not in document for document in data["documents"].values())
    if unlisted:
        print(f"warning: no manifest names {unlisted} of {len(data['documents'])} filings, so their evidence has no link to "
              "sec.gov", file=sys.stderr)
    for failure in data["failures"]:
        print(f"warning: {failure}", file=sys.stderr)
    print(f"wrote {out} ({out.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
