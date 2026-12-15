"""Ask one question of a company's own latest filing and of the latest filing of each linked company that files, as known at
a cutoff, so what the company says sits beside what its customers, suppliers, rivals and partners say.

    python -m linkgraph.questions.neighbours --db GRAPH --company nvidia --question "inventory and lead times"
        [--cutoff YYYY-MM-DD] [--statuses active stale] [--types supplies_to competes_with partners_with] [--limit 3]
        [--jobs 4] [--include-former] [--submissions DIR] [--out FILE.json] [--semantic [MODEL] | --no-semantic]

The links are the graph's at the cutoff, with the stored semantic check applied as in the viewer, and a filing counts only
if it was available by the cutoff, so nothing is read that was not yet public. Each filing is read by `evidence`, which
fetches it from SEC EDGAR through the HTTP cache and returns only quotes that pass the source check. A filing that cannot
be read is reported with its error and does not stop the others. Ownership links are left out: a subsidiary files nothing
of its own here.

A linked company that had stopped filing by the cutoff is named but not asked, since its last 10-K says nothing about the
cutoff's present. It counts as stopped when its saved SEC submission history shows a Form 15 after that 10-K and by the
cutoff; with no history saved, when its latest 10-K is older than the graph's stale window. `--include-former` asks them
too."""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from ..annotation.relations_sheet import business
from ..annotation.successions import SUBMISSIONS, is_deregistration
from ..store import Store
from ..store.export import Edge, add_semantic_options, chosen_semantic, edges, parse_cutoff
from ..store.temporal import STALE_AFTER
from .collect import EVIDENCE_NOTICE, MAX_LIMIT, evidence

ANNOTATION = Path(__file__).resolve().parent.parent / "annotation"
DEFAULT_MANIFESTS = (ANNOTATION / "semis_manifest.json", ANNOTATION / "semis_all_manifest.json")
TYPES = ("supplies_to", "competes_with", "partners_with")
DEFAULT_JOBS = 4
REPEAT_SPARE = 3


@dataclass(frozen=True)
class FilingRef:
    """A 10-K as the fetch manifests name it, with the time the graph says it became public."""
    slot: str
    node: str
    company: str
    cik: str
    accession: str
    available_at: str
    url: str | None = None


@dataclass(frozen=True)
class Former:
    """Why a linked company counts as no longer filing at the cutoff, and since when, where that is known."""
    since: str | None
    basis: str


@dataclass
class Answer:
    """What one filing says, or why it could not be read."""
    node: str
    side: str                        # "own" for the company's filing, "neighbour" for a linked company's
    relations: list[str]
    filing: FilingRef | None
    evidence: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    error: str | None = None
    former: Former | None = None


def node_of(company: str) -> str:
    """Accepts a node id or a bare business key: `business:nvidia` or `nvidia`."""
    return company if ":" in company else f"business:{company}"


def relations_of(links: Iterable[Edge], company: str, types: Sequence[str], statuses: Sequence[str] | None) -> dict[str, list[str]]:
    """Each linked company and what it is to `company`, from either end's filing: customer, supplier, competitor or partner."""
    out: dict[str, set[str]] = {}
    for link in links:
        if link.type not in types or (statuses is not None and link.status not in statuses) or company not in (link.source, link.target):
            continue
        other = link.target if link.source == company else link.source
        if other == company:
            continue
        relation = {"competes_with": "competitor", "partners_with": "partner"}.get(link.type) \
            or ("customer" if link.source == company else "supplier")
        out.setdefault(other, set()).add(relation)
    return {node: sorted(found) for node, found in sorted(out.items())}


def latest_filings(slots: Mapping[str, Mapping[str, Any]], available: Mapping[str, str], cutoff: datetime) -> dict[str, FilingRef]:
    """Each business's latest 10-K that was available by the cutoff. A slot the graph holds no availability for is skipped,
    since without it there is no telling whether it was public yet."""
    out: dict[str, FilingRef] = {}
    for slot, entry in slots.items():
        when = available.get(slot)
        if not when or not entry.get("accession") or not entry.get("anchor") or parse_cutoff(when) > cutoff:
            continue
        node = f"business:{business(entry['anchor'])}"
        documents = entry.get("documents") or []
        primary = next((d for d in documents if str(d.get("type", "")).startswith("10-K")), documents[0] if documents else {})
        ref = FilingRef(slot, node, entry.get("company") or node, str(entry.get("cik") or "").zfill(10), entry["accession"], when,
                        primary.get("url"))
        if node not in out or (out[node].available_at, out[node].slot) < (ref.available_at, ref.slot):
            out[node] = ref
    return out


