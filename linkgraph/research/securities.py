"""The SecurityMap of a built graph: each node, on a date, to the SEC registrant that carried it then, or to nothing.

    python -m linkgraph.research.securities --db linkgraph/annotation/graph/semis_all.sqlite [--out FILE]

The identity is the registrant's CIK, as `cik:<10 digits>`. A CIK names a registrant, not a share class or a listing: a
registrant may have several classes, trade over the counter or abroad, or not trade at all. So whoever loads prices must
join the price source's security ids to these CIKs, by date. Today's ticker is never an identity here.

- `business:<key>`: the CIK the company master (`store/master.py`) dates for the business on that day, from its anchor
  entities only. So Avago, Broadcom Ltd and Broadcom Inc each hold on their own dates, and nobody holds between them.
  Each interval runs from a registrant's first 10-K to its last, so the months after a last 10-K have no identity.
- `name:<words>`: resolved by `resolve_semis.resolve`, imported unchanged, on the filing date of each document that
  names the node, as the resolver dates a mention (the acceptance date, as `store/load.py` dates names). On a date, the node's identity is the one registrant that every
  mention available by that day's `formation_cutoff` resolves to. A mention that abstains, or two mentions that
  resolve to different registrants ("Broadcom" in 2014 and in 2019), leave the node with none from then on, so a later
  holder of a name never stands in for the firm an earlier filing meant. A node only ever a subsidiary has none.
- A `name:` node can join several names of one firm (`store/joins.py`). Each name agrees on a registrant by itself, and the
  node has the one that carries its names on the date. A name that never resolved leaves the others alone.
- `lei:<LEI>`: the name nodes of one legal entity, joined at load. Each mention resolves as above by the name node
  its own filing gave, so a former name is resolved on its own dates and a later one never on earlier ones.
- A claim whose source status is `past` or `unclear` may name a firm as it was then, such as a director's former
  employer, so when such a mention abstains it is passed over rather than leaving the node with none. One that resolves
  to another registrant still does.
- A registrant whose SEC submission history is not saved under `annotation/sec_names/submissions/` is never an
  identity: the resolver treats its names as in use on every date. Such a candidate still makes a name ambiguous, as
  the resolver counts it, so leaving it out removes mappings and never creates one.
- A registrant is an identity only within its filing life: from its first saved filing to `STILL_FILING_WITHIN` after
  its last annual report, open while it has none. A mention filed outside the life of the registrant it resolves to
  abstains, since the filing cannot have meant it, and on a date outside that life the node has none. So a name today's
  registrant took later never points at a registrant before it existed.
- Today's tickers enter only through the resolver's candidate pool, where a registrant listed today can make a name
  ambiguous. They never extend a name's dates (`listed` is empty). A registrant neither listed today nor saved is no
  candidate, so a name unique among today's registrants may have been ambiguous at the time.
- A model's saved answers (`annotation/match_judge.py`) then leave a node with none from the first mention that
  means another company than the registrant its name resolved to, past mentions included. A
  match not asked yet stands, and a warning counts them.
- The owner's verdicts (`labels/resolution_dev.csv`) are not used unless asked. The master reads the sheet into its
  counterparty entities, which the map leaves out; its anchor CIK intervals do not depend on it. `drop_judged_wrong`
  removes only a mapping the owner judged wrong, for that node and CIK on every date. An `lei:` node's mention whose
  dated name the owner judged wrong for its CIK abstains instead, so the verdict holds from that mention on and never
  changes an earlier date.

Registrant breadth, which the command measures, counts registrants with a linked neighbour. It is not tradable breadth:
there is no price data, a registrant may be delisted, foreign or over the counter, and no price or size filter is
applied. Offline: it reads only files under `linkgraph/annotation/`, the graph through a read-only connection."""

from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import sys
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from ..annotation import match_judge, resolve_semis
from ..core.errors import LinkgraphError
from ..core.files import read_sheet
from ..reference.names import words
from ..store.master import STILL_FILING_WITHIN, Master
from ..store import master as company_master
from ..store.temporal import Store, has_table
from .calendar import formation_cutoff
from .contracts import LINK_STATUSES, links_as_of

