"""Extraction for the forms besides the 10-K: 10-Qs and 8-Ks with their press releases, as fetch_forms pins them.

    python -m linkgraph.extract.form_reports --dry-run [--only KEY ...] [--filtered --db GRAPH]
    python -m linkgraph.extract.form_reports --model SPEC [--only KEY ...] [--filtered --db GRAPH] [--jobs N]
    python -m linkgraph.extract.form_reports --model SPEC --manifest FILE --retry-log LOG
    python -m linkgraph.extract.form_reports --model SPEC --manifest FILE --scan-jobs N
    python -m linkgraph.extract.form_reports --check --db GRAPH [--only KEY ...] [--out FILE]

Each document of a filing is parsed as the filing's form, and every passage is read, with no item chosen or left out, save
in a 20-F, which is read as a 10-K is: its counterparts of the 10-K's routed items (`ROUTED_20F`). A 40-F's annual
information form, MD&A and statements are its exhibits, all read with it. An exhibit's passages carry its SEC type, such as
ex-99.1, as their section. The model, prompt and cache come from model_arm,
so both commands reuse the same answers.

With --filtered only the passages the passage filter keeps are asked, the filter fitted on 10-Ks as passage_filter fits it,
except in a current report (8-K or 6-K), which is always read whole. The filter knows only names an earlier filing gave, and a
current report is where a new partner is first announced: on the pilot's full read most named links the filter missed were
such first mentions. Without --filtered every passage is asked: the shadow read. --check reads only cached answers and asks no model. It measures, form
by form, what the filter would have left unread of what the full read found."""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
from functools import partial
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..annotation.fetch_forms import CURRENT_REPORTS
from . import llm_arm, model_arm, passage_filter
from .model_arm import Passage


# Form 20-F's counterparts of the items model_arm reads in a 10-K: Item 3 (key information, with the risk factors), 4 (the
# company), 5 (the operating and financial review), and 8, 17 and 18 (financial information and statements). Items 17 and
# 18 usually only point to the statements' own pages, which follow the signature block, or Item 19's exhibit list, so the
# parser places them under signatures or Item 19: TSMC's, Sony's and UMC's 2021 to 2026 20-Fs hold 50,000 to 85,000
# tokens of statements and notes there, customer concentration among them.
ROUTED_20F = frozenset({"item_3", "item_4", "item_5", "item_8", "item_17", "item_18", "item_19", "signatures"})


def routed(form: str, found: list[Passage]) -> list[Passage]:
    """A 20-F's passages in `ROUTED_20F`, or all of them where the parser placed none there; any other form's, all."""
    if form.upper().split("/", 1)[0] != "20-F":
        return found
    inside = [p for p in found if p.section in ROUTED_20F]
    return inside or found


def documents_read(root: Path, entry: Mapping[str, Any]) -> list[tuple[Mapping[str, Any], bytes, Any, Any, list[Passage]]]:
    """Each document of the filing, primary first, with its bytes, its parse and narrative as the filing's form, and its
    passages: a 20-F's primary document only its routed items (`routed`). An exhibit's passages carry its SEC type as their
    section."""
    from .. import pipeline
    out = []
    for number, document in enumerate(entry["documents"]):
        raw = (root / document["path"]).read_bytes()
        read = pipeline.read_document(raw, document["name"], entry["form"])
        narrative = pipeline.read_filing([read], entry["form"]).narrative
        found = model_arm.passages(narrative, read)
        if number:
            found = [dataclasses.replace(p, section=document["type"].casefold()) for p in found]
        else:
            found = routed(entry["form"], found)
        out.append((document, raw, read, narrative, found))
    return out


def filing_passages(root: Path, entry: Mapping[str, Any]) -> list[Passage]:
    """Every passage of every document of the filing, the primary document first."""
    return [p for *_, found in documents_read(root, entry) for p in found]


def filing_day(entry: Mapping[str, Any]) -> str:
    return (entry.get("acceptance_datetime") or entry["filing_date"])[:10]


