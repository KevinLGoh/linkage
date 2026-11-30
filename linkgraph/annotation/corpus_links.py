"""Rule links from the whole semiconductor corpus, for Phase 0 items 6, 7, 9 and 10 (FEASIBILITY.md).

    python3 -m linkgraph.annotation.corpus_links       # writes semis_links.json; offline
    python3 -m linkgraph.annotation.corpus_links --manifest semis_all_manifest.json --links semis_all_links.json

For each filing: the rules arm on every text passage, each candidate put through the source check (checks/), and the named
customers its Inline XBRL tags. It also times the rules and counts the tokens an LLM would read, both for the whole filing
and for the passages a keyword filter would send. These are unverified candidates: their precision is measured on the
labelled sheet, not here."""

from __future__ import annotations

import argparse
import json
import re
import signal
import sys
import time
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

from ..checks import check_citations
from ..checks.source import MAX_CITATIONS
from .. import pipeline, validate
from ..extract import hybrid, llm_arm, rules
from ..extract.subsidiaries import subsidiaries
from ..extract.tables import customer_tables
from ..parsing.model import INDEX
from ..parsing.passages import RULESET
from .check_truth import document_text, squeeze
from ..store.temporal import EASTERN, available_from_acceptance
from .fetch_semis import MANIFEST_NAME
from .measure_semis import named_member, xbrl_customers
from .relations_sheet import ROW_SEPARATOR, _flat, business, frame_of, fresh_businesses, holdout_businesses, rules_sha256

LINKS_NAME = "semis_links.json"
# Each filing's result holds the text of every passage a text or table link cites, so the semantic check reads exactly what
# was extracted from. A parser change moves passage ids, so the text cannot be found again later by id.
RESULT_SHAPE = "cited_passages_v1"
# One request reads about this many passage tokens when a whole filing is sent in pieces.
CHUNK_TOKENS = 8000


def member_name(member: str) -> str:
    """'crus:LuxsharePrecisionMember' to 'Luxshare Precision'; 'amat:SamsungElectronicsCo.Ltd.Member' to 'Samsung Electronics Co. Ltd.'"""
    local = member.split(":")[-1].removesuffix("Member")
    return re.sub(r"(?<=[a-z.])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", local).strip()


def passage_key(source: str, narrative_id: str) -> str:
    """A table block can carry text links on its raw text and table links on its rows, so the method is part of the key."""
    return f"{source}:{narrative_id}"


def cited_passages(found: list[tuple[Any, Any, str]], tables: list[Any]) -> dict[str, dict[str, str]]:
    """The passages the text and table links cite, as the labelled sheets show them to a reader: a text passage flattened,
    a table as the sentence that introduces it and then its rows."""
    table_text = {t.passage.narrative_id: ROW_SEPARATOR.join([rules.table_intro(t.context) or "", *t.rows]) for t in tables}
    out: dict[str, dict[str, str]] = {}
    for passage, _, source in found:
        key = passage_key(source, passage.narrative_id)
        if key not in out:
            text = table_text[passage.narrative_id] if source == "table" else _flat(passage.text)
            out[key] = {"section": passage.section_key or "", "heading": " > ".join(passage.heading_path), "text": text}
    return out


