"""
warning_registry: the single emission path for every warning the package writes.

Stage 1b (lock v2.32 rev-1), design D and migration table E. Each entry keeps
the exact prose the frozen v2.31 code produced, as a template with named
placeholders only where that code interpolated. `render` owns every join and
sort step, so byte identity with the frozen output is proven in one place.

The registry does not decide whether to warn, does not deduplicate, and does
not sort: the emitting site keeps its condition, its position and any dedupe
check it had. Codes are namespaced by concern (TABLE_, FILING_, XBRL_,
TIMESERIES_) so the table warning `scale_unresolved` and the cell status
`scale_unresolved` cannot be confused.

    render(code, **render_params) -> str   strict: unknown code, missing or
                                           extra parameter is an error
    record(code, render_params, metadata)  the structured form kept beside the
                                           prose in `warning_records`
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

__all__ = ["REGISTRY", "WarningSpec", "render", "record", "RegistryError"]


class RegistryError(ValueError):
    """A warning emission that the registry does not recognise."""


@dataclass(frozen=True)
class WarningSpec:
    code: str
    surface: str                 # A: table _manifest.csv, B: extract manifest, C: timeseries manifest
    template: str                # frozen prose with {name} placeholders
    render_params: tuple[str, ...] = ()
    metadata_keys: tuple[str, ...] = ()   # structured fields carried in the record, never rendered
    # how each render parameter is turned into the text the frozen code wrote
    formatters: dict[str, Callable[[Any], str]] = field(default_factory=dict)


def _join_sorted_set(sep: str) -> Callable[[Iterable[str]], str]:
    return lambda values: sep.join(sorted(set(values)))


def _seams(values: Iterable[Iterable[str]]) -> str:
    return "; ".join(f"{item}: {a} -> {b}" for item, a, b in values)


def _weak(values: Iterable[Iterable[str]]) -> str:
    return "; ".join(f"{item} {end} {status}" for item, end, status in values)


_ENTRIES: tuple[WarningSpec, ...] = (
    # ---- surface A: table-level tokens (tables.py) ----------------------
    WarningSpec("TABLE_LOCALE_CONFLICT", "A", "conflicting_number_locales"),
    WarningSpec("TABLE_SCALE_MULTIPLE", "A", "multiple_scales_declared"),
    WarningSpec("TABLE_SCALE_FROM_PRECEDING_TEXT", "A", "scale_from_text_outside_table"),
    WarningSpec("TABLE_SCALE_COLUMN_SCOPED", "A", "column_scoped_scale"),
    WarningSpec("TABLE_SCALE_UNRESOLVED", "A", "scale_unresolved"),
    WarningSpec("TABLE_CURRENCY_MIXED_HEADER_SYMBOLS", "A", "mixed_currency_symbols_in_header"),
    WarningSpec("TABLE_CURRENCY_MIXED_NARRATIVE", "A", "mixed_currency_narrative"),
    WarningSpec("TABLE_CURRENCY_TEXT_SYMBOL_CONFLICT", "A", "currency_text_symbol_conflict"),
    WarningSpec("TABLE_CURRENCY_SYMBOL_WITHOUT_CURRENCY", "A", "currency_symbol_without_currency"),
    WarningSpec("TABLE_SECTION_ROW_UNRECOGNISED", "A", "unrecognised_row_in_section:{labels}",
                ("labels",), formatters={"labels": _join_sorted_set(",")}),
    # ---- surface B: extract manifest sentences ---------------
    WarningSpec("FILING_NO_XBRL", "B",
                "Submissions metadata reports no XBRL for this filing; use scope='tables' for untagged documents."),
    WarningSpec("XBRL_DUPLICATE_CONFLICT", "B",
                "{n} fact group(s) report values that cannot be reconciled even allowing for their declared "
                "decimals; nothing was deduplicated.", ("n",)),
    WarningSpec("XBRL_TRANSFORMATION_UNSUPPORTED", "B",
                "{n} fact(s) use Inline XBRL transformations this parser does not implement ({formats}). "
                "No value is reported for them: display_value and normalized_value are blank and the "
                "displayed characters appear in candidate_value only.",
                ("n", "formats"), formatters={"formats": _join_sorted_set(", ")}),
    WarningSpec("XBRL_EXTRACTION_FAILED", "B", "XBRL extraction failed: {exc}", ("exc",)),
    WarningSpec("FILING_NO_PRIMARY_DOCUMENT", "B", "Filing has no primary document to scrape."),
    WarningSpec("TABLE_WARNINGS_RELAYED", "B", "{table_id}: {parse_warnings}",
                ("table_id", "parse_warnings"), metadata_keys=("codes",)),
    # ---- surface C: timeseries manifest sentences (companyfacts.py) -----
    WarningSpec("TIMESERIES_SHARE_BASIS_CHANGES", "C",
                "share_basis_changes_across_series: {seams}. Values are correct as filed; periods either side "
                "of a seam sit on different share bases (see split_events_reflected) and are not comparable "
                "without adjustment.", ("seams",), formatters={"seams": _seams}),
    WarningSpec("TIMESERIES_SHARE_BASIS_NOT_ESTABLISHED", "C",
                "share_basis_not_fully_established: {weak}. See split_basis_evidence for what could and could "
                "not be established.", ("weak",), formatters={"weak": _weak}),
    WarningSpec("TIMESERIES_SOURCE_VERSION_EVIDENCE", "C",
                "source_version_evidence: {n} selected rows carry cross-version, same-filing consistency, or "
                "date evidence; see source_version_status. Values are as filed; no version is asserted correct "
                "and no fact is identified as the source of an inconsistency.", ("n",)),
)

REGISTRY: dict[str, WarningSpec] = {e.code: e for e in _ENTRIES}
assert len(REGISTRY) == len(_ENTRIES) == 19, "registry must hold exactly the 19 migrated sites"


def render(code: str, **render_params: Any) -> str:
    """The frozen prose for `code`. Strict about the parameter set."""
    spec = REGISTRY.get(code)
    if spec is None:
        raise RegistryError(f"unknown warning code {code!r}")
    given, expected = set(render_params), set(spec.render_params)
    if given != expected:
        raise RegistryError(
            f"{code}: render parameters {sorted(given)} do not match {sorted(expected)}")
    text = spec.template
    for name in spec.render_params:
        fmt = spec.formatters.get(name, str)
        text = text.replace("{" + name + "}", fmt(render_params[name]))
    return text


def record(code: str, render_params: dict[str, Any] | None = None,
           metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    """The structured warning carried beside its prose in `warning_records`."""
    spec = REGISTRY.get(code)
    if spec is None:
        raise RegistryError(f"unknown warning code {code!r}")
    render_params = dict(render_params or {})
    metadata = dict(metadata or {})
    if set(metadata) - set(spec.metadata_keys):
        raise RegistryError(f"{code}: metadata {sorted(set(metadata) - set(spec.metadata_keys))} not declared")
    # Structured values must be JSON-serialisable and stable: lists, not sets.
    params_out = {k: (sorted(v) if isinstance(v, (set, frozenset)) else v) for k, v in render_params.items()}
    return {"code": code, "parameters": params_out, "metadata": metadata}
