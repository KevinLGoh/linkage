"""Behaviour baseline for linkgraph: record its offline outputs on a corpus of filings, or check that they are unchanged.

    python -m tests.output_baseline record  [--corpus DIR] --out FILE      [--slots a,b] [--jobs N]
    python -m tests.output_baseline compare [--corpus DIR] --baseline FILE [--slots a,b] [--jobs N] [--strict-parser-digest]

DIR holds one directory per filing (a slot) with its .htm documents; it defaults to the development split under
linkgraph/annotation/filings/, where annotation/fetch_corpus.py puts it. Only DIR/*/*.htm is read. Every output comes from
file bytes through linkgraph's own functions; sockets are refused for the whole run, so nothing can be fetched.

compare exits 0 only when every recorded output is identical, and prints the first differing paths of each section
otherwise. The SHA-256 of documents/blocks/_html_parser.py is reported but fails compare only with --strict-parser-digest.
A FILE ending in .gz is read and written gzip-compressed."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import multiprocessing
import os
import platform
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Iterable, Mapping

from .baseline_capture import Slot, canonical, discover, linkgraph_modules, observe_safely, refuse_network, worker_start

FORMAT = "linkgraph-output-baseline/1"
DEFAULT_PRIMARY_PATTERN = r"10-?k"
PARSER_FILE = Path("documents/blocks/_html_parser.py")
DEFAULT_CORPUS = Path(__file__).resolve().parents[1] / "linkgraph" / "annotation" / "filings" / "development"


def _use_package_root(root: str | None) -> None:
    if root:
        sys.path.insert(0, str(Path(root).resolve()))


def _package_dir() -> Path:
    return Path(linkgraph_modules().package.__file__).resolve().parent


def run(slots: list[Slot], jobs: int) -> dict[str, Any]:
    """Each slot's observation, keyed by slot name. A slot that raised fails the whole run."""
    order = sorted(slots, key=lambda s: -sum(p.stat().st_size for p, _ in s.documents))
    results: dict[str, Any] = {}
    jobs = max(1, min(jobs, len(order)))
    if jobs == 1:
        outcomes: Iterable[tuple[str, Any, float]] = map(observe_safely, order)
        pool = None
    else:
        pool = multiprocessing.get_context("spawn").Pool(jobs, initializer=worker_start, initargs=(list(sys.path),))
        outcomes = pool.imap_unordered(observe_safely, order)
    try:
        for name, outcome, seconds in outcomes:
            if "failure" in outcome:
                print(f"slot {name} failed:\n{outcome['failure']}", file=sys.stderr)
                raise SystemExit(2)
            print(f"  {name:28} {seconds:7.1f}s  {_brief(outcome['counts'])}", file=sys.stderr, flush=True)
            results[name] = outcome
    finally:
        if pool is not None:
            pool.terminate()
            pool.join()
    return {name: results[name] for name in sorted(results)}


def _brief(counts: Mapping[str, int]) -> str:
    return " ".join(f"{k}={v}" for k, v in counts.items())


def _informational() -> dict[str, Any]:
    parser_file = _package_dir() / PARSER_FILE
    return {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
            "html_parser_sha256": hashlib.sha256(parser_file.read_bytes()).hexdigest() if parser_file.exists() else "<absent>"}


# ---------------------------------------------------------------- files

def write_json(path: Path, value: Any) -> None:
    data = (canonical(value) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(data, mtime=0) if path.suffix == ".gz" else data)


def read_json(path: Path) -> Any:
    data = path.read_bytes()
    return json.loads(gzip.decompress(data) if path.suffix == ".gz" else data)


# ---------------------------------------------------------------- comparison

def differences(old: Any, new: Any, path: str, out: list[tuple[str, Any, Any]], limit: int) -> None:
    """The first `limit` paths at which two plain JSON values differ, depth first in key order."""
    if len(out) >= limit:
        return
    if type(old) is not type(new):
        out.append((path, old, new))
    elif isinstance(old, dict):
        if set(old) == {"columns", "rows"} == set(new) and old["columns"] == new["columns"]:
            columns = old["columns"]
            for i, (a, b) in enumerate(zip(old["rows"], new["rows"])):
                for column, x, y in zip(columns, a, b):
                    differences(x, y, f"{path}.rows[{i}].{column}", out, limit)
            if len(old["rows"]) != len(new["rows"]):
                out.append((f"{path}.rows<length>", len(old["rows"]), len(new["rows"])))
            return
        for key in sorted(set(old) | set(new)):
            if key not in new:
                out.append((f"{path}.{key}", old[key], "<absent>"))
            elif key not in old:
                out.append((f"{path}.{key}", "<absent>", new[key]))
            else:
                differences(old[key], new[key], f"{path}.{key}", out, limit)
            if len(out) >= limit:
                return
    elif isinstance(old, list):
        for i, (a, b) in enumerate(zip(old, new)):
            differences(a, b, f"{path}[{i}]", out, limit)
            if len(out) >= limit:
                return
        if len(old) != len(new):
            out.append((f"{path}<length>", len(old), len(new)))
    elif old != new:
        out.append((path, old, new))


