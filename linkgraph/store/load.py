"""Load the semiconductor corpus links (semis_links.json) into the point-in-time store.

    python -m linkgraph.store.load [--db PATH] [--links FILE ...] [--manifest FILE ...] [--replace] [--verdicts FILE ...] [--entities FILE ... [--gleif [FOLDER]]]

One document per filing slot, one relationship per (source, target, type) and one assertion per extracted link, so a link
repeated across filings or within one filing adds evidence, not edges. Until entity resolution exists, a corpus business is
`business:<key>` and any other counterparty is `name:<normalised words>` (`reference.names`). Offline: it reads the two JSON
files, the pinned ISO 20275 legal forms (`reference.legal_forms`) and whatever submission histories `resolve_semis --fetch`
has saved. With `--verdicts`, each link's semantic check outcome from a
verify_corpus run is stored beside its assertion, so rebuilding the graph never loses them. With `--entities`, each
counterparty is named by the business a name_entities run gives for it, and with `--gleif` too, the names of one legal
entity, by the LEI each matched in the GLEIF lookups saved by `reference.gleif --fetch`, are one node. So are the old and
new names of a firm the filers themselves switched between (`renames`)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Collection, Iterable, Mapping, Sequence

from ..annotation import short_forms
from ..annotation.businesses import business
from ..parsing.tree import decode
from ..reference import gleif, legal_forms
from ..reference.names import first_word, legal_form, same_firm, tokens, words
from ..annotation import corpora
from . import entity_answers
from .master import MANIFEST_NAMES, STATE_SUFFIX, STILL_FILING_WITHIN, SUBMISSIONS, registrant_names
from ..extract import llm_arm, verify
from .fragments import document_text
from .joins import joins, merged
from .renames import Mention, renames
from .temporal import (NO_SEMANTIC_RUN, SEMANTIC_SOURCES, CheckOutcome, Extraction, Provenance, Store, Unnamed,
                       _iso, available_from_acceptance)

ANNOTATION = Path(__file__).resolve().parent.parent / "annotation"
SUCCESSIONS = ANNOTATION / "successions.json"
DEFAULT_DB = ANNOTATION / "graph" / "semis.sqlite"
TICKERS = ANNOTATION / "sec_names" / "company_tickers.json"
DEFAULT_LINKS = ANNOTATION / "semis_links.json"
DEFAULT_MANIFEST = ANNOTATION / "semis_manifest.json"
ANNUAL_FORMS = frozenset({"10-K", "20-F", "40-F"})

# A proposal is stored but never reads as active: see `state()`.
KIND = {"current": "asserts", "past": "asserts", "unclear": "asserts", "terminated": "terminates", "negated": "negates",
        "proposed": "proposes"}
# `STATE_SUFFIX` keeps "/ADR": that suffix names the depositary facility's filer, not the foreign issuer, so that whole
# name is ineligible for issuer matching.
ADR_SUFFIX = re.compile(r"\s*/ADR/?\s*$")
FOOTNOTE = re.compile(r"\(\s*\d*\s*\)")


def issuer_words(name: str) -> tuple[str, ...]:
    return () if ADR_SUFFIX.search(name) else words(STATE_SUFFIX.sub("", name))


def entity_words(name: str) -> tuple[str, ...]:
    """Like `words` but keeping the legal form, so "NVIDIA GmbH" and "NVIDIA Ltd" stay two subsidiaries. Exhibit 21
    footnote markers such as "(13)" are dropped."""
    return tuple(re.sub(r"[^a-z0-9& ]", " ", FOOTNOTE.sub(" ", STATE_SUFFIX.sub("", name)).lower()).split())


@dataclass(frozen=True)
class IssuerName:
    """A name a corpus business is matched under, on ISO dates from `valid_from` to `valid_to` inclusive; None is open."""
    business: str
    name: str
    valid_from: str | None = None
    valid_to: str | None = None

    def holds_on(self, on: str) -> bool:
        return (self.valid_from is None or self.valid_from <= on) and (self.valid_to is None or on <= self.valid_to)


def _later(a: str | None, b: str | None) -> str | None:
    return max(a, b) if a and b else a or b


def _earlier(a: str | None, b: str | None) -> str | None:
    return min(a, b) if a and b else a or b


def issuer_names(slots: Mapping[str, Mapping[str, Any]], acceptance: Mapping[str, str],
                 submissions: Mapping[str, Mapping[str, Any]] | None = None,
                 filed_elsewhere: Mapping[str, Iterable[str]] | None = None,
                 forms: Mapping[str, str] | None = None,
                 succeeded: Mapping[str, str] | None = None,
                 deregistered: Mapping[str, str] | None = None) -> list[IssuerName]:
    """The dated names of every registrant in `slots`, which `Resolver` matches counterparties against.

    Links carry EDGAR's current name, which can belong to a later owner: IDT's filings all read "Renesas Electronics America",
    so every mention of Renesas, a rival, would match IDT. So a name counts only on dates its registrant could be meant by it:
    - From the registrant's first 10-K, or with no start for the first registrant of its business (Avago, not Broadcom Inc.).
      A registrant that took over from another starts when it did so (`succeeded`, by CIK), often months before its first
      10-K: Broadcom Limited took over from Avago in February 2016 and first filed a 10-K that December.
    - To its last 10-K plus `STILL_FILING_WITHIN`, or with no end while it still files. One that deregistered as another took
      over (`deregistered`, by CIK) ends then, so "Broadcom" never means both Broadcom Corp. and Broadcom Limited.
    - Within the name's own dates when the registrant's submission history is saved (`submissions`, by 10-digit CIK), and
      only if the name was in use on one of the registrant's own filings, so a name taken after the last 10-K never counts.
      One that respells a name that was in use, "MONOLITHIC POWER SYSTEMS, INC." for "... INC", counts too.
    So "Broadcom" means Broadcom Corp. in 2014, nobody in mid-2016, and Broadcom Inc. from its first 10-K.

    `filed_elsewhere` gives, by anchor, the dates of the registrant's other pinned 10-Ks, as the other fetch manifests
    list them: a sample that skips some of a registrant's filings would otherwise leave its name held by nobody between
    the ones it keeps, as Broadcom Inc. between April 2018 and December 2019 in the sampled corpus. Other forms supply
    dates only for a registrant without annual filings."""
    filed: dict[str, list[str]] = defaultdict(list)
    other_dates: dict[str, list[str]] = defaultdict(list)
    current: dict[str, tuple[str, str]] = {}
    other_names: dict[str, tuple[str, str]] = {}
    for slot, entry in slots.items():
        annual = (forms or {}).get(slot, "10-K").upper().split("/", 1)[0] in ANNUAL_FORMS
        (filed if annual else other_dates)[slot.rsplit("_", 1)[0]].append(acceptance[slot][:10])
        for link in entry["links"][:1]:
            (current if annual else other_names)[link["anchor"]] = (link["issuer"], str(link.get("issuer_cik") or "").zfill(10))
    for anchor, dates in (filed_elsewhere or {}).items():
        if dates and (anchor in filed or anchor in other_dates):
            filed[anchor] = sorted({*filed[anchor], *(d[:10] for d in dates)})
    annual_latest = max((d for dates in filed.values() for d in dates), default=None)
    annual_newest = date.fromisoformat(annual_latest) if annual_latest else None
    annual_anchors = filed.keys()
    filed = {**other_dates, **filed}
    current = {**other_names, **current}
    if not filed:
        return []
    newest = date.fromisoformat(max(d for dates in filed.values() for d in dates))
    by_business: dict[str, list[str]] = defaultdict(list)
    for anchor in current:
        by_business[business(anchor)].append(anchor)
    out = []
    for key, anchors in sorted(by_business.items()):
        first_registrant = min(anchors, key=lambda a: (min(filed[a]), a))
        for anchor in sorted(anchors):
            first, last = min(filed[anchor]), max(filed[anchor])
            name, cik = current[anchor]
            start = None if anchor == first_registrant else _earlier(first, (succeeded or {}).get(cik))
            reference_date = annual_newest if annual_newest and anchor in annual_anchors else newest
            still_filing = date.fromisoformat(last) >= reference_date - STILL_FILING_WITHIN
            end = None if still_filing else (date.fromisoformat(last) + STILL_FILING_WITHIN).isoformat()
            end = _earlier(end, (deregistered or {}).get(cik))
            used_names = [IssuerName(key, used, since, until)
                          for used, since, until, _ in registrant_names(name, (submissions or {}).get(cik))]
            on_filings = {issuer_words(held.name) for held in used_names if any(held.holds_on(d) for d in filed[anchor])}
            out += [IssuerName(key, held.name, _later(start, held.valid_from), _earlier(end, held.valid_to))
                    for held in used_names if issuer_words(held.name) in on_filings]
    return out


def name_on(name: str, submission: Mapping[str, Any] | None, day: str) -> str:
    """The name a registrant filed under that day, by its saved submission history; EDGAR's current name where the history
    is not saved or has a gap there."""
    held = [IssuerName("", used, since, until) for used, since, until, _ in registrant_names(name, submission)]
    return max((n for n in held if n.holds_on(day)), key=lambda n: n.valid_from or "", default=held[0]).name


def form_family(name: str) -> str | None:
    """"us" or "foreign" from the legal form the name ends in, by the countries that use it (`legal_forms.family`), or None
    when it ends in none or in one used both in the US and elsewhere. Filings write a US firm's Inc. as Corporation and back
    freely, so only a US form against a foreign one says the mention names another legal entity: "Broadcom Ltd" in February
    2016 is not Broadcom Corp. A run-together list ("Lam Research Corporation Applied Materials Inc And ASML Holding NV")
    takes the form of the firm it ends with."""
    form = legal_form(STATE_SUFFIX.sub("", name))
    return legal_forms.family(form) if form else None


class Resolver:
    """Maps a counterparty name to a node id. A customer, supplier, competitor or partner is a corpus business when `same_firm`
    matches one of its names that holds on the mentioning filing's date (`issuer_names`); when several businesses match, only
    an identical normalised name decides, else it stays a name node. A one-word mention that only begins a business's name
    matches it only when that word begins one listed firm's name, or the business once registered under that word alone:
    "Micron" is Micron Technology, while "Taiwan", "United" or "Banks" begin several (`shared_first_words`). The match is dropped, leaving a name node, when the
    mention's legal form is of the other family from every name the business has had, on any date. A subsidiary is a legal entity: it is a corpus business
    only when its name, legal form included, equals one of that business's names, on any date, and the business is not the
    parent itself.

    A name whose business has stopped filing under it still means that business, "Xilinx" after AMD bought it, where the
    mention is the whole name, no other business here ever held it, and no other registrant had taken it by then (`taken`,
    each name's first filing date by a registrant outside the corpus): "SanDisk" is the firm Western Digital bought until the
    one it spun off files."""

    def __init__(self, issuers: Iterable[IssuerName], shared: Collection[str] = frozenset(),
                 taken: Mapping[tuple[str, ...], str] | None = None) -> None:
        names: dict[str, list[tuple[tuple[str, ...], IssuerName]]] = defaultdict(list)
        entities: dict[str, set[tuple[str, ...]]] = defaultdict(set)
        families: dict[str, set[str | None]] = defaultdict(set)
        for issuer in issuers:
            if issuer_words(issuer.name):
                names[issuer.business].append((issuer_words(issuer.name), issuer))
                entities[issuer.business].add(entity_words(issuer.name))
                families[issuer.business].add(form_family(issuer.name))
        self.names, self.entities, self.families = dict(names), dict(entities), dict(families)
        self.shared = frozenset(shared)
        self.taken = dict(taken or {})
        self.ambiguous: Counter[str] = Counter()
        self.other_form: Counter[str] = Counter()
        self.spelled: dict[str, tuple[str, ...]] = {}

    def _name(self, name: tuple[str, ...]) -> str:
        """A name node, one for every spacing of the same letters: "STATS ChipPAC" and "STATSChipPAC", or "ST
        Microelectronics" and "STMicroelectronics", take the id of the spacing loaded first."""
        return "name:" + "-".join(self.spelled.setdefault("".join(name), name))

    def _business(self, key: str, counterparty: str, name: tuple[str, ...]) -> str:
        family, known = form_family(counterparty), self.families[key]
        if family is not None and None not in known and family not in known:
            self.other_form[" ".join(name)] += 1
            return self._name(name)
        return f"business:{key}"

    def _lapsed(self, name: tuple[str, ...], on: str) -> str | None:
        """The one business that ever held exactly this name and no longer files under it, unless another firm took it."""
        holders = [key for key, forms in self.names.items() if any(f == name for f, _ in forms)]
        if len(holders) != 1 or self.taken.get(name, "9999") <= on[:10]:
            return None
        ends = [issuer.valid_to for f, issuer in self.names[holders[0]] if f == name]
        return holders[0] if all(end is not None and end < on[:10] for end in ends) else None

    def node(self, counterparty: str, role: str, parent: str, on: str) -> str | None:
        if role == "subsidiary":
            entity = entity_words(counterparty)
            if not entity or not words(counterparty):
                return None
            match = sorted(key for key, forms in self.entities.items() if entity in forms and key != parent)
            return f"business:{match[0]}" if len(match) == 1 else "name:" + "-".join(entity)
        name = words(counterparty)
        if not name:
            return None
        # A filer calling itself or its own segment by a name it registered later, as Cree did "Wolfspeed", names itself.
        if any(form == name for form, _ in self.names.get(parent, ())):
            return f"business:{parent}"
        held = {key: {form for form, issuer in forms if issuer.holds_on(on[:10])} for key, forms in self.names.items()}
        # A shared word still names a business, under a name it holds on the date, that once registered under exactly that
        # word: "Sony" for SONY CORP, now Sony Group.
        loose = sorted(key for key, forms in held.items()
                       if any(same_firm(" ".join(name), " ".join(f)) and (len(f) <= len(name) or not self.too_short(name))
                              for f in forms)
                       or forms and self.too_short(name) and any(f == name for f, _ in self.names[key])
                       and any(same_firm(" ".join(name), " ".join(f)) for f in forms))
        exact = [key for key in loose if name in held[key]]
        if len(loose) == 1:
            return self._business(loose[0], counterparty, name)
        if len(loose) > 1:
            if len(exact) == 1:
                return self._business(exact[0], counterparty, name)
            self.ambiguous[" ".join(name)] += 1
        elif lapsed := self._lapsed(name, on):
            return self._business(lapsed, counterparty, name)
        return self._name(name)

    def answered(self, answer: str, written: str, role: str, parent: str, on: str) -> str | None:
        """The node of the business a name_entities run gives for a written name. Where that is no corpus business but the
        written name is, the written name decides: a filing's "ON Semiconductor" is the filer registered under it, although
        the run gives its trade name, "onsemi"."""
        node = self.node(answer, role, parent, on)
        if node is None or not node.startswith("name:") or same_firm(answer, written):
            return node
        counted = self.ambiguous.copy(), self.other_form.copy()
        own = self.node(written, role, parent, on)
        self.ambiguous, self.other_form = counted
        return own if own is not None and own.startswith("business:") else node

    def too_short(self, name: Sequence[str]) -> bool:
        """Whether name words are one word that begins several listed firms' names, too little to name one firm."""
        return len(name) == 1 and first_word(name[0]) in self.shared


def _too_loose(resolver: Resolver, short: str, role: str, parent: str, on: str) -> bool:
    """Whether the short form is one shared word that names no corpus business by itself, so reading the name as it would
    merge it with every other firm the word begins. The resolver's counts of what it found are left as they were."""
    if not resolver.too_short(words(short)):
        return False
    counted = resolver.ambiguous.copy(), resolver.other_form.copy()
    node = resolver.node(short, role, parent, on)
    resolver.ambiguous, resolver.other_form = counted
    return not (node or "").startswith("business:")


def shared_first_words(tickers: Path) -> frozenset[str]:
    """The first words, in the singular, that begin more than one name in SEC's company_tickers.json: none where the file
    is not saved."""
    if not tickers.is_file():
        return frozenset()
    counts = Counter(first_word(" ".join(name)) for name in
                     {words(entry["title"]) for entry in json.loads(tickers.read_text(encoding="utf-8")).values()} if name)
    return frozenset(word for word, count in counts.items() if word and count > 1)


def letters(node: str) -> str:
    """A name node's words run together, as `Resolver` keys every spacing of one name."""
    return node.removeprefix("name:").replace("-", "")


def named_mentions(slots: Mapping[str, Mapping[str, Any]], acceptance: Mapping[str, str], resolver: Resolver,
                   entities: Mapping[str, Mapping[str, Mapping[str, str]]]) -> list[tuple[Mention, str]]:
    """Each link whose counterparty a name_entities run named and no corpus business matches, with that business name.
    `resolver` must be a fresh one, as resolving counts what it finds."""
    out = []
    for slot in sorted(slots):
        for ordinal, link in enumerate(slots[slot]["links"]):
            answer = entities.get(slot, {}).get(str(ordinal))
            if (answer is None or not answer["entity"] or link["role"] == "subsidiary" or KIND.get(link["status"]) is None
                    or link["counterparty"].strip().lower() == llm_arm.UNNAMED):
                continue
            filer = business(link["anchor"])
            node = resolver.answered(answer["entity"], short_forms.before_aside(link["counterparty"]), link["role"], filer,
                                     acceptance[slot])
            if node is not None and node.startswith("name:"):
                out.append((Mention(node, filer, words(link["counterparty"]), date.fromisoformat(acceptance[slot][:10]),
                                    link["counterparty"]),
                            answer["entity"]))
    return out


def lei_nodes(leis: Mapping[str, set[str]]) -> dict[str, str]:
    """The `lei:<LEI>` node each name node joins, by its `letters`. `leis` holds the LEIs the business names given to a
    node's links matched in GLEIF (`reference.gleif.matched`), where only a single exact match counts. A name node joins
    when they matched one LEI between them and another name node matched that LEI too. So a renamed firm's names become one
    node, while a node whose names matched two LEIs, or whose LEI joins nothing, keeps its name key. The id holds no name,
    so it shows none a firm took later, and it depends on no load order."""
    keys: dict[str, list[str]] = defaultdict(list)
    for key, found in leis.items():
        if len(found) == 1:
            keys[next(iter(found))].append(key)
    return {key: f"lei:{lei}" for lei, joined in keys.items() if len(joined) > 1 for key in joined}


def joined_nodes(mentions: Sequence[tuple[Mention, str]], matches: Mapping[str, Mapping[str, Any]],
                 parents: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None, shared: Collection[str] = frozenset(),
                 registrants: Mapping[tuple[str, ...], Mapping[str, str]] | None = None) -> tuple[dict[str, str], dict[str, str]]:
    """The node each name node joins, by its `letters`, and the name node each joined node goes by today. GLEIF joins names
    first (`lei_nodes`), then the filers' own switch from one name to the next (`renames`), whose node takes the `lei:` node
    of either name, or else the older name, so its id shows no name the firm took later. Last come the names other evidence
    shows to be one firm's (`joins`), from GLEIF's `parents`, first words `shared` by several firms and SEC's `registrants` by name among it."""
    leis: dict[str, set[str]] = defaultdict(set)
    for mention, entity in mentions:
        match = matches.get(entity) or {}
        if match.get("basis") == gleif.MATCHED:
            leis[letters(mention.node)].add(match["lei"])
    joined = lei_nodes(leis)
    current = current_names(joined, matches)
    # Every spacing of one name is one node (`letters`), which the first mention spells.
    spelled: dict[str, str] = {}
    by_node: dict[str, set[str]] = defaultdict(set)
    grouped = []
    for mention, _ in mentions:
        key = letters(mention.node)
        node = joined.get(key) or spelled.setdefault(key, mention.node)
        by_node[node] |= leis.get(key, set())
        grouped.append(replace(mention, node=node))
    for old, new in renames(grouped, by_node).items():
        node = new if new.startswith("lei:") else old
        joined.update({letters(name): node for name in (old, new) if name.startswith("name:")})
        if new.startswith("name:"):
            current[node] = new

    # By now each mention's node is the one the steps above gave it.
    placed = [replace(m, node=joined.get(letters(m.node)) or spelled[letters(m.node)], named=m.node) for m, _ in mentions]
    parent_leis = gleif.parent_names(parents or {})
    held: dict[str, set[str]] = defaultdict(set)
    first: dict[str, date] = {}
    for mention, (_, entity) in zip(placed, mentions):
        lei = (matches.get(entity) or {}).get("lei") or parent_leis.get(tokens(entity))
        held[mention.node] |= {lei} if lei else set()
        first[mention.node] = min(first.get(mention.node, mention.filed), mention.filed)
    above = {lei: {parent["lei"] for parent in found.values()} for lei, found in (parents or {}).items()}
    kept, stated = merged(joins(placed, held, above, shared, registrants), first.__getitem__)
    for mention in placed:
        if mention.node in kept:
            joined[letters(mention.named)] = kept[mention.node]
    names_now = {kept.get(node, node): name for node, name in current.items()}
    return joined, {**names_now, **stated}


def current_names(joined: Mapping[str, str], matches: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
    """The name node of each `lei:` node's legal name today, where the filings use that name (`lei_nodes`)."""
    out = {}
    for match in matches.values():
        name = "name:" + "-".join(words(match.get("legal_name") or ""))
        if joined.get(letters(name)) == f"lei:{match['lei']}":
            out[f"lei:{match['lei']}"] = name
    return out


def edge(link: dict[str, Any], issuer_node: str, counterparty_node: str) -> tuple[str, str, str]:
    """(source, target, type): supplies_to runs from supplier to customer, owns from parent to subsidiary, whichever of the
    two the filing's issuer is.

    competes_with and partners_with are symmetric in meaning but stored directed, from the filing's issuer (the firm that
    states the rivalry or partnership) to the counterparty it names. So A's filing naming B and B's filing naming A give
    two relationships, one per point of view, and a reader wanting the undirected link takes either direction."""
    if link["role"] == "customer":
        return issuer_node, counterparty_node, "supplies_to"
    if link["role"] == "supplier":
        return counterparty_node, issuer_node, "supplies_to"
    if link["role"] == "subsidiary":
        return issuer_node, counterparty_node, "owns"
    if link["role"] == "parent":
        return counterparty_node, issuer_node, "owns"
    if link["role"] == "competitor":
        return issuer_node, counterparty_node, "competes_with"
    if link["role"] == "partner":
        return issuer_node, counterparty_node, "partners_with"
    raise ValueError(f"unknown role {link['role']!r}")


RULE_METHODS = {"text", "table", "xbrl", "ex21"}


def extraction_at_load(slots: Mapping[str, Mapping[str, Any]], links_sha256: str | None) -> Extraction:
    """For a link file that does not say what extracted it: what the loader can say, marked as recorded at load. Only
    the retired rules made text and table links, beside XBRL and Exhibit 21 ones, so a file of those alone is the rules
    extractor's; for any other file the extractor is left unknown. No rules hash, code tag or model is ever guessed."""
    methods = {link["source"] for entry in slots.values() for link in entry["links"]}
    return Extraction(extractor="rules" if methods <= RULE_METHODS else None, recorded="load", links_sha256=links_sha256)


def extraction_of(entry: Mapping[str, Any], at_load: Extraction) -> Extraction:
    """The slot's own record, written when its links were extracted, or else what the loader found. The two are never
    mixed: a value the link file leaves out stays empty."""
    found = entry.get("extraction")
    if found is None:
        return at_load
    return Extraction(extractor=found.get("extractor"), rules_sha256=found.get("rules_sha256"),
                      code_tag=found.get("code_tag"), recorded="extraction", links_sha256=at_load.links_sha256)


FAILED = "failed"                   # verify.py's mark for a claim without a valid verdict


def reported_unnamed(link: Mapping[str, Any], verdict: Mapping[str, str] | None) -> bool:
    """Whether a link is one firm the filing reports without naming, worth keeping as a record of its filer: the check
    calls its counterparty an unnamed company, finds the link stated, and the filing gives a figure for it ("one customer
    accounted for 13% of revenue"). A passing mention such as "our suppliers" carries no figure and is not kept."""
    return bool(verdict) and verdict.get("kind") == verify.UNNAMED_COMPANY \
        and verdict["verdict"] in (verify.SUPPORTED, verify.WRONG_STATUS) and any(c.isdigit() for c in link.get("exposure") or "")


def name_kinds(slots: Mapping[str, Mapping[str, Any]], run: Mapping[str, Any]) -> dict[tuple[str, ...], str]:
    """The names a check run judged not to be a company in most of their claims, with the kind it gave most: the kind
    belongs to the name, so a lone "company" among "unnamed_company" verdicts for "Customer A" is the odd one out. A tie
    decides nothing."""
    given: dict[tuple[str, ...], Counter[str]] = defaultdict(Counter)
    for slot, entry in slots.items():
        for ordinal, link in enumerate(entry["links"]):
            kind = (run["verdicts"].get(slot, {}).get(str(ordinal)) or {}).get("kind")
            if kind:
                given[words(short_forms.before_aside(link["counterparty"]))][kind] += 1
    out = {}
    for key, kinds in given.items():
        (top, most), *rest = kinds.most_common()
        others = sum(kinds.values()) - kinds[verify.COMPANY]
        if top != verify.COMPANY and others > kinds[verify.COMPANY] and (not rest or rest[0][1] < most):
            out[key] = top
    return out


def semantic_outcome(link: Mapping[str, Any], verdict: Mapping[str, str] | None) -> tuple[str, tuple[str, ...]] | None:
    """The semantic check's outcome and reason codes for one stored link, or None for an Exhibit 21 line, which the check
    does not cover. Only `supported` passes; a corrected role or status is recorded, not applied. A claim the model gave no valid
    verdict for, after every rerun asked again, is not_checked. A counterparty the check calls anything but a named company
    fails, whatever its verdict.

    Raises:
        ValueError: a text or table link has no verdict, or one the check could not give."""
    if link["source"] == "ex21":
        return None
    if link["source"] not in SEMANTIC_SOURCES:
        return "not_checked", ("no_passage",)
    if verdict is not None and verdict["verdict"] == FAILED:
        return "not_checked", (f"verdict {FAILED}",)
    if verdict is None or verdict["verdict"] not in verify.VERDICTS:
        raise ValueError(f"link has no usable verdict: {verdict}")
    reasons = (f"verdict {verdict['verdict']}",)
    if verdict["verdict"] in verify.CORRECTIONS:
        # A verify_v1 run gave no role with wrong_role, so a correction is recorded only where one was given.
        field = verify.CORRECTIONS[verdict["verdict"]][1]
        reasons += (f"{field} {verdict[field]}",) if verdict.get(field) else ()
    # From verify_v3 each verdict says which way goods or services go; earlier runs did not.
    if verdict.get("flow"):
        reasons += (f"flow {verdict['flow']}",)
    # From verify_v4 each verdict says whether the counterparty is a named company; only one that is can pass.
    if verdict.get("kind"):
        reasons += (f"kind {verdict['kind']}",)
    if verdict.get("kind_from"):
        reasons += (f"kind_from {verdict['kind_from']}",)
    named = verdict.get("kind", verify.COMPANY) == verify.COMPANY
    return ("pass" if verdict["verdict"] == verify.SUPPORTED and named else "fail"), reasons


def matches_links(digest: str | None, expected: str | Collection[str]) -> bool:
    return digest == expected if isinstance(expected, str) else digest in expected


def read_verdicts(path: Path, links_sha256: str | Collection[str]) -> dict[str, Any]:
    """A complete verify_corpus run over exactly these links.

    Raises:
        SystemExit: the run stopped before asking about every link, or it judged another links file."""
    raw = path.read_bytes()
    verdicts = json.loads(raw)
    if not matches_links(verdicts.get("links_sha256"), links_sha256):
        raise SystemExit(f"{path} judged another links file ({verdicts.get('links')}); run verify_corpus on these links")
    if not verdicts.get("complete"):
        raise SystemExit(f"{path} stopped before asking about every link; run verify_corpus again to finish it")
    return {**verdicts, "sha256": hashlib.sha256(raw).hexdigest()}


def read_entities(path: Path, links_sha256: str | Mapping[str, Collection[str]]) -> dict[str, dict[str, dict[str, str]]]:
    """A name_entities run's answers over exactly these links, by slot and then ordinal.

    Raises:
        SystemExit: the run named the entities of another links file."""
    run = json.loads(path.read_text(encoding="utf-8"))
    digest = run.get("links_sha256")
    if not matches_links(digest, links_sha256):
        raise SystemExit(f"{path} named the entities of another links file ({run.get('links')}); run name_entities on these links")
    if not isinstance(links_sha256, str) and run["entities"].keys() - links_sha256[digest]:
        raise SystemExit(f"{path} contains entities outside the links file it names")
    return run["entities"]


def load(store: Store, slots: dict[str, dict[str, Any]], acceptance: dict[str, str], ingested_at: datetime,
         submissions: Mapping[str, Mapping[str, Any]] | None = None, *, links_sha256: str | None = None,
         verdicts: Sequence[Mapping[str, Any]] = (),
         definitions: Callable[[str], dict[tuple[str, ...], set[str]]] | None = None,
         filed_elsewhere: Mapping[str, Iterable[str]] | None = None,
         entities: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None,
         matches: Mapping[str, Mapping[str, Any]] | None = None,
         source_extractions: Mapping[str, Extraction] | None = None,
         forms: Mapping[str, str] | None = None, shared: Collection[str] = frozenset(),
         parents: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None,
         succeeded: Mapping[str, str] | None = None, deregistered: Mapping[str, str] | None = None,
         taken: Mapping[tuple[str, ...], str] | None = None) -> Counter[str]:
    """Write one document per slot and one assertion per loadable link; returns counts of what was written and skipped.
    `slots` has the shape of semis_links.json, `acceptance` maps each slot to EDGAR's acceptanceDateTime (UTC), and
    `submissions` holds saved EDGAR submission histories by 10-digit CIK, for dated former names. Each assertion's ordinal
    is the link's position in its slot's list, counted before any skips. Each document also gets what extracted its links
    (`extraction_of`), with `links_sha256`, the hash of the link file read, and each LLM link the model and prompt version
    it carries, if any. For each of `verdicts`, complete verify_corpus runs as `read_verdicts` returns them, each stored
    link also gets that run's semantic check outcome (`semantic_outcome`). With `definitions`, which gives the short forms
    each slot's filing defines, a counterparty the filing names by a short form, or cuts short inside a long form it
    defines, is named by that long form (`short_forms.expanded`), so "GF" and "GLOBALFOUNDRIES Inc." are one node. A short
    form its own filing does not define takes the long form every earlier filing gives it, where those filed by then
    all name one firm (`defined_before`). A long form whose defined short form begins it takes the short form, so "ASML
    Holding N.V." and "ASML" are one node too. A counterparty written with no capital letter is a description ("third-party
    foundries"), not a name, and makes no node. With `entities`, a name_entities run's answers by slot and ordinal
    (`read_entities`), a link it answered for is named by the business it gives instead, so every spelling of one firm is
    one node; one it found no single business behind makes no node. An answer the filings contradict is first replaced
    (`entity_answers.checked`). The name as written stays in the assertion. With
    `entities` and `matches`, each business name's GLEIF match, the name nodes of one LEI are one `lei:` node
    (`lei_nodes`), and each of its assertions keeps the name node it took on its filing date (`Store.record_name`). The business name each
    link was given is kept too (`Store.record_firms`). The LEIs a
    node's names matched, or that `parents`, GLEIF's parents by LEI, give under the same legal name, are kept to find owners
    with (`Store.record_leis`). `succeeded`, `deregistered` and `taken` are as `issuer_names` and `Resolver` read them."""
    issuers = issuer_names(slots, acceptance, submissions, filed_elsewhere, forms, succeeded, deregistered)
    resolver = Resolver(issuers, shared, taken)
    corrected: Counter[str] = Counter()
    if entities:
        entities, corrected = entity_answers.checked(slots, entities, acceptance, shared, definitions)
    joined, current = joined_nodes(named_mentions(slots, acceptance, Resolver(issuers, shared, taken), entities or {}), matches or {},
                                   parents, shared, registrants_by_name(submissions or {}))
    earlier = defined_before(slots, acceptance, definitions) if definitions is not None else None
    verdicts = [{**run, "name_kinds": name_kinds(slots, run)} for run in verdicts]
    semantic_runs = {(run["model"], run["prompt_version"]): run for run in verdicts}
    at_load = extraction_at_load(slots, links_sha256)
    counts: Counter[str] = Counter(corrected)
    outcomes: list[CheckOutcome] = []
    unnamed: list[Unnamed] = []
    firms: list[tuple[int, str]] = []
    parent_leis = gleif.parent_names(parents or {})
    leis = {(f"business:{issuer.business}", parent_leis[name]) for issuer in issuers
            if (name := tokens(issuer.name)) in parent_leis}

    def reported(link: Mapping[str, Any], slot: str, ordinal: int, parent: str,
                 runs: Sequence[Mapping[str, Any]]) -> list[Unnamed]:
        """The unnamed firm a link that makes no node still reports, for each check run that finds one (`reported_unnamed`)."""
        return [Unnamed(slot, f"business:{parent}", link["role"], link["counterparty"], link["source"], link["quote"],
                        link.get("exposure") or None, run["model"], run["prompt_version"])
                for run in runs if reported_unnamed(link, run["verdicts"].get(slot, {}).get(str(ordinal)))]

    for slot in sorted(slots):
        published = datetime.fromisoformat(acceptance[slot].replace("Z", "+00:00"))
        available = {link["available_at"] for link in slots[slot]["links"]}
        if len(available) > 1:
            raise ValueError(f"{slot}: links disagree on available_at: {sorted(available)}")
        available_at = datetime.fromisoformat(available.pop()) if available else available_from_acceptance(acceptance[slot])
        store.document(slot, published, available_at, ingested_at, availability_observed=False)
        source_info = source_extractions[slot] if source_extractions is not None else at_load
        extraction = extraction_of(slots[slot], source_info)
        store.record_extraction(slot, extraction, ingested_at)
        runs = [run for run in verdicts if source_extractions is None or run["links_sha256"] == source_info.links_sha256]
        missing = semantic_runs.keys() - {(run["model"], run["prompt_version"]) for run in runs}
        counts["documents"] += 1
        counts[f"extraction recorded at {extraction.recorded}"] += 1
        for found in slots[slot].get("unnamed", []):
            unnamed.append(Unnamed(slot, f"business:{business(found['anchor'])}", found["role"], found["label"], found["source"],
                                   found["quote"], found.get("exposure") or None))
        for ordinal, link in enumerate(slots[slot]["links"]):
            kind = KIND.get(link["status"])
            if kind is None:
                counts[f"skipped {link['status']}"] += 1
                continue
            parent = business(link["anchor"])
            # The extraction prompt's own word for a counterparty the passage does not name. It never makes a node, which
            # would join every filer's unnamed customers into one; it is recorded only where a check run finds one firm
            # the filing reports a figure for (`reported_unnamed`).
            if link["counterparty"].strip().lower() == llm_arm.UNNAMED:
                for run in runs:
                    if reported_unnamed(link, run["verdicts"].get(slot, {}).get(str(ordinal))):
                        unnamed.append(Unnamed(slot, f"business:{parent}", link["role"], link["quote"], link["source"],
                                               link["quote"], link.get("exposure") or None, run["model"], run["prompt_version"]))
                counts["skipped as named by no one"] += 1
                continue
            answer = (entities or {}).get(slot, {}).get(str(ordinal)) if link["role"] != "subsidiary" else None
            if answer is not None and not answer["entity"]:
                counts[f"skipped as {answer['kind']}"] += 1
                unnamed.extend(reported(link, slot, ordinal, parent, runs))
                continue
            named = answer["entity"] if answer is not None else short_forms.subsidiary_name(link["counterparty"]) \
                if link["role"] == "subsidiary" else short_forms.before_aside(link["counterparty"])
            counts["named by its entity"] += answer is not None
            if answer is None and link["role"] != "subsidiary" and short_forms.described(named):
                counts["skipped as described, not named"] += 1
                continue
            if answer is None and definitions is not None and earlier is not None and link["role"] != "subsidiary":
                written = named
                named = short_forms.expanded(named, definitions(slot))
                if named == written:
                    named = short_forms.expanded(named, earlier(words(named), acceptance[slot]))
                # Only this filing's own definition says which firm a shared word means: another filer's "Quantum" may be
                # another firm.
                if named == written and _too_loose(resolver, named, link["role"], parent, acceptance[slot]):
                    named = short_forms.only_long_form(named, definitions(slot))
                full = named
                named = short_forms.shortened(named, {**earlier(words(named), acceptance[slot]), **definitions(slot)})
                # A short form names the firm more briefly only where it is not looser than the name it stands for: "United
                # SiC" for United Silicon Carbide reads as "United", which begins many firms' names.
                if named != full and _too_loose(resolver, named, link["role"], parent, acceptance[slot]):
                    named = full
                counts["named by a form the filings define"] += named != written
            if answer is None:
                counterparty = resolver.node(named, link["role"], parent, acceptance[slot])
            else:
                written = short_forms.before_aside(link["counterparty"])
                counterparty = resolver.answered(named, written, link["role"], parent, acceptance[slot])
                if counterparty is None:
                    # A business may be given a name with no words to match, such as one in Japanese script.
                    counterparty = resolver.node(written, link["role"], parent, acceptance[slot])
            if counterparty is None:
                counts["skipped unnamed"] += 1
                continue
            dated = None
            if link["role"] != "subsidiary" and counterparty.startswith("name:") and letters(counterparty) in joined:
                dated, counterparty = counterparty, joined[letters(counterparty)]
            if answer is not None:
                lei = (matches or {}).get(answer["entity"], {}).get("lei") or parent_leis.get(tokens(answer["entity"]))
                if lei:
                    leis.add((counterparty, lei))
            source, target, type = edge(link, f"business:{parent}", counterparty)
            if source == target:
                counts["skipped self-link"] += 1
                continue
            provenance = Provenance(method=link["source"], role=link["role"], source_status=link["status"],
                                    raw_issuer=name_on(link["issuer"], (submissions or {}).get(str(link.get("issuer_cik") or "").zfill(10)),
                                                       acceptance[slot][:10]), raw_counterparty=link["counterparty"],
                                    narrative_id=link.get("narrative_id") or None, jurisdiction=link.get("jurisdiction"),
                                    source_check=link.get("source_check"))
            assertion = store.assert_(store.relationship(source, target, type), slot, kind, link["quote"],
                                      exposure=link.get("exposure") or None, ordinal=ordinal,
                                      confidence=link.get("confidence"), provenance=provenance)
            counts[f"assertions {kind}"] += 1
            if answer is not None:
                firms.append((assertion, answer["entity"]))
            if dated is not None:
                store.record_name(assertion, dated)
                counts["assertions joined by LEI" if counterparty.startswith("lei:") else "assertions joined by a rename"] += 1
            for run in runs:
                verdict = run["verdicts"].get(slot, {}).get(str(ordinal))
                majority = run["name_kinds"].get(words(short_forms.before_aside(link["counterparty"])))
                if verdict and majority and verdict.get("kind") == verify.COMPANY:
                    verdict = {**verdict, "kind": majority, "kind_from": "name"}
                judged = semantic_outcome(link, verdict)
                if judged is not None:
                    outcomes.append(CheckOutcome(assertion, "semantic", run["code_tag"], judged[0], judged[1],
                                                 model=run["model"], prompt_version=run["prompt_version"],
                                                 inputs_sha256=run["sha256"], checked_at=_iso(ingested_at)))
                    counts[f"semantic {run['model']} {judged[0]}"] += 1
                if reported_unnamed(link, run["verdicts"].get(slot, {}).get(str(ordinal))):
                    unnamed.append(Unnamed(slot, f"business:{parent}", link["role"], link["counterparty"], link["source"],
                                           link["quote"], link.get("exposure") or None, run["model"], run["prompt_version"]))
            if link["source"] in SEMANTIC_SOURCES:
                for model, prompt in sorted(missing):
                    run = semantic_runs[model, prompt]
                    outcomes.append(CheckOutcome(assertion, "semantic", run["code_tag"], "not_checked",
                                                 (NO_SEMANTIC_RUN,), model=model,
                                                 prompt_version=prompt, checked_at=_iso(ingested_at)))
                    counts[f"semantic {model} not_checked"] += 1
            # The key names are those llm_arm.py writes into each cached answer.
            if link["source"] == "llm" and (link.get("model") or link.get("prompt_version")):
                store.record_model(assertion, link.get("model") or None, link.get("prompt_version") or None)
                counts["llm assertions with a model or prompt version"] += 1
    if firms:
        store.record_firms(firms)
    if shared:
        store.record_shared_words(shared)
    if leis:
        store.record_leis(leis)
    if joined:
        store.record_current_names(current)
    if outcomes:
        store.record_check_outcomes(outcomes)
    if unnamed:
        counts["unnamed counterparties recorded"] = store.record_unnamed(unnamed)
    counts["relationships"] = store.db.execute("SELECT COUNT(*) FROM relationships").fetchone()[0]
    counts["ambiguous names"] = sum(resolver.ambiguous.values())
    counts["names of another legal form"] = sum(resolver.other_form.values())
    if by_lei := [node for node in joined.values() if node.startswith("lei:")]:
        counts["name nodes joined by LEI"] = len(by_lei)
        counts["LEI nodes"] = len(set(by_lei))
    store.db.commit()
    return counts


def defined_before(slots: Mapping[str, Any], acceptance: Mapping[str, str],
                   definitions: Callable[[str], dict[tuple[str, ...], set[str]]]
                   ) -> Callable[[tuple[str, ...], str], dict[tuple[str, ...], set[str]]]:
    """For a short form and a filing's acceptance time, the long forms the filings accepted by then give it, so a mention
    never takes a meaning from a later filing. `short_forms.expanded` uses them only when they all name one firm."""
    given: dict[tuple[str, ...], list[tuple[str, str]]] = defaultdict(list)
    for slot in slots:
        for key, fulls in definitions(slot).items():
            given[key] += [(acceptance[slot], full) for full in fulls]
    # The same definitions found by their long form, so a long name can find the short form that begins it.
    by_long: dict[tuple[str, ...], set[tuple[str, ...]]] = defaultdict(set)
    for key, dated in given.items():
        for _, full in dated:
            by_long[words(full)].add(key)

    def before(key: tuple[str, ...], on: str) -> dict[tuple[str, ...], set[str]]:
        """The definitions filed by `on` of the short form `key`, and of every short form defined for the long form `key`."""
        out: dict[tuple[str, ...], set[str]] = {}
        for short in {key, *by_long.get(key, ())}:
            fulls = {full for at, full in given.get(short, ()) if at <= on}
            if fulls:
                out[short] = fulls
        return out
    return before


def succession_dates(path: Path = SUCCESSIONS) -> tuple[dict[str, str], dict[str, str]]:
    """When each registrant that took over from another did so, and when each that gave way deregistered, both by CIK, as
    `annotation/successions.py` found."""
    found = json.loads(path.read_text(encoding="utf-8"))
    ended = {entry["predecessor_cik"]: entry["deregistration"] for entry in found["successions"]}
    ended.update({candidate["cik"]: candidate["deregistration"] for entry in found["ambiguous"] for candidate in entry["candidates"]})
    return ({entry["successor_cik"]: entry["filing_date"] for entry in found["successions"]},
            {cik: filing.rsplit(" ", 1)[1] for cik, filing in ended.items() if filing})


def registrants_by_name(submissions: Mapping[str, Mapping[str, Any]]) -> dict[tuple[str, ...], dict[str, str]]:
    """The saved registrants that ever filed under each name, by CIK, with the last day each did ("9999" where it still does)."""
    out: dict[tuple[str, ...], dict[str, str]] = defaultdict(dict)
    for cik, history in submissions.items():
        for name, until in ((history.get("name"), "9999"), *((former.get("name"), (former.get("to") or "")[:10])
                                                             for former in history.get("formerNames") or [])):
            if name and (key := issuer_words(name)):
                out[key][cik] = max(until, out[key].get(cik, ""))
    return dict(out)


def names_taken(submissions: Mapping[str, Mapping[str, Any]], ours: Collection[str]) -> dict[tuple[str, ...], str]:
    """The first filing date of each name a registrant outside `ours` (10-digit CIKs) files under today, from the saved
    submission histories. A history that lists only recent filings gives a later date than the true one."""
    out: dict[tuple[str, ...], str] = {}
    for cik, history in submissions.items():
        dates = ((history.get("filings") or {}).get("recent") or {}).get("filingDate") or []
        name = words(history.get("name") or "")
        if cik not in ours and dates and name:
            out[name] = min(out.get(name, "9999"), min(dates))
    return out


def pinned_filings(root: Path = ANNOTATION) -> dict[str, list[str]]:
    """The acceptance times of every 10-K the fetch manifests pin, by anchor."""
    out: dict[str, list[str]] = defaultdict(list)
    for name in (*MANIFEST_NAMES, *corpora.manifest_names(root)):
        path = root / name
        if path.exists():
            for slot, entry in json.loads(path.read_text(encoding="utf-8"))["slots"].items():
                if entry.get("acceptance_datetime") and entry.get("anchor"):
                    out[entry["anchor"]].append(entry["acceptance_datetime"])
    return dict(out)


def filing_definitions(manifest: Mapping[str, Mapping[str, Any]], folder: Path | Mapping[str, Path]
                       ) -> Callable[[str], dict[tuple[str, ...], set[str]]]:
    """A reader of the short forms each slot's primary document defines, reading each saved filing once and only when asked.
    A filing that is not saved defines none."""
    read: dict[str, dict[tuple[str, ...], set[str]]] = {}

    def defined(slot: str) -> dict[tuple[str, ...], set[str]]:
        if slot not in read:
            documents = (manifest.get(slot) or {}).get("documents") or []
            root = folder if isinstance(folder, Path) else folder.get(slot)
            path = root / documents[0]["path"] if root and documents and documents[0].get("path") else None
            read[slot] = short_forms.defined(document_text(decode(path.read_bytes())[0])) if path and path.exists() else {}
        return read[slot]
    return defined


def link_inputs(paths: Sequence[Path]) -> tuple[dict[str, dict[str, Any]], dict[str, Extraction], dict[str, set[str]]]:
    """Join disjoint filing slots and keep the exact input digest for extraction and model verdicts."""
    slots, extractions, slot_sets = {}, {}, {}
    for path in paths:
        raw = path.read_bytes()
        part = json.loads(raw)
        digest = hashlib.sha256(raw).hexdigest()
        repeated = slots.keys() & part.keys()
        if repeated:
            raise SystemExit(f"{path.name}: repeated filing slot {min(repeated)}")
        slots.update(part)
        slot_sets[digest] = set(part)
        extraction = extraction_at_load(part, digest)
        extractions.update(dict.fromkeys(part, extraction))
    return slots, extractions, slot_sets


def manifest_inputs(paths: Sequence[Path]) -> tuple[dict[str, dict[str, Any]], dict[str, Path]]:
    """Read filing metadata and retain the root relative to which each document was pinned."""
    slots, roots = {}, {}
    for path in paths:
        for slot, entry in json.loads(path.read_text(encoding="utf-8"))["slots"].items():
            if slot in slots and (slots[slot] != entry or roots[slot] != path.parent):
                raise SystemExit(f"{path.name}: conflicting manifest entries for {slot}")
            slots[slot], roots[slot] = entry, path.parent
    return slots, roots


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--links", type=Path, nargs="+", default=[DEFAULT_LINKS])
    parser.add_argument("--manifest", type=Path, nargs="+", default=[DEFAULT_MANIFEST])
    parser.add_argument("--replace", action="store_true", help="delete an existing database first; it is never appended to")
    parser.add_argument("--ingested-at", type=datetime.fromisoformat, help="ISO time with zone; default: now")
    parser.add_argument("--verdicts", type=Path, nargs="+", default=[],
                        help="complete verify_corpus runs on these links, each stored as semantic check outcomes")
    parser.add_argument("--entities", type=Path, nargs="+", default=[],
                        help="name_entities runs on these links: each counterparty is named by the business it gives")
    parser.add_argument("--gleif", type=Path, nargs="?", const=gleif.ROOT, metavar="FOLDER",
                        help="with --entities, join the name nodes of one LEI, from the GLEIF lookups saved in FOLDER "
                             f"(default {gleif.ROOT}); a name without a saved lookup joins nothing")
    args = parser.parse_args(argv)
    if args.gleif and not args.entities:
        parser.error("--gleif matches the business names of a name_entities run, so it needs --entities")
    if args.db.exists() and not args.replace:
        print(f"{args.db} exists; documents are written once, so pass --replace to rebuild it", file=sys.stderr)
        return 1
    slots, extractions, slot_sets = link_inputs(args.links)
    manifest, roots = manifest_inputs(args.manifest)
    for slot in slots:
        if not (manifest.get(slot) or {}).get("acceptance_datetime"):
            parser.error(f"no filing acceptance time in the supplied manifests for {slot}")
    acceptance = {slot: manifest[slot]["acceptance_datetime"] for slot in slots}
    forms = {slot: entry.get("form") or "10-K" for slot, entry in manifest.items()}
    submissions = {path.stem.removeprefix("CIK"): json.loads(path.read_text(encoding="utf-8"))
                   for path in sorted((ANNOTATION / SUBMISSIONS).glob("CIK*.json"))}
    verdicts = []
    for path in args.verdicts:
        run = read_verdicts(path, slot_sets.keys())
        if run["verdicts"].keys() - slot_sets[run["links_sha256"]]:
            parser.error(f"{path.name} contains verdicts outside the links file it names")
        verdicts.append(run)
    entities = {}
    for path in args.entities:
        named = read_entities(path, slot_sets)
        if entities.keys() & named.keys():
            parser.error(f"{path.name} repeats entity names for a slot")
        entities.update(named)
    matches = gleif.matched(gleif.entity_names({"entities": entities}), args.gleif) if args.gleif else None
    succeeded, deregistered = succession_dates()
    ours = {str(entry["cik"]).zfill(10) for entry in manifest.values() if entry.get("cik")}
    # The new graph is built beside the old one and takes its place only once complete, so a bad input never costs the
    # graph that was there.
    args.db.parent.mkdir(parents=True, exist_ok=True)
    building = args.db.with_name(args.db.name + ".building")
    building.unlink(missing_ok=True)
    store = Store(str(building))
    try:
        counts = load(store, slots, acceptance, args.ingested_at or datetime.now(timezone.utc).replace(microsecond=0),
                      submissions, verdicts=verdicts, definitions=filing_definitions(manifest, roots),
                      filed_elsewhere=pinned_filings(), entities=entities, matches=matches,
                      source_extractions=extractions, forms=forms, shared=shared_first_words(TICKERS),
                      parents=gleif.saved_parents(args.gleif) if args.gleif else None,
                      succeeded=succeeded, deregistered=deregistered, taken=names_taken(submissions, ours))
    except BaseException:
        store.db.close()
        building.unlink(missing_ok=True)
        raise
    store.db.close()
    os.replace(building, args.db)
    print(f"links read: {sum(len(s['links']) for s in slots.values())}")
    for digest in slot_sets:
        print(f"links file sha256: {digest}")
    for key in sorted(counts):
        print(f"{key}: {counts[key]}")
    print(f"wrote {args.db}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