# Counterparty nodes: named by their words, or by the LEI their names were joined on (`store/load.py`).
NAMED = ("name:", "lei:")
HISTORICAL = ("past", "unclear")
def load_master() -> Master:
    """The semiconductor master only: the research corpus is the semiconductor one (RESEARCH.md), so another industry's
    corpus fetched beside it never changes which firms count as its registrants."""
    return company_master.load(with_corpora=False)


POWER_FIRMS = 100       # RESEARCH.md, Power: fewer firms a month with a linked neighbour can only be inconclusive
FIRST_YEAR, LAST_YEAR = 2014, 2025
CONFLICT = ""


def security_id(cik: str) -> str:
    return f"cik:{cik.zfill(10)}"


def _within(on: str, start: str | None, end: str | None) -> bool:
    return (start is None or start <= on) and (end is None or on <= end)


@dataclass(frozen=True)
class Mention:
    """A document naming a node, and the CIK the resolver gives the name on its filing date; None when it abstains,
    CONFLICT when the filing means another company (`annotation/match_judge.py`).
    `name` is the name node the filing gave, when it differs from the node."""
    available_at: datetime
    filed: str                      # ISO date
    cik: str | None
    name: str | None = None
    historical: bool = False        # from a claim whose source status is in `HISTORICAL`


class RegistrantMap:
    """A SecurityMap to registrant CIKs. `business` holds each business key's (CIK, valid_from, valid_to) intervals;
    `mentions` each name node's mentions; `lives` each usable CIK's filing life, and a CIK without one is never an
    identity; `wrong` the (name node, CIK) pairs to refuse, which an `lei:` node's mentions meet by their names."""

    def __init__(self, business: Mapping[str, Sequence[tuple[str, str | None, str | None]]],
                 mentions: Mapping[str, Iterable[Mention]], lives: Mapping[str, tuple[str | None, str | None]],
                 wrong: Iterable[tuple[str, str]] = ()) -> None:
        self.business = {key: tuple(spans) for key, spans in business.items()}
        self.lives = dict(lives)
        self.wrong = frozenset(wrong)
        # Per node, the CIKs its names agree on after each mention in order of availability, or CONFLICT alone once one
        # name's mentions disagree.
        self._times: dict[str, list[datetime]] = {}
        self._agreed: dict[str, list[tuple[str, ...]]] = {}
        for node, found in mentions.items():
            times, agreed = [], []
            by_name: dict[str | None, str] = {}
            lost = False
            for mention in sorted(found, key=lambda m: m.available_at):
                life = self.lives.get(mention.cik or "")
                abstains = mention.cik is None or (life is not None and not _within(mention.filed, *life))
                if abstains and mention.historical:
                    continue
                judged = node.startswith("lei:") and (mention.name, mention.cik) in self.wrong
                current = by_name.get(mention.name)
                if abstains or judged or (current is not None and mention.cik != current):
                    # A name that never resolved, "Apple Computer", or whose registrant has stopped filing, as Dell Inc. had
                    # before Dell Technologies, says nothing against the firm's other names.
                    held = bool(current) and _within(mention.filed, *self.lives.get(current, (None, None)))
                    lost |= held or judged or mention.cik == CONFLICT or node.startswith("lei:")
                    by_name[mention.name] = CONFLICT
                elif current is None:
                    by_name[mention.name] = mention.cik
                times.append(mention.available_at)
                agreed.append((CONFLICT,) if lost else tuple(sorted({cik for cik in by_name.values() if cik})) or (CONFLICT,))
            self._times[node], self._agreed[node] = times, agreed

    def name_cik(self, node: str, on: date) -> str | None:
        """The CIK a name node's mentions available by `on`'s formation cutoff agree on, before any other check."""
        return self._agreed_by(node, formation_cutoff(on))

    def _agreed_by(self, node: str, cutoff: datetime) -> str | None:
        k = bisect_right(self._times.get(node, []), cutoff) - 1
        found = self._agreed[node][k] if k >= 0 else ()
        if len(found) > 1:
            # Two of a firm's names can be two registrants', one after the other: Dell and Dell Technologies.
            day = cutoff.astimezone(timezone.utc).date().isoformat()
            found = [cik for cik in found if cik in self.lives and _within(day, *self.lives[cik])]
        return (found[0] or None) if len(found) == 1 else None

    def name_nodes(self) -> list[str]:
        return sorted(self._times)

    def name_security_at(self, node: str, cutoff: datetime) -> str | None:
        """A name node's `cik:` id from the mentions available by `cutoff` itself, for a cutoff that is not a formation,
        with the same checks as `security_of`. The filing life is checked on the cutoff's UTC date."""
        cik = self._agreed_by(node, cutoff)
        day = cutoff.astimezone(timezone.utc).date().isoformat()
        if cik is None or (node, cik) in self.wrong or cik not in self.lives or not _within(day, *self.lives[cik]):
            return None
        return security_id(cik)

    def security_of(self, node: str, on: date) -> str | None:
        """The node's `cik:` id on the date, or None.

        Raises:
            LinkgraphError: the master gives a business two CIKs on the date.
        """
        day = on.isoformat()
        if node.startswith("business:"):
            found = {cik for cik, start, end in self.business.get(node.removeprefix("business:"), ())
                     if _within(day, start, end)}
            if len(found) > 1:
                raise LinkgraphError(f"securities: {node} has CIKs {sorted(found)} on {on}")
            return security_id(found.pop()) if found else None
        if not node.startswith(NAMED):
            return None
        cik = self.name_cik(node, on)
        if cik is None or (node, cik) in self.wrong or cik not in self.lives or not _within(day, *self.lives[cik]):
            return None
        return security_id(cik)

    def unsaved(self) -> list[tuple[str, str]]:
        """(node, CIK) for every mention resolved to a registrant without a saved history, left out for that reason."""
        return sorted({(node, cik) for node, agreed in self._agreed.items() for ciks in agreed for cik in ciks
                       if cik and cik not in self.lives})