def chosen_entries(root: Path, only: Iterable[str] | None, manifest: str,
                   *, slots: set[str] | None = None) -> list[dict[str, Any]]:
    from ..annotation.fetch_semis import _load_manifest
    keys = set(only or ())
    return [e for slot, e in sorted(_load_manifest(root, manifest)["slots"].items())
            if e.get("status") == "ok" and (not keys or e["anchor"] in keys) and (slots is None or slot in slots)]


def retry_passages(lines: Iterable[str]) -> set[tuple[str, str]]:
    """Read the filing and passage IDs from the extraction errors in a saved terminal log."""
    references: set[tuple[str, str]] = set()
    for number, line in enumerate(lines, 1):
        failure = re.fullmatch(r"(\d+) unanswered passage\(s\) \([^)]+\):\s*(.*)", line.strip())
        if not failure:
            continue
        fields = [field.strip() for field in failure[2].split(",")]
        if len(fields) != int(failure[1]) or any(not re.fullmatch(r"[\w-]+/[\w-]+", field) for field in fields):
            raise ValueError(f"retry log line {number} has missing or malformed passage IDs")
        references.update((slot, passage) for slot, passage in (field.split("/") for field in fields))
    if not references:
        raise ValueError("retry log has no unanswered passage IDs")
    return references


def form_rows(root: Path, entries: Iterable[Mapping[str, Any]],
              keep: passage_filter.PassageFilter | None = None) -> list[dict[str, str]]:
    """The rows to ask: every passage, or with `keep` those it keeps, save in a current report, which is read whole."""
    rows = []
    for entry in entries:
        day, whole = filing_day(entry), keep is None or entry["form"].upper() in CURRENT_REPORTS
        rows += [{**p.row(entry["company"]), "slot": entry["slot"]}
                 for p in filing_passages(root, entry) if whole or keep.reason(p.text, day)]
    return rows


def filing_misses(entry: Mapping[str, Any], *, root: Path, keep: passage_filter.PassageFilter | None,
                  cache: Path, model: str | None) -> tuple[int, list[dict[str, str]]]:
    rows = form_rows(root, [entry], keep)
    return len(rows), model_arm.unanswered(rows, cache, model)


def scan_misses(root: Path, entries: list[dict[str, Any]], keep: passage_filter.PassageFilter | None,
                cache: Path, model: str | None, jobs: int) -> tuple[int, list[dict[str, str]]]:
    """Parse in parallel and return only cache misses from each worker."""
    scan = partial(filing_misses, root=root, keep=keep, cache=cache, model=model)
    passages = 0
    rows = []
    print(f"Scanning {len(entries):,} filings with {jobs} workers for unanswered passages.", file=sys.stderr, flush=True)
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        for number, (count, missing) in enumerate(pool.map(scan, entries, chunksize=8), 1):
            passages += count
            rows.extend(missing)
            if number % 500 == 0 or number == len(entries):
                print(f"Scanned {number:,}/{len(entries):,} filings.", file=sys.stderr, flush=True)
    return passages, rows


def form_reads(root: Path, entries: Iterable[Mapping[str, Any]]) -> tuple[dict[str, list[passage_filter.Read]], int]:
    """Each form's passages with a cached answer, as passage_filter measures them, and how many still await one."""
    cache, model = model_arm.cache_folder(root), model_arm.extracting_model(root)
    reads: dict[str, list[passage_filter.Read]] = {}
    awaiting = 0
    for entry in entries:
        for passage in filing_passages(root, entry):
            row = passage.row(entry["company"])
            found = model_arm.answer(cache, model, row)
            if found is None:
                awaiting += 1
                continue
            reads.setdefault(entry["form"], []).append(passage_filter.Read(
                (entry["slot"], filing_day(entry)), row["text"], llm_arm.estimate_tokens(llm_arm.prompt_text(row)),
                tuple((c.counterparty, c.role, c.exposure or "") for c in found[0])))
    return reads, awaiting


def fitted_filter(root: Path, db: Path) -> passage_filter.PassageFilter:
    from ..annotation.fetch_semis import ALL_MANIFEST_NAME
    keep, _ = passage_filter.fit(root, db, ALL_MANIFEST_NAME, passage_filter.fit_anchors(root, ALL_MANIFEST_NAME))
    return keep


