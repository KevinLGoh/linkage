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
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Collection, Iterable, Mapping

from ..core.errors import LinkgraphError
from ..annotation.short_forms import before_aside, long_form
from ..reference import legal_forms
from ..reference.names import first_word, legal_form, legal_forms_of, one_slip, tokens, words
from . import master as company_master
from .communities import supply_communities
from .joins import MIN_SLIP_WORD
from .load import DEFAULT_DB, letters
from .master import STATE_SUFFIX, STILL_FILING_WITHIN, Master
from .renames import CHANGEOVER
from .temporal import Semantic, Store, chosen_run, has_table

GEXF_NS = "http://gexf.net/1.3"
# Each spelling of a firm's name, with the document and the assertion of every use of it.
Uses = Mapping[str, set[tuple[str, int]]]
# A name in capitals no longer than this may be initials, such as "KLA", which title case would spoil.
MAX_INITIALS = 4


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
    """A display name per node from evidence visible at the cutoff, without its legal form: a business's most used short name
    for the name it filed under last (`_filer_label`), otherwise the most common spelling of the counterparty that is not
    another spelling with a description after it (`adds_a_description`). A firm GLEIF joined under several names takes a
    spelling of its legal name today once a filing has used that name. Two nodes never share a label (`_told_apart`).
    Falls back to the node id when no visible assertion records the raw names."""
    return names(store, cutoff, nodes)[0]


def without_form(name: str, used: Collection[tuple[str, ...]] = ()) -> str:
    """A name as written, without the legal form at its end or what follows it: a parenthesis, or a comma and lower case, as
    in "Best Buy Co., Inc., or Best Buy". A form spelled out goes if it only means "Inc." (`legal_forms.corporate`), and
    otherwise only where a filing leaves it out too (`used`, the tokens of the firm's other spellings), as it may be part of
    what the firm is called: "Deutsche Bank", "Wells Fargo Bank, National Association"."""
    kept = re.split(r",\s+(?=[a-z])", before_aside(name), maxsplit=1)[0].strip()
    while form := legal_form(kept):
        spelled_out = max(map(len, form)) > MAX_INITIALS or form not in legal_forms.abbreviations()
        # "Pty Limited", but not "Trust Company" or "Investment Company".
        corporate = form[-1:] in legal_forms.corporate() and all(
            len(word) <= MAX_INITIALS or (word,) in legal_forms.corporate() for word in form)
        if spelled_out and not corporate and tokens(kept)[:-len(form)] not in used:
            break
        shorter = kept
        while len(tokens(shorter)) > len(tokens(kept)) - len(form) and shorter:
            shorter = re.sub(r"[\s,./]*[^\s,./]+[\s,./]*$", "", shorter)
        # "Johnson & Co" has a legal form only by its spelling.
        if tokens(shorter) != tokens(kept)[:-len(form)] or not tokens(shorter) or shorter.endswith("&"):
            break
        kept = shorter
    # "The" goes with the form that called for it: "The Boeing Company".
    if kept != before_aside(name) and len(tokens(kept)) == 1:
        kept = re.sub(r"^The\s+", "", kept)
    return _calmed(kept) or name


def _shortens(short: str, word: str) -> bool:
    """Whether a word is another cut down, "Labs" for "Laboratories"."""
    rest = iter(word)
    return short != word and short[0] == word[0] and short[-1] == word[-1] and all(letter in rest for letter in short)


def _misspelt(name: str, firm: str) -> bool:
    """Whether a filing's name for a firm is the firm's own, `firm`, with a slip of the pen in a long word, "Abbot Labs" for
    Abbott Laboratories, or run into its legal form, "IbidenCo"."""
    a, b, whole = tokens(name), words(firm), tokens(firm)
    if len(a) <= len(b) and "".join(a) in {"".join(whole[:end]) for end in range(len(b) + 1, len(whole) + 1)}:
        return True
    apart = [(x, y) for x, y in zip(a, b) if x != y]
    slips = [one_slip(x, y) and max(len(x), len(y)) >= MIN_SLIP_WORD for x, y in apart]
    return len(a) == len(b) and any(slips) and all(slip or _shortens(*pair) for slip, pair in zip(slips, apart))