def manifest_slots(paths: Iterable[Path]) -> dict[str, dict[str, Any]]:
    """Every fetch manifest's slots; a slot in a later manifest replaces the same slot in an earlier one."""
    out: dict[str, dict[str, Any]] = {}
    for path in paths:
        if path.exists():
            out.update(json.loads(path.read_text(encoding="utf-8")).get("slots", {}))
    return out


def deregistrations(histories: Iterable[Mapping[str, Any]]) -> dict[str, list[tuple[str, str]]]:
    """Each saved registrant's Form 15 filings, as (date, form) by ten-digit CIK, oldest first. A registrant with a saved
    history but none of these is a key with an empty list, so "never deregistered" differs from "not known"."""
    out: dict[str, list[tuple[str, str]]] = {}
    for history in histories:
        recent = (history.get("filings") or {}).get("recent") or {}
        out[str(history["cik"]).zfill(10)] = sorted((on, form) for form, on in zip(recent.get("form", []), recent.get("filingDate", []))
                                                   if is_deregistration(form))
    return out


def read_histories(folder: Path) -> list[dict[str, Any]]:
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.glob("CIK*.json"))] if folder.is_dir() else []


def former_status(filing: FilingRef, deregistered: Mapping[str, list[tuple[str, str]]], cutoff: datetime) -> Former | None:
    """Whether the filer had stopped filing by the cutoff: a Form 15 after this 10-K and by the cutoff, or, where no history
    is saved, a 10-K older than the stale window."""
    last, until = filing.available_at[:10], cutoff.date().isoformat()
    if filing.cik in deregistered:
        stopped = [(on, form) for on, form in deregistered[filing.cik] if last <= on <= until]
        return Former(stopped[0][0], f"Form {stopped[0][1]} filed {stopped[0][0]}") if stopped else None
    if cutoff - parse_cutoff(filing.available_at) > STALE_AFTER:
        return Former(None, f"no 10-K in the {STALE_AFTER.days} days before the cutoff, and no SEC history is saved to say why")
    return None


Ask = Callable[..., dict[str, Any]]


def _answer(ask: Ask, question: str, limit: int, node: str, side: str, relations: list[str], filing: FilingRef | None,
            former: Former | None = None, skip: bool = False) -> Answer:
    if filing is None:
        return Answer(node, side, relations, None, error="no filing of this company was available by the cutoff")
    if skip:
        return Answer(node, side, relations, filing, former=former)
    try:
        # A filing often repeats a sentence in several sections, so ask for a few more and keep each quote once.
        found = ask(accession=filing.accession, cik=filing.cik, question=question, limit=min(MAX_LIMIT, limit + REPEAT_SPARE))
    except Exception as failure:  # one unreadable filing must not stop the rest; it is reported, never dropped
        return Answer(node, side, relations, filing, error=f"{type(failure).__name__}: {failure}")
    kept, seen, repeats = [], set(), 0
    for record in found.get("evidence", []):
        text = " ".join(str(record.get("quote", "")).split())
        if text in seen:
            repeats += 1
        elif len(kept) < limit:
            seen.add(text)
            kept.append(record)
    notes = list(found.get("notes", []))
    if repeats:
        notes.append(f"{repeats} passage{'s' if repeats != 1 else ''} left out because {'they repeat' if repeats != 1 else 'it repeats'} a quote already given")
    return Answer(node, side, relations, filing, kept, notes, former=former)


def ask_around(company: str, related: Mapping[str, list[str]], filings: Mapping[str, FilingRef], question: str, *,
               limit: int = 3, jobs: int = DEFAULT_JOBS, ask: Ask | None = None,
               former: Mapping[str, Former] | None = None, include_former: bool = False) -> tuple[list[Answer], list[str]]:
    """The company's own answer first, then one per linked company with a filing, in name order; and the linked companies
    without a filing in the graph, which are only named. A linked company in `former` is named with why it stopped filing,
    and asked only with `include_former`. Filings are read in up to `jobs` threads, since reading waits on the network."""
    former = former or {}
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be from 1 to {MAX_LIMIT}")
    reader = ask or evidence  # looked up per call, so a test can stand in for the network
    filers = [node for node in related if node in filings]
    tasks = [(company, "own", [], filings.get(company), None, False),
             *((node, "neighbour", related[node], filings[node], former.get(node), node in former and not include_former) for node in filers)]
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        answers = list(pool.map(lambda task: _answer(reader, question, limit, *task), tasks))
    return answers, [node for node in related if node not in filings]


