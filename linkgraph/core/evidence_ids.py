"""
evidence: route-specific evidence identities and the canonical JSONL rows.

Stage 3 (lock from v2.33 rev-1), design stage3_design.zip (ed350e03…). Three
identity schemes, each a full SHA-256 over canonical identity bytes, rendered
``<scheme>:<64 hex>``. The scheme version names the identity semantics; any
change to inputs or canonicalisation is a new scheme version.

    xbrl_fact_v1          source_sha256 + occurrence (element id, else source order)
    html_cell_v1          source_sha256 + table_id + row_index + col_index
    companyfacts_fact_v1  request_id + accession + filed + taxonomy + concept + unit
                          + period_start + period_end + source_order

JSONL: one ``edgar_evidence_row_v1`` object per CSV row, in CSV row order,
compact, key-sorted, ASCII, LF-terminated. Strings are unescaped; the CSV cell
is reproduced by applying the writer's Excel-safety rule (core._escape).
Numeric values are the canonical decimal string (the text the CSV writer
derives before Excel-safety), never JSON numbers; structural integers and
booleans are native; None is null and "" stays "".
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from .output import _escape

__all__ = ["SCHEMA", "SCHEMES", "canonical_bytes", "evidence_id", "xbrl_identity", "html_identity",
           "companyfacts_identity", "jsonl_row", "jsonl_line", "write_jsonl", "csv_cell_from_jsonl",
           "XBRL_TYPING", "HTML_TYPING", "CF_TYPING"]

SCHEMA = "edgar_evidence_row_v1"
SCHEMES = ("xbrl_fact_v1", "html_cell_v1", "companyfacts_fact_v1")

# Typing contracts: (structural integer columns, boolean columns, numeric-string columns).
XBRL_TYPING = ({"n_dimensions", "duplicate_count", "source_order"},
               {"is_custom", "xsi_nil", "is_hidden", "presentation_observed"},
               {"display_value", "normalized_value", "candidate_value"})
HTML_TYPING = ({"row_index", "col_index"}, set(), {"display_value", "normalized_value", "scale"})
CF_TYPING = ({"period_end_year", "duration_days", "filing_fiscal_year", "candidate_count"},
             {"selected_from_amendment"}, {"value"})


def canonical_bytes(obj: Any) -> bytes:
    return json.dumps(obj, separators=(",", ":"), sort_keys=True, ensure_ascii=True).encode("utf-8")


def evidence_id(scheme: str, identity: dict[str, Any]) -> str:
    if scheme not in SCHEMES:
        raise ValueError(f"unknown evidence scheme {scheme!r}")
    return f"{scheme}:{hashlib.sha256(canonical_bytes({'scheme': scheme, **identity})).hexdigest()}"


def xbrl_identity(row: dict[str, Any]) -> dict[str, Any]:
    eid = str(row.get("source_element_id", "") or "")
    occurrence = {"element_id": eid} if eid else {"source_order": int(row["source_order"])}
    return {"source_sha256": str(row.get("source_sha256", "")), "occurrence": occurrence}


def html_identity(row: dict[str, Any]) -> dict[str, Any]:
    return {"source_sha256": str(row.get("source_sha256", "")), "table_id": str(row["table_id"]),
            "row_index": int(row["row_index"]), "col_index": int(row["col_index"])}


def companyfacts_identity(row: dict[str, Any], request_id: str, source_order: int) -> dict[str, Any]:
    return {"request_id": request_id, "accession": str(row["accession"]), "filed": str(row["filed"]),
            "taxonomy": str(row["taxonomy"]), "concept": str(row["concept"]), "unit": str(row["unit"]),
            "period_start": str(row["period_start"]), "period_end": str(row["period_end"]),
            "source_order": int(source_order)}


def _typed(value: Any, col: str, typing: tuple[set[str], set[str], set[str]]) -> Any:
    ints, bools, numeric = typing
    if value is None:
        return None
    if col in bools:
        return value if isinstance(value, bool) or value == "" else {"True": True, "False": False}[str(value)]
    if col in ints:
        return "" if value == "" else int(value)
    if col in numeric:
        return "" if value == "" else str(value)
    return str(value)


def jsonl_row(scheme: str, identity: dict[str, Any], row: dict[str, Any], columns: Sequence[str],
              typing: tuple[set[str], set[str], set[str]]) -> dict[str, Any]:
    return {"schema": SCHEMA, "evidence_id": evidence_id(scheme, identity), "identity": identity,
            "data": {c: _typed(row.get(c, ""), c, typing) for c in columns}}


def jsonl_line(obj: dict[str, Any]) -> str:
    return json.dumps(obj, separators=(",", ":"), sort_keys=True, ensure_ascii=True) + "\n"


def write_jsonl(path: str | Path, rows: Iterable[dict[str, Any]], columns: Sequence[str], scheme: str,
                identity_of: Callable[[dict[str, Any]], dict[str, Any]],
                typing: tuple[set[str], set[str], set[str]]) -> Path:
    """One line per row in the given order; the canonical companion of a CSV written from the same rows."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(jsonl_line(jsonl_row(scheme, identity_of(row), row, columns, typing)))
    return p


def csv_cell_from_jsonl(value: Any) -> str:
    """The CSV cell text for a JSONL data value: typing text, then the writer's Excel-safety rule."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "True" if value else "False"
    return _escape(str(value), True)
