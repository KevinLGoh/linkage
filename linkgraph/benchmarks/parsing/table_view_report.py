"""Compare the new table view with the old table reader, in three ways, while both exist.

cells: the view with no roles against the old reader told to find no header. Both then show every row, so this checks the
laying out of cells in columns alone, cell by cell. ex21: the entities `extract.subsidiaries` reads from an EX-21, with the
old reader and with the new view under edgartools' header rows. customers: the customer tables of a 10-K, their rows and
the customers the rules name in them, the same two ways. The last two run the consumers' own code with the new view put
in the reader's place, so nothing of theirs is copied here.

    python -m linkgraph.benchmarks.parsing.table_view_report cells --files files.txt --out cells.json
    python -m linkgraph.benchmarks.parsing.table_view_report ex21 --manifest linkgraph/annotation/semis_all_manifest.json --out ex21.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Sequence
from unittest import mock

from ...core.refs import Document
from ...documents.blocks.extractor import extract
from ...documents.passages.extractor import extract_narrative
from ...extract import rules, subsidiaries
from ...extract import tables as customer_tables
from ...parsing.index import build_index
from ...parsing.passages import passages
from ...parsing.tree import _NOT_COUNTED, document_text
from ...sources.sec.delivery import without_delivery_script
from ...structured import edgartools, sections, table_view
from ...structured import tables as table_join
from ...tables import reader
from .index_equality import run

_own_directories_set = False
_INVISIBLE = re.compile("[\u00ad\u200b\ufeff]")


def _squeezed(text: str) -> str:
    return _NOT_COUNTED.sub("", text)


def _joined(raw: bytes, name: str) -> tuple[Any, Any]:
    """The index of a document and the join of edgartools' tables to it."""
    global _own_directories_set
    if not _own_directories_set:
        sections._own_directories()     # edgartools writes a cache as it reads, and no two processes share one
        _own_directories_set = True
    index = build_index(raw, name)
    return index, table_join.join(index, edgartools.table_hints(document_text(without_delivery_script(raw)[0])))


class _NewReader:
    """The new view behind the calls a consumer makes on the old reader. A table is named by its order in the index
    where the consumer asked for the tables, and found by a passage's place in the text stream otherwise."""
    row_text = staticmethod(table_view.row_text)

    def __init__(self, index: Any, joined: Any) -> None:
        self.index, self.joined = index, joined

    def table_intervals(self, content: bytes) -> list[tuple[int, int]]:
        return [(-table.order - 1, -table.order - 1) for table in self.index.tables]

    def read_table(self, content: bytes, start: int, end: int, encoding: str = "utf-8", *, find_header: bool = True) -> Any:
        table = self.index.tables[-start - 1] if start < 0 else table_view.table_at(self.index, start, end)
        if table is None:
            return None
        structure = self.joined.tables[table.order]
        return table_view.view(table, structure.row_roles if find_header else None, structure.caption)


def cells(path: str) -> dict[str, Any]:
    raw = Path(path).read_bytes()
    content = without_delivery_script(raw)[0]
    index = build_index(raw, Path(path).name)
    intervals = sorted(reader.table_intervals(content))
    counts: Counter[str] = Counter()
    examples: list[str] = []
    if len(intervals) != len(index.tables):
        return {"path": path, "outcome": "compared", "counts": {"file_not_compared_table_count_differs": 1}, "examples": []}
    for (begin, end), table in zip(intervals, index.tables):
        holds_another = any(table.start <= other.start and other.end <= table.end and other is not table for other in index.tables)
        if table.depth or holds_another:
            counts["nested_not_compared"] += 1
            continue
        old = reader.read_table(content, begin, end, index.encoding, find_header=False)
        new = table_view.view(table)
        problems = table_view.view_problems(table, new)
        if problems:
            counts["view_fails_its_own_check"] += 1
            examples.append(f"table {table.order}: {problems[0]}")
        # The old reader keeps a cell's invisible characters, a zero-width space or a byte-order mark, and so shows rows
        # that hold nothing else. The index drops them, as the blocks do, so they are taken out before the two are compared.
        old_rows = [row for row in (tuple(_INVISIBLE.sub("", cell).strip() for cell in row) for row in (old.rows if old else ())) if any(row)]
        new_rows = list(new.rows) if new else []
        spans = "_with_a_row_span" if any(cell.rowspan > 1 for row in table.rows for cell in row) else ""
        if old_rows == new_rows:
            counts["same_cells" + spans] += 1
        elif not old_rows:
            counts["old_reader_shows_no_rows"] += 1
        elif [[_squeezed(cell) for cell in row] for row in old_rows] == [[_squeezed(cell) for cell in row] for row in new_rows]:
            counts["same_cells_but_for_spaces" + spans] += 1
        elif [_squeezed("".join(row)) for row in old_rows] == [_squeezed("".join(row)) for row in new_rows]:
            counts["same_rows_other_columns" + spans] += 1
        elif [sorted(_squeezed("".join(row))) for row in old_rows] == [sorted(_squeezed("".join(row))) for row in new_rows]:
            counts["same_characters_other_order_in_a_row"] += 1     # a footnote mark the old reader moves to the end of its cell
        elif any(cell.hidden_characters for row in table.rows for cell in row):
            counts["old_reader_shows_hidden_text"] += 1
        else:
            counts["different" + spans] += 1
            if len(examples) < 4:
                at = next((i for i, (a, b) in enumerate(zip(old_rows, new_rows)) if a != b), min(len(old_rows), len(new_rows)))
                examples.append(f"table {table.order} row {at}: old {old_rows[at:at + 1]!r:.170} new {new_rows[at:at + 1]!r:.170}")
    return {"path": path, "outcome": "compared", "counts": dict(counts), "examples": examples}