def business_intervals(master: Master) -> dict[str, list[tuple[str, str | None, str | None]]]:
    """The dated CIKs of the master's anchor businesses. Its counterparty entities come from the owner's verdicts, with
    undated CIKs, and are not used."""
    anchors = {e.entity_id for e in master.entities if e.kind == "anchor"}
    out: dict[str, list[tuple[str, str | None, str | None]]] = defaultdict(list)
    for i in master.identifiers:
        if i.scheme == "cik" and i.entity_id in anchors:
            out[i.entity_id].append((i.value, i.valid_from, i.valid_to))
    return dict(out)


def open_graph(path: Path) -> Store:
    """A Store over the graph at `path` through SQLite's read-only URI mode, so the graph is never changed.

    Raises:
        FileNotFoundError: there is no database at `path`; read-only mode never creates one.
    """
    if not path.is_file():
        raise FileNotFoundError(path)
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    # Store's constructor opens a writable path and may write its schema, so the connection is attached instead.
    store = Store.__new__(Store)
    store.db = db
    return store


def name_nodes(store: Store) -> dict[str, list[tuple[datetime, str, str, bool]]]:
    """Each name or LEI node of a relationship other than `owns`, with the availability and filing date of every
    document that names it and the name node the filing gave: the node itself, or for an LEI node, the one each assertion
    took before the load joined it (`assertion_names`), and whether the claim's source status is in `HISTORICAL`."""
    out: dict[str, set[tuple[datetime, str, str, bool]]] = defaultdict(set)
    dated = has_table(store.db, "assertion_names")
    rows = store.db.execute("SELECT r.source, r.target, d.available_at, d.published_at, "
                            f"{'n.name' if dated else 'NULL'}, a.source_status FROM assertions a "
                            "JOIN relationships r ON r.id = a.relationship_id JOIN documents d ON d.id = a.document_id "
                            f"{'LEFT JOIN assertion_names n ON n.assertion_id = a.id ' if dated else ''}"
                            "WHERE r.type != 'owns'")
    for source, target, available_at, published_at, name, status in rows:
        for node in (source, target):
            if node.startswith(NAMED):
                out[node].add((datetime.fromisoformat(available_at), published_at[:10], name or node, status in HISTORICAL))
    return {node: sorted(seen) for node, seen in out.items()}


