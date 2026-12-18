"""Links from the whole semiconductor corpus, for Phase 0 items 6, 7, 9 and 10 (FEASIBILITY.md).

    python3 -m linkgraph.annotation.corpus_links       # writes semis_links.json; offline
    python3 -m linkgraph.annotation.corpus_links --manifest semis_all_manifest.json --links semis_all_links.json

For each filing: the model's answers for the passages of the items it reads (extract/model_arm.py), each put through the
source check (checks/); the named customers its Inline XBRL tags; and its Exhibit 21 subsidiaries. Offline: it reads only
the answers model_arm has cached, so a passage no model has answered yet gives no links and is counted as awaiting. Run
it again after each model_arm run, then verify_corpus on the file it writes. It also counts the tokens a model reads,
for the routed passages and for the whole filing. These are unverified candidates: verify_corpus checks them."""

from __future__ import annotations

import argparse
import json
import re
import signal
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from contextlib import closing
from datetime import date, datetime
from functools import partial
from itertools import islice
from pathlib import Path
from typing import Any, Iterable, Iterator

from ..checks import check_citations
from ..checks.source import MAX_CITATIONS
from .. import pipeline, validate
from ..extract import llm_arm, model_arm
from ..extract.subsidiaries import subsidiaries
from ..parsing import superscripts
from ..parsing.model import INDEX
from ..parsing.passages import RULESET
from .check_truth import document_text, squeeze
from ..store.temporal import EASTERN, available_from_acceptance
from .fetch_semis import MANIFEST_NAME
from .measure_semis import xbrl_customers
from . import xbrl_members
from .relations_sheet import business, fresh_businesses, holdout_businesses

LINKS_NAME = "semis_links.json"
# Each filing's result holds the text of every passage a text or table link cites, so the semantic check reads exactly what
# was extracted from. A parser change moves passage ids, so the text cannot be found again later by id.
RESULT_SHAPE = "model_links_v1"
AWAITING = "awaiting_extraction"


def passage_key(source: str, narrative_id: str) -> str:
    """A table block once carried text links on its raw text and table links on its rows, so the method is part of the key."""
    return f"{source}:{narrative_id}"


def cited_passages(found: list[tuple[model_arm.Passage, Any]]) -> dict[str, dict[str, str]]:
    """The passages the model's links cite, exactly as the model read them: a text passage flattened, a table as its rows."""
    return {passage_key(model_arm.SOURCE, p.narrative_id): {"section": p.section, "heading": p.heading, "text": p.text}
            for p, _ in found}


def tokens(passages: list[model_arm.Passage]) -> int:
    return sum(llm_arm.estimate_tokens(p.text) for p in passages)


def unmark(links: list[dict[str, Any]], raw: bytes) -> None:
    """Drop from each counterparty a superscript mark the filing sets after its name, as a footnote mark in "Arris1",
    keeping the name as written in `counterparty_as_written`. The quote stays as written, for the source check."""
    if not links:
        return
    marks = superscripts.marked_words(raw)
    for link in links:
        clean = superscripts.unmarked(link["counterparty"], marks)
        if clean != link["counterparty"]:
            link["counterparty_as_written"], link["counterparty"] = link["counterparty"], clean


