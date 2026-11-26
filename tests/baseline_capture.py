"""What the output baseline records for one slot (a filing's directory of .htm documents), as plain JSON sections.

Every output comes from file bytes through linkgraph's own offline functions. linkgraph is imported on first use, so the
caller decides which copy runs. output_baseline drives this module, writes and compares its results."""

from __future__ import annotations

import dataclasses
import hashlib
import importlib
import json
import re
import socket
import sys
import time
import traceback
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterable, Mapping

DEFAULT_FORM = "10-K"

QUERIES = ("revenue", "supplier concentration", "customers accounted for", "risk factors", "long-term debt",
           "goodwill impairment", "segment information", "lease obligations", "share repurchase", "income taxes")
EDGE_QUERIES = ("10-K", 'risk "factors" OR NEAR(debt', "revenue\x00recognition", "", "%%")
SEARCH_LIMIT = 25
PROSE_CITATIONS = 10
TABLE_CITATIONS = 4
FACT_CITATIONS = 6
UNKNOWN_NARRATIVE_ID = "0" * 16
UNKNOWN_FACT_ID = "fact_v1:" + "0" * 64

_FORM_RE = re.compile(rb'<ix:nonNumeric\b[^>]*\bname="dei:DocumentType"[^>]*>(.*?)</ix:nonNumeric>', re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(rb"<[^>]+>")


# ---------------------------------------------------------------- environment

def refuse_network() -> None:
    def refused(*_: Any, **__: Any) -> Any:
        raise OSError("network access is disabled while the output baseline runs")

    socket.socket.connect = refused             # type: ignore[method-assign]
    socket.socket.connect_ex = refused          # type: ignore[method-assign]
    socket.create_connection = refused          # type: ignore[assignment]
    socket.getaddrinfo = refused                # type: ignore[assignment]


def linkgraph_modules() -> SimpleNamespace:
    """The modules used, imported on first use so that --package-root decides which copy of linkgraph runs."""
    names = {
        "package": "linkgraph",
        "blocks": "linkgraph.documents.blocks",
        "rules": "linkgraph.documents.blocks.rules",
        "tree": "linkgraph.documents.blocks.tree",
        "block_checks": "linkgraph.documents.blocks.invariants",
        "passage_checks": "linkgraph.documents.passages.invariants",
        "passages": "linkgraph.documents.passages",
        "narrative_loader": "linkgraph.documents.loader",
        "reader": "linkgraph.tables.reader",
        "parser": "linkgraph.tables.parser",
        "facts": "linkgraph.xbrl.facts",
        "checks": "linkgraph.checks",
        "search": "linkgraph.search",
        "refs": "linkgraph.core.refs",
        "errors": "linkgraph.core.errors",
        "delivery": "linkgraph.sources.sec.delivery",
        "filings": "linkgraph.sources.sec.filings",
    }
    return SimpleNamespace(**{key: importlib.import_module(name) for key, name in names.items()})


# ---------------------------------------------------------------- canonical JSON

def plain(value: Any) -> Any:
    """Plain JSON types only, so a fresh result equals the same result read back from a file."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else f"float:{value!r}"
    if isinstance(value, Decimal):
        return f"decimal:{value}"
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for key, item in value.items():
            name = key if isinstance(key, str) else json.dumps(plain(key), sort_keys=True)
            if name in out:
                raise TypeError(f"two keys render as {name!r}")
            out[name] = plain(item)
        return out
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted((plain(item) for item in value), key=lambda item: canonical(item))
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {field.name: plain(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, re.Pattern):
        return f"pattern:{value.pattern}"
    raise TypeError(f"no canonical form for {type(value).__name__}")


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def sha(value: Any) -> str:
    text = value if isinstance(value, str) else canonical(plain(value))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def columnar(records: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Records as one list of columns and one row of values each. A key a record lacks reads as <absent>."""
    records = [plain(record) for record in records]
    columns = sorted({key for record in records for key in record})
    return {"columns": columns, "rows": [[record.get(c, "<absent>") for c in columns] for record in records]}


# ---------------------------------------------------------------- corpus

@dataclasses.dataclass(frozen=True)
class Slot:
    name: str
    documents: tuple[tuple[Path, str], ...]     # (path, role), primary first
    form: str
    cik: str
    accession: str
    base_url: str

    def url(self, name: str) -> str:
        return f"{self.base_url}/{name}"


def _synthetic_filing(slot: str) -> tuple[str, str]:
    """A CIK and accession from the slot name alone, so a subset of slots gets the identifiers a full run gives."""
    digits = str(int(hashlib.sha256(slot.encode("utf-8")).hexdigest(), 16))
    return digits[:10], f"{digits[10:20]}-{digits[20:22]}-{digits[22:28]}"


def _form_of(raw: bytes) -> str:
    match = _FORM_RE.search(raw)
    form = _TAG_RE.sub(b"", match.group(1)).decode("utf-8", "replace").strip() if match else ""
    return form or DEFAULT_FORM


def discover(corpus: Path, wanted: list[str] | None, primary_pattern: str) -> list[Slot]:
    if not corpus.is_dir():
        raise SystemExit(f"--corpus {corpus}: not a directory")
    found: dict[str, list[Path]] = {}
    for path in sorted(corpus.glob("*/*.htm")):
        found.setdefault(path.parent.name, []).append(path)
    if wanted:
        missing = [name for name in wanted if name not in found]
        if missing:
            raise SystemExit(f"--slots: not in the corpus: {', '.join(missing)}")
        found = {name: found[name] for name in wanted}
    pattern = re.compile(primary_pattern, re.IGNORECASE)
    slots = []
    for name in sorted(found):
        paths = found[name]
        if len(paths) == 1:
            primary = paths[0]
        else:
            matching = [p for p in paths if pattern.search(p.name)]
            if len(matching) != 1:
                raise SystemExit(f"slot {name}: {len(matching)} of its documents match --primary-pattern {primary_pattern!r}; "
                                 "exactly one must, to be the primary document")
            primary = matching[0]
        documents = ((primary, "primary_html"), *((p, "exhibit") for p in paths if p != primary))
        cik, accession = _synthetic_filing(name)
        base_url = linkgraph_modules().filings.filing_base_url(cik, accession)
        slots.append(Slot(name, documents, _form_of(primary.read_bytes()), cik, accession, base_url))
    if not slots:
        raise SystemExit(f"--corpus {corpus}: no */*.htm documents")
    return slots


# ---------------------------------------------------------------- observation

def _failure(lg: SimpleNamespace, call: Any) -> Any:
    """The result of `call`, or the package's own refusal recorded as data. Anything else fails the run."""
    try:
        return call()
    except lg.errors.LinkgraphError as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


class _CapturedTables:
    """Records what extract_tables returns while read_table runs, so cell facts come from the pieces it parses."""

    def __init__(self, lg: SimpleNamespace) -> None:
        self.original = lg.parser.extract_tables
        self.bound = [(module, name) for module in (lg.parser, lg.reader)
                      for name, value in vars(module).items() if value is self.original]
        self.calls: list[list[Any]] = []

    def _recording(self, *args: Any, **kwargs: Any) -> Any:
        tables = self.original(*args, **kwargs)
        self.calls.append(list(tables))
        return tables

    def __enter__(self) -> "_CapturedTables":
        for module, name in self.bound:
            setattr(module, name, self._recording)
        return self

    def __exit__(self, *_: Any) -> None:
        for module, name in self.bound:
            setattr(module, name, self.original)


def _table_record(table: Any) -> dict[str, Any]:
    """What reader.py reads of a parsed table, and its cell facts. Cell facts first: extract_tables has already run
    them once, so every other field is read from the state the reader also sees."""
    facts = table.cell_facts()
    missing = "<absent>"
    return {
        "table_id": table.table_id,
        "title": table.title,
        "header_rows": table.header_rows,
        "column_labels": table.column_labels,
        "scales": table.scales,
        "scale_source": table.scale_source,
        "table_currency": table.table_currency,
        "warnings": table.warnings,
        "scale_exceptions": getattr(table, "scale_exceptions", missing),
        "per_share_excepted": getattr(table, "per_share_excepted", missing),
        "label_blocks": table.label_blocks(),
        "grid": [len(table.matrix), len(table.matrix[0]) if table.matrix else 0],
        "matrix_sha256": sha(table.matrix),
        "preceding_text_sha256": sha(table.preceding_text),
        "cell_facts": columnar(facts),
    }


def _citation_rows(lg: SimpleNamespace, view: Any) -> list[str]:
    """A table's rows as verify_citations hands them to check_citations."""
    return [*view.header_lines, lg.reader.row_text(view.column_labels), *(lg.reader.row_text(row) for row in view.rows)]


def _view_record(lg: SimpleNamespace, view: Any) -> Any:
    if view is None:
        return None
    return {"view": plain(view), "mid_table_headings": plain(lg.reader.mid_table_headings(view.rows)),
            "citation_rows": _citation_rows(lg, view)}


def _tables(lg: SimpleNamespace, slot: Slot, name: str, raw: bytes, content: bytes, encoding: str) -> tuple[dict[str, Any], dict]:
    intervals = lg.reader.table_intervals(content)
    readings = []
    for start, end in intervals:
        with _CapturedTables(lg) as captured:
            view = lg.reader.read_table(content, start, end, encoding)
        if view is not None and not captured.calls:
            raise RuntimeError(f"{slot.name}/{name}: read_table returned a table but no extract_tables call was seen")
        readings.append({"span": [start, end], **(_view_record(lg, view) or {"view": None}),
                         "parsed": [[_table_record(t) for t in tables] for tables in captured.calls]})
    html = content.decode(encoding, errors="replace")
    whole = lg.parser.extract_tables(html, None, min_numeric_cells=0)
    source = {"source_document": name, "source_url": slot.url(name), "source_sha256": hashlib.sha256(raw).hexdigest()}
    selected = lg.parser.extract_tables(html, source)
    out = {
        "intervals": plain(intervals),
        "read_table": readings,
        "document_tables": [_table_record(t) for t in whole],
        "document_tables_selected": [{"table_id": t.table_id, "cells": len(facts), "cell_facts_sha256": sha(columnar(facts))}
                                     for t in selected for facts in [t.cell_facts()]],
    }
    return out, {"intervals": intervals}


def _facts(lg: SimpleNamespace, slot: Slot, name: str, raw: bytes) -> tuple[dict[str, Any], dict[str, Any]]:
    """The facts as filing_facts_with_source reads a primary Inline XBRL document, keyed as xbrl/loader keys them."""
    text = raw.decode("utf-8", errors="replace")
    meta = {"cik": slot.cik, "accession": slot.accession, "company_name": "", "ticker": "", "form": slot.form,
            "filing_date": "", "report_date": "", "source_document": name, "source_url": slot.url(name),
            "source_sha256": hashlib.sha256(raw).hexdigest()}
    route = "inline_xbrl"
    try:
        rows = lg.facts.parse_inline_xbrl(text, meta)
    except lg.errors.LinkgraphError as inline_error:
        route = "xbrl_instance"
        try:
            rows = lg.facts.parse_xbrl_instance(text, meta)
        except lg.errors.LinkgraphError as instance_error:
            return ({"route": "none", "errors": [f"{type(e).__name__}: {e}" for e in (inline_error, instance_error)]}, {})
    content_sha256 = lg.delivery.content_sha256(raw)
    by_id = {lg.checks.fact_id(content_sha256, row): row for row in rows}
    records = [{**row, "fact_id": lg.checks.fact_id(content_sha256, row)} for row in rows]
    return {"route": route, "count": len(rows), "distinct_fact_ids": len(by_id), "rows": columnar(records)}, by_id


def _search(lg: SimpleNamespace, passages: tuple[Any, ...]) -> dict[str, Any]:
    def result(query: str, **options: Any) -> Any:
        def run() -> Any:
            found = lg.search.search(passages, query, limit=SEARCH_LIMIT, **options)
            return {"method": found.method, "terms": list(found.terms), "total_matches": found.total_matches,
                    "hits": [[hit.rank, hit.score, hit.passage.narrative_id] for hit in found.hits]}
        return _failure(lg, run)

    out = {f"query:{q}": result(q) for q in QUERIES + EDGE_QUERIES}
    sections = sorted({p.section_key for p in passages})
    if sections:
        out[f"query:revenue|section:{sections[len(sections) // 2]}"] = result("revenue", section=sections[len(sections) // 2])
    out["query:risk factors|no_heading_context"] = result("risk factors", settings=lg.search.Settings(heading_context=False))
    out["query:risk factors|heading_passages"] = result("risk factors", settings=lg.search.Settings(heading_passages=True))
    return out


def _spread(items: list[Any], count: int) -> list[Any]:
    if len(items) <= count:
        return list(items)
    return [items[i * len(items) // count] for i in range(count)]


def _number_in(text: str) -> str | None:
    numbers = re.findall(r"(?<![\w.,])\d[\d,]*\d(?:\.\d+)?(?![\w])", text)
    return numbers[-1] if numbers else None


def _citations(lg: SimpleNamespace, passages: tuple[Any, ...], tables: dict[str, list[str]],
               facts: dict[str, Mapping[str, Any]]) -> dict[str, Any]:
    """A fixed set of citations built from this run's own passages and facts, covering each outcome check_citations has."""
    citations: list[Any] = []
    prose = [p for p in passages if p.kind not in ("table", "heading") and len(p.text.split()) >= 12]
    for passage in _spread(prose, PROSE_CITATIONS):
        words = passage.text.split()
        citations.append({"narrative_id": passage.narrative_id, "quote": " ".join(words[1:10])})
        citations.append({"narrative_id": passage.narrative_id, "quote": " ".join(reversed(words[1:10]))})
        word = next((w for w in words if len(w) > 3 and w.isalpha()), None)
        if word is not None:
            citations.append({"narrative_id": passage.narrative_id, "quote": word[1:]})
    headings = [p for p in passages if p.kind == "heading" and p.text]
    if headings:
        citations.append({"narrative_id": headings[0].narrative_id, "quote": headings[0].text})
    table_passages = [p for p in passages if p.kind == "table"]
    for passage in _spread([p for p in table_passages if p.narrative_id in tables], TABLE_CITATIONS):
        rows = tables[passage.narrative_id]
        row = next((r for r in rows if _number_in(r)), rows[-1] if rows else "")
        number = _number_in(row)
        citations.append({"narrative_id": passage.narrative_id, "quote": row})
        if number:
            citations.append({"narrative_id": passage.narrative_id, "quote": number})
            citations.append({"narrative_id": passage.narrative_id, "quote": number[1:]})
        citations.append({"narrative_id": passage.narrative_id, "quote": "no such words appear in this table"})
    unread = [p for p in table_passages if p.narrative_id not in tables]
    if unread:
        citations.append({"narrative_id": unread[0].narrative_id, "quote": "anything"})
    numeric = [(i, row) for i, row in facts.items() if isinstance(row.get("normalized_value"), Decimal)]
    for fact_id, row in _spread(numeric, FACT_CITATIONS):
        citations.append({"fact_id": fact_id, "value": str(row["normalized_value"])})
        citations.append({"fact_id": fact_id, "value": str(row["normalized_value"] + 1)})
    if numeric:
        citations.append({"fact_id": numeric[0][0], "value": "not a number"})
    text_fact = next((i for i, row in facts.items() if row.get("normalized_value") in ("", None)), None)
    if text_fact is not None:
        citations.append({"fact_id": text_fact, "value": "1"})
    citations += [
        {"fact_id": UNKNOWN_FACT_ID, "value": "1"},
        {"narrative_id": UNKNOWN_NARRATIVE_ID, "quote": "revenue"},
        {"narrative_id": UNKNOWN_NARRATIVE_ID, "fact_id": UNKNOWN_FACT_ID},
        {"quote": "neither key"},
        "not a mapping",
    ]
    if prose:
        citations.append({"narrative_id": prose[0].narrative_id, "quote": "--"})
    by_id = {p.narrative_id: p for p in passages}
    check = lg.checks.check_citations
    return {
        "checked": _failure(lg, lambda: check(citations, passages=by_id, facts=facts, tables=tables)),
        "empty": _failure(lg, lambda: check([], passages=by_id, facts=facts, tables=tables)),
        "over_limit": _failure(lg, lambda: check([citations[0]] * 101, passages=by_id, facts=facts, tables=tables)),
        # verify_citations leaves a table out of `tables` when read_table finds no rows in it.
        "table_unread": _failure(lg, lambda: check([{"narrative_id": p.narrative_id, "quote": "anything"} for p in table_passages[:1]]
                                                   or [{"narrative_id": UNKNOWN_NARRATIVE_ID, "quote": "anything"}],
                                                   passages=by_id, facts=facts, tables={})),
    }


def observe(slot: Slot) -> dict[str, Any]:
    """Every recorded output of one slot, as sections of plain JSON."""
    lg = linkgraph_modules()
    filing_id = lg.refs.FilingId(slot.cik, slot.accession)
    sections: dict[str, Any] = {}
    documents, contents, facts_by_id, intervals = [], {}, {}, {}
    for path, role in slot.documents:
        name, raw = path.name, path.read_bytes()
        document = lg.blocks.extract(lg.refs.Document.of(slot.url(name), name, raw, filing_id), role=role)
        documents.append(document)
        content, removed = lg.delivery.without_delivery_script(raw)
        contents[name] = (content, document.encoding)
        benchmark_blocks = lg.rules.blocks_from_tree(lg.tree.build_tree(raw))
        sections[f"blocks:{name}"] = plain({
            "role": role, "bytes": len(raw), "raw_sha256": hashlib.sha256(raw).hexdigest(),
            "content_sha256": document.content_sha256, "delivery_script_removed": removed,
            "digest": document.digest, "benchmark_digest": lg.rules.digest(benchmark_blocks),
            "benchmark_blocks": len(benchmark_blocks),
            "problems": lg.block_checks.all_problems(document, raw),
            "document": document.to_mapping(),
        })
        facts_record, by_id = _facts(lg, slot, name, raw)
        sections[f"facts:{name}"] = plain(facts_record)
        facts_by_id.update(by_id)
        tables_record, extra = _tables(lg, slot, name, raw, content, document.encoding)
        sections[f"tables:{name}"] = plain(tables_record)
        intervals[name] = extra["intervals"]

    result = lg.passages.extract_narrative(documents, form=slot.form)
    sections["passages"] = plain({
        "digest": result.digest, "status": result.status, "ruleset": result.ruleset, "form": result.form,
        "narrative_ids": [p.narrative_id for p in result.blocks],
        "section_gaps": lg.narrative_loader.section_gaps(result),
        "problems": lg.passage_checks.all_problems(result, documents),
        "narrative": result.to_mapping(),
    })

    table_views: dict[str, list[str]] = {}
    table_passages = []
    for passage in (p for p in result.blocks if p.kind == "table"):
        content, encoding = contents[passage.document]
        view = lg.reader.read_table(content, passage.start, passage.end, encoding)
        if view is not None:
            table_views[passage.narrative_id] = _citation_rows(lg, view)
        table_passages.append({"narrative_id": passage.narrative_id, "document": passage.document, "span": [passage.start, passage.end],
                               "enclosing": lg.reader.enclosing(intervals[passage.document], passage.start, passage.end),
                               "view_sha256": None if view is None else sha(_view_record(lg, view))})
    sections["table_passages"] = plain(table_passages)
    sections["search"] = plain(_search(lg, result.blocks))
    sections["citations"] = plain(_citations(lg, result.blocks, table_views, facts_by_id))
    sections["filing"] = plain({"form": slot.form, "documents": [[p.name, role] for p, role in slot.documents],
                                "cik": slot.cik, "accession": slot.accession})
    return {"digests": {key: sha(value) for key, value in sections.items()}, "sections": sections, "counts": _counts(sections)}


def _counts(sections: Mapping[str, Any]) -> dict[str, int]:
    counts = dict.fromkeys(("documents", "blocks", "table_intervals", "table_views", "reader_cells", "document_tables",
                            "document_cells", "facts", "passages", "table_passages", "queries", "citations",
                            "recorded_errors"), 0)
    for key, value in sections.items():
        kind = key.split(":", 1)[0]
        if kind == "blocks":
            counts["documents"] += 1
            counts["blocks"] += len(value["document"]["blocks"])
        elif kind == "facts":
            counts["facts"] += value.get("count", 0)
        elif kind == "tables":
            counts["table_intervals"] += len(value["intervals"])
            counts["table_views"] += sum(1 for r in value["read_table"] if r["view"] is not None)
            counts["reader_cells"] += sum(len(t["cell_facts"]["rows"]) for r in value["read_table"] for call in r["parsed"] for t in call)
            counts["document_tables"] += len(value["document_tables"])
            counts["document_cells"] += sum(len(t["cell_facts"]["rows"]) for t in value["document_tables"])
    counts["passages"] = len(sections["passages"]["narrative_ids"])
    counts["table_passages"] = len(sections["table_passages"])
    counts["queries"] = len(sections["search"])
    checked = sections["citations"]["checked"]
    counts["citations"] = checked.get("total", 0) if isinstance(checked, dict) else 0
    counts["recorded_errors"] = canonical(sections).count('"error":')
    return counts


def observe_safely(slot: Slot) -> tuple[str, Any, float]:
    started = time.perf_counter()
    try:
        return slot.name, observe(slot), time.perf_counter() - started
    except BaseException:
        return slot.name, {"failure": traceback.format_exc()}, time.perf_counter() - started


def worker_start(path: list[str]) -> None:
    sys.path[:] = path
    refuse_network()