def _entity(found: Any) -> tuple[str, str]:
    return (" ".join(found.name.split()), " ".join(found.jurisdiction.split()))


def ex21(task: str) -> dict[str, Any]:
    slot, path, name, company = json.loads(task)
    raw = Path(path).read_bytes()
    old_document = extract(Document.of(f"https://www.sec.gov/Archives/local/{name}", name, raw), role="exhibit")
    index, joined = _joined(raw, name)
    new_document = SimpleNamespace(encoding=index.encoding, blocks=[SimpleNamespace(block_type=b.kind, text=b.text) for b in index.blocks])
    no_lines = SimpleNamespace(encoding=index.encoding, blocks=[])
    old_final = subsidiaries.subsidiaries(raw, old_document, company)
    old_tables = subsidiaries.subsidiaries(raw, no_lines, company)
    with mock.patch.object(subsidiaries, "reader", _NewReader(index, joined)):
        new_final = subsidiaries.subsidiaries(raw, new_document, company)
        new_tables = subsidiaries.subsidiaries(raw, no_lines, company)
    before, after = Counter(map(_entity, old_final)), Counter(map(_entity, new_final))
    names_before, names_after = Counter(e[0] for e in before.elements()), Counter(e[0] for e in after.elements())
    return {"path": task, "outcome": "compared", "slot": slot,
            "old_final": len(old_final), "new_final": len(new_final), "old_from_tables": len(old_tables), "new_from_tables": len(new_tables),
            "same_final": old_final == new_final,
            "same_entities": before == after,
            "old_read_from": "tables" if len(old_tables) and old_final == old_tables else "lines",
            "new_read_from": "tables" if len(new_tables) and new_final == new_tables else "lines",
            "lost": [list(e) for e in (before - after).elements()][:8], "gained": [list(e) for e in (after - before).elements()][:8],
            "lost_count": sum((before - after).values()), "gained_count": sum((after - before).values()),
            "names_lost": sum((names_before - names_after).values()), "names_gained": sum((names_after - names_before).values()),
            "same_names": names_before == names_after,
            "tables_with_no_partner": sum(1 for t in joined.tables if t.method == table_join.UNRESOLVED)}


def customers(task: str) -> dict[str, Any]:
    slot, path, name, company = json.loads(task)
    raw = Path(path).read_bytes()
    content = without_delivery_script(raw)[0]
    old_document = extract(Document.of(f"https://www.sec.gov/Archives/local/{name}", name, raw), role="primary_html")
    old = list(customer_tables.customer_tables(extract_narrative([old_document], form="10-K"), content, old_document.encoding))
    index, joined = _joined(raw, name)
    with mock.patch.object(customer_tables, "reader", _NewReader(index, joined)):
        new = list(customer_tables.customer_tables(SimpleNamespace(blocks=passages(index)), content, index.encoding))

    def named(found: Sequence[Any]) -> list[tuple[str, ...]]:
        return sorted({(c.counterparty, c.quote) for table in found for c in rules.extract_table(list(table.rows), table.context, company)})

    old_named, new_named = named(old), named(new)
    same_rows = [t.rows for t in old] == [t.rows for t in new]
    return {"path": task, "outcome": "compared", "slot": slot, "old_tables": len(old), "new_tables": len(new),
            "same_rows": same_rows, "same_citation_rows": [t.citation_rows for t in old] == [t.citation_rows for t in new],
            # The old reader's line of column labels is its own wording; without it, are the lines a quote is checked against the same?
            "same_citation_rows_but_for_the_label_line": [_without_labels(t, len(t.rows)) for t in old] == [_without_labels(t, len(t.rows)) for t in new],
            "lost_in_new_header_lines": sum(1 for name in {c[0] for c in old_named} - {c[0] for c in new_named}
                                            if any(name in line for t in new for line in t.citation_rows[:len(t.citation_rows) - len(t.rows)])),
            "lost_names": len({c[0] for c in old_named} - {c[0] for c in new_named}),
            "gained_names": len({c[0] for c in new_named} - {c[0] for c in old_named}),
            "old_customers": len(old_named), "new_customers": len(new_named),
            "same_customers": [c[0] for c in old_named] == [c[0] for c in new_named], "same_customers_and_quotes": old_named == new_named,
            "lost": [list(c) for c in old_named if c[0] not in {n[0] for n in new_named}][:6],
            "gained": [list(c) for c in new_named if c[0] not in {o[0] for o in old_named}][:6]}