def _calmed(name: str) -> str:
    """A name of several words all in capitals with the longer ones in title case, "FLIR SYSTEMS" as "FLIR Systems". One
    word in capitals stays, as it may be how the firm writes itself."""
    parts = name.split()
    if not name.isupper() or len(parts) < 2:
        return name
    return " ".join(part.capitalize() if len(part) > MAX_INITIALS else part for part in parts)


def _filer_label(filed_as: str, spelled: Uses, quotes: Callable[[], Iterable[str]]) -> str:
    """The name others most use for a filer, among those that write its name in full or abbreviate it ("AMD"), so a name it
    has given up or not yet taken is never shown. Where no one names it, its own filings' spelling of its name, since EDGAR
    writes most names in capitals."""
    key = words(filed_as)
    used = {key, *map(tokens, spelled)}
    plain = without_form(filed_as, used)
    agreeing: Uses = defaultdict(set)
    for written, filings in spelled.items():
        name = without_form(written, used)
        if words(name) == key or long_form(name, plain) == plain:
            agreeing[name] |= filings
    if not agreeing and key:
        pattern = re.compile(r"\b" + r"[\W_]+".join(map(re.escape, plain.split())) + r"\b", re.IGNORECASE)
        for number, quote in enumerate(quotes()):
            for found in pattern.findall(quote):
                agreeing[" ".join(found.split())].add((filed_as, number))
    if agreeing:
        return _calmed(_most_used(agreeing)[0])
    return plain.title() if plain.isupper() and len(plain) > MAX_INITIALS else plain


def _most_used(spelled: Uses, prefer: str = "") -> list[str]:
    """Spellings, first those the most filers use, then those in most filings, then those used most, so one filer's own initials do not name a firm.
    Those that differ only in capitals count as one, written as most write it. A tie goes to one with the letters `prefer`."""
    by_name: dict[str, Uses] = defaultdict(dict)
    for name, filings in spelled.items():
        by_name[name.casefold()][name] = filings

    def rank(found: Uses) -> tuple[int, int, int, bool, str]:
        uses = set().union(*found.values())
        filings = {filing for filing, _ in uses}
        filers = {filing.rsplit("_", 1)[0] for filing in filings}
        return -len(filers), -len(filings), -len(uses), "".join(words(min(found))) != prefer, min(found)

    return [min(found, key=lambda name: (-len(found[name]), name)) for found in sorted(by_name.values(), key=rank)]


def _told_apart(labels: Mapping[str, str], full: Mapping[str, str], last_filed: Mapping[str, str], weight: Mapping[str, int],
                cutoff: str = "", named: Mapping[str, str] = {}) -> dict[str, str]:
    """The labels, with those several nodes would share made different. A filer still filing at the cutoff keeps the name, or else
    the firm most filings name that is no filer. Another filer adds the year it last filed, as for the two SanDisks, and
    another firm takes its name in full, or the spelling its node is named after (`named`), "CommScope" where most write
    "Arris", or else adds the name in its node's id."""
    shared: dict[str, list[str]] = defaultdict(list)
    for node in sorted(labels):
        shared[labels[node].casefold()].append(node)

    def still_filing(node: str) -> int:
        """2 for a filer whose last annual report is recent at the cutoff, 0 for one that has stopped."""
        ends = date.fromisoformat(last_filed[node][:10]) + STILL_FILING_WITHIN
        return 2 if not cutoff or ends >= date.fromisoformat(cutoff[:10]) else 0

    out = dict(labels)
    taken = set(shared)
    for nodes in shared.values():
        nodes.sort(key=lambda n: (still_filing(n) if n in last_filed else 1, last_filed.get(n, ""), weight.get(n, 0)), reverse=True)
        for node in nodes[1:]:
            year = f"{labels[node]} (filings to {last_filed[node][:4]})" if node in last_filed else full.get(node, "")
            own = f"{labels[node]} ({node.split(':', 1)[1].replace('-', ' ')})"
            out[node] = next(name for name in (year, named.get(node), own, f"{labels[node]} ({node})") if name and name.casefold() not in taken)
            taken.add(out[node].casefold())
    return out


