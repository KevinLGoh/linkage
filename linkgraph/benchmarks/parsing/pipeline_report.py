"""Read and check every document of a corpus manifest, and write one report of the run.

For each primary document, and each exhibit with --exhibits: the pipeline reads it, the validator checks it, and the
outcome is kept. The report counts documents by status and by finding, how sections and tables were placed, which
documents were read without edgartools, and how long each took. It is what a run is watched by: a rise in one count
from one run to the next is a change in the filings or in a library.

    python -m linkgraph.benchmarks.parsing.pipeline_report --manifest linkgraph/annotation/semis_all_manifest.json --jobs 6 --out run.json
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any, Sequence

from ... import pipeline, recover, validate
from ...structured import edgartools
from .workers import run

_ready = False
_encoder: Any = None


def _prepare() -> None:
    global _ready
    if not _ready:
        edgartools.own_directories()
        _ready = True


def _digests(read: pipeline.Read) -> dict[str, str | None]:
    return {"index": read.index.digest, "sections": read.sections.digest if read.sections is not None else None,
            "tables": read.tables.digest if read.tables is not None else None}


def check(task: str) -> dict[str, Any]:
    """One document read and checked. `task` is JSON: slot, path, name, form, filing date, whether it is the primary
    document, and whether to propose sections."""
    global _encoder
    slot, path, name, form, filed, primary, propose = json.loads(task)
    _prepare()
    raw = Path(path).read_bytes()
    started = time.perf_counter()
    read = pipeline.read_document(raw, name, form, sections=primary)
    report = validate.validate(read, form, date.fromisoformat(filed) if filed else None)
    seconds = time.perf_counter() - started
    out = {"path": task, "outcome": "checked", "slot": slot, "document": name, "primary": primary, "status": report.status,
           "findings": dict(Counter(finding.code for finding in report.findings)),
           "targets": [target["section"] for target in report.recovery_targets],
           "section_methods": dict(Counter(row.mapping_method for row in read.sections.rows)) if read.sections is not None else {},
           "table_methods": dict(Counter(table.method for table in read.tables.tables)) if read.tables is not None else {},
           "notes": list(read.notes), "seconds": round(seconds, 2), "bytes": len(raw), "digests": _digests(read)}
    if propose and report.recovery_targets:
        from ...search import dense
        if _encoder is None:
            _encoder = dense.load_encoder()
        out["proposals"] = [proposal.to_mapping() for proposal in recover.propose(read, report, _encoder, model=f"{dense.MODEL}@{dense.REVISION[:12]}")]
    return out


def summary(results: Sequence[dict[str, Any]]) -> dict[str, Any]:
    done = [r for r in results if r["outcome"] == "checked"]

    def part(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
        seconds = sorted(r["seconds"] for r in rows)
        findings: Counter[str] = Counter()
        documents: Counter[str] = Counter()
        sections: Counter[str] = Counter()
        tables: Counter[str] = Counter()
        targets: Counter[str] = Counter()
        proposals: Counter[str] = Counter()
        for r in rows:
            findings.update(r["findings"])
            documents.update(r["findings"].keys())
            sections.update(r["section_methods"])
            tables.update(r["table_methods"])
            targets.update(r["targets"])
            proposals.update(p["outcome"] for p in r.get("proposals", ()))
        return {"documents": len(rows), "status": dict(sorted(Counter(r["status"] for r in rows).items())),
                "findings": dict(sorted(findings.items())), "documents_with_finding": dict(sorted(documents.items())),
                "section_methods": dict(sorted(sections.items())), "table_methods": dict(sorted(tables.items())),
                "recovery_targets": dict(targets.most_common()), "proposals": dict(sorted(proposals.items())),
                "read_without_edgartools": sorted(f"{r['slot']}/{r['document']}" for r in rows if any("edgartools could not read" in note for note in r["notes"])),
                "seconds": {"total": round(sum(seconds), 1), "median": round(statistics.median(seconds), 2) if seconds else None,
                            "ninety_fifth": seconds[int(len(seconds) * 0.95)] if seconds else None, "longest": seconds[-1] if seconds else None}}

    return {"validator": validate.VALIDATOR, "edgartools": edgartools.PINNED_VERSION, "documents": len(results),
            "failed": sorted(f"{json.loads(r['path'])[0]}/{json.loads(r['path'])[2]}: {r.get('error', '')[:120]}" for r in results if r["outcome"] != "checked"),
            "primary": part([r for r in done if r["primary"]]), "exhibits": part([r for r in done if not r["primary"]])}


def determinism(tasks: Sequence[str], pooled: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Read some documents twice more, here in one process with no kept hints, and compare with the run's outcome: once
    with edgartools' own cache cold, in directories made empty for this, once with it warm, against workers that each
    had a cache of their own. Only where this process has not yet loaded edgartools are those directories its own."""
    was = {name: os.environ.get(name) for name in ("LINKGRAPH_HINTS_CACHE", "EDGAR_LOCAL_DATA_DIR", "EDGAR_CACHE_DIR")}
    os.environ.pop("LINKGRAPH_HINTS_CACHE", None)
    empty = tempfile.TemporaryDirectory()
    os.environ["EDGAR_LOCAL_DATA_DIR"], os.environ["EDGAR_CACHE_DIR"] = f"{empty.name}/data", f"{empty.name}/cache"
    cold_start = "edgar" not in sys.modules
    differ: list[str] = []
    try:
        for task, before in zip(tasks, pooled):
            slot, path, name, form, _, primary, _ = json.loads(task)
            raw = Path(path).read_bytes()
            cold = _digests(pipeline.read_document(raw, name, form, sections=primary, cache=False))
            warm = _digests(pipeline.read_document(raw, name, form, sections=primary, cache=False))
            if not (cold == warm == before.get("digests")):
                differ.append(f"{slot}/{name}")
    finally:
        for name, value in was.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        empty.cleanup()
    return {"documents_read_three_ways": len(tasks), "first_read_with_an_empty_edgartools_cache": cold_start, "differ": differ}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read and check every document of a corpus manifest and write a report of the run.")
    parser.add_argument("--manifest", required=True, type=Path, help="a manifest of linkgraph/annotation, whose paths are relative to it")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--exhibits", action="store_true", help="also each exhibit the manifest holds, read with no sections")
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1), help="worker processes; the report is the same whatever the number")
    parser.add_argument("--seconds", type=float, default=600, help="the time one document may take before it is failed")
    parser.add_argument("--no-cache", action="store_true", help="ask edgartools afresh for every document, and keep nothing")
    parser.add_argument("--check-determinism", type=int, default=0, metavar="N", help="read the first N documents twice more in this process and compare")
    parser.add_argument("--propose-recovery", action="store_true", help="propose a start for each section the validator names, with the "
                        "sentence encoder of search/dense.py, which must be installed; the proposals are recorded and change nothing")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args(argv)
    if not args.no_cache:
        os.environ["LINKGRAPH_HINTS_CACHE"] = "1"      # workers take it from here
    tasks = []
    for slot, entry in json.loads(args.manifest.read_text())["slots"].items():
        form = entry.get("form", "")
        for document in entry.get("documents", ()):
            primary = document.get("type") == form
            path = args.manifest.parent / document["path"]
            if (primary or args.exhibits) and path.exists() and path.suffix.lower() in {".htm", ".html"}:
                tasks.append(json.dumps([slot, str(path), document["name"], form, entry.get("filing_date"), primary, args.propose_recovery]))
    tasks = tasks[:args.limit]
    started = time.perf_counter()
    results = run(tasks, max(1, args.jobs), check, args.seconds)
    report = {"summary": {**summary(results), "wall_seconds": round(time.perf_counter() - started, 1), "jobs": args.jobs,
                          "hints_cache": not args.no_cache}, "results": results}
    if args.check_determinism:
        # Spread over the manifest's primary documents, not its first few, which are often one registrant's.
        primaries = [i for i, task in enumerate(tasks) if json.loads(task)[5]]
        chosen = primaries[::max(1, len(primaries) // args.check_determinism)][:args.check_determinism]
        report["summary"]["determinism"] = determinism([tasks[i] for i in chosen], [results[i] for i in chosen])
    if args.out:
        args.out.write_text(json.dumps(report, indent=1))
    print(json.dumps(report["summary"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
