"""The section audit of a filing the project loads: the loader's own record of it, and beside that the join of edgartools'
section names to the primary document's blocks.

The audit reads the loaded narrative and never changes it. Every passage keeps its section and its narrative_id, every
digest is the loader's, and nothing from edgartools creates, changes, validates or replaces a passage or a citation. Where
edgartools is not installed, the loader's record comes back with a note in place of the join.

    python -m linkgraph.structured.audit --accession 0000104169-17-000021 --ticker WMT --out audit.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..documents import loader as _narrative
from ..sources.sec.filings import lookup_filing, resolve_entity
from . import edgartools as _edgartools
from . import sections as _sections


def _loader_record(filing: Mapping[str, Any], loaded: Any) -> dict[str, Any]:
    result = loaded.result
    return {"filing": {key: filing.get(key) for key in ("accession", "form", "filing_date", "report_date")},
            "ruleset": result.ruleset, "status": result.status, "digest": result.digest,
            "sources": [{"name": d.source.name, "role": d.source.role, **d.source.document.to_mapping(),
                         "content_sha256": d.content_sha256} for d in loaded.documents],
            "notes": [*result.notes, *loaded.notes]}


def section_audit(filing: Mapping[str, Any]) -> dict[str, Any]:
    """The loader's fields for `filing`, a record from `sources/sec/filings`, as `filing.load` reports them, with
    `section_join`, the join's record, beside them. Without edgartools, `section_join` is None and `audit_notes` says
    why; any other refusal of the structured branch is raised."""
    record = _loader_record(filing, _narrative.load(filing))
    try:
        joined = _sections.join_filing(filing)
    except _edgartools.NotInstalled as exc:
        return {**record, "section_join": None, "audit_notes": [f"no section audit: {exc}"]}
    return {**record, "section_join": joined.to_mapping(), "audit_notes": []}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The section audit of one filing, beside its loaded narrative.")
    parser.add_argument("--accession", required=True)
    who = parser.add_mutually_exclusive_group(required=True)
    who.add_argument("--ticker")
    who.add_argument("--cik")
    parser.add_argument("--out", type=Path, help="write the audit here rather than to standard output")
    args = parser.parse_args(argv)
    entity = resolve_entity(args.ticker, args.cik)
    # The form is not read when an accession is given; filing.load passes the same.
    audit = {"entity": entity, **section_audit(lookup_filing(entity, args.accession, "10-K", None, True))}
    text = json.dumps(audit, indent=1)
    if args.out is None:
        print(text)
    else:
        args.out.write_text(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
