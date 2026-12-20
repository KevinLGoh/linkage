"""Check 3 of 4, the entity check: are both companies of a stored assertion correctly identified?

Each rule answers one narrow question about one assertion and gives a `Finding`: `pass`, `fail` or `not_checked`, with a
reason code; a rule that does not apply gives none. The check fails if any rule fails, is `not_checked` if any rule could not
decide, and passes only when every rule that applies passed.

A `pass` means only this: the counterparty's name as filed is in the quote, as whole words; the filer is one end of the link
and the counterparty is neither the filer's node nor, by name, the filer itself on that date; the name has none of the
artefact forms in `ARTEFACTS`; no stored semantic check calls the counterparty anything but a named company; and, where the
counterparty became a corpus business, a name of that business matching the mention held on the filing's date, its legal
form does not contradict it, and resolving the name again with `Resolver` gives the stored node. It does not mean the quote is about that firm, that two name nodes are not one firm (Apple and Apple
Computer), that an abbreviation was expanded rightly, or that a name node is not a corpus business under a name it never
filed under. Those need a model or a labelled sheet.

Several rules hold by construction for links whose names were cut from their quotes and load.py stored: the name was cut from the quote, and
the resolution and self-link rules are the loader's own. They guard against an LLM's names, which a quote need not contain,
and against a graph built by other code. The artefact forms and the filer's own name are what this check adds.

`Finding`, `Verdict`, `verdict` and `Claim` are shared with the temporal check."""

from __future__ import annotations

import functools
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Callable, Collection, Iterable, Mapping

from ..annotation.businesses import business
from ..extract.verify import COMPANY, KINDS
from ..reference import places
from ..reference.names import legal_form, same_firm, tokens, words
from ..store.load import IssuerName, Resolver, entity_words, form_family, issuer_words

PASS, FAIL, NOT_CHECKED = "pass", "fail", "not_checked"
OUTCOMES = (PASS, FAIL, NOT_CHECKED)
# The name stored with each outcome. A change to any rule's behaviour is a new name, so stored outcomes of the old rules
# stay beside the new ones and are never read as theirs.
RULESET = "entity_v3"


@dataclass(frozen=True)
class Finding:
    """One rule's answer for one assertion. Reason codes are unique across rules, so a code names its rule."""
    rule: str
    outcome: str
    reason: str


@dataclass(frozen=True)
class Verdict:
    check: str
    outcome: str
    findings: tuple[Finding, ...]

    @property
    def reasons(self) -> tuple[str, ...]:
        """The codes behind the outcome: the failures, else the undecided rules, else every pass."""
        return tuple(f.reason for f in self.findings if f.outcome == self.outcome)


def verdict(check: str, findings: Iterable[Finding | None]) -> Verdict:
    """Fail on any failure; pass only when every applicable rule passed; otherwise not_checked, also when no rule applied."""
    found = tuple(f for f in findings if f is not None)
    outcomes = {f.outcome for f in found}
    if FAIL in outcomes:
        return Verdict(check, FAIL, found)
    if NOT_CHECKED in outcomes or not found:
        return Verdict(check, NOT_CHECKED, found)
    return Verdict(check, PASS, found)


@dataclass(frozen=True)
class Claim:
    """One stored assertion with its relationship and document, as the checks read it."""
    id: int
    document_id: str
    source: str
    target: str
    type: str
    kind: str
    quote: str
    role: str | None = None
    source_status: str | None = None
    method: str | None = None
    raw_issuer: str | None = None
    raw_counterparty: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    jurisdiction: str | None = None
    published_at: str = ""
    available_at: str = ""
    semantic: tuple[str, ...] = ()      # the reason codes of every stored semantic check of the claim

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "Claim":
        return cls(**{name: row[name] for name in cls.__dataclass_fields__})


def filer_node(document_id: str) -> str:
    """The node of the business whose filing this is. A document id is a 10-K slot, `<anchor>_<year>`, as in load.py."""
    return "business:" + business(document_id.rsplit("_", 1)[0])


def counterparty_node(claim: Claim) -> str | None:
    """The side of the relationship that is not the filer, or None when the filer is on neither side."""
    filer = filer_node(claim.document_id)
    if claim.source == filer:
        return claim.target
    if claim.target == filer:
        return claim.source
    return None


