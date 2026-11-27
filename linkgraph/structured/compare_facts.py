"""Compare the two readers of a filing's XBRL facts, to decide which one owns fact identity.

`linkgraph/xbrl` and edgartools each read the Inline XBRL facts of the same document. Facts are paired by the id the filer
gave the fact's element, the one thing both readers pass through unchanged, and each pair is compared field by field. The
report gives counts and examples and picks no owner: nothing downstream may depend on both readers until that is decided.

It covers Inline XBRL in a filing's primary document. It does not cover edgartools' reader of the XBRL instance and
linkbases, which builds statements: the annotation corpus holds no instance files.

    python -m linkgraph.structured.compare_facts --manifest linkgraph/annotation/manifest.json --out facts.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..core.errors import LinkgraphError
from ..documents.blocks.tree import decode
from ..sources.sec.delivery import without_delivery_script
from ..xbrl import facts as _local
from . import edgartools as _edgartools

FIELDS = ("concept", "context", "period", "dimensions", "unit", "decimals", "nil", "hidden", "numeric", "value")
EXAMPLES = 5


def _number(value: Any) -> Decimal | None:
    if value in ("", None):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _local_view(row: Mapping[str, Any]) -> dict[str, Any]:
    dimensions = sorted(part for part in str(row.get("dimensions") or "").split(";") if part)
    value = _number(row.get("normalized_value"))
    return {"concept": row.get("qname"), "context": row.get("context_id"),
            "period": (row.get("period_type") or "", row.get("period_start") or "", row.get("period_end") or ""),
            "dimensions": dimensions, "unit": row.get("unit") or "", "decimals": str(row.get("decimals") or ""),
            "nil": bool(row.get("xsi_nil")), "hidden": bool(row.get("is_hidden")), "numeric": value is not None, "value": value}


def _external_view(fact: Mapping[str, Any]) -> dict[str, Any]:
    context = fact.get("context") or {}
    instant = context.get("instant")
    period = ((context.get("period_type") or "", "", instant) if instant
              else (context.get("period_type") or "", context.get("start_date") or "", context.get("end_date") or ""))
    dimensions = sorted(f"{axis}={member}" for axis, member in (context.get("dimensions") or {}).items())
    value = _number(fact.get("value")) if fact.get("is_numeric") else None
    return {"concept": fact.get("concept"), "context": fact.get("context_ref"), "period": period, "dimensions": dimensions,
            "unit": fact.get("unit") or "", "decimals": str(fact.get("decimals") or ""), "nil": bool(fact.get("is_nil")),
            "hidden": bool(fact.get("hidden")), "numeric": value is not None, "value": value}


def _shown(value: Any) -> Any:
    return str(value) if isinstance(value, Decimal) else list(value) if isinstance(value, tuple) else value


def compare(local_rows: Sequence[Mapping[str, Any]], external_facts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Pair the two readers' facts for one document by element id and count where each field differs.

    A fact with no element id, or an id carried by several facts, cannot be paired and is counted on its own side: those
    are the facts an identity built on the element id alone would not tell apart."""
    local_ids = Counter(str(row.get("source_element_id") or "") for row in local_rows)
    external_ids = Counter(str(fact.get("element_id") or "") for fact in external_facts)
    ours = {str(row["source_element_id"]): row for row in local_rows if local_ids[str(row.get("source_element_id") or "")] == 1 and row.get("source_element_id")}
    theirs = {str(fact["element_id"]): fact for fact in external_facts if external_ids[str(fact.get("element_id") or "")] == 1 and fact.get("element_id")}
    paired = sorted(ours.keys() & theirs.keys())
    differences: dict[str, int] = {field: 0 for field in FIELDS}
    examples: dict[str, list[dict[str, Any]]] = {field: [] for field in FIELDS}
    inexact_floats = 0
    for element_id in paired:
        mine, other = _local_view(ours[element_id]), _external_view(theirs[element_id])
        for field in FIELDS:
            if field == "value" and not (mine["numeric"] and other["numeric"]):
                continue            # text values are stored differently by design; only figures are compared
            if mine[field] != other[field]:
                differences[field] += 1
                if len(examples[field]) < EXAMPLES:
                    examples[field].append({"element_id": element_id, "concept": mine["concept"], "local": _shown(mine[field]),
                                            "edgartools": _shown(other[field])})
        as_float = theirs[element_id].get("numeric_value")
        if other["value"] is not None and as_float is not None and _number(repr(as_float)) != other["value"]:
            inexact_floats += 1
    return {"local_facts": len(local_rows), "edgartools_facts": len(external_facts), "paired": len(paired),
            "only_local": len(ours.keys() - theirs.keys()), "only_edgartools": len(theirs.keys() - ours.keys()),
            "local_without_element_id": local_ids.get("", 0), "edgartools_without_element_id": external_ids.get("", 0),
            "local_repeated_element_ids": sum(1 for key, count in local_ids.items() if key and count > 1),
            "edgartools_repeated_element_ids": sum(1 for key, count in external_ids.items() if key and count > 1),
            "differences": differences, "examples": {field: found for field, found in examples.items() if found},
            # edgartools also gives each figure as a float; this counts those that are not exactly the figure's digits.
            "edgartools_inexact_floats": inexact_floats}


def compare_document(raw: bytes, name: str) -> dict[str, Any]:
    """Both readers on one Inline XBRL document held as bytes. Nothing is fetched.

    Raises:
        LinkgraphError: the document holds no Inline XBRL facts.
    """
    text = decode(without_delivery_script(raw)[0])[0]
    local_rows = _local.parse_inline_xbrl(text, {})
    external = _edgartools.inline_facts({name: text})
    return {"document": name, "source": external["source"], "source_version": external["version"],
            **compare(local_rows, external["facts"][name])}


def totals(reports: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    counted = ("local_facts", "edgartools_facts", "paired", "only_local", "only_edgartools", "local_without_element_id",
               "edgartools_without_element_id", "local_repeated_element_ids", "edgartools_repeated_element_ids",
               "edgartools_inexact_floats")
    return {"documents": len(reports), **{key: sum(report[key] for report in reports.values()) for key in counted},
            "differences": {field: sum(report["differences"][field] for report in reports.values()) for field in FIELDS}}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare linkgraph's and edgartools' Inline XBRL facts for each filing of a corpus manifest.")
    parser.add_argument("--manifest", required=True, type=Path, help="a manifest of linkgraph/annotation, whose paths are relative to it")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    reports: dict[str, Any] = {}
    skipped: dict[str, str] = {}
    not_on_disk: list[str] = []         # a holdout split is listed in the manifest and kept off this machine
    for name, slot in json.loads(args.manifest.read_text())["slots"].items():
        primary = next((document for document in slot.get("documents", ()) if document.get("type") == slot.get("form")), None)
        if primary is None or not slot.get("is_inline_xbrl"):
            continue
        path = args.manifest.parent / primary["path"]
        if not path.is_file():
            not_on_disk.append(name)
            continue
        try:
            reports[name] = compare_document(path.read_bytes(), primary["name"])
        except (LinkgraphError, OSError) as exc:
            skipped[name] = f"{type(exc).__name__}: {exc}"
        print(name, reports[name]["paired"] if name in reports else skipped[name], flush=True)
    result = {"totals": totals(reports), "skipped": skipped, "not_on_disk": not_on_disk, "documents": reports}
    args.out.write_text(json.dumps(result, indent=1))
    print(json.dumps(result["totals"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
