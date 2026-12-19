"""Links from the 10-Qs and 8-Ks fetch_forms pins, in corpus_links' shape, so verify_corpus and the loader read them as they
read a 10-K's.

    python -m linkgraph.annotation.form_links [--manifest semis_forms_manifest.json] [--links semis_forms_links.json] [--jobs N]

Offline: it reads only the answers model_arm's cache holds, which form_reports asked. Each document is parsed as the
filing's form and its links are checked against its own passages. A passage without an answer gives no links and is counted
as unanswered: in a 10-Q that is usually one the passage filter left unread, so it is not reported as awaiting. An 8-K's
exhibits are its press releases, read as passages, never as Exhibit 21 subsidiary lists."""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import date, datetime
from functools import partial
from pathlib import Path
from typing import Any

from .. import validate
from ..checks import check_citations
from ..checks.source import MAX_CITATIONS
from ..extract import form_reports, model_arm
from ..store.temporal import EASTERN, available_from_acceptance
from .corpus_links import cited_passages, run, tokens, unmark
from .fetch_forms import FORMS_MANIFEST_NAME
from .relations_sheet import business

FORMS_LINKS_NAME = "semis_forms_links.json"
UNANSWERED = "unanswered"


def sent_tokens(passages: list[model_arm.Passage], issuer: str) -> dict[str, int]:
    requests = [model_arm.request_tokens(b) for b in model_arm.batches([p.row(issuer) for p in passages])]
    return {"passages": len(passages), "passage_tokens": tokens(passages), "requests": len(requests),
            "input_tokens": sum(t.input for t in requests)}


def form_links(root: Path, entry: dict[str, Any], *, only_verified_quotes: bool = False) -> dict[str, Any]:
    cache, model = model_arm.cache_folder(root), model_arm.extracting_model(root)
    accepted = entry.get("acceptance_datetime")
    available = (available_from_acceptance(accepted) if accepted
                 else datetime.fromisoformat(entry["filing_date"]).replace(hour=23, minute=59, tzinfo=EASTERN)).isoformat()
    common = {"slot": entry["slot"], "anchor": entry["anchor"], "business": business(entry["anchor"]), "issuer": entry["company"],
              "issuer_cik": entry["cik"], "filing_date": entry["filing_date"], "available_at": available, "form": entry["form"]}
    links: list[dict[str, Any]] = []
    passages: dict[str, dict[str, str]] = {}
    every: list[model_arm.Passage] = []
    answered = unanswered = dropped = 0
    documents = form_reports.documents_read(root, entry)
    for document, raw, read, narrative, found_passages in documents:
        every += found_passages
        found: list[tuple[model_arm.Passage, Any]] = []
        for passage in found_passages:
            given = model_arm.answer(cache, model, passage.row(entry["company"]))
            if given is None:
                unanswered += 1
                continue
            answered += 1
            dropped += given[1]
            found += [(passage, c) for c in given[0]]
        by_id = {b.narrative_id: b for b in narrative.blocks}
        tables = {p.narrative_id: list(p.rows) for p in found_passages if p.read_as == "table"}
        verified: list[bool] = []
        for start in range(0, len(found), MAX_CITATIONS):
            batch = found[start:start + MAX_CITATIONS]
            result = check_citations([{"narrative_id": p.narrative_id, "quote": c.quote} for p, c in batch], passages=by_id,
                                     facts={}, tables=tables)
            verified += [r["verified"] for r in result["citations"]]
        mine = [{**common, **vars(c), "narrative_id": p.narrative_id, "source": model_arm.SOURCE, "read_as": p.read_as,
                 "document": document["name"], "model": model, "prompt_version": model_arm.PROMPT_VERSION, "source_check": ok}
                for (p, c), ok in zip(found, verified)]
        unmark(mine, raw)
        links += mine
        passages |= cited_passages(found)
    primary = documents[0][2]
    checked = validate.validate(primary, entry["form"], date.fromisoformat(entry["filing_date"]) if entry.get("filing_date") else None)
    failed_sources = sum(not link["source_check"] for link in links)
    if only_verified_quotes:
        links = [link for link in links if link["source_check"]]
    return {"links": links, "unnamed": [], "passages": passages,
            "economics": {"whole_filing": sent_tokens(every, entry["company"])},
            "model_extraction": {"model": model, "prompt_version": model_arm.PROMPT_VERSION, "routing": "every document",
                                 "answered": answered, UNANSWERED: unanswered, "dropped_quotes": dropped,
                                 "source_check_failed": failed_sources},
            "validation": {"validator": checked.validator, "status": checked.status,
                           "findings": dict(Counter(f.code for f in checked.findings)), "notes": list(primary.notes)}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--manifest", default=FORMS_MANIFEST_NAME)
    parser.add_argument("--links", default=FORMS_LINKS_NAME)
    parser.add_argument("--jobs", type=int, default=1, help="number of filing workers (default: %(default)s)")
    parser.add_argument("--only-verified-quotes", action="store_true", help="exclude claims that fail the source check")
    args = parser.parse_args(argv)
    if args.manifest != FORMS_MANIFEST_NAME and args.links == FORMS_LINKS_NAME:
        parser.error(f"pass --links to keep the links from {FORMS_MANIFEST_NAME}")
    if args.only_verified_quotes and args.links == FORMS_LINKS_NAME:
        parser.error("pass --links to preserve the pilot's links with failed source checks")
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    run(args.root, args.manifest, args.links, process=partial(form_links, only_verified_quotes=args.only_verified_quotes),
        jobs=args.jobs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