def _unclear(name: str, firm: str, uses: Uses, shared: Collection[str]) -> bool:
    """Whether a label does not say which firm it is: one word that begins several listed firms' names, "Atlas" for Atlas
    Technology Group, or one filer's own shorthand, "LSC" for Lite-On Semiconductor or "Leshan" for the Leshan-Phoenix
    Semiconductor it also names in full."""
    short, long = words(name), words(firm)
    if len(short) != 1 or len(long) < 2:
        return False
    filers: dict[tuple[str, ...], set[str]] = defaultdict(set)
    for written, found in uses.items():
        filers[words(before_aside(written))] |= {document.rsplit("_", 1)[0] for document, _ in found}
    if short[0] == long[0]:
        return first_word(name) in shared or len(filers[short]) == 1 and filers[short] <= filers[long]
    return len(filers[short]) == 1 and name.isupper() and short[0] not in "".join(long) and long_form(name, firm) is not None


def _cased(name: str, firm: str) -> str:
    """A name in the capitals of the firm's own, which begins with it: "vivo" where most filings write "VIVO"."""
    own = firm[:len(name)]
    return own if own.casefold() == name.casefold() and not firm[len(name):len(name) + 1].isalnum() \
        and (len(own) <= MAX_INITIALS or not own.isupper()) else name


def adds_a_description(longer: str, shorter: str) -> bool:
    """Whether a spelling is the other one with a description written after it, "Maxtek and its affiliates" for "Maxtek" or
    "Intega, a subsidiary of Air Liquide" for "Intega". A legal form such as "plc" is part of the name, not a description."""
    extra = longer[len(shorter):]
    if longer == shorter or not longer.startswith(shorter) or extra[:1].isalnum():
        return False
    added = "".join(c if c.isalnum() else " " for c in extra).split()
    # A description is a phrase: one word, as in "SK hynix", is part of the name.
    return len(added) > 1 and any(word[0].isalpha() and word[0].islower() for word in added) and not legal_forms_of(extra.strip(" ,.()"))


