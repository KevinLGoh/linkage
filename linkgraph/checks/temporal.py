"""Check 4 of 4, the temporal check: are a stored assertion's direction, dates and status supported? The deterministic part
only. Rules, findings and the way they combine are those of the entity check (`entity.verdict`).

Two kinds of rule:
- Guards, which a graph built by load.py passes by construction: the direction matches the role (`edge()`), the document
  was not available before it was published, the dates are in order and not after publication, and the kind is the one
  load.py maps the extractor's status to. They catch a graph built by other code, or a later change to the loader.
- Cue rules, which read the quote for words the extractor does not weigh: a `current` claim near "our former" or
  "previously purchased"; a `terminates` whose only end word is hypothetical ("may be terminated", "upon termination",
  "termination fee"); a `negates` whose only negation is "no other customer", which excepts the firm it names; a proposal of
  rivalry, or one with no word of a proposal. End, negation and proposal words start from rules.py's `TERMINATED`, `NEGATED`
  and `PROPOSED`, so the two agree.

A `pass` means only this: the guards hold and, for prose, the quote has no such cue near the counterparty for a current
claim, or has the cue a termination, negation or proposal needs. It does not mean the link held on the filing's date: a
sentence with no end word can still describe a link that ended, and a share given only for an earlier year is not read
here. Exhibit 21 rows, table rows and XBRL members carry no status words, so their status is not_checked, and so is the
check; `past` and `unclear` statuses are not_checked too."""

from __future__ import annotations

import re
from datetime import datetime

from ..extract.rules import NEGATED, PROPOSED, TERMINATED
from ..store.load import KIND, edge
from .entity import FAIL, NOT_CHECKED, PASS, Claim, Finding, Verdict, counterparty_node, filer_node, locate, verdict, without_asides

# The name stored with each outcome. A change to any rule's behaviour is a new name, so stored outcomes of the old rules
# stay beside the new ones and are never read as theirs.
RULESET = "temporal_v1"
PROSE_METHODS = {"text", "llm", None}
# How far, in characters, a cue may sit from the counterparty's name and still be read as about it.
NEAR = 60

END = re.compile(rf"{TERMINATED.pattern}|\bexpired\b", re.IGNORECASE)
# An end word in a condition or a contract term ends nothing yet.
HYPOTHETICAL_BEFORE = re.compile(r"\b(?:may|might|could|can|cannot|would|will|shall|should|if|upon|unless|whether|right to|"
                                 r"ability to|option to|in the event of|subject to)\b(?:\s+\S+){0,3}\s*$", re.IGNORECASE)
NOT_AN_END_AFTER = re.compile(r"^\w*\s+(?:fees?|charges?|payments?|costs?|provisions?|rights?|clauses?|penalt(?:y|ies)|"
                              r"benefits?|dates?)\b", re.IGNORECASE)
PAST = re.compile(r"\b(?:our|its|their)\s+former\b|"
                  r"\bformer\s+(?:\w+\s+){0,2}?(?:customers?|suppliers?|partners?|joint ventures?|foundr(?:y|ies)|distributors?|"
                  r"vendors?|licensees?)\b|"
                  r"\bpreviously\s+(?:purchased|bought|sourced|supplied|sold|licensed|partnered|relied|used|manufactured)\b",
                  re.IGNORECASE)
NEGATED_OTHERS = re.compile(r"\bno other customer\b", re.IGNORECASE)
PROPOSAL = re.compile(rf"{PROPOSED.pattern}|\bmerger agreement\b|\bplan of merger\b|\bagreement\b[^.;]{{0,40}}?\bto acquire\b|"
                      rf"\bagreed to acquire\b|\btender offer\b|\bpurchase agreement\b|\bagreement to (?:divest|sell|form)\b|"
                      rf"\bwill merge\b", re.IGNORECASE)


