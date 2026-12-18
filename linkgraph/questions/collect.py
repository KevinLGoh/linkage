"""Evidence for a question about one filing: passages and displayed tables, each quoted, located and checked."""

from __future__ import annotations

import dataclasses
from typing import Any

from .. import checks, filing
from ..core.errors import LinkgraphError
from ..search import METHOD, query_terms, search
from . import quotes, routing

MAX_LIMIT = 20

EVIDENCE_NOTICE = ("A passage shows what the filer said, not that it is true. An answer drawn from this evidence should say that the "
                   "filing states it, and cite the passage.")
INDEXED = ("each passage's text, and for each HTML table its rows as read_table displays them, since a table passage carries no "
           "text of its own; every passage also matches on the headings above it")
NARRATIVE_CALCULATION_NOTE = "A narrative question is answered from passages, so no figure is worked out."
STRUCTURED_CALCULATION_NOTE = ("Figures worked out from XBRL facts are not produced yet: the project has not decided which of its two XBRL "
                               "readers owns fact identity (PLAN.md, condition 4), so no fact is read. The passages and tables below "
                               "show the figures as the filing displays them.")


def _table_lines(loaded: Any) -> tuple[dict[str, list[str]], int]:
    """The displayed lines of each table passage without text, built as `filing.verify_citations` builds them, and how many
    such tables could not be read into rows."""
    tables: dict[str, list[str]] = {}
    unread = 0
    for passage in loaded.result.blocks:
        if passage.kind != "table" or passage.text:
            continue
        view = filing._read_table_of(loaded, passage)
        if view is None:
            unread += 1
            continue
        tables[passage.narrative_id] = filing.table_lines(view)
    return tables, unread


def _quote(passage: Any, lines: list[str] | None, terms: tuple[str, ...], weights: dict[str, float]) -> tuple[quotes.Quote | None, str]:
    if lines is not None:
        return quotes.from_lines(lines, quotes.term_spans(lines, terms), weights), "table_row"
    return quotes.from_text(passage.text, quotes.term_spans([passage.text], terms)[0], weights), "text"


def _record(hit: Any, passage: Any, ruleset: str, quote: quotes.Quote, source: str) -> dict[str, Any]:
    return {"passage_id": passage.narrative_id, "ruleset": ruleset, "document": passage.document, "start": passage.start,
            "end": passage.end, "section": passage.section_key, "heading_path": list(passage.heading_path),
            "kind": passage.kind, "quote": quote.text, "quote_source": source, "matched_terms": list(quote.matched_terms),
            "score": hit.score, "rank": hit.rank}


def evidence(*, accession: str, question: str, ticker: str | None = None, cik: str | None = None, limit: int = 5) -> dict[str, Any]:
    """Passages and displayed tables of one filing that bear on `question`, best first, at most `limit` (1 to 20).

    The filing is read as `filing.load` reads it, the primary document and any EX-13, and searched with BM25. Each record names
    its passage by the loader's own `narrative_id` (`passage_id`) and `ruleset`, and locates it by `document`, `start` and
    `end`: where the whole passage, not the quote alone, sits in that document's text stream, which is the document's text
    in order as the pinned parser reads it. `quote` is taken verbatim from the passage, or for a table is one row or header line as `read_table` displays it.
    Every quote is run through the source check before it is returned; one that fails is dropped and named in `notes`.

    `route` is "structured" or "narrative", by the rule in `questions.routing`. It changes no evidence: a structured question gets
    the same passages and tables, with `calculation` None, because no XBRL fact is read.

    A question with words none of which is in the filing returns no evidence and a note saying so.

    Raises:
        LinkgraphError: `question` has no words, is too long, or `limit` is not a whole number from 1 to MAX_LIMIT; or the filing
            cannot be read.
    """
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise LinkgraphError(f"limit: {limit!r} must be a whole number from 1 to {MAX_LIMIT}")
    terms = query_terms(question)
    route, basis = routing.classify(question)
    entity, record, loaded = filing.load(accession, ticker, cik)
    header = filing._filing_header(entity, record, loaded)
    notes = list(header["notes"])
    tables, unread = _table_lines(loaded)
    if unread:
        notes.append(f"{unread} table passage{'s' if unread != 1 else ''} could not be read into rows, so "
                     f"{'they were' if unread != 1 else 'it was'} not searched")
    indexed = [dataclasses.replace(p, text="\n".join(tables[p.narrative_id])) if p.narrative_id in tables else p
               for p in loaded.result.blocks]
    found = search(indexed, question, limit=limit)
    # A phrase counts as a term of its own, and each term by its rarity in the filing, so a sentence that says "lead times"
    # is quoted before one with the words apart, and "the" or "did" barely counts.
    chosen, weights = (*terms, *found.phrases), dict(found.weights)
    candidates = []
    for hit in found.hits:
        passage = loaded.by_id[hit.passage.narrative_id]
        quote, source = _quote(passage, tables.get(passage.narrative_id), chosen, weights)
        if quote is None:
            notes.append(f"passage {passage.narrative_id} (rank {hit.rank}) has no line with a word or number to quote, so it is left out")
            continue
        candidates.append(_record(hit, passage, loaded.result.ruleset, quote, source))
    records = []
    verification_notice = checks.source.VERIFICATION_NOTICE
    if candidates:
        checked = checks.check_citations([{"narrative_id": r["passage_id"], "quote": r["quote"]} for r in candidates],
                                         passages=loaded.by_id, facts={}, tables=tables)
        for candidate, outcome in zip(candidates, checked["citations"]):
            verdict = {k: v for k, v in outcome.items() if k != "citation"}
            if verdict["verified"]:
                records.append({**candidate, "verification": verdict})
            else:
                notes.append(f"passage {candidate['passage_id']} (rank {candidate['rank']}) is left out: its quote did not verify "
                             f"({verdict['reason']})")
    dropped = len(found.hits) - len(records)
    if dropped:
        notes.append(f"{dropped} of {len(found.hits)} search hits left out of the evidence, each named above")
    if not found.hits:
        notes.append("no passage or table of this filing contains any of the question's words, so there is no evidence to return")
    return {**header, "notes": notes, "question": question, "route": route, "route_basis": basis,
            "search": {"method": METHOD, "terms": list(found.terms), "phrases": list(found.phrases), "quote_terms": list(chosen), "indexed": INDEXED,
                       "total_matches": found.total_matches, "limit": limit},
            "evidence": records, "dropped": dropped, "calculation": None,
            "calculation_note": STRUCTURED_CALCULATION_NOTE if route == routing.STRUCTURED else NARRATIVE_CALCULATION_NOTE,
            "evidence_notice": EVIDENCE_NOTICE, "verification_notice": verification_notice}