def names(store: Store, cutoff: datetime, nodes: set[str]) -> tuple[dict[str, str], dict[str, list[str]], dict[str, str]]:
    """`labels`; every other name the evidence visible at the cutoff gives each node, its issuer names and others' spellings
    of it, most used first; and each node's name in full, as a filer files under it or as filings most often write it with a
    legal form, where that differs from its label."""
    issuer: dict[str, str] = {}
    last_filed: dict[str, str] = {}
    spelled: dict[str, Uses] = defaultdict(lambda: defaultdict(set))
    renamed: dict[str, Uses] = defaultdict(lambda: defaultdict(set))
    current = dict(store.db.execute("SELECT node, name FROM current_names")) if has_table(store.db, "current_names") else {}
    dated, kept = ("n.name", "LEFT JOIN assertion_names n ON n.assertion_id = a.id ") if current else ("NULL", "")
    read_as, answered = ("f.name", "LEFT JOIN assertion_firms f ON f.assertion_id = a.id ") \
        if has_table(store.db, "assertion_firms") else ("NULL", "")
    shared = {word for word, in store.db.execute("SELECT word FROM shared_words")} if has_table(store.db, "shared_words") else set()
    firms: dict[str, Uses] = defaultdict(lambda: defaultdict(set))
    # Each name a joined firm went by, with the day a filing last used it and that filing's spellings of it.
    went_by: dict[str, dict[str, str]] = defaultdict(dict)
    spelled_by: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    read_by: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    visible = "JOIN documents d ON d.id = a.document_id "
    at = (cutoff.astimezone(timezone.utc).isoformat(timespec="seconds"),)
    rows = store.db.execute(
        f"SELECT r.source, r.target, a.id, a.role, a.raw_issuer, a.raw_counterparty, a.document_id, d.published_at, {dated} AS dated, {read_as} AS firm FROM assertions a "
        f"JOIN relationships r ON r.id = a.relationship_id {visible}{kept}{answered}"
        "WHERE d.available_at <= ? AND a.role IS NOT NULL AND a.raw_issuer IS NOT NULL AND a.raw_counterparty IS NOT NULL "
        "ORDER BY d.published_at, a.ordinal, a.id", at)
    for row in rows:
        # A supplier supplies the issuer and a parent owns it, so on those edges the issuer is the target.
        issuer_node, other = (row["target"], row["source"]) if row["role"] in ("supplier", "parent") else (row["source"], row["target"])
        issuer[issuer_node] = STATE_SUFFIX.sub("", row["raw_issuer"])
        last_filed[issuer_node] = row["published_at"]
        spelled[other][row["raw_counterparty"]].add((row["document_id"], row["id"]))
        if row["firm"]:
            firms[other][row["firm"]].add((row["document_id"], row["id"]))
            if row["dated"]:
                read_by[other][row["firm"]].add(row["dated"])
        if row["dated"]:
            went_by[other][row["dated"]] = row["published_at"][:10]
            spelled_by[other][row["raw_counterparty"]].add(row["dated"])
        # A filing's spelling counts only where it was read as today's firm: "HP" was short for Hewlett-Packard at first.
        if other in current and row["dated"] and letters(current[other]) == letters(row["dated"]) \
                == "".join(words(row["raw_counterparty"])):
            renamed[other][row["raw_counterparty"]].add((row["document_id"], row["id"]))

    def in_use(node: str, uses: Uses, by: Mapping[str, set[str]], now: str | None = None) -> Uses:
        """The uses under the name `now`, or else those not under one that filings gave up more than `CHANGEOVER` before the
        node's latest one; `by` gives the names each spelling was used under."""
        latest = max(went_by[node].values(), default="")
        old = {name for name, last in went_by[node].items() if name != now and (
            now or date.fromisoformat(last) + CHANGEOVER < date.fromisoformat(latest))}
        return {name: found for name, found in uses.items() if not by[name] or by[name] - old}

    def quotes(node: str) -> Iterable[str]:
        return (row["quote"] for row in store.db.execute(
            f"SELECT a.quote FROM assertions a JOIN relationships r ON r.id = a.relationship_id {visible}"
            "WHERE d.available_at <= ? AND ? IN (r.source, r.target) ORDER BY a.id", (*at, node)))

    out, others, full, named = {}, {}, {}, {}
    for node in nodes:
        own = node.split(":", 1)[1]
        ranked = _most_used(in_use(node, spelled[node], spelled_by[node]), "".join(words(own.replace("-", " "))))
        called = in_use(node, firms[node], read_by[node], current.get(node) if renamed[node] else None)
        firm = next(iter(_most_used(called)), "")
        today = _most_used(renamed[node])
        if node in issuer:
            out[node] = _filer_label(issuer[node], spelled[node], lambda node=node: quotes(node))
            full[node] = issuer[node]
        elif today or ranked:
            best = today[0] if today else next(
                (name for name in ranked if not any(adds_a_description(name, other) for other in ranked)), ranked[0])
            out[node] = without_form(best, {tokens(name) for name in ranked})
            named.update({node: without_form(name) for name in reversed(ranked) if words(name) == words(own.replace("-", " "))})
            whole = {before_aside(name): None for name in (best, *ranked) if legal_form(before_aside(name))}
            full[node] = next((name for name in whole if words(name) in (words(best), tuple(own.split("-")))), out[node])
            plain = without_form(firm, {tokens(name) for name in ranked})
            if firm and (_misspelt(out[node], firm) or _unclear(out[node], firm, spelled[node], shared)):
                out[node], full[node] = plain, firm
            elif firm:
                out[node] = _cased(out[node], plain)
                if words(plain) != words(out[node]):
                    named[node] = plain
        else:
            out[node] = full[node] = own
    out = _told_apart(out, full, last_filed, {node: len(set().union(*spelled[node].values())) for node in nodes}, at[0], named)
    for node in nodes:
        written = [*([issuer[node]] if node in issuer else []), *_most_used(spelled[node])]
        others[node] = [name for name in dict.fromkeys(written) if name != out[node]]
    return out, others, {node: name for node, name in full.items() if name != out[node]}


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


def _share_tickers(tickers: list[str], name: str) -> list[str]:
    """A registrant's first two tickers, or none where they are not its shares'. SEC puts the main share first, so a longer
    list in alphabetical order has none, unless one shortens the firm's name: UBS AG's are all of notes it sold."""
    if len(tickers) > 2 and tickers == sorted(tickers) and not any(long_form(ticker, name) for ticker in tickers):
        return []
    return tickers[:2]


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
        tickers = _share_tickers([str(t).upper() for t in history.get("tickers") or []], history.get("name") or "")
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
