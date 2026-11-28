"""Run the table join on files of the corpus, and compare the header rows it names with those of the old table reader.

For each HTML file: edgartools reads the text the index parsed, its tables are joined to the index's, and for each table
the join confirms by text, the rows edgartools reads as headers are set beside the lines the old reader shows as headers.
The cell text on both sides of that comparison is the index's and the old reader's; edgartools gives only the roles.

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
from ...parsing.tree import _NOT_COUNTED, document_text
from ...sources.sec.delivery import without_delivery_script
from ...structured import edgartools, sections, tables
from ...tables import reader
from .index_equality import run

_own_directories_set = False


def _squeezed(text: str) -> str:
    return _NOT_COUNTED.sub("", text)


def _headers_against_old(index: Any, joined: tables.TableJoin, content: bytes) -> dict[str, Any]:
    """Tables confirmed by text, with no cell spanning rows and no table inside: do the header and body rows named through
    edgartools hold the same text as the header lines and rows of the old reader?"""
    intervals = sorted(reader.table_intervals(content))
    counts: Counter[str] = Counter()
    examples: list[str] = []
    if len(intervals) != len(index.tables):
        return {"counts": {"file_not_compared_table_count_differs": 1}, "examples": []}
    for (begin, end), table, structure in zip(intervals, index.tables, joined.tables):
        if structure.method not in tables.CONFIRMED:
            continue
        holds_another = any(table.start <= other.start and other.end <= table.end and other is not table for other in index.tables)
        if table.depth or holds_another or any(cell.rowspan > 1 for row in table.rows for cell in row):
            counts["not_compared_spans_or_nesting"] += 1
            continue
        view = reader.read_table(content, begin, end, index.encoding)
        if view is None:
            counts["old_reader_shows_no_table"] += 1
            continue
        lines = [_squeezed(" ".join(cell.text for cell in row if cell.text)) for row in table.rows]
        new_header = "".join(line for line, role in zip(lines, structure.row_roles) if role == tables.HEADER)
        new_body = "".join(line for line, role in zip(lines, structure.row_roles) if role in {tables.BODY, tables.FOOTER, tables.UNMATCHED})
        old_header = "".join(_squeezed(line) for line in view.header_lines)
        old_body = "".join(_squeezed(reader.row_text(row)) for row in view.rows)
        if sorted(new_header + new_body) != sorted(old_header + old_body):
            counts["other_text"] += 1       # hidden text or a footnote mark, as the cell comparison already counts
        elif (new_header, new_body) == (old_header, old_body):
            counts["same_header_and_body"] += 1
        elif not old_header and new_header:
            counts["only_edgartools_names_a_header"] += 1
        elif old_header and not new_header:
            counts["only_the_old_reader_names_a_header"] += 1
        elif len(new_header) > len(old_header):
            counts["edgartools_header_is_longer"] += 1
        else:
            counts["old_header_is_longer"] += 1
        if (new_header, new_body) != (old_header, old_body) and len(examples) < 3:
            examples.append(f"table {table.order}: old header {old_header[:90]!r} new header {new_header[:90]!r}")
    return {"counts": dict(counts), "examples": examples}


def _compare(path: str, against_old: bool) -> dict[str, Any]:
    global _own_directories_set
    if not _own_directories_set:
        sections._own_directories()     # edgartools writes a cache as it reads, and no two processes share one
        _own_directories_set = True
    raw = Path(path).read_bytes()
    name = Path(path).name
    content = without_delivery_script(raw)[0]
    index = build_index(raw, name)
    hints = edgartools.table_hints(document_text(content))
    joined = tables.join(index, hints)
    return {"path": path, "outcome": "joined", "summary": tables.summary([joined]), "edgartools_tables": len(hints.tables),
            "headers": _headers_against_old(index, joined, content) if against_old else {"counts": {}, "examples": []},
            "warnings": [dict(warning) for warning in joined.warnings[:6]]}


def compare(path: str) -> dict[str, Any]:
    return _compare(path, True)


def join_only(path: str) -> dict[str, Any]:
    return _compare(path, False)


def summary(results: Sequence[dict[str, Any]]) -> dict[str, Any]:
    done = [r for r in results if r["outcome"] == "joined"]
    total: dict[str, Counter[str]] = {key: Counter() for key in ("methods", "rows_of_those", "unresolved_by_size", "warnings", "headers")}
    for r in done:
        for key in ("methods", "rows_of_those", "unresolved_by_size", "warnings"):
            total[key].update(r["summary"][key])
        total["headers"].update(r["headers"]["counts"])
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
    parser = argparse.ArgumentParser(description="Join edgartools' tables to the index's on HTML files and compare header rows with the old reader.")
    parser.add_argument("--root", type=Path, help="every .htm and .html file under this directory")
    parser.add_argument("--files", type=Path, help="or the paths listed in this file, one to a line")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1), help="worker processes; the report is the same whatever the number")
    parser.add_argument("--limit", type=int, help="only the first N files, in path order")
    parser.add_argument("--join-only", action="store_true", help="leave out the comparison with the old table reader, which is the slow part")
    args = parser.parse_args(argv)
    if (args.root is None) == (args.files is None):
        parser.error("give --root or --files")
    paths = sorted(str(p) for p in args.root.rglob("*") if p.suffix.lower() in {".htm", ".html"}) if args.root \
        else [line for line in args.files.read_text().splitlines() if line]
    results = run(paths[:args.limit], max(1, args.jobs), join_only if args.join_only else compare)
    report = {"summary": summary(results), "results": results}
    if args.out:
        args.out.write_text(json.dumps(report, indent=1))
    print(json.dumps(report["summary"], indent=1))
    for result in [r for r in results if r["outcome"] != "joined"][:5]:
        print(json.dumps(result)[:400])
    return 0


if __name__ == "__main__":
    sys.exit(main())