def resolved_mentions(nodes: Mapping[str, Sequence[tuple[datetime, str, str, bool]]]) -> dict[str, list[Mention]]:
    """Each node's mentions resolved by `resolve_semis.resolve` on their filing dates, each by the name node its filing
    gave, with the resolver's candidates and past registrants and no listed registrants. Reads the files under
    `resolve_semis.NAMES`."""
    past = resolve_semis.past_registrants(resolve_semis._pool())
    names = resolve_semis._candidate_names(past)
    by_day: dict[str, set[str]] = defaultdict(set)
    for seen in nodes.values():
        for _, filed, name, _ in seen:
            if name.startswith("name:") and resolve_semis._matchable(tuple(name.removeprefix("name:").split("-"))) in names:
                by_day[filed].add(name)
    cik: dict[tuple[str, str], str | None] = {}
    for day, named in sorted(by_day.items()):
        found = {tuple(name.removeprefix("name:").split("-")): {"variants": Counter({name: 1}), "roles": set(),
                                                                 "first_filing": day} for name in sorted(named)}
        for row in resolve_semis.resolve(found, names, past, frozenset()):
            cik[row["mention"], day] = row["cik"] or None
    return {node: [Mention(available, filed, cik.get((name, filed)), name if name != node else None, historical)
                   for available, filed, name, historical in seen]
            for node, seen in nodes.items()}


def checked_mentions(store: Store) -> dict[str, list[Mention]]:
    """The graph's resolved mentions, less the matches the saved answers refuse."""
    found = resolved_mentions(name_nodes(store))
    checked = match_judge.check(store, found)
    if checked.awaiting:
        print(f"warning: {checked.awaiting} registrant match(es) have not been checked against their passages; check them "
              "with python -m linkgraph.annotation.match_judge --db GRAPH --model SPEC", file=sys.stderr)
    return checked.applied_to(found)


def filing_lives() -> dict[str, tuple[str | None, str | None]]:
    """Each saved registrant's filing life: its first filing to `STILL_FILING_WITHIN` after its last annual report."""
    out = {}
    for path in sorted((resolve_semis.NAMES / "submissions").glob("CIK*.json")):
        first, last_annual = resolve_semis._filing_span(json.loads(path.read_text(encoding="utf-8")))
        end = (date.fromisoformat(last_annual) + STILL_FILING_WITHIN).isoformat() if last_annual else None
        out[path.stem.removeprefix("CIK")] = (first, end)
    return out


def judged_wrong(sheet: Path = resolve_semis.SHEET) -> frozenset[tuple[str, str]]:
    """(name node, CIK) for every mention the owner judged resolved to the wrong registrant."""
    return frozenset(("name:" + "-".join(words(row["mention"])), row["cik"].strip().zfill(10))
                     for row in read_sheet(sheet) if row["verdict"].strip() == "wrong" and row["cik"].strip())


def load(db: Path, *, drop_judged_wrong: bool = False) -> tuple[Store, RegistrantMap]:
    """The read-only graph at `db` and its registrant map, from the files under `linkgraph/annotation/`."""
    store = open_graph(db)
    mentions = checked_mentions(store)
    wrong = judged_wrong() if drop_judged_wrong else ()
    return store, RegistrantMap(business_intervals(load_master()), mentions, filing_lives(), wrong)