def _time(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None
    except ValueError:
        return None


def factual_end_cues(quote: str) -> list[tuple[int, int]]:
    """Spans of end words that report an end, leaving out those in a condition or naming a contract term."""
    spans = []
    for match in END.finditer(quote):
        before, after = quote[max(0, match.start() - 60):match.start()], quote[match.start():match.end() + 30]
        clause = re.split(r"[;,:]", before)[-1]
        # "Can no longer" and "will no longer" state an end; only a termination can be conditional.
        conditional = not match.group(0).lower().startswith("no longer") and HYPOTHETICAL_BEFORE.search(clause)
        if conditional or NOT_AN_END_AFTER.match(after):
            continue
        spans.append(match.span())
    return spans


def past_cues(quote: str) -> list[tuple[int, int]]:
    return [m.span() for m in PAST.finditer(quote)]


def _near(spans: list[tuple[int, int]], names: list[tuple[int, int]]) -> bool:
    return any(max(s - e2, s2 - e) <= NEAR for s, e in spans for s2, e2 in names)


def direction_matches_role(claim: Claim) -> Finding:
    """The type and direction are what `edge()` gives the role, with the filer as the issuer."""
    rule = "direction_matches_role"
    if not claim.role:
        return Finding(rule, NOT_CHECKED, "no_role")
    other = counterparty_node(claim)
    if other is None:
        return Finding(rule, NOT_CHECKED, "filer_not_a_party")
    try:
        source, target, type = edge({"role": claim.role}, filer_node(claim.document_id), other)
    except ValueError:
        return Finding(rule, FAIL, "unknown_role")
    if type != claim.type:
        return Finding(rule, FAIL, "type_does_not_match_role")
    if (source, target) != (claim.source, claim.target):
        return Finding(rule, FAIL, "direction_reversed")
    return Finding(rule, PASS, "direction_matches_role")


def available_not_before_published(claim: Claim) -> Finding:
    rule = "available_not_before_published"
    published, available = _time(claim.published_at), _time(claim.available_at)
    if published is None or available is None:
        return Finding(rule, NOT_CHECKED, "document_time_missing")
    if available < published:
        return Finding(rule, FAIL, "available_before_published")
    return Finding(rule, PASS, "available_after_published")


def valid_dates_supported(claim: Claim) -> Finding | None:
    """A stated `valid_from` is not after `valid_to`, and neither is after the document's publication, except a proposal's
    start, which may lie ahead. No date stated, nothing to check: load.py fills none from a 10-K."""
    rule = "valid_dates_supported"
    if not claim.valid_from and not claim.valid_to:
        return None
    published = claim.published_at[:10]
    if not published:
        return Finding(rule, NOT_CHECKED, "document_time_missing")
    if claim.valid_from and claim.valid_to and claim.valid_from[:10] > claim.valid_to[:10]:
        return Finding(rule, FAIL, "valid_from_after_valid_to")
    if claim.valid_to and claim.valid_to[:10] > published:
        return Finding(rule, FAIL, "valid_to_after_publication")
    if claim.valid_from and claim.kind != "proposes" and claim.valid_from[:10] > published:
        return Finding(rule, FAIL, "valid_from_after_publication")
    return Finding(rule, PASS, "valid_dates_not_after_publication")


def kind_matches_status(claim: Claim) -> Finding | None:
    """The kind is the one load.py maps the extractor's status to. A correction has no status to map."""
    rule = "kind_matches_status"
    if claim.kind == "corrects":
        return None
    if claim.source_status not in KIND:
        return Finding(rule, NOT_CHECKED, "status_not_mapped")
    if KIND[claim.source_status] != claim.kind:
        return Finding(rule, FAIL, "kind_does_not_match_status")
    return Finding(rule, PASS, "kind_matches_status")


def current_without_end_cue(claim: Claim) -> Finding | None:
    """A current `asserts` has no reported end ("terminated", "no longer", "expired") and no past cue ("our former",
    "previously purchased") within `NEAR` characters of the counterparty's name."""
    rule = "current_without_end_cue"
    if claim.kind != "asserts" or claim.source_status != "current":
        return None
    quote = claim.quote or ""
    cues = factual_end_cues(quote) + past_cues(quote)
    if not cues:
        return Finding(rule, PASS, "no_end_cue")
    name = claim.raw_counterparty or ""
    spans = locate(name, quote) or locate(without_asides(name), quote)
    if not spans:
        return Finding(rule, NOT_CHECKED, "end_cue_but_name_not_located")
    if _near(cues, spans):
        return Finding(rule, FAIL, "current_but_end_cue_near_name")
    return Finding(rule, PASS, "end_cue_not_near_name")


def termination_has_end_cue(claim: Claim) -> Finding | None:
    """A `terminates` quote reports an end, not only a condition under which one could happen."""
    rule = "termination_has_end_cue"
    if claim.kind != "terminates":
        return None
    quote = claim.quote or ""
    if factual_end_cues(quote):
        return Finding(rule, PASS, "factual_end_cue")
    if END.search(quote):
        return Finding(rule, FAIL, "end_cue_only_hypothetical")
    return Finding(rule, FAIL, "terminates_without_end_cue")


def negation_has_cue(claim: Claim) -> Finding | None:
    """A `negates` quote denies a link. "No other customer" denies the others and excepts the firm the sentence names."""
    rule = "negation_has_cue"
    if claim.kind != "negates":
        return None
    quote = claim.quote or ""
    cues = [m.group(0) for m in NEGATED.finditer(quote)]
    if not cues:
        return Finding(rule, FAIL, "negates_without_negation_cue")
    if all(NEGATED_OTHERS.fullmatch(cue) for cue in cues):
        return Finding(rule, FAIL, "negation_is_about_other_firms")
    return Finding(rule, PASS, "negation_cue")


def proposal_has_cue(claim: Claim) -> Finding | None:
    """A `proposes` is a deal not yet done, worded as one. Rivalry is never proposed: such a claim takes a deal named
    elsewhere in a list of rivals for the counterparty's."""
    rule = "proposal_has_cue"
    if claim.kind != "proposes":
        return None
    if claim.type == "competes_with":
        return Finding(rule, FAIL, "rivalry_cannot_be_proposed")
    if PROPOSAL.search(claim.quote or ""):
        return Finding(rule, PASS, "proposal_cue")
    return Finding(rule, FAIL, "proposes_without_proposal_cue")


def status_supported(claim: Claim) -> Finding | None:
    """The cue rule that applies to the claim's kind and status; not_checked where the quote is not prose or the status
    has no rule."""
    if claim.kind == "corrects":
        return None
    if claim.method not in PROSE_METHODS:
        return Finding("status_supported", NOT_CHECKED, "quote_is_not_prose")
    for rule in (current_without_end_cue, termination_has_end_cue, negation_has_cue, proposal_has_cue):
        found = rule(claim)
        if found is not None:
            return found
    return Finding("status_supported", NOT_CHECKED, f"{claim.source_status or 'no'}_status_not_checked")


def check(claim: Claim) -> Verdict:
    """The temporal check of one assertion."""
    return verdict("temporal", (
        direction_matches_role(claim),
        available_not_before_published(claim),
        valid_dates_supported(claim),
        kind_matches_status(claim),
        status_supported(claim),
    ))
