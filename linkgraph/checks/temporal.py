"""Check 4 of 4, the temporal check: are a stored assertion's direction, dates and status supported? Rules, findings and the
way they combine are those of the entity check (`entity.verdict`).

Two kinds of rule:
- Guards, which a graph built by load.py passes by construction: the direction matches the role (`edge()`), the document
  was not available before it was published, the dates are in order and not after publication, and the kind is the one
  load.py maps the extractor's status to. They catch a graph built by other code, or a later change to the loader.
- The status. A rivalry is never proposed. Any other status is the semantic check's to judge: the model read the passage
  and said whether it gives the link this status (`extract/verify.py`), and its stored answer is taken here. No list of
  words for an end, a denial or a proposal is kept.

Where the graph holds no such answer (an Exhibit 21 row, an XBRL member, a graph loaded without `--verdicts`, or a claim
the model refused for another reason first), the status is not_checked, and so is the check."""

from __future__ import annotations

from datetime import datetime

from ..extract.verify import SUPPORTED, WRONG_STATUS
from ..store.load import KIND, edge
from .entity import FAIL, NOT_CHECKED, PASS, Claim, Finding, Verdict, counterparty_node, filer_node, verdict

# The name stored with each outcome. A change to any rule's behaviour is a new name, so stored outcomes of the old rules
# stay beside the new ones and are never read as theirs.
RULESET = "temporal_v2"


def _time(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None
    except ValueError:
        return None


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


def status_supported(claim: Claim) -> Finding | None:
    """The semantic check found the passage gives the link this status. Where runs of several models disagree, one that
    finds it wrong is enough to fail. A correction has no status."""
    rule = "status_supported"
    if claim.kind == "corrects":
        return None
    # Such a claim takes a deal named elsewhere in a list of rivals for the counterparty's.
    if claim.kind == "proposes" and claim.type == "competes_with":
        return Finding(rule, FAIL, "rivalry_cannot_be_proposed")
    if f"verdict {WRONG_STATUS}" in claim.semantic:
        return Finding(rule, FAIL, "status_not_in_passage")
    if f"verdict {SUPPORTED}" in claim.semantic:
        return Finding(rule, PASS, "status_in_passage")
    return Finding(rule, NOT_CHECKED, "no_verdict_on_status")


def check(claim: Claim) -> Verdict:
    """The temporal check of one assertion."""
    return verdict("temporal", (
        direction_matches_role(claim),
        available_not_before_published(claim),
        valid_dates_supported(claim),
        kind_matches_status(claim),
        status_supported(claim),
    ))
