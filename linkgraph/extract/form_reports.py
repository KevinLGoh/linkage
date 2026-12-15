"""Extraction for the forms besides the 10-K: 10-Qs and 8-Ks with their press releases, as fetch_forms pins them.

    python -m linkgraph.extract.form_reports --dry-run [--only KEY ...] [--filtered --db GRAPH]
    python -m linkgraph.extract.form_reports --model SPEC [--only KEY ...] [--filtered --db GRAPH] [--jobs N]
    python -m linkgraph.extract.form_reports --check --db GRAPH [--only KEY ...] [--out FILE]

Each document of a filing is parsed as the filing's form, and every passage is read, with no item chosen or left out. An
exhibit's passages carry its SEC type, such as ex-99.1, as their section. The model, prompt and cache are model_arm's, so a
passage is asked once whichever command reads it, and model_arm's code and cache keys do not change.

With --filtered only the passages the passage filter keeps are asked, the filter fitted on 10-Ks as passage_filter fits it,
except in a current report (8-K or 6-K), which is always read whole. The filter knows only names an earlier filing gave, and a
current report is where a new partner is first announced: on the pilot's full read most named links the filter missed were
such first mentions. Without --filtered every passage is asked: the shadow read. --check reads only cached answers and asks no model. It measures, form
by form, what the filter would have left unread of what the full read found."""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..annotation.fetch_forms import CURRENT_REPORTS
from . import llm_arm, model_arm, passage_filter
from .model_arm import Passage


def filing_passages(root: Path, entry: Mapping[str, Any]) -> list[Passage]:
    """Every passage of every document of the filing, the primary document first."""
    from .. import pipeline
    out: list[Passage] = []
    for number, document in enumerate(entry["documents"]):
        read = pipeline.read_document((root / document["path"]).read_bytes(), document["name"], entry["form"])
        found = model_arm.passages(pipeline.read_filing([read], entry["form"]).narrative, read)
        out += found if number == 0 else [dataclasses.replace(p, section=document["type"].casefold()) for p in found]
    return out


def filing_day(entry: Mapping[str, Any]) -> str:
    return (entry.get("acceptance_datetime") or entry["filing_date"])[:10]


def chosen_entries(root: Path, only: Iterable[str] | None, manifest: str) -> list[dict[str, Any]]:
    from ..annotation.fetch_semis import _load_manifest
    keys = set(only or ())
    return [e for _, e in sorted(_load_manifest(root, manifest)["slots"].items())
            if e.get("status") == "ok" and (not keys or e["anchor"] in keys)]


def form_rows(root: Path, entries: Iterable[Mapping[str, Any]],
              keep: passage_filter.PassageFilter | None = None) -> list[dict[str, str]]:
    """The rows to ask: every passage, or with `keep` those it keeps, save in a current report, which is read whole."""
    rows = []
    for entry in entries:
        day, whole = filing_day(entry), keep is None or entry["form"].upper() in CURRENT_REPORTS
        rows += [p.row(entry["company"]) for p in filing_passages(root, entry) if whole or keep.reason(p.text, day)]
    return rows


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
    parser.add_argument("--only", nargs="+", metavar="KEY", help="only these anchors, by key")
    parser.add_argument("--filtered", action="store_true", help="ask only the passages the passage filter keeps")
    parser.add_argument("--db", type=Path, help="the built graph, for the filter's known names")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent / "annotation")
    parser.add_argument("--manifest", default=FORMS_MANIFEST_NAME)
    parser.add_argument("--batch-tokens", type=int, default=model_arm.BATCH_TOKENS)
    parser.add_argument("--jobs", type=int, default=llm_arm.JOBS)
    parser.add_argument("--out", type=Path, help="with --check, write the report as JSON here")
    args = parser.parse_args(argv)
    if (args.filtered or args.check) and not args.db:
        parser.error("--filtered and --check need --db")
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    entries = chosen_entries(args.root, args.only, args.manifest)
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
    rows = form_rows(args.root, entries, keep if args.filtered else None)
    cache, recorded = model_arm.cache_folder(args.root), model_arm.extracting_model(args.root)
    if args.dry_run:
        estimate = model_arm.dry_run(model_arm.unanswered(rows, cache, recorded), args.batch_tokens)
        print(json.dumps({"filings": len(entries), "passages": len(rows), "filtered": args.filtered, "answered_by": recorded,
                          "to_ask": estimate}, indent=1))
        return 0
    client, model, _ = llm_arm.client_for(args.model)
    if recorded and model != recorded:
        parser.error(f"model_arm's cache records {recorded}; asking {model} would change which answers the 10-Ks read")
    result = model_arm.extract(rows, client, model, cache, args.batch_tokens, args.jobs)
    print(f"{len(entries)} filing(s), {len(rows)} passage(s), {result['passages']} to ask: {result['requests']} request(s), "
          f"{result['failed']} passage(s) without a usable reply.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