def filing_links(root: Path, entry: dict[str, Any]) -> dict[str, Any]:
    primary = entry["documents"][0]
    raw = (root / primary["path"]).read_bytes()
    read = pipeline.read_document(raw, primary["name"], "10-K")
    narrative = pipeline.read_filing([read], "10-K").narrative
    every = model_arm.passages(narrative, read)
    chosen, routing = model_arm.routed(every)
    cache, model = model_arm.cache_folder(root), model_arm.extracting_model(root)
    found: list[tuple[model_arm.Passage, Any]] = []
    answered = awaiting = dropped = 0
    for passage in chosen:
        given = model_arm.answer(cache, model, passage.row(entry["company"]))
        if given is None:
            awaiting += 1
            continue
        answered += 1
        dropped += given[1]
        found += [(passage, c) for c in given[0]]
    by_id = {p.narrative_id: p for p in narrative.blocks}
    table_rows = {p.narrative_id: list(p.rows) for p in chosen if p.read_as == "table"}
    verified: list[bool] = []
    for start in range(0, len(found), MAX_CITATIONS):
        batch = found[start:start + MAX_CITATIONS]
        result = check_citations([{"narrative_id": p.narrative_id, "quote": c.quote} for p, c in batch], passages=by_id, facts={},
                                 tables=table_rows)
        verified += [r["verified"] for r in result["citations"]]
    # Without an acceptance time, assume the end of the filing date: never earlier than the filing could have been seen.
    accepted = entry.get("acceptance_datetime")
    available = (available_from_acceptance(accepted) if accepted
                 else datetime.fromisoformat(entry["filing_date"]).replace(hour=23, minute=59, tzinfo=EASTERN)).isoformat()
    common = {"slot": entry["slot"], "anchor": entry["anchor"], "business": business(entry["anchor"]), "issuer": entry["company"],
              "issuer_cik": entry["cik"], "filing_date": entry["filing_date"], "available_at": available}
    links = [{**common, **vars(c), "narrative_id": p.narrative_id, "source": model_arm.SOURCE, "read_as": p.read_as,
              "model": model, "prompt_version": model_arm.PROMPT_VERSION, "source_check": ok}
             for (p, c), ok in zip(found, verified)]
    unmark(links, raw)
    passages = cited_passages(found)
    xbrl = xbrl_customers(raw, primary["name"])
    # A member links only once a model has judged its name (xbrl_members --judge); until then it is counted as awaiting.
    customers, members = xbrl_members.customer_links(root, entry, (xbrl or {}).get("customer_members", {}))
    unnamed = [{**common, "label": name, "role": "customer", "exposure": "% " + "/".join(bases), "quote": member, "source": "xbrl"}
               for name, member, bases in xbrl_members.anonymous_members(root, entry, (xbrl or {}).get("customer_members", {}))]
    for name, member, bases in customers:
        links.append({**common, "counterparty": name, "role": "customer", "status": "current",
                      "exposure": "% " + "/".join(bases), "quote": member, "narrative_id": "", "source": "xbrl", "source_check": True})
    for exhibit in entry["documents"][1:]:
        ex_raw = (root / exhibit["path"]).read_bytes()
        ex_text = document_text(ex_raw)
        for sub in subsidiaries(pipeline.read_document(ex_raw, exhibit["name"], "10-K", sections=False), entry["company"]):
            links.append({**common, "counterparty": sub.name, "role": "subsidiary", "status": "current", "exposure": "",
                          "quote": sub.line, "narrative_id": "", "source": "ex21", "jurisdiction": sub.jurisdiction,
                          "source_check": squeeze(sub.line) in ex_text})
    def sent(passages: list[model_arm.Passage]) -> dict[str, int]:
        requests = [model_arm.request_tokens(b) for b in model_arm.batches([p.row(entry["company"]) for p in passages])]
        return {"passages": len(passages), "passage_tokens": tokens(passages), "requests": len(requests),
                "input_tokens": sum(t.input for t in requests)}
    economics = {
        "whole_filing": sent(every),
        "routed": {"routing": routing, **sent(chosen), "tables": len(table_rows),
                   "items_without_passages": sorted(model_arm.ROUTED_ITEMS - {p.section for p in chosen})},
    }
    checked = validate.validate(read, "10-K", date.fromisoformat(entry["filing_date"]) if entry.get("filing_date") else None)
    return {"links": links, "unnamed": unnamed, "passages": passages, "economics": economics, "inline_xbrl": xbrl is not None,
            "model_extraction": {"model": model, "prompt_version": model_arm.PROMPT_VERSION, "routing": routing,
                                 "answered": answered, AWAITING: awaiting, "dropped_quotes": dropped},
            "xbrl_members": {"label_linkbase": bool(entry.get("label_linkbase")), **dict(sorted(members.items()))},
            "validation": {"validator": checked.validator, "status": checked.status,
                           "findings": dict(Counter(finding.code for finding in checked.findings)), "notes": list(read.notes)}}