def main(argv: list[str] | None = None) -> int:
    from ..annotation.fetch_forms import FORMS_MANIFEST_NAME
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="tokens of the passages not yet answered; no requests")
    mode.add_argument("--model", help="the model to ask, which must be the one model_arm's cache records")
    mode.add_argument("--check", action="store_true", help="measure the filter against the cached full read; no requests")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--only", nargs="+", metavar="KEY", help="only these anchors, by key")
    scope.add_argument("--retry-log", metavar="LOG",
                       help="retry passages logged as unanswered, reading only their filings. Use - for stdin")
    parser.add_argument("--filtered", action="store_true", help="ask only the passages the passage filter keeps")
    parser.add_argument("--db", type=Path, help="the built graph, for the filter's known names")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent / "annotation")
    parser.add_argument("--manifest", default=FORMS_MANIFEST_NAME)
    parser.add_argument("--batch-tokens", type=int, default=model_arm.BATCH_TOKENS)
    parser.add_argument("--jobs", type=int, default=llm_arm.JOBS)
    parser.add_argument("--scan-jobs", type=int, default=1, help="processes to scan the manifest for cache misses")
    parser.add_argument("--out", type=Path, help="with --check, write the report as JSON here")
    args = parser.parse_args(argv)
    if (args.filtered or args.check) and not args.db:
        parser.error("--filtered and --check need --db")
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    if args.scan_jobs < 1:
        parser.error("--scan-jobs must be at least 1")
    if args.scan_jobs > 1 and (args.check or args.retry_log is not None):
        parser.error("--scan-jobs is for scanning the manifest for cache misses")
    retry = None
    if args.retry_log is not None:
        if args.check or args.filtered:
            parser.error("--retry-log reads saved passage IDs and cannot be used with --check or --filtered")
        try:
            with nullcontext(sys.stdin) if args.retry_log == "-" else Path(args.retry_log).open(encoding="utf-8") as log:
                retry = retry_passages(log)
        except (OSError, ValueError) as error:
            parser.error(str(error))
    entries = chosen_entries(args.root, args.only, args.manifest, slots={slot for slot, _ in retry} if retry else None)
    if not entries:
        parser.error(f"{args.manifest} has no successfully fetched filings for this run")
    keep = fitted_filter(args.root, args.db) if args.filtered or args.check else None
    if args.check:
        reads, awaiting = form_reads(args.root, entries)
        report = {"cutoff": round(keep.cutoff, 6), "awaiting_answers": awaiting,
                  **{form: passage_filter.measure(found, keep) for form, found in sorted(reads.items())}}
        text = json.dumps(report, indent=1)
        if args.out:
            args.out.write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0
    cache, recorded = model_arm.cache_folder(args.root), model_arm.extracting_model(args.root)
    if args.scan_jobs > 1:
        passages, rows = scan_misses(args.root, entries, keep, cache, recorded, args.scan_jobs)
    else:
        rows = form_rows(args.root, entries, keep)
        passages = len(rows)
    if retry:
        rows = [row for row in rows if (row["slot"], row["row_id"]) in retry]
        missing = retry - {(row["slot"], row["row_id"]) for row in rows}
        if missing:
            slot, passage = min(missing)
            parser.error(f"{len(missing)} logged passage(s) no longer match the pinned files, including {slot}/{passage}")
        passages = len(rows)
    if args.dry_run:
        estimate = model_arm.dry_run(model_arm.unanswered(rows, cache, recorded), args.batch_tokens)
        print(json.dumps({"filings": len(entries), "passages": passages, "filtered": args.filtered, "answered_by": recorded,
                          "to_ask": estimate}, indent=1))
        return 0
    client, model, _ = llm_arm.client_for(args.model)
    if recorded and model != recorded:
        parser.error(f"model_arm's cache records {recorded}; asking {model} would change which answers the 10-Ks read")
    result = model_arm.extract(rows, client, model, cache, args.batch_tokens, args.jobs)
    print(f"{len(entries)} filing(s), {passages} passage(s), {result['passages']} to ask: {result['requests']} request(s), "
          f"{result['failed']} passage(s) without a usable reply.")
    return int(result["failed"] > 0)


if __name__ == "__main__":
    sys.exit(main())
