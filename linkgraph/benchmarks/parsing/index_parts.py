"""Compare what the new index adds, and its passages, with what the old code gives for the same file, while both exist.

Anchors: each anchor a link of the document points to lands on the same block as the old join's search of the bytes.
Passages: the joining rule gives the same passages over the new blocks as over the old ones. Tables, with --tables: the
index's cells, joined row by row, against the rows the old table reader shows. That one is slow, since the old reader
parses every table again.

    python -m linkgraph.benchmarks.parsing.index_parts --root linkgraph/annotation/filings --jobs 4 --out parts.json
"""

from __future__ import annotations

import argparse
import bisect
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

from ...core.refs import Document
from ...documents.blocks.extractor import extract
from ...documents.passages.grouping import group as old_group
from ...parsing.index import build_index
from ...parsing.passages import group as new_group
from ...parsing.tree import _NOT_COUNTED
from ...sources.sec.delivery import without_delivery_script
from ...structured.sections import anchor_offsets
from ...tables import reader
from .index_equality import run

MAX_ANCHORS = 400       # per file; a search of the bytes for each one is what the old join costs


def _squeezed(text: str) -> str:
    return _NOT_COUNTED.sub("", text)


def _anchors(old: Any, new: Any, content: bytes) -> dict[str, Any]:
    """Anchors that a link of the document points to: the block each lands on, old against new."""
    targets = {link.target[1:] for link in new.links if link.target.startswith("#") and len(link.target) > 1}
    old_ends = [block.span.end for block in old.blocks]
    new_ends = [block.end for block in new.blocks]
    positions: dict[str, list[int]] = {}
    for anchor in new.anchors:
        if anchor.name in targets:
            positions.setdefault(anchor.name, []).append(anchor.position)
    compared = same = 0
    different: list[str] = []
    for name in sorted(positions)[:MAX_ANCHORS]:
        # As sets: two tags that give one value at one place are two offsets in the old search and one position here.
        old_blocks = sorted({bisect.bisect_right(old_ends, offset) for offset in anchor_offsets(content, name)})
        new_blocks = sorted({bisect.bisect_right(new_ends, position) for position in positions[name]})
        compared += 1
        if old_blocks == new_blocks:
            same += 1
        else:
            different.append(f"{name}: old {old_blocks[:4]} new {new_blocks[:4]}")
    return {"targets": len(targets), "found": len(positions), "compared": compared, "same": same,
            "not_compared_over_the_limit": max(0, len(positions) - MAX_ANCHORS), "different": different[:5]}


def _passages(old: Any, new: Any) -> dict[str, Any]:
    old_pieces, old_artifacts = old_group(old.blocks)
    new_pieces, new_artifacts = new_group(new.blocks)
    before = [(piece.kind, piece.text, len(piece.blocks)) for piece in old_pieces]
    after = [(piece[0].kind, " ".join(block.text for block in piece), len(piece)) for piece in new_pieces]
    return {"old": len(before), "new": len(after), "same": before == after and old_artifacts == new_artifacts}


