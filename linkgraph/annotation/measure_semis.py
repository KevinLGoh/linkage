"""Phase 0 coverage of the semiconductor corpus, by rules alone: does each 10-K give a subsidiary list and name major customers?

    python3 -m linkgraph.annotation.measure_semis            # reads annotation/filings/semis/; writes semis_coverage.json

Offline: it reads only the bytes pinned in semis_manifest.json. The counts are candidates found by patterns, not verified
relationships; their precision is measured later against annotated examples."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from ..core import refs
from ..core.errors import LinkgraphError
from ..documents import blocks, passages
from ..sources.sec import delivery
from ..tables import reader
from ..xbrl import facts
from .fetch_semis import MANIFEST_NAME

COVERAGE_NAME = "semis_coverage.json"
PERCENT = re.compile(r"\d{1,3}(?:\.\d+)?\s?%|(?:\d{1,3}(?:\.\d+)?|ten|fifteen|twenty|twenty-five|thirty|forty|fifty)\s+percent",
                     re.IGNORECASE)
CUSTOMER = re.compile(r"\bcustomers?\b|\bdistributors?\b", re.IGNORECASE)
REVENUE = re.compile(r"\b(?:revenues?|net sales|sales|shipments)\b", re.IGNORECASE)
NAME = r"[A-Z][A-Za-z0-9&.'-]*(?:\s+(?:[A-Z][A-Za-z0-9&.'-]*|of|and|&)){0,5}"
NAMED_PATTERNS = (
    re.compile(rf"\b(?:sales|revenues?|shipments) (?:to|from) ({NAME})"),
    re.compile(rf"({NAME})(?:\s*\([^)]{{0,80}}\))?,?\s+(?:accounted|represented|comprised)\s+(?:for\s+)?"
               r"(?:approximately\s+|about\s+|more than\s+|over\s+)?\d"),
)
# A capture starting with one of these words is a description of a customer, not its name.
NOT_A_NAME = {
    "a", "an", "the", "our", "we", "one", "two", "three", "no", "each", "any", "all", "other", "these", "this", "such",
    "customer", "customers", "distributor", "distributors", "sales", "revenue", "revenues", "net", "total", "fiscal",
    "in", "for", "during", "as", "of", "and", "approximately", "u.s", "united", "international", "asia", "europe", "china",
    "january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
    "december", "oem", "oems", "odm", "odms", "segment", "product", "products", "it", "they", "which", "none", "top", "largest",
    "ten", "five", "direct", "end", "major", "significant", "certain", "inventory", "accounts", "receivable", "receivables",
}
CUSTOMER_AXIS = "srt:MajorCustomersAxis="
ANONYMOUS_MEMBER = re.compile(r"(?:Major|Top|Largest|Second|Undisclosed|Total|One|Two|Three|Four|Five|Ten)*"
                              r"(?:Customers?|Compan(?:y|ies))", re.IGNORECASE)
EXHIBIT_TITLE = re.compile(r"(?:ex-?\s?\d|exhibit\b|(?:list of )?(?:significant )?subsidiaries\b|name\b|jurisdiction\b|"
                           r"state or\b|country\b|[\w.-]+\.html?$|\d+$)", re.IGNORECASE)


def _named(text: str) -> set[str]:
    out = set()
    for pattern in NAMED_PATTERNS:
        for match in pattern.finditer(text):
            name = re.sub(r"\s+(?:of|and|&)$", "", match.group(1).strip(" .,'"))
            if name and name.split()[0].lower().rstrip(".,'") not in NOT_A_NAME:
                out.add(name)
    return out


def text_customers(narrative: Any) -> dict[str, Any]:
    concentration = [p for p in narrative.blocks if p.kind != "heading" and PERCENT.search(p.text)
                     and CUSTOMER.search(p.text) and REVENUE.search(p.text)]
    names: Counter[str] = Counter()
    for passage in concentration:
        names.update(_named(passage.text))
    return {"concentration_passages": len(concentration), "named_candidates": sorted(names)}


def xbrl_customers(raw: bytes, name: str) -> dict[str, Any] | None:
    try:
        rows = facts.parse_inline_xbrl(raw.decode("utf-8", errors="replace"), {"source_document": name})
    except LinkgraphError:
        return None
    members: dict[str, set[str]] = {}
    for row in rows:
        if row["concept"] != "ConcentrationRiskPercentage1" or CUSTOMER_AXIS not in (row["dimensions"] or ""):
            continue
        dimensions = dict(part.split("=", 1) for part in row["dimensions"].split(";") if "=" in part)
        member = dimensions["srt:MajorCustomersAxis"]
        benchmark = dimensions.get("us-gaap:ConcentrationRiskByBenchmarkAxis", "").split(":")[-1].removesuffix("Member")
        members.setdefault(member, set()).add(benchmark or "unstated")
    return {"customer_members": {m: sorted(b) for m, b in sorted(members.items())}}


def named_member(member: str) -> bool:
    """A member such as AppleIncMember names its customer; CustomerOneMember or TenLargestCustomersMember does not."""
    return not ANONYMOUS_MEMBER.match(member.split(":")[-1])


def subsidiary_rows(raw: bytes, document: Any) -> dict[str, Any]:
    """Table rows with a name and at least one more filled cell, less each table's first row; or, for an exhibit with no
    such table, its short lines other than titles. The larger is an approximate count of listed entities."""
    content, _ = delivery.without_delivery_script(raw)
    table_rows = 0
    for start, end in reader.table_intervals(content):
        view = reader.read_table(content, start, end, document.encoding)
        if view is None:
            continue
        filled = [row for row in view.rows if sum(1 for cell in row if str(cell).strip()) >= 2]
        table_rows += max(0, len(filled) - 1)
    # Lists without a table put each entity in a heading, text or paragraph block, depending on its styling.
    texts = [b.text.strip() for b in document.blocks if b.block_type in ("heading", "text", "paragraph")]
    lines = len({t for t in texts if 0 < len(t) < 200 and not EXHIBIT_TITLE.match(t)} - {document_title(texts)})
    # A list laid out in a table that read_table reads only partly still shows its rows as lines, so take the larger.
    return {"table_rows": table_rows, "short_lines": lines, "entities_estimate": max(table_rows, lines)}


def document_title(texts: list[str]) -> str:
    """The first line that is not an exhibit title: usually the registrant's name above its list."""
    return next((t for t in texts if not EXHIBIT_TITLE.match(t)), "")