class NameIndex:
    """The dated names of the corpus businesses (`issuer_names` in load.py), by business key, and a `Resolver` over them.
    `registrants` holds each filing registrant's own dated names by anchor, apart from the other registrants of its business:
    Marvell Technology, Inc.'s 2022 Exhibit 21 lists Marvell Technology Group Ltd, the business's earlier registrant."""

    def __init__(self, names: Iterable[IssuerName], registrants: Mapping[str, Iterable[IssuerName]] | None = None,
                 incorporated: Mapping[str, str] | None = None, shared: Collection[str] = frozenset()) -> None:
        self.names = tuple(names)
        # Each registrant's place of incorporation by anchor, as EDGAR states it today: "DE", "Cayman Islands".
        self.incorporated = {anchor: place for anchor, place in (incorporated or {}).items() if place}
        by_business: dict[str, list[IssuerName]] = defaultdict(list)
        for name in self.names:
            by_business[name.business].append(name)
        self.by_business = dict(by_business)
        self.registrants = {anchor: list(held) for anchor, held in (registrants or {}).items()}
        self.resolver = Resolver(self.names, shared)

    def of(self, key: str) -> list[IssuerName]:
        return self.by_business.get(key, [])

    def registrant(self, anchor: str) -> list[IssuerName]:
        return self.registrants.get(anchor, [])


FOOTNOTE_MARK = re.compile(r"\(\s*\d{1,2}\s*\)")
ASIDE = re.compile(r"\([^()]*\)")


def _tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text)


def locate(name: str, text: str) -> list[tuple[int, int]]:
    """Spans where `name` occurs in `text` as whole words, ignoring case and the punctuation and spacing between words."""
    tokens = _tokens(name)
    if not tokens:
        return []
    pattern = r"(?<![^\W_])" + r"[\W_]+".join(map(re.escape, tokens)) + r"(?![^\W_])"
    return [m.span() for m in re.finditer(pattern, text, re.IGNORECASE)]


def without_asides(text: str) -> str:
    """The text with footnote marks and then parenthesised asides taken out: "Unissoft (Wuxi) Group Co." is "Unissoft Group Co."."""
    return ASIDE.sub(" ", FOOTNOTE_MARK.sub(" ", text))


def xbrl_member_words(quote: str) -> str:
    """An XBRL member id as words: "crus:AppleIncMember" is "Apple Inc"."""
    local = re.sub(r"Member$", "", quote.strip().rsplit(":", 1)[-1])
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", local)


def _has_words(text: str | None) -> bool:
    return bool(text) and any(c.isalnum() for c in text)


def name_in_quote(claim: Claim) -> Finding:
    """The counterparty's name as filed is in the quote as whole words. A quote that drops an aside the name keeps, or the
    reverse, still counts. Only the name's first word being there ("Arrow" for "Arrow Electronics", which the extractor takes
    from another sentence of the filing) is undecided. An XBRL member id is not prose: the name was read from it, so a match
    there says nothing."""
    rule = "name_in_quote"
    name, quote = claim.raw_counterparty or "", claim.quote or ""
    if not _has_words(name):
        return Finding(rule, NOT_CHECKED, "no_counterparty_name")
    if not _has_words(quote):
        return Finding(rule, NOT_CHECKED, "quote_has_no_words")
    if claim.method == "xbrl":
        member = xbrl_member_words(quote)
        found = locate(name, member) or locate(without_asides(name), member)
        return Finding(rule, NOT_CHECKED, "name_read_from_xbrl_member") if found else Finding(rule, FAIL, "name_not_in_xbrl_member")
    if locate(name, quote):
        return Finding(rule, PASS, "name_in_quote")
    if locate(without_asides(name), without_asides(quote)):
        return Finding(rule, PASS, "name_in_quote_without_asides")
    first = words(name)[:1]
    if len(_tokens(name)) > 1 and first and locate(first[0], quote):
        return Finding(rule, NOT_CHECKED, "only_first_word_of_name_in_quote")
    return Finding(rule, FAIL, "name_not_in_quote")


