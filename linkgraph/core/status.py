"""
status: the additive four-state assurance column on the two filing surfaces.

Stage 1b (lock v2.32 rev-1). Each function is a pure, deterministic function of
columns the frozen v2.31 code already writes; it reads nothing else and
consults no new evidence. The tables are transcribed from the precommitted
design (stage1b_design.zip, A §3 and B §3); the reference implementation
shipped with that design is the independent recomputation oracle.

Vocabulary (fixed): DIRECT, DERIVED_SAFE, PARTIAL, UNRESOLVED.

Both functions raise rather than default when an input is outside its
reachable domain, so a blank or unknown value is a defect, not a fifth state.
"""

from __future__ import annotations

from typing import Any

STATES = ("DIRECT", "DERIVED_SAFE", "PARTIAL", "UNRESOLVED")

_XBRL_INPUTS = ("transformation_status", "duplicate_status", "period_type", "scale", "sign")
_HTML_INPUTS = ("value_type", "normalization_status", "unit")

# Reachable input domains (design A §1 with amendment 01; B §1). Validated
# before any rule runs, so an unknown literal can never be classified by a
# cross-cutting rule such as X3 on the way to the exhaustion check.
XBRL_TRANSFORMATION_STATUSES = frozenset((
    "applied", "no_format", "unsupported_format", "failed", "empty_content", "nil", "not_numeric",
    "unavailable_extracted_instance", "not_applicable_instance", "unavailable_instance",
))
XBRL_DUPLICATE_STATUSES = frozenset(("unique", "consistent_exact", "consistent_with_rounding", "conflicting_duplicate"))
XBRL_PERIOD_TYPES = frozenset(("instant", "duration", ""))
HTML_VALUE_TYPES = frozenset(("number", "percent", "text", "unparsed_numeric", "period", "blank"))
HTML_NORMALIZATION_STATUSES = frozenset(("applied", "ambiguous", "ambiguous_section_unit", "not_applicable", "scale_unresolved"))


class StatusDomainError(ValueError):
    """An input combination the decision table does not cover."""


def _s(row: dict[str, Any], key: str) -> str:
    v = row.get(key, "")
    return "" if v is None else str(v)


def xbrl_status(row: dict[str, Any]) -> str:
    """Surface 1, facts.csv. Design table A, rules X1-X11 in precedence order."""
    ts = _s(row, "transformation_status")
    ds = _s(row, "duplicate_status")
    if ts not in XBRL_TRANSFORMATION_STATUSES or ds not in XBRL_DUPLICATE_STATUSES \
            or _s(row, "period_type") not in XBRL_PERIOD_TYPES:
        raise StatusDomainError(
            f"outside the XBRL status domain: transformation_status={ts!r} "
            f"duplicate_status={ds!r} period_type={_s(row, 'period_type')!r}")
    if ds == "conflicting_duplicate":                                   # X1
        return "UNRESOLVED"
    if ts in ("unsupported_format", "failed"):                          # X2
        return "UNRESOLVED"
    if _s(row, "period_type") == "":                                    # X3
        return "PARTIAL"
    if ts == "nil":                                                     # X4
        return "DIRECT"
    if ts == "not_numeric":                                             # X5
        return "DIRECT"
    if ts == "empty_content":                                           # X6
        return "PARTIAL"
    if ds == "consistent_with_rounding":                                # X7
        return "PARTIAL"
    if ts in ("unavailable_extracted_instance", "not_applicable_instance",
              "unavailable_instance"):                                  # X8 (amendment 01)
        return "DIRECT"
    if ts == "no_format" and _s(row, "scale") in ("", "0") and _s(row, "sign") == "":  # X9
        return "DIRECT"
    if ts == "no_format":                                               # X10
        return "DERIVED_SAFE"
    if ts == "applied":                                                 # X11
        return "DERIVED_SAFE"
    raise StatusDomainError(f"XBRL table exhausted: transformation_status={ts!r} duplicate_status={ds!r}")


def html_status(row: dict[str, Any]) -> str:
    """Surface 2, per-table *_facts.csv. Design table B, rules H1-H8."""
    vt = _s(row, "value_type")
    ns = _s(row, "normalization_status")
    if vt not in HTML_VALUE_TYPES or ns not in HTML_NORMALIZATION_STATUSES:
        raise StatusDomainError(f"outside the HTML status domain: value_type={vt!r} normalization_status={ns!r}")
    if vt == "unparsed_numeric":                                        # H1
        return "UNRESOLVED"
    if vt in ("text", "blank"):                                         # H2
        return "DIRECT"
    if vt == "period":                                                  # H3
        return "DIRECT"
    if vt == "percent":                                                 # H4
        return "DERIVED_SAFE"
    if vt == "number":
        if ns in ("scale_unresolved", "ambiguous", "ambiguous_section_unit"):  # H5
            return "UNRESOLVED"
        if _s(row, "unit") == "":                                       # H6
            return "PARTIAL"
        if ns == "not_applicable":                                      # H7
            return "DIRECT"
        if ns == "applied":                                             # H8
            return "DERIVED_SAFE"
    raise StatusDomainError(f"HTML table exhausted: value_type={vt!r} normalization_status={ns!r} unit={_s(row, 'unit')!r}")