def _tables(new: Any, content: bytes, encoding: str) -> dict[str, Any]:
    intervals = sorted(reader.table_intervals(content))
    counts: Counter[str] = Counter()
    examples: list[str] = []
    if len(intervals) != len(new.tables):
        return {"old_tables": len(intervals), "new_tables": len(new.tables), "counts": {"table_count_differs": 1}, "examples": []}
    starts = [table.start for table in new.tables]
    for (begin, end), table in zip(intervals, new.tables):
        holds_another = any(table.start <= other.start and other.end <= table.end and other is not table for other in new.tables)
        if table.depth or holds_another:
            counts["nested_not_compared"] += 1
            continue
        if any(cell.rowspan > 1 for row in table.rows for cell in row):
            counts["rowspan_not_compared"] += 1
            continue
        view = reader.read_table(content, begin, end, encoding, find_header=False)
        old_lines = [reader.row_text(row) for row in view.rows] if view else []
        new_lines = [line for line in (" ".join(cell.text for cell in row if cell.text) for row in table.rows) if line]
        old_rows, new_rows = [_squeezed(line) for line in old_lines], [_squeezed(line) for line in new_lines]
        if old_rows == new_rows:
            # The same characters row by row. Whether the spaces fall the same too is counted apart, since patterns
            # read a row with its spaces.
            counts["same"] += 1
            counts["same_and_same_spaces"] += old_lines == new_lines
        elif not old_rows:
            counts["old_reader_shows_no_rows"] += 1     # it declines a table of one cell, such as a page number set in a table
        elif "".join(old_rows) == "".join(new_rows):
            counts["same_text_other_rows"] += 1
        elif [sorted(row) for row in old_rows] == [sorted(row) for row in new_rows]:
            # The old reader moves a footnote mark set inside a cell's text to the end of the cell.
            counts["same_characters_other_order_in_a_row"] += 1
        elif any(cell.hidden_characters for row in table.rows for cell in row):
            # The old reader shows text that the filing hides in a cell; the index leaves it out, as the blocks always have.
            counts["old_reader_shows_hidden_text"] += 1
        else:
            counts["different"] += 1
            if len(examples) < 3:
                at = next((i for i, (a, b) in enumerate(zip(old_rows, new_rows)) if a != b), min(len(old_rows), len(new_rows)))
                examples.append(f"table {table.order} row {at}: old {old_rows[at:at + 1]!r:.160} new {new_rows[at:at + 1]!r:.160}")
    return {"old_tables": len(intervals), "new_tables": len(new.tables), "counts": dict(counts), "examples": examples}


def _compare(path: str, tables: bool) -> dict[str, Any]:
    raw = Path(path).read_bytes()
    name = Path(path).name
    old = extract(Document.of(f"https://www.sec.gov/Archives/local/{name}", name, raw), role="exhibit")
    new = build_index(raw, name)
    content = without_delivery_script(raw)[0]
    result = {"path": path, "outcome": "compared", "anchors": _anchors(old, new, content), "passages": _passages(old, new)}
    if tables:
        result["tables"] = _tables(new, content, new.encoding)
    return result


def compare(path: str) -> dict[str, Any]:
    return _compare(path, False)


def compare_with_tables(path: str) -> dict[str, Any]:
    return _compare(path, True)


def summary(results: Sequence[dict[str, Any]]) -> dict[str, Any]:
    done = [r for r in results if r["outcome"] == "compared"]
    tables: Counter[str] = Counter()
    for r in done:
        tables.update(r.get("tables", {}).get("counts", {}))
    return {"files": len(results), "failed": len(results) - len(done),
            "anchors": {"compared": sum(r["anchors"]["compared"] for r in done), "same": sum(r["anchors"]["same"] for r in done),
                        "link_targets_with_no_anchor": sum(r["anchors"]["targets"] - r["anchors"]["found"] for r in done),
                        "not_compared_over_the_limit": sum(r["anchors"]["not_compared_over_the_limit"] for r in done),
                        "files_with_a_difference": sum(1 for r in done if r["anchors"]["different"])},
            "passages": {"files_same": sum(r["passages"]["same"] for r in done), "old": sum(r["passages"]["old"] for r in done),
                         "new": sum(r["passages"]["new"] for r in done)},
            "tables": dict(sorted(tables.items()))}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare the new index's anchors, passages and tables with the old code on HTML files.")
    parser.add_argument("--root", type=Path, help="every .htm and .html file under this directory")
    parser.add_argument("--files", type=Path, help="or the paths listed in this file, one to a line")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--tables", action="store_true", help="also compare table rows with the old table reader; slow")
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1), help="worker processes; the report is the same whatever the number")
    parser.add_argument("--limit", type=int, help="only the first N files, in path order")
    args = parser.parse_args(argv)
    if (args.root is None) == (args.files is None):
        parser.error("give --root or --files")
    paths = sorted(str(p) for p in args.root.rglob("*") if p.suffix.lower() in {".htm", ".html"}) if args.root \
        else [line for line in args.files.read_text().splitlines() if line]
    results = run(paths[:args.limit], max(1, args.jobs), compare_with_tables if args.tables else compare)
    report = {"summary": summary(results), "results": results}
    if args.out:
        args.out.write_text(json.dumps(report, indent=1))
    print(json.dumps(report["summary"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
