"""Route-specific evidence identities.

Three identity schemes, each a full SHA-256 over canonical identity bytes, rendered ``<scheme>:<64 hex>``. The scheme
version names the identity semantics; any change to inputs or canonicalisation is a new scheme version.

    xbrl_fact_v1          source_sha256 + occurrence (element id, else source order)
    html_cell_v1          source_sha256 + table_id + row_index + col_index
    companyfacts_fact_v1  request_id + accession + filed + taxonomy + concept + unit
                          + period_start + period_end + source_order
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

__all__ = ["SCHEMES", "canonical_bytes", "evidence_id", "xbrl_identity", "html_identity"]

SCHEMES = ("xbrl_fact_v1", "html_cell_v1", "companyfacts_fact_v1")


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