def filing_links(root: Path, entry: dict[str, Any]) -> dict[str, Any]:
    primary = entry["documents"][0]
    raw = (root / primary["path"]).read_bytes()
    read = pipeline.read_document(raw, primary["name"], "10-K")
    narrative = pipeline.read_filing([read], "10-K").narrative
    texts = [p for p in narrative.blocks if p.kind != "heading" and p.text]
    tables = list(customer_tables(narrative, read))
    started = time.perf_counter()
    year = rules.fiscal_year_of(entry.get("report_date"))
    found = [(p, c, "text") for p in texts for c in rules.extract(p.text, entry["company"], year)]
    found += [(t.passage, c, "table") for t in tables for c in rules.extract_table(list(t.rows), t.context, entry["company"])]
    rule_seconds = time.perf_counter() - started
    by_id = {p.narrative_id: p for p in narrative.blocks}
    table_rows = {t.passage.narrative_id: list(t.citation_rows) for t in tables}
    verified: list[bool] = []
    for start in range(0, len(found), MAX_CITATIONS):
        batch = found[start:start + MAX_CITATIONS]
        result = check_citations([{"narrative_id": p.narrative_id, "quote": c.quote} for p, c, _ in batch], passages=by_id, facts={},
                                 tables=table_rows)
        verified += [r["verified"] for r in result["citations"]]
    # Without an acceptance time, assume the end of the filing date: never earlier than the filing could have been seen.
    accepted = entry.get("acceptance_datetime")
    available = (available_from_acceptance(accepted) if accepted
                 else datetime.fromisoformat(entry["filing_date"]).replace(hour=23, minute=59, tzinfo=EASTERN)).isoformat()
    common = {"slot": entry["slot"], "anchor": entry["anchor"], "business": business(entry["anchor"]), "issuer": entry["company"],
              "issuer_cik": entry["cik"], "filing_date": entry["filing_date"], "available_at": available}
    links = [{**common, **vars(c), "narrative_id": p.narrative_id, "source": source, "source_check": ok}
             for (p, c, source), ok in zip(found, verified)]
    passages = cited_passages(found, tables)
    xbrl = xbrl_customers(raw, primary["name"])
    for member, bases in ((xbrl or {}).get("customer_members", {})).items():
        if named_member(member):
            links.append({**common, "counterparty": member_name(member), "role": "customer", "status": "current",
                          "exposure": "% " + "/".join(bases), "quote": member, "narrative_id": "", "source": "xbrl", "source_check": True})
    for exhibit in entry["documents"][1:]:
        ex_raw = (root / exhibit["path"]).read_bytes()
        ex_text = document_text(ex_raw)
        for sub in subsidiaries(pipeline.read_document(ex_raw, exhibit["name"], "10-K", sections=False), entry["company"]):
            links.append({**common, "counterparty": sub.name, "role": "subsidiary", "status": "current", "exposure": "",
                          "quote": sub.line, "narrative_id": "", "source": "ex21", "jurisdiction": sub.jurisdiction,
                          "source_check": squeeze(sub.line) in ex_text})
    by_passage: dict[str, list[Any]] = {}
    for p, c, source in found:
        if source == "text":
            by_passage.setdefault(p.narrative_id, []).append(c)
    to_model = [p for p in texts if hybrid.routed(p.text, by_passage.get(p.narrative_id, []))]
    keyword = [p for p in texts if frame_of({"text": p.text})]
    passage_tokens = sum(llm_arm.estimate_tokens(p.text) for p in texts)
    economics = {
        "passages": len(texts), "rule_seconds": round(rule_seconds, 3),
        "whole_filing": {"passage_tokens": passage_tokens, "requests": -(-passage_tokens // CHUNK_TOKENS)},
        "keyword_filtered": {"passages": len(keyword), "passage_tokens": sum(llm_arm.estimate_tokens(p.text) for p in keyword)},
        "hybrid": {"passages": len(to_model), "passage_tokens": sum(llm_arm.estimate_tokens(p.text) for p in to_model)},
    }
    checked = validate.validate(read, "10-K", date.fromisoformat(entry["filing_date"]) if entry.get("filing_date") else None)
    return {"links": links, "passages": passages, "economics": economics, "inline_xbrl": xbrl is not None,
            "validation": {"validator": checked.validator, "status": checked.status,
                           "findings": dict(Counter(finding.code for finding in checked.findings)), "notes": list(read.notes)}}


def coverage(filings: dict[str, Any]) -> dict[str, Any]:
    """Item 9's diagnostics over the rule links. A counterparty that is another registrant of the corpus is matched by name,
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
            for business, issuer in issuers.items():
                if business != link["business"] and same_firm(link["counterparty"], issuer):
                    inside.add((link["business"], business, link["role"]))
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


def economics(filings: dict[str, Any], output_per_request: int = 300, output_per_passage: int = llm_arm.OUTPUT_GUESS) -> dict[str, Any]:
    """Item 10: rules time, and LLM tokens and cost per filing for three designs, for every model priced in llm/model.py. Each request is
    costed on its own, since a model with a long-prompt rate bills by the length of each request."""
    from ..llm.model import PROFILES, Tokens, cost_usd, priced_models
    models = priced_models()
    fixed = llm_arm.fixed_tokens()
    n = len(filings)
    totals = {design: {"input": 0, "output": 0, **{m: 0.0 for m in models}} for design in ("whole_filing", "keyword_filtered", "hybrid")}
    for filing in filings.values():
        whole, kept, mixed = (filing["economics"][d] for d in ("whole_filing", "keyword_filtered", "hybrid"))
        batched = -(-mixed["passages"] // hybrid.BATCH_SIZE)
        designs = {"whole_filing": (whole["requests"], whole["passage_tokens"], output_per_request, fixed),
                   "keyword_filtered": (kept["passages"], kept["passage_tokens"], output_per_passage, fixed),
                   "hybrid": (batched, mixed["passage_tokens"], output_per_passage * mixed["passages"] // max(batched, 1),
                              hybrid.fixed_tokens())}
        for design, (requests, passage_tokens, output, overhead) in designs.items():
            if not requests:
                continue
            each = Tokens(input=passage_tokens // requests + overhead, output=output)
            totals[design]["input"] += each.input * requests
            totals[design]["output"] += output * requests
            for m in models:
                totals[design][m] += (cost_usd(PROFILES[m], each) or 0.0) * requests
    links = sum(len(f["links"]) for f in filings.values())
    out: dict[str, Any] = {"filings": n, "rules_seconds_per_filing": round(sum(f["economics"]["rule_seconds"] for f in filings.values()) / n, 3),
                           "parse_and_rules_seconds_per_filing": round(sum(f["economics"]["total_seconds"] for f in filings.values()) / n, 2),
                           "rule_candidates_per_filing": round(links / n, 1)}
    out["hybrid_routed_passages_per_filing"] = round(sum(f["economics"]["hybrid"]["passages"] for f in filings.values()) / n, 1)
    for design, t in totals.items():
        out[design] = {"input_tokens_per_filing": t["input"] // n, "output_tokens_per_filing": t["output"] // n,
                       **{f"usd_per_filing_{m}": round(t[m] / n, 4) for m in models},
                       **{f"usd_per_4000_filings_{m}": round(t[m] / n * 4000) for m in models}}
    return out


def _identity() -> dict[str, str]:
    """What a filing's result depends on beside its bytes: the rules that extract, the index and passage ruleset its
    `narrative_id`s are ids of, and the shape of the result."""
    return {"rules_sha256": rules_sha256(), "index": INDEX, "passages": RULESET, "result": RESULT_SHAPE}


def _resume(partial: Path) -> dict[str, Any]:
    """Filings finished by an earlier run, from its partial file. Results from other rules, or with passage ids of another
    index, are refused, never mixed in."""
    if not partial.exists():
        return {}
    header, *lines = partial.read_text(encoding="utf-8").splitlines()
    if json.loads(header) != _identity():
        raise SystemExit(f"{partial} was written by other rules or on another index; delete it to start again")
    done = {}
    for line in lines:
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            break           # a line cut short by the crash; its filing is run again
        done[record["slot"]] = record["result"]
    return done


# A filing normally takes about a second. One that runs for minutes means a pattern is stuck, so it is skipped, reported and
# left out of the partial file, so the rest carry on and a rerun tries it again.
FILING_SECONDS = 300


class FilingTimeout(Exception):
    pass


def _alarm(signum: int, frame: Any) -> None:
    raise FilingTimeout


def run(root: Path, manifest_name: str, links_name: str, process: Any = filing_links,
        limit: int = FILING_SECONDS) -> dict[str, Any]:
    """Every pinned filing's links, saved one filing at a time to `<links>.partial.jsonl`, so a crash loses at most the
    filing in hand and a rerun carries on. The links file is written, and the partial file removed, only when all are done."""
    manifest = json.loads((root / manifest_name).read_text(encoding="utf-8"))
    # Both holdouts: the first one's businesses and the prototype registrants kept for the fresh one.
    held = holdout_businesses() | fresh_businesses()
    partial = root / f"{links_name}.partial.jsonl"
    # Each filing records what extracted it, for the graph loader, and the index its passage ids are of. Resumed filings
    # were made by the same: `_resume` refuses a partial file written by others.
    extraction = {"extractor": "rules", **_identity()}
    filings = _resume(partial)
    for result in filings.values():
        result.setdefault("extraction", dict(extraction))
    timed_out: list[str] = []
    if filings:
        print(f"Resuming: {len(filings)} filing(s) already done in {partial}", flush=True)
    else:
        partial.write_text(json.dumps(_identity()) + "\n", encoding="utf-8")
    with partial.open("a", encoding="utf-8") as saved:
        for slot, entry in sorted(manifest["slots"].items()):
            if entry.get("status") != "ok" or slot in filings:
                continue
            started = time.perf_counter()
            previous = signal.signal(signal.SIGALRM, _alarm)
            signal.alarm(limit)
            try:
                result = process(root, entry)
            except FilingTimeout:
                timed_out.append(slot)
                print(f"{slot:24} TIMEOUT after {limit}s: skipped; a rerun tries it again", flush=True)
                continue
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, previous)
            result["economics"]["total_seconds"] = round(time.perf_counter() - started, 2)
            result["holdout"] = business(entry["anchor"]) in held
            result["extraction"] = dict(extraction)
            filings[slot] = result
            saved.write(json.dumps({"slot": slot, "result": result}) + "\n")
            saved.flush()
            counts = Counter(l["source"] for l in result["links"])
            print(f"{slot:24} text={counts['text']:3} table={counts['table']:2} xbrl={counts['xbrl']:2} ex21={counts['ex21']:3} "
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