def _shown(value: Any, width: int = 160) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return text if len(text) <= width else text[:width] + f"... ({len(text)} characters)"


def compare(baseline: Mapping[str, Any], fresh: Mapping[str, Any], subset: bool, max_paths: int, strict_parser: bool) -> int:
    failures = 0
    old_parser = baseline.get("informational", {}).get("html_parser_sha256")
    new_parser = fresh["informational"]["html_parser_sha256"]
    if old_parser != new_parser:
        print(f"_html_parser.py SHA-256 changed: {old_parser} -> {new_parser}"
              + ("" if strict_parser else " (informational; --strict-parser-digest makes this fail)"))
        failures += strict_parser
    for key in ("python", "sqlite"):
        if baseline.get("informational", {}).get(key) != fresh["informational"][key]:
            print(f"note: {key} was {baseline.get('informational', {}).get(key)}, is {fresh['informational'][key]}")
    old_slots, new_slots = baseline["slots"], fresh["slots"]
    names = sorted(new_slots) if subset else sorted(set(old_slots) | set(new_slots))
    for name in names:
        if name not in old_slots:
            print(f"[{name}] not in the baseline")
            failures += 1
            continue
        if name not in new_slots:
            print(f"[{name}] in the baseline but not in the corpus")
            failures += 1
            continue
        old, new = old_slots[name], new_slots[name]
        changed = [key for key in sorted(set(old["digests"]) | set(new["digests"])) if old["digests"].get(key) != new["digests"].get(key)]
        if not changed:
            print(f"[{name}] identical ({len(new['digests'])} sections)")
            continue
        failures += 1
        print(f"[{name}] {len(changed)} of {len(set(old['digests']) | set(new['digests']))} sections differ: {', '.join(changed)}")
        for key in changed:
            found: list[tuple[str, Any, Any]] = []
            differences(old["sections"].get(key, "<absent>"), new["sections"].get(key, "<absent>"), key, found, max_paths)
            for path, a, b in found:
                print(f"    {path}\n        baseline: {_shown(a)}\n        now:      {_shown(b)}")
    print("compare: identical" if not failures else f"compare: {failures} difference(s)")
    return 1 if failures else 0


# ---------------------------------------------------------------- command line

def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("record", "compare"):
        sub = commands.add_parser(command)
        sub.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS, help="directory of slot directories holding .htm documents")
        sub.add_argument("--slots", help="comma-separated slot names, for a quick run")
        sub.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1), help="worker processes; 1 runs in this process")
        sub.add_argument("--package-root", help="directory to import linkgraph from, ahead of the usual path")
        if command == "record":
            sub.add_argument("--out", type=Path, required=True)
            sub.add_argument("--primary-pattern", default=DEFAULT_PRIMARY_PATTERN,
                             help="in a slot of several documents, the one whose name matches is the primary document")
        else:
            sub.add_argument("--baseline", type=Path, required=True)
            sub.add_argument("--strict-parser-digest", action="store_true")
            sub.add_argument("--max-paths", type=int, default=5, help="differing paths shown per section")
            sub.add_argument("--save", type=Path, help="also write this run's results here")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _arguments(argv)
    _use_package_root(args.package_root)
    refuse_network()
    print(f"linkgraph from {_package_dir()}", file=sys.stderr)
    baseline = read_json(args.baseline) if args.command == "compare" else None
    if baseline is not None and baseline.get("format") != FORMAT:
        raise SystemExit(f"--baseline {args.baseline}: format {baseline.get('format')!r} is not {FORMAT!r}")
    pattern = args.primary_pattern if baseline is None else baseline["options"]["primary_pattern"]
    wanted = [s for s in args.slots.split(",") if s] if args.slots else None
    slots = discover(args.corpus, wanted, pattern)
    started = time.perf_counter()
    fresh = {"format": FORMAT, "options": {"primary_pattern": pattern}, "informational": _informational(),
             "slots": run(slots, args.jobs)}
    totals: dict[str, int] = {}
    for outcome in fresh["slots"].values():
        for key, value in outcome["counts"].items():
            totals[key] = totals.get(key, 0) + value
    print(f"{len(slots)} slots in {time.perf_counter() - started:.1f}s: {_brief(totals)}", file=sys.stderr)
    if args.command == "record":
        write_json(args.out, fresh)
        print(f"recorded {args.out} ({args.out.stat().st_size:,} bytes)", file=sys.stderr)
        return 0
    if args.save:
        write_json(args.save, fresh)
    return compare(baseline, fresh, bool(wanted), args.max_paths, args.strict_parser_digest)


if __name__ == "__main__":
    sys.exit(main())