def report(company: str, question: str, cutoff: datetime, answers: Sequence[Answer], unfiled: Sequence[str]) -> dict[str, Any]:
    def filing(ref: FilingRef | None) -> dict[str, Any] | None:
        # A filing older than the graph's stale window may describe a company that has since been bought or stopped filing.
        return {**asdict(ref), "older_than_stale_window": cutoff - parse_cutoff(ref.available_at) > STALE_AFTER} if ref else None

    return {"company": company, "question": question, "cutoff": cutoff.isoformat(),
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "stale_after_days": STALE_AFTER.days,
            "answers": [{**asdict(answer), "filing": filing(answer.filing)} for answer in answers],
            "linked_without_filings": list(unfiled), "evidence_notice": EVIDENCE_NOTICE}


def summary(result: Mapping[str, Any]) -> str:
    """A short plain-text reading of the report: each filing, its date and its best quotes."""
    lines = [f"{result['question']!r} for {result['company']}, as known at {result['cutoff'][:10]}", ""]
    for answer in result["answers"]:
        filing = answer["filing"]
        who = filing["company"] if filing else answer["node"]
        role = "own filing" if answer["side"] == "own" else ", ".join(answer["relations"])
        lines.append(f"{who} ({role})" + (f", 10-K available {filing['available_at'][:10]}" if filing else "")
                     + (f", older than {result['stale_after_days']} days" if filing and filing["older_than_stale_window"] else ""))
        if answer["former"] and not answer["evidence"] and not answer["error"]:
            lines.append(f"  stopped filing ({answer['former']['basis']}), so not asked; pass --include-former to ask it")
        elif answer["error"]:
            lines.append(f"  not read: {answer['error']}")
        elif not answer["evidence"]:
            lines.append("  no passage bears on the question")
        for record in answer["evidence"]:
            lines.append(f"  - {' '.join(record['quote'].split())[:240]}")
        lines.append("")
    if result["linked_without_filings"]:
        lines.append(f"{len(result['linked_without_filings'])} linked companies have no filings in the graph, so they were not asked.")
    lines.append(result["evidence_notice"])
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--db", type=Path, required=True, help="the graph to read links from")
    parser.add_argument("--company", required=True, help="a node id such as business:nvidia, or its key, nvidia")
    parser.add_argument("--question", required=True)
    parser.add_argument("--cutoff", help="what was public by this date or time (default: now)")
    parser.add_argument("--types", nargs="+", default=list(TYPES), choices=TYPES)
    parser.add_argument("--statuses", nargs="+", default=["active", "stale"],
                        help="link statuses to follow (default: active stale, the viewer's current links)")
    parser.add_argument("--limit", type=int, default=3, help=f"passages per filing, 1 to {MAX_LIMIT}")
    parser.add_argument("--jobs", type=int, default=DEFAULT_JOBS, help="filings read at once")
    parser.add_argument("--manifest", type=Path, nargs="*", default=list(DEFAULT_MANIFESTS))
    parser.add_argument("--submissions", type=Path, default=SUBMISSIONS,
                        help="saved SEC submission histories, read for Form 15 deregistrations")
    parser.add_argument("--include-former", action="store_true", help="also ask linked companies that had stopped filing")
    parser.add_argument("--out", type=Path, help="write the full report as JSON here")
    add_semantic_options(parser)
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= MAX_LIMIT:
        parser.error(f"--limit must be from 1 to {MAX_LIMIT}")
    cutoff = parse_cutoff(args.cutoff) if args.cutoff else datetime.now(timezone.utc)
    store = Store(str(args.db))
    semantic = chosen_semantic(store, args.semantic) if args.semantic is not None else None
    company = node_of(args.company)
    related = relations_of(edges(store, cutoff, include_prose=True, semantic=semantic), company, args.types, args.statuses)
    available = dict(store.db.execute("SELECT id, available_at FROM documents").fetchall())
    filings = latest_filings(manifest_slots(args.manifest), available, cutoff)
    if company not in filings and not related:
        print(f"{company} has no filing and no links in {args.db} by {cutoff.date()}", file=sys.stderr)
        return 1
    deregistered = deregistrations(read_histories(args.submissions))
    former = {node: found for node in related if node in filings
              if (found := former_status(filings[node], deregistered, cutoff)) is not None}
    answers, unfiled = ask_around(company, related, filings, args.question, limit=args.limit, jobs=args.jobs, former=former,
                                  include_former=args.include_former)
    result = report(company, args.question, cutoff, answers, unfiled)
    if args.out:
        args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(summary(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
