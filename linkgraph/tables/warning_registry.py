"""
warning_registry: the single emission path for every warning the package writes.

Each entry is the exact token a table warning carries, as a template with
named placeholders where a value is interpolated. `render` owns every join and
sort step, so the output is defined in one place.

The registry does not decide whether to warn, does not deduplicate, and does
not sort: the emitting site keeps its condition, its position and any dedupe
check it had. Codes are namespaced (TABLE_) so the table warning
`scale_unresolved` and the cell status `scale_unresolved` cannot be confused.

    render(code, **render_params) -> str   strict: unknown code, missing or
                                           extra parameter is an error
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

__all__ = ["REGISTRY", "WarningSpec", "render", "RegistryError"]


class RegistryError(ValueError):
    """A warning emission that the registry does not recognise."""


@dataclass(frozen=True)
class WarningSpec:
    code: str
    surface: str                 # A: table-level tokens
    template: str                # frozen prose with {name} placeholders
    render_params: tuple[str, ...] = ()
    # how each render parameter is turned into the text the frozen code wrote
    formatters: dict[str, Callable[[Any], str]] = field(default_factory=dict)


_ENTRIES: tuple[WarningSpec, ...] = (
    # ---- surface A: table-level tokens ----------------------
    WarningSpec("TABLE_LOCALE_CONFLICT", "A", "conflicting_number_locales"),
    WarningSpec("TABLE_SCALE_MULTIPLE", "A", "multiple_scales_declared"),
    WarningSpec("TABLE_SCALE_FROM_PRECEDING_TEXT", "A", "scale_from_text_outside_table"),
    WarningSpec("TABLE_SCALE_COLUMN_SCOPED", "A", "column_scoped_scale"),
    WarningSpec("TABLE_SCALE_UNRESOLVED", "A", "scale_unresolved"),
    WarningSpec("TABLE_CURRENCY_MIXED_HEADER_SYMBOLS", "A", "mixed_currency_symbols_in_header"),
    WarningSpec("TABLE_CURRENCY_MIXED_NARRATIVE", "A", "mixed_currency_narrative"),
    WarningSpec("TABLE_CURRENCY_TEXT_SYMBOL_CONFLICT", "A", "currency_text_symbol_conflict"),
    WarningSpec("TABLE_CURRENCY_SYMBOL_WITHOUT_CURRENCY", "A", "currency_symbol_without_currency"),
)

REGISTRY: dict[str, WarningSpec] = {e.code: e for e in _ENTRIES}
assert len(REGISTRY) == len(_ENTRIES) == 9, "registry must hold exactly the 9 table warnings"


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