def filer_is_party(claim: Claim) -> Finding:
    """The filer's own node is one end of the relationship: every extracted link is the filer's."""
    if counterparty_node(claim) is None:
        return Finding("filer_is_party", FAIL, "filer_not_in_relationship")
    return Finding("filer_is_party", PASS, "filer_in_relationship")


def counterparty_is_other_node(claim: Claim) -> Finding | None:
    """The counterparty node is not the filer's node."""
    other = counterparty_node(claim)
    if other is None:
        return None
    if other == filer_node(claim.document_id):
        return Finding("counterparty_is_other_node", FAIL, "counterparty_node_is_filer")
    return Finding("counterparty_is_other_node", PASS, "counterparty_node_differs")


def _letters(text: str) -> str:
    return "".join(tokens(text))


def is_united_states(place: str) -> bool:
    """"United States", "the United States of America", "U.S.A.": the country's name or a longer form of it, but not "U.S. Virgin
    Islands", a place of its own."""
    key, own = _letters(place), tuple(map(_letters, places.united_states()))
    return key.startswith(own) and (key in own or key not in _place_names())


def same_jurisdiction(row: str | None, incorporated: str | None) -> bool | None:
    """Whether an Exhibit 21 row's jurisdiction is the filer's place of incorporation, or None when either is unknown. A US
    filer's state matches its name or a bare "United States": "Delaware, USA" and "United States" for a Delaware filer."""
    if not row or not _has_words(row) or not incorporated:
        return None
    text = row.lower()
    state = places.us_states().get(incorporated.upper())
    if state:
        return state.lower() in text or is_united_states(row)
    return incorporated.lower() in text


def not_filers_own_name(claim: Claim, names: NameIndex | None) -> Finding | None:
    """The mention is not the filer's own name on the filing's date. A customer, supplier, rival or partner fails when it is a
    same-firm match of a name of the filer's business that held then. A subsidiary fails only when its full name, legal form
    included, is the filing registrant's own name then and its row's jurisdiction is the registrant's place of incorporation,
    as EDGAR states it today: "Analog Devices, Inc. United States" under Analog Devices is the parent listing itself, but
    "Ichor Holdings Ltd. Scotland" under the Cayman Ichor Holdings, Ltd. is a namesake, and Marvell Technology Group Ltd under
    its later parent Marvell Technology, Inc. is another registrant's name. Without a jurisdiction on both sides it is
    not_checked."""
    rule = "not_filers_own_name"
    if not _has_words(claim.raw_counterparty):
        return None
    if names is None:
        return Finding(rule, NOT_CHECKED, "no_dated_names")
    on = claim.published_at[:10]
    if claim.role == "subsidiary":
        anchor = claim.document_id.rsplit("_", 1)[0]
        own = [n for n in names.registrant(anchor) if n.holds_on(on)]
        if not own:
            return Finding(rule, NOT_CHECKED, "filer_has_no_dated_names")
        if entity_words(claim.raw_counterparty) not in {entity_words(n.name) for n in own}:
            return Finding(rule, PASS, "subsidiary_differs_from_filer")
        same = same_jurisdiction(claim.jurisdiction, names.incorporated.get(anchor))
        if same is None:
            return Finding(rule, NOT_CHECKED, "subsidiary_has_filers_name")
        return Finding(rule, FAIL, "subsidiary_is_the_filer") if same else Finding(rule, PASS, "subsidiary_is_namesake_elsewhere")
    own = [n for n in names.of(filer_node(claim.document_id).removeprefix("business:")) if n.holds_on(on) and issuer_words(n.name)]
    if not own:
        return Finding(rule, NOT_CHECKED, "filer_has_no_dated_names")
    mention = " ".join(words(claim.raw_counterparty))
    if mention and any(same_firm(mention, " ".join(issuer_words(n.name))) for n in own):
        return Finding(rule, FAIL, "name_is_filers_own_name")
    return Finding(rule, PASS, "name_differs_from_filers_names")