def _without_labels(table: Any, rows: int) -> tuple[str, ...]:
    """A customer table's citation rows less the line of column labels, which stands just before its body rows."""
    lines = table.citation_rows
    at = len(lines) - rows - 1
    return (*lines[:at], *lines[at + 1:]) if at >= 0 else tuple(lines)


def _summary(part: str, results: Sequence[dict[str, Any]]) -> dict[str, Any]:
    done = [r for r in results if r["outcome"] == "compared"]
    out: dict[str, Any] = {"files": len(results), "failed": len(results) - len(done)}
    if part == "cells":
        counts: Counter[str] = Counter()
        for r in done:
            counts.update(r["counts"])
        out["tables"] = dict(sorted(counts.items()))
    elif part == "ex21":
        out.update({"same_final_list": sum(r["same_final"] for r in done), "same_entities": sum(r["same_entities"] for r in done),
                    "old_entities": sum(r["old_final"] for r in done), "new_entities": sum(r["new_final"] for r in done),
                    "pairs_lost": sum(r["lost_count"] for r in done), "pairs_gained": sum(r["gained_count"] for r in done),
                    "same_names": sum(r["same_names"] for r in done),
                    "names_lost": sum(r["names_lost"] for r in done), "names_gained": sum(r["names_gained"] for r in done),
                    "read_from": dict(sorted(Counter(f"old {r['old_read_from']}, new {r['new_read_from']}" for r in done).items())),
                    "old_from_tables": sum(r["old_from_tables"] for r in done), "new_from_tables": sum(r["new_from_tables"] for r in done),
                    "exhibits_with_a_table_edgartools_lacks": sum(1 for r in done if r["tables_with_no_partner"])})
    else:
        done = [r for r in done if r["old_tables"] or r["new_tables"]]      # a filing with no customer table has nothing to differ in
        out.update({"filings_with_a_customer_table": len(done),
                    "old_tables": sum(r["old_tables"] for r in done), "new_tables": sum(r["new_tables"] for r in done),
                    "filings_same_rows": sum(r["same_rows"] for r in done), "filings_same_citation_rows": sum(r["same_citation_rows"] for r in done),
                    "filings_same_citation_rows_but_for_the_label_line": sum(r["same_citation_rows_but_for_the_label_line"] for r in done),
                    "old_customers": sum(r["old_customers"] for r in done), "new_customers": sum(r["new_customers"] for r in done),
                    "filings_same_customers": sum(r["same_customers"] for r in done),
                    "customer_names_lost": sum(r["lost_names"] for r in done), "customer_names_gained": sum(r["gained_names"] for r in done),
                    "lost_names_found_in_the_new_header_lines": sum(r["lost_in_new_header_lines"] for r in done)})
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare the new table view with the old table reader.")
    parser.add_argument("part", choices=("cells", "ex21", "customers"))
    parser.add_argument("--files", type=Path, help="for cells: the paths listed in this file, one to a line")
    parser.add_argument("--manifest", type=Path, help="for ex21 and customers: a manifest of linkgraph/annotation")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1), help="worker processes; the report is the same whatever the number")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args(argv)
    if args.part == "cells":
        if args.files is None:
            parser.error("cells needs --files")
        tasks = [line for line in args.files.read_text().splitlines() if line]
    else:
        if args.manifest is None:
            parser.error(f"{args.part} needs --manifest")
        tasks = []
        for slot, entry in json.loads(args.manifest.read_text())["slots"].items():
            for document in entry.get("documents", ()):
                wanted = str(document.get("type", "")).upper().startswith("EX-21") if args.part == "ex21" else document.get("type") == entry.get("form")
                path = args.manifest.parent / document["path"]
                if wanted and path.exists() and path.suffix.lower() in {".htm", ".html"}:
                    tasks.append(json.dumps([slot, str(path), document["name"], entry.get("company", "")]))
    results = run(tasks[:args.limit], max(1, args.jobs), {"cells": cells, "ex21": ex21, "customers": customers}[args.part])
    report = {"summary": _summary(args.part, results), "results": results}
    if args.out:
        args.out.write_text(json.dumps(report, indent=1))
    print(json.dumps(report["summary"], indent=1))
    for result in [r for r in results if r["outcome"] != "compared"][:5]:
        print(json.dumps(result)[:500])
    return 0


if __name__ == "__main__":
    sys.exit(main())
