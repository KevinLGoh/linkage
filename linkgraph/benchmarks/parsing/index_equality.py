"""Compare the new source index with the old blocks, file by file, while both parsers exist.

Stage one of the new index must give the old parser's blocks exactly: kind, text, signals and table shape, the same text
left out as hidden, and the same answers from the invariants. Positions are not compared: the old ones are byte offsets
and the new ones are offsets into the text stream.

    python -m linkgraph.benchmarks.parsing.index_equality --root linkgraph/annotation/filings --jobs 4 --out equality.json
"""

from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import sys
from collections import Counter
from multiprocessing import connection
from pathlib import Path
from typing import Any, Callable, Sequence

from ...core.errors import LinkgraphError
from ...core.refs import Document
from ...documents.blocks import invariants as old_invariants
from ...documents.blocks.extractor import extract
from ...documents.blocks.models import TEXT_EXCLUSIONS
from ...parsing import invariants as new_invariants
from ...parsing.index import build_index
from ...parsing.tree import build_tree, text_stream
from ...sources.sec.delivery import without_delivery_script

SHARED_CHECKS = ("round_trip", "order", "overlap", "identity", "conservation")
DIED = "its worker process died before this file's outcome came back"


def _first_difference(old: Sequence[Any], new: Sequence[Any]) -> dict[str, Any]:
    at = next((i for i, (a, b) in enumerate(zip(old, new)) if a != b), min(len(old), len(new)))
    return {"at": at, "old": repr(old[at:at + 1])[:300], "new": repr(new[at:at + 1])[:300]}


def compare(path: str) -> dict[str, Any]:
    """One file's outcome: `same`, `both_refused`, or what differs."""
    raw = Path(path).read_bytes()
    name = Path(path).name
    old = new = old_refusal = new_refusal = None
    try:
        old = extract(Document.of(f"https://www.sec.gov/Archives/local/{name}", name, raw), role="exhibit")
    except LinkgraphError as exc:
        old_refusal = str(exc)
    try:
        new = build_index(raw, name)
    except LinkgraphError as exc:
        new_refusal = str(exc)
    if old is None and new is None:
        return {"path": path, "outcome": "both_refused"}
    if old is None or new is None:
        return {"path": path, "outcome": "one_refused", "old_refusal": old_refusal, "new_refusal": new_refusal}

    differences: dict[str, Any] = {}
    old_blocks = [(b.block_type, b.text, dict(b.signals), b.table.to_mapping() if b.table else None) for b in old.blocks]
    new_blocks = [(b.kind, b.text, dict(b.signals), b.table.to_mapping() if b.table else None) for b in new.blocks]
    if old_blocks != new_blocks:
        differences["blocks"] = {"old_count": len(old_blocks), "new_count": len(new_blocks), **_first_difference(old_blocks, new_blocks)}
        if len(old_blocks) == len(new_blocks):
            # What differs, block by block: the text, else the kind, else only the signals or the table's shape.
            pairs = [(a, b) for a, b in zip(old_blocks, new_blocks) if a != b]
            differences["blocks"]["text"] = sum(a[1] != b[1] for a, b in pairs)
            differences["blocks"]["kind"] = sum(a[1] == b[1] and a[0] != b[0] for a, b in pairs)
            differences["blocks"]["signals_or_table_only"] = sum(a[:2] == b[:2] for a, b in pairs)
    old_hidden = sorted((e.reason, e.characters) for e in old.excluded if e.reason in TEXT_EXCLUSIONS)
    new_hidden = sorted((e.reason, e.characters) for e in new.excluded if e.reason in TEXT_EXCLUSIONS)
    if old_hidden != new_hidden:
        differences["hidden"] = _first_difference(old_hidden, new_hidden)
    if old.encoding != new.encoding:
        differences["encoding"] = {"old": old.encoding, "new": new.encoding}
    old_problems = old_invariants.all_problems(old, without_delivery_script(raw)[0])
    new_problems = new_invariants.all_problems(new, raw)
    for check in SHARED_CHECKS:
        if len(old_problems[check]) != len(new_problems[check]):
            differences[f"invariant_{check}"] = {"old": len(old_problems[check]), "new": len(new_problems[check]),
                                                 "first_new": new_problems[check][:1], "first_old": old_problems[check][:1]}
    if new_problems["path"]:
        differences["invariant_path"] = {"new": len(new_problems["path"]), "first_new": new_problems["path"][:1]}
    problems = {check: len(found) for check, found in new_problems.items() if found}
    content = without_delivery_script(raw)[0]
    share = new_invariants.stream_share(text_stream(build_tree(content)), content, new.encoding)
    return {"path": path, "outcome": "different" if differences else "same", "blocks": len(new_blocks), "stream_share": round(share, 4),
            **({"differences": differences} if differences else {}), **({"new_invariant_problems": problems} if problems else {})}