def business_name_held_on_date(claim: Claim, names: NameIndex | None) -> Finding | None:
    """Where the counterparty is a corpus business, the name it was matched on is one of that business's: for a customer,
    supplier, rival or partner, a same-firm match of a name that held on the filing's date; for a subsidiary, its full name,
    on any date, as load.py rules, since a subsidiary outlives its own filings (Xilinx, Inc. under AMD)."""
    rule = "business_name_held_on_date"
    node = counterparty_node(claim)
    if node is None or not node.startswith("business:") or not _has_words(claim.raw_counterparty):
        return None
    if names is None:
        return Finding(rule, NOT_CHECKED, "no_dated_names")
    own = names.of(node.removeprefix("business:"))
    if claim.role == "subsidiary":
        if entity_words(claim.raw_counterparty) in {entity_words(n.name) for n in own}:
            return Finding(rule, PASS, "subsidiary_name_is_business_name")
        return Finding(rule, FAIL, "subsidiary_name_not_business_name")
    mention = " ".join(words(claim.raw_counterparty))
    matching = [n for n in own if issuer_words(n.name) and same_firm(mention, " ".join(issuer_words(n.name)))]
    if not matching:
        return Finding(rule, FAIL, "no_business_name_matches")
    if any(n.holds_on(claim.published_at[:10]) for n in matching):
        return Finding(rule, PASS, "matched_name_held_on_date")
    return Finding(rule, FAIL, "matched_name_not_held_on_date")


def legal_form_agrees(claim: Claim, names: NameIndex | None) -> Finding | None:
    """A customer, supplier, rival or partner resolved to a corpus business does not carry a legal form of the other family
    (US against foreign) from every name that business has had: "Broadcom Ltd" is not Broadcom Corp."""
    rule = "legal_form_agrees"
    node = counterparty_node(claim)
    if node is None or not node.startswith("business:") or claim.role == "subsidiary" or not _has_words(claim.raw_counterparty):
        return None
    if names is None:
        return Finding(rule, NOT_CHECKED, "no_dated_names")
    family = form_family(claim.raw_counterparty)
    if family is None:
        return Finding(rule, PASS, "mention_has_no_legal_form")
    known = {form_family(n.name) for n in names.of(node.removeprefix("business:")) if issuer_words(n.name)}
    if None in known or family in known:
        return Finding(rule, PASS, "legal_form_not_contradicted")
    return Finding(rule, FAIL, "legal_form_of_other_family")


def resolution_reproduces(claim: Claim, names: NameIndex | None) -> Finding | None:
    """A reproduction check, not an independent one: resolving the name as filed again with load.py's `Resolver`, on the
    filing's date, gives the stored counterparty node. It catches a graph built by other rules or from other names."""
    rule = "resolution_reproduces"
    node = counterparty_node(claim)
    if node is None or not claim.role or not _has_words(claim.raw_counterparty):
        return None
    if names is None:
        return Finding(rule, NOT_CHECKED, "no_dated_names")
    parent = filer_node(claim.document_id).removeprefix("business:")
    again = names.resolver.node(claim.raw_counterparty, claim.role, parent, claim.published_at)
    if again == node:
        return Finding(rule, PASS, "stored_node_reproduced")
    return Finding(rule, FAIL, "stored_node_differs")


# Each artefact test names one kind of artefact the schema's Known gaps lists or the all-years graph shows. They are found by
# form, never by length (GF, ZTE and NXP are firms), and never by a list of words kept here: what a name that looks well
# formed stands for ("Industrial", "Other Customer") is the semantic check's to say (`counterparty_is_company`).

def _form_words(name: str) -> list[str]:
    # Dotted abbreviations are one word: "S.A." is "SA", "N.V." is "NV".
    undotted = re.sub(r"\b([A-Za-z])\.(?=[A-Za-z]\b)", r"\1", name)
    return [w.lower() for w in _tokens(undotted)]


def is_bare_year(name: str) -> bool:
    return re.fullmatch(r"\W*(?:19|20)\d\d\W*", name) is not None


def has_no_letters(name: str) -> bool:
    return not any(c.isalpha() for c in name)


def _ends_in_legal_form(name: str) -> bool:
    """By the ISO 20275 list (`reference.names.legal_form`), dotted abbreviations read as one word."""
    return legal_form(" ".join(_form_words(name))) is not None