def measure(root: Path, entry: dict[str, Any]) -> dict[str, Any]:
    filing_id = refs.FilingId(entry["cik"], entry["accession"])
    primary, *exhibits = entry["documents"]
    raw = (root / primary["path"]).read_bytes()
    document = blocks.extract(refs.Document.of(primary["url"], primary["name"], raw, filing_id), role="primary_html")
    narrative = passages.extract_narrative([document], form="10-K")
    out: dict[str, Any] = {
        "slot": entry["slot"], "anchor": entry["anchor"], "role": entry["role"], "filing_date": entry["filing_date"],
        "parse_status": narrative.status, "passages": len(narrative.blocks),
        "items": sorted({p.section_key for p in narrative.blocks if p.section_key}),
        **text_customers(narrative), "xbrl": xbrl_customers(raw, primary["name"]), "ex21": None,
    }
    if exhibits:
        ex21 = exhibits[0]
        ex_raw = (root / ex21["path"]).read_bytes()
        ex_doc = blocks.extract(refs.Document.of(ex21["url"], ex21["name"], ex_raw, filing_id), role="exhibit")
        out["ex21"] = {"type": ex21["type"], "exhibits": len(exhibits), **subsidiary_rows(ex_raw, ex_doc)}
    return out


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def share(test: Any) -> str:
        return f"{sum(1 for r in rows if test(r))} of {len(rows)}"
    ixbrl = [r for r in rows if r["xbrl"] is not None]
    return {
        "filings": len(rows),
        "parsed_ok": share(lambda r: r["parse_status"] == "ok"),
        "with_ex21": share(lambda r: r["ex21"] is not None),
        "ex21_with_10_or_more_entities": share(lambda r: r["ex21"] is not None and r["ex21"]["entities_estimate"] >= 10),
        "with_concentration_passage": share(lambda r: r["concentration_passages"] > 0),
        "with_text_named_candidate": share(lambda r: bool(r["named_candidates"])),
        "inline_xbrl": f"{len(ixbrl)} of {len(rows)}",
        "inline_xbrl_with_customer_member": f"{sum(1 for r in ixbrl if r['xbrl']['customer_members'])} of {len(ixbrl)}",
        "inline_xbrl_with_named_customer": f"{sum(1 for r in ixbrl if any(map(named_member, r['xbrl']['customer_members'])))}"
                                           f" of {len(ixbrl)}",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args(argv)
    manifest = json.loads((args.root / MANIFEST_NAME).read_text(encoding="utf-8"))
    rows = []
    for slot, entry in sorted(manifest["slots"].items()):
        if entry.get("status") != "ok":
            continue
        row = measure(args.root, entry)
        rows.append(row)
        members = len(row["xbrl"]["customer_members"]) if row["xbrl"] else "-"
        ex21 = row["ex21"]["entities_estimate"] if row["ex21"] else "-"
        print(f"{slot:24} {row['parse_status']:8} conc={row['concentration_passages']:<3} text_names={len(row['named_candidates']):<3} "
              f"xbrl_customers={members!s:<3} ex21_entities={ex21}", flush=True)
    summary = summarise(rows)
    (args.root / COVERAGE_NAME).write_text(json.dumps({"summary": summary, "filings": rows}, indent=1) + "\n", encoding="utf-8")
    print("\n" + "\n".join(f"{k:34} {v}" for k, v in summary.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