def month_ends(first: int = FIRST_YEAR, last: int = LAST_YEAR) -> list[date]:
    """The last calendar day of each month: a formation date without a trading calendar."""
    return [date(y + m // 12, m % 12 + 1, 1) - timedelta(days=1) for y in range(first, last + 1) for m in range(1, 13)]


@dataclass(frozen=True)
class Breadth:
    """Registrant breadth at one formation: `supplies_to` links, active or stale, and the registrants they join."""
    formation: date
    links: int
    joined: int                     # links with a registrant at both ends, the two different
    corpus: int                     # distinct corpus registrants with a linked neighbour
    names: int                      # distinct other registrants with one

    @property
    def registrants(self) -> int:
        return self.corpus + self.names


def registrant_breadth(store: Store, securities: RegistrantMap, corpus: Iterable[str],
                       formations: Sequence[date], semantic: str | None = None) -> list[Breadth]:
    """Breadth at each formation, from `links_as_of` at its `formation_cutoff`. `corpus` holds the corpus registrants'
    CIKs; a name node that resolves to one counts as that corpus registrant."""
    corpus_ids = {security_id(cik) for cik in corpus}
    out = []
    for day in formations:
        links = links_as_of(store, formation_cutoff(day), types=("supplies_to",), statuses=LINK_STATUSES,
                            semantic=semantic)
        linked, joined = set(), 0
        for link in links:
            ends = securities.security_of(link.source, day), securities.security_of(link.target, day)
            if None not in ends and ends[0] != ends[1]:
                joined += 1
                linked.update(ends)
        out.append(Breadth(day, len(links), joined, len(linked & corpus_ids), len(linked - corpus_ids)))
    return out


def _summary(rows: Sequence[Breadth]) -> dict:
    counts = [row.registrants for row in rows]
    by_year = {str(row.formation.year): row.registrants for row in rows if row.formation.month == 12}
    return {"median": statistics.median(counts), "minimum": min(counts), "maximum": max(counts),
            "months_under_power": sum(c < POWER_FIRMS for c in counts), "months": len(counts), "december": by_year}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, required=True, help="a built graph, opened read-only")
    parser.add_argument("--out", type=Path, help="write every count as JSON here; nothing is written without it")
    parser.add_argument("--ciks-out", type=Path, help="write every registrant a node maps to on some formation, one a line")
    parser.add_argument("--semantic", metavar="MODEL", help="the semantic check run to filter by, as MODEL or MODEL@PROMPT; needed only "
                        "if the graph stores several")
    args = parser.parse_args(argv)
    store = open_graph(args.db)
    nodes = name_nodes(store)
    master = load_master()
    business, lives = business_intervals(master), filing_lives()
    corpus = {cik for spans in business.values() for cik, _, _ in spans}
    formations = month_ends()
    mentions = checked_mentions(store)
    variants = {"default": RegistrantMap(business, mentions, lives),
                "judged wrong removed": RegistrantMap(business, mentions, lives, judged_wrong())}
    breadth = {name: registrant_breadth(store, securities, corpus, formations, args.semantic) for name, securities in variants.items()}

    default = variants["default"]
    supplying = {n for row in store.db.execute("SELECT source, target FROM relationships WHERE type = 'supplies_to'")
                 for n in row if n.startswith(NAMED)}
    mapped = {node for node in nodes if any(default.security_of(node, day) for day in formations)}
    agreed = {node for node in nodes if any(default.name_cik(node, day) for day in formations)}
    unsaved = default.unsaved()
    resolution = {"name nodes": len(nodes), "name nodes in supplies_to": len(supplying),
                  "name nodes whose mentions agree on one registrant on some formation": len(agreed),
                  "name nodes with a registrant on some formation": len(mapped),
                  "of them in supplies_to": len(mapped & supplying),
                  "left out for an unsaved history (nodes)": len({node for node, _ in unsaved}),
                  "left out for an unsaved history (registrants)": len({cik for _, cik in unsaved})}

    print("Registrant breadth, not tradable breadth: no price data; registrants may be delisted, foreign or over the "
          "counter; no price or size filter. Formation: the last calendar day of each month.")
    for key, value in resolution.items():
        print(f"{key}: {value}")
    print(f"left out for an unsaved history: {', '.join(f'{node} ({cik})' for node, cik in unsaved)}")
    print(f"\n{'formation':10} {'links':>5} {'joined':>6} {'corpus':>6} {'names':>5} {'total':>5} "
          f"{'no wrong':>8}")
    for row, dropped in zip(*breadth.values()):
        print(f"{row.formation.isoformat():10} {row.links:5} {row.joined:6} {row.corpus:6} {row.names:5} "
              f"{row.registrants:5} {dropped.registrants:8}")
    summaries = {name: _summary(rows) for name, rows in breadth.items()}
    for name, summary in summaries.items():
        print(f"{name}: median {summary['median']}, minimum {summary['minimum']}, maximum {summary['maximum']}; "
              f"{summary['months_under_power']} of {summary['months']} months under {POWER_FIRMS}")
    if args.ciks_out:
        held = sorted({security_id(cik) for cik in corpus}
                      | {cik for node in nodes for day in formations if (cik := default.security_of(node, day))})
        args.ciks_out.write_text("".join(cik + "\n" for cik in held), encoding="utf-8")
    if args.out:
        args.out.write_text(json.dumps({"resolution": resolution, "unsaved": unsaved, "summary": summaries,
                                        "months": {name: [{**asdict(row), "formation": row.formation.isoformat(),
                                                           "registrants": row.registrants} for row in rows]
                                                   for name, rows in breadth.items()}}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
