"""A filing's Inline XBRL facts as edgartools reads them: for citing a figure, and for the customers a filing tags.

edgartools is the one reader of facts. A fact's identity is the document's content hash and the fact's own element id,
the recipe `fact_v1` always had, so a fact keeps its id where the filing gives it one. Only Inline XBRL is read: a filing
whose facts are in a separate instance document has none here.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

from ..core.errors import LinkgraphError
from ..core.evidence_ids import fact_id
from ..parsing.tree import decode
from ..sources.sec import transport as _transport
from ..sources.sec.delivery import content_sha256, without_delivery_script
from . import edgartools

CACHE_SIZE = 4
CONCENTRATION = "ConcentrationRiskPercentage1"
CUSTOMER_AXIS = "srt:MajorCustomersAxis"
BENCHMARK_AXIS = "us-gaap:ConcentrationRiskByBenchmarkAxis"
_cache: "OrderedDict[tuple[str, str], FilingFacts]" = OrderedDict()
_lock = threading.Lock()


@dataclass(frozen=True)
class FilingFacts:
    rows: tuple[Mapping[str, Any], ...]
    source: Mapping[str, Any]
    by_id: Mapping[str, Mapping[str, Any]]


def _number(fact: Mapping[str, Any]) -> str | None:
    """The fact's value as a number with its scale and sign applied, as edgartools gives it, or None."""
    if not fact.get("is_numeric") or fact.get("is_nil"):
        return None
    for candidate in (fact.get("value"), fact.get("numeric_value")):
        try:
            return str(Decimal(str(candidate)))
        except (InvalidOperation, ValueError):
            continue
    return None


def rows(raw: bytes, name: str) -> list[dict[str, Any]]:
    """One row for each Inline XBRL fact of a document, in source order. Empty for a document with none."""
    content, _ = without_delivery_script(raw)
    read = edgartools.inline_facts({name: decode(content)[0]})
    out = []
    for order, fact in enumerate(read["facts"].get(name, ())):
        context = fact.get("context") or {}
        out.append({"concept": fact.get("concept"), "normalized_value": _number(fact), "displayed_value": fact.get("value"),
                    "unit": fact.get("unit"), "decimals": fact.get("decimals"),
                    "period_start": context.get("start_date"), "period_end": context.get("end_date") or context.get("instant"),
                    "dimensions": dict(context.get("dimensions") or {}), "hidden": bool(fact.get("hidden")),
                    "source_document": name, "source_element_id": fact.get("element_id") or "", "source_order": order,
                    "reader": f"{read['source']} {read['version']}"})
    return out


def customer_members(raw: bytes, name: str) -> dict[str, Any] | None:
    """The customers a document tags with a share of revenue or receivables: each member of the major-customers axis,
    with the benchmarks its shares are of. None for a document with no Inline XBRL facts."""
    found = rows(raw, name)
    if not found:
        return None
    members: dict[str, set[str]] = {}
    for row in found:
        if (row["concept"] or "").split(":")[-1] != CONCENTRATION or CUSTOMER_AXIS not in row["dimensions"]:
            continue
        benchmark = row["dimensions"].get(BENCHMARK_AXIS, "").split(":")[-1].removesuffix("Member")
        members.setdefault(row["dimensions"][CUSTOMER_AXIS], set()).add(benchmark or "unstated")
    return {"customer_members": {member: sorted(benchmarks) for member, benchmarks in sorted(members.items())}}


def load(filing: Mapping[str, Any], entity: Mapping[str, Any]) -> FilingFacts:
    """The facts of a filing's primary document, each under its fact id.

    Raises:
        LinkgraphError: the filing names no primary document, or that document has no Inline XBRL facts.
    """
    key = (filing["cik"], filing["accession"])
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    url, name = filing.get("primary_document_url"), filing.get("primary_document")
    if not url or not name:
        raise LinkgraphError("the filing record names no primary document, so its facts cannot be read")
    raw = _transport.http_get(url)
    found = rows(raw, name)
    if not found:
        raise LinkgraphError(f"{name} has no Inline XBRL facts. Facts filed in a separate instance document are not read.")
    source = {"role": "inline", "name": name, "url": url, "content_sha256": content_sha256(raw), "bytes": len(raw)}
    loaded = FilingFacts(tuple(found), source, {fact_id(source["content_sha256"], row): row for row in found})
    with _lock:
        _cache[key] = loaded
        _cache.move_to_end(key)
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return loaded


def clear_cache() -> None:
    with _lock:
        _cache.clear()
