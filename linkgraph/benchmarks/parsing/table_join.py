"""Run the table join on files of the corpus and count how each table of the index was paired with edgartools'.

A table of the index with text and no partner is one edgartools lost, and a file where it has no table at all is listed.

    python -m linkgraph.benchmarks.parsing.table_join --files files.txt --jobs 4 --out table_join.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

from ...parsing.index import build_index
from ...parsing.tree import document_text
from ...sources.sec.delivery import without_delivery_script
from ...structured import edgartools, tables
from .workers import run

_own_directories_set = False


def compare(path: str) -> dict[str, Any]:
    global _own_directories_set
    if not _own_directories_set:
        edgartools.own_directories()
        _own_directories_set = True
    raw = Path(path).read_bytes()
    name = Path(path).name
    content = without_delivery_script(raw)[0]
    index = build_index(raw, name)
    hints = edgartools.table_hints(document_text(content))
    joined = tables.join(index, hints)
    return {"path": path, "outcome": "joined", "summary": tables.summary([joined]), "edgartools_tables": len(hints.tables),
            "warnings": [dict(warning) for warning in joined.warnings[:6]]}



def summary(results: Sequence[dict[str, Any]]) -> dict[str, Any]:
    done = [r for r in results if r["outcome"] == "joined"]
    total: dict[str, Counter[str]] = {key: Counter() for key in ("methods", "rows_of_those", "unresolved_by_size", "warnings")}
    for r in done:
        for key in ("methods", "rows_of_those", "unresolved_by_size", "warnings"):
            total[key].update(r["summary"][key])
    return {"files": len(results), "failed": len(results) - len(done),
            "index_tables": sum(r["summary"]["tables"] for r in done), "index_tables_with_text": sum(r["summary"]["with_text"] for r in done),
            "edgartools_tables": sum(r["edgartools_tables"] for r in done),
            "files_where_edgartools_has_no_table_and_the_index_has_some": sorted(
                r["path"] for r in done if not r["edgartools_tables"] and r["summary"]["with_text"]),
            "confirmed_by_text": sum(r["summary"]["confirmed_by_text"] for r in done),
            "confirmed_tables_with_an_unmatched_row": sum(r["summary"]["tables_with_an_unmatched_row"] for r in done),
            "edgartools_tables_unpaired": sum(r["summary"]["edgartools_tables_unpaired"] for r in done),
            **{key: dict(sorted(counter.items())) for key, counter in total.items()}}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Join edgartools' tables to the index's on HTML files.")
    parser.add_argument("--root", type=Path, help="every .htm and .html file under this directory")
    parser.add_argument("--files", type=Path, help="or the paths listed in this file, one to a line")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1), help="worker processes; the report is the same whatever the number")
    parser.add_argument("--limit", type=int, help="only the first N files, in path order")
    args = parser.parse_args(argv)
    if (args.root is None) == (args.files is None):
        parser.error("give --root or --files")
    paths = sorted(str(p) for p in args.root.rglob("*") if p.suffix.lower() in {".htm", ".html"}) if args.root \
        else [line for line in args.files.read_text().splitlines() if line]
    results = run(paths[:args.limit], max(1, args.jobs), compare)
    report = {"summary": summary(results), "results": results}
    if args.out:
        args.out.write_text(json.dumps(report, indent=1))
    print(json.dumps(report["summary"], indent=1))
    for result in [r for r in results if r["outcome"] != "joined"][:5]:
        print(json.dumps(result)[:400])
    return 0


if __name__ == "__main__":
    sys.exit(main())