def is_legal_form_only(name: str) -> bool:
    return _ends_in_legal_form(name) and not words(" ".join(_form_words(name)))


def has_unbalanced_parenthesis(name: str) -> bool:
    """A name cut from a longer text: "Asia (primarily in Korea", "France)", "Light Engine Ltd. (see Note"."""
    return name.count("(") != name.count(")")


def starts_lowercase(name: str) -> bool:
    """A first word with no capital letter at all: "compensation", "c/o Visma", "of Incorporation or Organization", "(as of
    February 21, 2020)". eSilicon and innoCOMM keep a capital, so they are names."""
    first = name.lstrip("([{\"'“‘ ").split()
    word = first[0] if first else ""
    return bool(word) and word[0].isalpha() and word[0].islower() and not any(c.isupper() for c in word)


@functools.cache
def _place_names() -> frozenset[str]:
    return frozenset(map(_letters, (*places.names(), *places.regions())))


def is_region(name: str) -> bool:
    """A place, not a firm, by the CLDR names (`reference.places`): "Finland", "North America", "Delaware"."""
    return _letters(name) in _place_names()


def is_possessive(name: str) -> bool:
    """A name cut before the noun it owned, "LFoundry's", or with a jurisdiction cut after its first word, "Intel China Ltd.
    People’s". Either makes a node apart from the plain name."""
    return re.search(r"['’]s$", name.strip()) is not None


def has_descriptor_clause(name: str) -> bool:
    """An Exhibit 21 entry kept with its description, so it becomes a node apart from the plain name: "High Temperature
    Engineering Corporation, a Delaware corporation"."""
    return re.search(r",\s+an?\s", name) is not None


def has_footnote_digit(name: str) -> bool:
    """A footnote number run into the last word, "Arris1", "Cisco2", which makes a node apart from "Arris"."""
    return re.search(r"(?<![\w-])[A-Z][a-z]{2,}\d$", name.strip()) is not None


ARTEFACTS: tuple[tuple[str, Callable[[str], bool]], ...] = (
    ("name_is_bare_year", is_bare_year),
    ("name_has_no_letters", has_no_letters),
    ("name_is_legal_form_only", is_legal_form_only),
    ("name_has_unbalanced_parenthesis", has_unbalanced_parenthesis),
    ("name_starts_lowercase", starts_lowercase),
    ("name_is_region", is_region),
    ("name_has_descriptor_clause", has_descriptor_clause),
    ("name_has_footnote_digit", has_footnote_digit),
    ("name_is_possessive", is_possessive),
)


def name_not_artefact(claim: Claim) -> Finding:
    """The name is none of `ARTEFACTS`; the first that matches is the reason. A pass says only that these forms are absent."""
    name = (claim.raw_counterparty or "").strip()
    if not name:
        return Finding("name_not_artefact", NOT_CHECKED, "no_counterparty_name")
    for reason, test in ARTEFACTS:
        if test(name):
            return Finding("name_not_artefact", FAIL, reason)
    return Finding("name_not_artefact", PASS, "name_has_no_artefact_form")


def counterparty_is_company(claim: Claim) -> Finding | None:
    """The semantic check, which read the passage, found the counterparty to be one company it names. It applies only where
    the graph stores that answer, so never to an Exhibit 21 row or an XBRL member."""
    kinds = [kind for kind in KINDS if f"kind {kind}" in claim.semantic]
    if not kinds:
        return None
    other = next((kind for kind in kinds if kind != COMPANY), None)
    if other:
        return Finding("counterparty_is_company", FAIL, f"counterparty_is_{other}")
    return Finding("counterparty_is_company", PASS, "counterparty_is_company")


def check(claim: Claim, names: NameIndex | None = None) -> Verdict:
    """The entity check of one assertion. Without `names`, the rules that need dated names are not_checked."""
    return verdict("entity", (
        name_in_quote(claim),
        filer_is_party(claim),
        counterparty_is_other_node(claim),
        name_not_artefact(claim),
        counterparty_is_company(claim),
        not_filers_own_name(claim, names),
        business_name_held_on_date(claim, names),
        legal_form_agrees(claim, names),
        resolution_reproduces(claim, names),
    ))