def _safely(function: Callable[[str], dict[str, Any]], path: str) -> dict[str, Any]:
    try:
        return function(path)
    except Exception as exc:        # one file's failure is reported and the rest go on
        return {"path": path, "outcome": "failed", "error": f"{type(exc).__name__}: {exc}"[:300]}


def _work(link: Any, share: Sequence[str], function: Callable[[str], dict[str, Any]]) -> None:
    for path in share:
        link.send(_safely(function, path))
    link.close()


def run(paths: Sequence[str], jobs: int, function: Callable[[str], dict[str, Any]] = compare) -> list[dict[str, Any]]:
    """Every file's outcome from `function`, in the order of `paths` whatever the number of workers. `function` is named
    at the top of its module, since a worker process finds it by name.

    Each worker is given its share of the files when it starts and sends each outcome back over its own pipe, so nothing
    is shared between workers. A pipe that closes early means its worker died: the files it had not answered for fail,
    and the other workers go on."""
    if jobs <= 1:
        return [_safely(function, path) for path in paths]
    context = multiprocessing.get_context("spawn")
    results: dict[str, dict[str, Any]] = {}
    reading: dict[Any, list[str]] = {}
    for worker in range(jobs):
        share = list(paths[worker::jobs])
        if share:
            ours, theirs = context.Pipe(duplex=False)
            context.Process(target=_work, args=(theirs, share, function), daemon=True).start()
            theirs.close()      # so that the pipe closes when the worker ends
            reading[ours] = share
    while reading:
        for link in connection.wait(list(reading)):
            try:
                result = link.recv()
            except (EOFError, OSError):
                for path in reading.pop(link):
                    results.setdefault(path, {"path": path, "outcome": "failed", "error": DIED})
                link.close()
                continue
            results[result["path"]] = result
    return [results[path] for path in paths]


def summary(results: Sequence[dict[str, Any]]) -> dict[str, Any]:
    shares = sorted(r["stream_share"] for r in results if "stream_share" in r)
    return {"files": len(results), "outcomes": dict(sorted(Counter(r["outcome"] for r in results).items())),
            "blocks": sum(r.get("blocks", 0) for r in results),
            "stream_share": {"lowest": shares[:5], "highest": shares[-3:]} if shares else {},
            "differences": dict(sorted(Counter(k for r in results for k in r.get("differences", ())).items())),
            "files_with_invariant_problems": sum(1 for r in results if r.get("new_invariant_problems")),
            "new_invariant_problems": dict(sorted(Counter(k for r in results for k in r.get("new_invariant_problems", ())).items()))}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare the new source index with the old blocks on every HTML file under a directory.")
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1), help="worker processes; the report is the same whatever the number")
    parser.add_argument("--limit", type=int, help="only the first N files, in path order")
    args = parser.parse_args(argv)
    paths = sorted(str(p) for p in args.root.rglob("*") if p.suffix.lower() in {".htm", ".html"})[:args.limit]
    results = run(paths, max(1, args.jobs))
    report = {"summary": summary(results), "not_same": [r for r in results if r["outcome"] not in {"same", "both_refused"}],
              "results": results}
    if args.out:
        args.out.write_text(json.dumps(report, indent=1))
    print(json.dumps(report["summary"], indent=1))
    for result in report["not_same"][:10]:
        print(json.dumps(result)[:600])
    return 0 if not report["not_same"] else 1


if __name__ == "__main__":
    sys.exit(main())