def coverage(filings: dict[str, Any]) -> dict[str, Any]:
    """Item 9's diagnostics over the links. A counterparty that is another registrant of the corpus is matched by name,
    which gives the links seen from both ends; tradability waits for the CRSP link (item 1)."""
    from .score_relations import same_firm
    issuers = {f["links"][0]["business"]: f["links"][0]["issuer"] for f in filings.values() if f["links"]}
    by_filing, quantified, total, inside = {}, 0, 0, set()
    for slot, filing in filings.items():
        named = {(l["counterparty"].lower(), l["role"]) for l in filing["links"]
                 if l["status"] != "negated" and l["role"] in ("customer", "supplier")}
        by_filing[slot] = len(named)
        for link in (l for l in filing["links"] if l["role"] in ("customer", "supplier")):
            total += 1
            quantified += "%" in link["exposure"]
            for other, issuer in issuers.items():
                if other != link["business"] and same_firm(link["counterparty"], issuer):
                    inside.add((link["business"], other, link["role"]))
    degrees = sorted(by_filing.values())
    years = defaultdict(list)
    for slot, degree in by_filing.items():
        years[re.search(r"_(\d{4})[a-z]?$", slot).group(1)].append(degree)
    return {"filings": len(degrees), "with_a_link": sum(d > 0 for d in degrees), "median_degree": degrees[len(degrees) // 2],
            "isolated_share": round(sum(d == 0 for d in degrees) / len(degrees), 3),
            "by_year": {y: f"{sum(d > 0 for d in ds)}/{len(ds)} linked, median {sorted(ds)[len(ds) // 2]}" for y, ds in sorted(years.items())},
            "quantified_exposure_share": round(quantified / total, 3) if total else None,
            "supply_links": total, "subsidiary_links": sum(1 for f in filings.values() for l in f["links"] if l["role"] == "subsidiary"),
            "links_between_corpus_businesses": sorted(f"{a} -{role}-> {b}" for a, b, role in inside)}


def economics(filings: dict[str, Any], output_per_request: int = model_arm.OUTPUT_PER_REQUEST) -> dict[str, Any]:
    """Item 10: model tokens per filing for the passages routed by section and for the whole filing."""
    n = len(filings)
    designs = ("whole_filing", "routed")
    totals = {design: {"input": 0, "output": 0, "requests": 0} for design in designs}
    for filing in filings.values():
        for design in designs:
            figures = filing["economics"][design]
            requests = figures["requests"]
            if not requests:
                continue
            # Each request as sent: the fixed prompt, and every passage with its issuer, section and heading lines.
            totals[design]["input"] += figures["input_tokens"] // requests * requests
            totals[design]["output"] += output_per_request * requests
            totals[design]["requests"] += requests
    extraction = [f.get("model_extraction", {}) for f in filings.values()]
    out: dict[str, Any] = {"filings": n,
                           "seconds_per_filing": round(sum(f["economics"]["total_seconds"] for f in filings.values()) / n, 2),
                           "links_per_filing": round(sum(len(f["links"]) for f in filings.values()) / n, 1),
                           "routed_passages_per_filing": round(sum(f["economics"]["routed"]["passages"] for f in filings.values()) / n, 1),
                           "filings_read_whole": sum(f["economics"]["routed"]["routing"] == model_arm.WHOLE_FILING for f in filings.values()),
                           "filings_missing_a_routed_item": sum(bool(f["economics"]["routed"]["items_without_passages"]) for f in filings.values()),
                           "passages_answered": sum(e.get("answered", 0) for e in extraction),
                           "passages_awaiting_extraction": sum(e.get(AWAITING, 0) for e in extraction)}
    for design, t in totals.items():
        out[design] = {"requests_per_filing": round(t["requests"] / n, 1), "input_tokens_per_filing": t["input"] // n,
                       "output_tokens_per_filing": t["output"] // n}
    return out


def _identity(root: Path) -> dict[str, str | None]:
    """What a filing's result depends on beside its bytes: the model and prompt whose cached answers it reads, the index
    and passage ruleset its `narrative_id`s are ids of, and the shape of the result."""
    return {"model": model_arm.extracting_model(root), "prompt_version": model_arm.PROMPT_VERSION, "index": INDEX,
            "passages": RULESET, "result": RESULT_SHAPE}


def _resume(partial: Path, identity: dict[str, str | None]) -> dict[str, Any]:
    """Filings finished by an earlier run, from its partial file. Results read from another model's answers, or with
    passage ids of another index, are refused, never mixed in."""
    if not partial.exists():
        return {}
    done = {}
    with partial.open("r+", encoding="utf-8") as saved:
        header = saved.readline()
        if json.loads(header) != identity:
            raise SystemExit(f"{partial} was written from another model's answers or on another index; delete it to start again")
        needs_newline = not header.endswith("\n")
        for line in saved:
            needs_newline = not line.endswith("\n")
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue       # an interrupted append left this filing to retry
            done[record["slot"]] = record["result"]
        if needs_newline:
            saved.write("\n")
    return done


# A filing normally takes about a second. One that runs for minutes means a pattern is stuck, so it is skipped, reported and
# left out of the partial file, so the rest carry on and a rerun tries it again.
FILING_SECONDS = 300


class FilingTimeout(Exception):
    pass


def _alarm(signum: int, frame: Any) -> None:
    raise FilingTimeout


def _process_filing(filing: tuple[str, dict[str, Any]], *, root: Path, process: Any,
                    limit: int) -> tuple[str, dict[str, Any] | None]:
    slot, entry = filing
    started = time.perf_counter()
    previous = signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(limit)
    try:
        result = process(root, entry)
    except FilingTimeout:
        return slot, None
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    result["economics"]["total_seconds"] = round(time.perf_counter() - started, 2)
    return slot, result


def _filing_results(pending: Iterable[tuple[str, dict[str, Any]]], *, root: Path, process: Any, limit: int,
                    jobs: int) -> Iterator[tuple[str, dict[str, Any] | None]]:
    build = partial(_process_filing, root=root, process=process, limit=limit)
    if jobs == 1:
        yield from map(build, pending)
        return
    remaining = iter(pending)
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        active = {pool.submit(build, filing) for filing in islice(remaining, jobs)}
        while active:
            finished, active = wait(active, return_when=FIRST_COMPLETED)
            for future in finished:
                yield future.result()
                filing = next(remaining, None)
                if filing is not None:
                    active.add(pool.submit(build, filing))


def run(root: Path, manifest_name: str, links_name: str, process: Any = filing_links,
        limit: int = FILING_SECONDS, *, jobs: int = 1) -> dict[str, Any]:
    """Save each completed filing to `<links>.partial.jsonl` from the main process so a rerun can resume.
    The links file is written and the partial file removed once every filing finishes."""
    manifest = json.loads((root / manifest_name).read_text(encoding="utf-8"))
    # Both holdouts: the first one's businesses and the prototype registrants kept for the fresh one.
    held = holdout_businesses() | fresh_businesses()
    partial = root / f"{links_name}.partial.jsonl"
    # Each filing records what extracted it, for the graph loader, and the index its passage ids are of. Resumed filings
    # were made by the same: `_resume` refuses a partial file written by others.
    identity = _identity(root)
    extraction = {"extractor": "model_arm", **identity}
    filings = _resume(partial, identity)
    for result in filings.values():
        result.setdefault("extraction", dict(extraction))
    timed_out: list[str] = []
    if filings:
        print(f"Resuming: {len(filings)} filing(s) already done in {partial}", flush=True)
    else:
        partial.write_text(json.dumps(identity) + "\n", encoding="utf-8")
    pending = ((slot, entry) for slot, entry in sorted(manifest["slots"].items())
               if entry.get("status") == "ok" and slot not in filings)
    results = _filing_results(pending, root=root, process=process, limit=limit, jobs=jobs)
    with partial.open("a", encoding="utf-8") as saved, closing(results):
        for slot, result in results:
            if result is None:
                timed_out.append(slot)
                print(f"{slot:24} TIMEOUT after {limit}s: skipped; a rerun tries it again", flush=True)
                continue
            result["holdout"] = business(manifest["slots"][slot]["anchor"]) in held
            result["extraction"] = dict(extraction)
            filings[slot] = result
            saved.write(json.dumps({"slot": slot, "result": result}) + "\n")
            saved.flush()
            counts = Counter(l["source"] for l in result["links"])
            awaiting = result.get("model_extraction", {}).get(AWAITING, 0)
            print(f"{slot:24} llm={counts['llm']:3} xbrl={counts['xbrl']:2} ex21={counts['ex21']:3} awaiting={awaiting:4} "
                  f"source_check_failed={sum(not l['source_check'] for l in result['links'])} "
                  f"{result['economics']['total_seconds']:5.1f}s", flush=True)
    if timed_out:
        raise SystemExit(f"{len(timed_out)} filing(s) timed out ({', '.join(timed_out)}); the rest are saved in {partial}. "
                         "Fix the cause and run again: it resumes there.")
    filings = dict(sorted(filings.items()))
    (root / links_name).write_text(json.dumps(filings, indent=1) + "\n", encoding="utf-8")
    partial.unlink()
    print(f"\n{sum(len(f['links']) for f in filings.values())} candidate links from {len(filings)} filings: {root / links_name}")
    return filings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--manifest", default=MANIFEST_NAME, help="manifest under --root to read (default: %(default)s)")
    parser.add_argument("--links", default=LINKS_NAME, help="links file under --root to write, or read with --summary (default: %(default)s)")
    parser.add_argument("--summary", action="store_true", help="print items 9 and 10 from a saved links file")
    args = parser.parse_args(argv)
    if args.manifest != MANIFEST_NAME and args.links == LINKS_NAME and not args.summary:
        parser.error(f"name the links file with --links, so {LINKS_NAME} from {MANIFEST_NAME} is not overwritten")
    if args.summary:
        filings = json.loads((args.root / args.links).read_text(encoding="utf-8"))
        print(json.dumps({"coverage": coverage(filings), "economics": economics(filings)}, indent=1))
        return 0
    run(args.root, args.manifest, args.links)
    return 0


if __name__ == "__main__":
    sys.exit(main())
