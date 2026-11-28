"""Join edgartools' section names to the local parser's blocks, and record where the two disagree.

A section edgartools names is located by evidence in the original bytes, in this order: the anchor its contents page links
to, found in the bytes; its opening text, found in the local blocks near that anchor; the opening text alone. The location
is always a local block and its byte span. edgartools' transformed HTML and its node positions are never used.

The result is an audit. It moves no passage to another section, and a passage stays eligible for extraction whatever is
suggested here. Every difference in where a section starts is recorded with its size, because the size at which a
difference matters is not yet decided.

section_join_v2 differs from v1 in two ways, both found by reading the rows of the 741 filings of the semiconductor
corpus. Where several tags carry the anchor, as when a filer gives the same id to several places, v1 took the first tag
and v2 takes the first whose neighbourhood opens with the section's text, so `anchor_tag` names the one used. And where
the opening text is found as near after the anchor as before it, as with the same sentence under each Part III item, v2
takes the block after it, since a section's text follows its anchor; v1 took the one before. The record also names the
installed versions of the dependencies of edgartools that requirements-structured.txt pins, and they enter its digest.

    python -m linkgraph.structured.sections --manifest linkgraph/annotation/semis_all_manifest.json --out joins.json
"""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import multiprocessing
import os
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass
from multiprocessing import connection
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from ..core.errors import LinkgraphError
from ..core.refs import Document
from ..documents import loader as _narrative
from ..documents.blocks.extractor import extract
from ..documents.blocks.models import UnstructuredDocument
from ..documents.blocks.rules import parse_blocks
from ..documents.blocks.tree import build_tree, decode
from ..documents.passages import RULESET as NARRATIVE_RULESET
from ..documents.passages.extractor import extract_narrative
from ..documents.passages.models import Section
from ..sources.sec import transport as _transport
from ..sources.sec.delivery import content_sha256, without_delivery_script
from . import edgartools as _edgartools
from .edgartools import SectionHints

MAPPER = "section_join_v2"      # a change to the matching below is a new mapper, since it changes rows for the same inputs
HEAD = 24                       # letters and digits of a section's opening text that must match a block's
NEAR = (-6, 16)                 # blocks before and after the anchor's block searched for that text
MINIMUM_OPENING = 8

# Names edgartools gives a section in place of its item number.
_FRIENDLY = {"business": "1", "risk_factors": "1A", "mda": "7", "financial_statements": "8", "properties": "2",
             "legal_proceedings": "3", "market_risk": "7A", "controls_procedures": "9A"}

# Mapping methods that never occurred on the 51 filings the mapper was first run on. On the 741 filings of the
# semiconductor corpus they mapped 47 rows under v1, every one read by hand, so these are rare rather than unchecked.
UNTESTED = ("duplicate_anchor_only", "text_ambiguous", "unresolved")


def alnum(text: str) -> str:
    return "".join(c for c in text if c.isalnum())


def item_of(key: str, form: str) -> str | None:
    """The item a section name stands for, in one spelling for both parsers: "7", "1A", "II-1A" for a 10-Q, "5.02" for an
    8-K. None for a section that is no item, such as front_matter or signatures."""
    name = key.lower()
    undotted = re.fullmatch(r"item_(\d)(\d\d)", name)          # edgartools writes an 8-K's Item 5.02 as item_502
    if undotted:
        return f"{undotted.group(1)}.{undotted.group(2)}"
    match = re.search(r"item[_ ](\d{1,2}[a-c]?)(?:[_.](\d\d))?\b", name)
    part = re.search(r"part[_ ]([iv]+)", name)
    if match:
        item = match.group(1).upper() + (f".{match.group(2)}" if match.group(2) else "")
        return f"{part.group(1).upper()}-{item}" if (part and form.upper().startswith("10-Q")) else item
    return _FRIENDLY.get(name)


def anchor_offsets(content: bytes, anchor: str) -> list[int]:
    """Byte offsets of the tags that carry this id, or this name on an <a>, which is how edgartools resolves an anchor."""
    escaped = re.escape(anchor.encode())
    pattern = re.compile(rb"""\b(id|name)\s*=\s*(?:"%s"|'%s'|%s(?=[\s>/]))""" % (escaped, escaped, escaped), re.IGNORECASE)
    found: list[int] = []
    for match in pattern.finditer(content):
        start = content.rfind(b"<", 0, match.start())
        if start < 0 or b">" in content[start:match.start()]:
            continue            # the words sit in text, not in a tag
        if match.group(1).lower() == b"name" and not re.match(rb"<a[\s>]", content[start:start + 3], re.IGNORECASE):
            continue
        if start not in found:
            found.append(start)
    return found


def block_texts(content: bytes) -> list[str]:
    """Each block's text, with a data table's contents, which the stored block leaves empty. The blocks are parsed again
    for this: a section can open on a table, and the opening text must be matched against what is there."""
    blocks, _ = parse_blocks(build_tree(content))
    return [block.text or block.table_text for block in blocks]


@dataclass(frozen=True)
class SectionRow:
    """One section edgartools names, and the local block it was mapped to."""
    external_section: str
    item: str
    detection_method: str
    anchor_id: str | None
    anchor_matches: int | None          # tags in the original bytes that carry the anchor
    anchor_tag: int | None              # which of those tags was used, counted from 0 in byte order
    anchor_shared_by: int | None        # edgartools sections that gave this same anchor
    mapping_method: str
    block_id: str | None
    block_order: int | None
    byte_start: int | None
    byte_end: int | None
    anchor_to_block: int | None         # blocks from the anchor's block to the one the text confirmed
    local_section_there: str | None     # the local section that holds the mapped block
    local_section: str | None           # the local section for the same item
    local_method: str | None
    local_candidates: int               # local sections for the item; above 1, the nearest was taken, which favours agreement
    delta_blocks: int | None            # mapped block minus the local section's first block
    delta_bytes: int | None
    agreement: str                      # same_block, different_block, no_local_section or unresolved

    def to_mapping(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass(frozen=True)
class SectionJoin:
    mapper: str
    source: str                         # the structured branch's library
    source_version: str
    source_dependencies: Mapping[str, str | None]       # installed versions of the library's pinned dependencies
    form: str
    document: str
    content_sha256: str
    block_ruleset: str
    narrative_ruleset: str
    rows: tuple[SectionRow, ...]
    local_only: tuple[Mapping[str, Any], ...]       # items the local parser has and edgartools did not name
    warnings: tuple[Mapping[str, Any], ...]
    notes: tuple[str, ...]
    digest: str                         # over everything above, so a rerun on the same inputs gives the same digest

    def to_mapping(self) -> dict[str, Any]:
        return {**_content(self.mapper, self.source, self.source_version, self.source_dependencies, self.form, self.document,
                           self.content_sha256, self.block_ruleset, self.narrative_ruleset, self.rows, self.local_only,
                           self.warnings, self.notes),
                "digest": self.digest}


def _content(mapper, source, source_version, source_dependencies, form, document, content_hash, block_ruleset,
             narrative_ruleset, rows, local_only, warnings, notes) -> dict[str, Any]:
    return {"mapper": mapper, "source": source, "source_version": source_version,
            "source_dependencies": dict(source_dependencies), "form": form, "document": document,
            "content_sha256": content_hash, "block_ruleset": block_ruleset, "narrative_ruleset": narrative_ruleset,
            "rows": [row.to_mapping() for row in rows], "local_only": [dict(entry) for entry in local_only],
            "warnings": [dict(warning) for warning in warnings], "notes": list(notes)}


def _warnings(rows: Sequence[SectionRow], local_only: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    for row in rows:
        named = {"item": row.item, "external_section": row.external_section}
        if row.agreement == "unresolved":
            warnings.append({"code": "section_unresolved", **named,
                             "detail": "edgartools names this section, and neither its anchor nor its opening text was found in the local blocks"})
        elif row.agreement == "no_local_section":
            warnings.append({"code": "section_only_in_edgartools", **named, "block_id": row.block_id,
                             "local_section_there": row.local_section_there,
                             "detail": "the local parser has no section for this item; the mapped block stays in the local section named"})
        elif row.agreement == "different_block":
            warnings.append({"code": "section_start_differs", **named, "local_section": row.local_section,
                             "block_id": row.block_id, "delta_blocks": row.delta_blocks, "delta_bytes": row.delta_bytes,
                             "local_section_there": row.local_section_there,
                             "detail": "the two parsers start this item on different blocks; neither start is chosen"})
        if row.anchor_shared_by is not None and row.anchor_shared_by > 1:
            warnings.append({"code": "anchor_shared", **named, "anchor_id": row.anchor_id, "anchor_shared_by": row.anchor_shared_by,
                             "detail": "edgartools gave several sections this one anchor, so they cannot all start there"})
    for entry in local_only:
        warnings.append({"code": "section_only_local", "item": entry["item"], "local_section": entry["local_section"],
                         "detail": "the local parser has a section for this item and edgartools named none"})
    return warnings


def join(*, content: bytes, document: UnstructuredDocument, sections: Sequence[Section], texts: Sequence[str],
         hints: SectionHints) -> SectionJoin:
    """Map each item section in `hints` to a block of `document`.

    `content` is the document without SEC's delivery script, the bytes its spans point into. `sections` are the local
    sections of this document only, and `texts` is `block_texts(content)`.

    Raises:
        LinkgraphError: `texts` does not line up with the document's blocks.
    """
    blocks = document.blocks
    if len(texts) != len(blocks):
        raise LinkgraphError(f"{document.source.name}: {len(texts)} block texts for {len(blocks)} blocks, so they are not the same parse")
    form = hints.form
    squeezed = [alnum(text) for text in texts]
    ends = [block.span.end for block in blocks]

    def opening(index: int) -> str:
        return "".join(squeezed[index:index + 6])[:HEAD * 3]

    def confirm(head: str, around: int | None) -> list[int]:
        """Blocks whose text, run on into the next few, opens with the section's opening text."""
        if len(head) < MINIMUM_OPENING:
            return []
        candidates = range(len(blocks)) if around is None else range(max(0, around + NEAR[0]), min(len(blocks), around + NEAR[1]))
        return [i for i in candidates if squeezed[i] and opening(i).startswith(head[:HEAD])]

    def nearest(found: list[int], around: int) -> int:
        # Of two blocks as near, the one after the anchor, which a section's text follows.
        return min(found, key=lambda i: (abs(i - around), i < around))

    ordered = sorted(sections, key=lambda section: section.start_order)
    starts = [section.start_order for section in ordered]
    local: dict[str, list[Section]] = {}
    for section in ordered:
        item = item_of(section.key, form)
        if item:
            local.setdefault(item, []).append(section)

    def section_at(index: int) -> str:
        at = bisect.bisect_right(starts, index) - 1
        return ordered[at].key if at >= 0 else "front_matter"

    anchors_used: Counter[str] = Counter()
    seen: set[str] = set()
    drafts: list[dict[str, Any]] = []
    for hint in hints.hints:
        item = item_of(hint.name, form)
        if item is None:
            continue
        if item in seen and hint.detection_method != "toc":
            continue            # a second, weaker detection of an item already named
        seen.add(item)
        anchor_block = matches = tag = None
        tag_blocks: list[int] = []
        if hint.anchor_id:
            anchors_used[hint.anchor_id] += 1
            offsets = anchor_offsets(content, hint.anchor_id)
            matches = len(offsets)
            if blocks:
                tag_blocks = [min(bisect.bisect_right(ends, offset), len(blocks) - 1) for offset in offsets]
        final = None
        if tag_blocks:
            duplicate = "" if matches == 1 else "duplicate_"
            # The first tag the opening text confirms; with none, the first tag, as in v1.
            confirmed = ((i, confirm(hint.opening, block)) for i, block in enumerate(tag_blocks))
            tag, near = next(((i, found) for i, found in confirmed if found), (0, []))
            anchor_block = tag_blocks[tag]
            if near:
                final, method = nearest(near, anchor_block), f"{duplicate}anchor_text_confirmed"
            else:
                final, method = anchor_block, f"{duplicate}anchor_only"
        else:
            anywhere = confirm(hint.opening, None)
            if len(anywhere) == 1:
                final, method = anywhere[0], "text_unique"
            elif anywhere:
                final, method = anywhere[-1], "text_ambiguous"      # the last is past the contents page
            else:
                method = "unresolved"
        ours = local.get(item, [])
        best = min(ours, key=lambda section: abs(section.start_order - final)) if ours and final is not None else (ours[0] if ours else None)
        delta_blocks = delta_bytes = None
        if best is not None and final is not None:
            delta_blocks = final - best.start_order
            delta_bytes = blocks[final].span.start - blocks[best.start_order].span.start
        agreement = ("unresolved" if final is None else "no_local_section" if best is None
                     else "same_block" if delta_blocks == 0 else "different_block")
        drafts.append({"external_section": hint.name, "item": item, "detection_method": hint.detection_method,
                       "anchor_id": hint.anchor_id, "anchor_matches": matches, "anchor_tag": tag, "mapping_method": method,
                       "block_id": None if final is None else blocks[final].block_id, "block_order": final,
                       "byte_start": None if final is None else blocks[final].span.start,
                       "byte_end": None if final is None else blocks[final].span.end,
                       "anchor_to_block": None if final is None or anchor_block is None else final - anchor_block,
                       "local_section_there": None if final is None else section_at(final),
                       "local_section": None if best is None else best.key, "local_method": None if best is None else best.method,
                       "local_candidates": len(ours), "delta_blocks": delta_blocks, "delta_bytes": delta_bytes, "agreement": agreement})
    rows = tuple(SectionRow(anchor_shared_by=anchors_used[draft["anchor_id"]] if draft["anchor_id"] else None, **draft)
                 for draft in drafts)
    local_only = tuple({"item": item, "local_section": found[0].key, "local_method": found[0].method, "local_role": found[0].role}
                       for item, found in local.items() if item not in seen)
    notes = []
    untested = sorted({row.mapping_method for row in rows if row.mapping_method in UNTESTED})
    if untested:
        notes.append(f"mapped by {', '.join(untested)}, which did not occur on the filings the mapper was first checked on, so these rows are less sure")
    if any(row.local_candidates > 1 for row in rows):
        notes.append("an item with several local sections, such as a pointer and its target, was compared with the nearest one, which favours agreement")
    warnings = tuple(_warnings(rows, local_only))
    fields = (MAPPER, hints.source, hints.version, dict(hints.dependencies), form, document.source.name, document.content_sha256,
              document.ruleset, NARRATIVE_RULESET, rows, local_only, warnings, tuple(notes))
    canonical = json.dumps(_content(*fields), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return SectionJoin(*fields, hashlib.sha256(canonical.encode("utf-8")).hexdigest())


def _join_parsed(content: bytes, document: UnstructuredDocument, sections: Sequence[Section], form: str) -> SectionJoin:
    # edgartools is given the characters the local parser read, as a copy of its own.
    hints = _edgartools.section_hints(decode(content)[0], form)
    own = [section for section in sections if section.document == document.source.name]
    return join(content=content, document=document, sections=own, texts=block_texts(content), hints=hints)


def join_document(raw: bytes, name: str, form: str) -> SectionJoin:
    """The join for one primary document held as bytes, such as a file of the annotation corpus. Nothing is fetched."""
    content, _ = without_delivery_script(raw)
    document = extract(Document.of(f"https://www.sec.gov/Archives/local/{name}", name, raw), role="primary_html")
    narrative = extract_narrative([document], form=form)
    return _join_parsed(content, document, narrative.sections, form)


def join_filing(filing: Mapping[str, Any]) -> SectionJoin:
    """The join for a filing's primary document. `filing` is a record from `sources/sec/filings`; the bytes are the ones the
    narrative was built from, read again from the cache, so the spans in the result are spans in what was parsed.

    Raises:
        LinkgraphError: the document changed between the two reads.
    """
    loaded = _narrative.load(filing)
    primary = loaded.documents[0]
    raw = _transport.http_get(primary.source.document.url)
    if content_sha256(raw) != primary.content_sha256:
        raise LinkgraphError(f"{primary.source.name} changed while it was being read. Try again.")
    return _join_parsed(without_delivery_script(raw)[0], primary, loaded.result.sections, filing["form"])


def summary(joins: Mapping[str, SectionJoin]) -> dict[str, Any]:
    """Counts over many joins, for a report. `comparable` rows have a local section for the same item."""
    rows = [row for joined in joins.values() for row in joined.rows]
    comparable = [row for row in rows if row.delta_blocks is not None]
    return {"filings": len(joins), "rows": len(rows),
            "mapped": sum(row.block_id is not None for row in rows), "comparable": len(comparable),
            "same_block": sum(row.delta_blocks == 0 for row in comparable),
            "within_3_blocks": sum(0 < abs(row.delta_blocks) <= 3 for row in comparable),
            "further": sum(abs(row.delta_blocks) > 3 for row in comparable),
            "nearest_of_several": sum(row.local_candidates > 1 for row in comparable),
            "mapping_methods": dict(sorted(Counter(row.mapping_method for row in rows).items())),
            "warnings": dict(sorted(Counter(w["code"] for joined in joins.values() for w in joined.warnings).items()))}


def _primary(slot: Mapping[str, Any]) -> Mapping[str, Any] | None:
    return next((document for document in slot.get("documents", ()) if document.get("type") == slot.get("form")), None)


def _own_directories() -> None:
    """Give this worker process its own edgartools directories. edgartools writes an anchor cache as it reads, and several
    processes writing one cache has not been checked, so none share one."""
    for variable, name in _edgartools._DIRECTORIES.items():
        base = os.environ.get(variable) or str(_edgartools._cache.CACHE_DIR / "edgartools" / name)
        os.environ[variable] = str(Path(base) / f"worker-{os.getpid()}")


def _join_slot(task: tuple[str, str, str, str]) -> tuple[str, SectionJoin | None, str | None]:
    name, path, document, form = task
    try:
        return name, join_document(Path(path).read_bytes(), document, form), None
    except (LinkgraphError, OSError) as exc:
        return name, None, f"{type(exc).__name__}: {exc}"


DIED = "the worker process died while reading this filing"
Task = tuple[str, str, str, str]        # slot name, path, document name, form


def _work(link: Any) -> None:
    """One worker: read each filing it is handed and send back what came of it, until handed None."""
    _own_directories()
    for task in iter(link.recv, None):
        link.send(_join_slot(task))


def _pooled(tasks: Sequence[Task], jobs: int, limit: float) -> Iterator[tuple[str, SectionJoin | None, str | None]]:
    """Each task's outcome from `jobs` worker processes, in the order they finish.

    A worker can die outright, as on a filing nested too deeply for the interpreter, and a pool would then wait for its
    filing for ever. Here each worker is handed one filing at a time over its own pipe, so when a pipe closes the filing
    lost is known: it alone fails, a new worker takes the place and the rest go on. A filing still being read after
    `limit` seconds fails the same way, and its worker is stopped."""
    context = multiprocessing.get_context("spawn")
    waiting = list(reversed(tasks))
    reading: dict[Any, tuple[Any, Task, float]] = {}        # the parent's end of each pipe: its worker, its filing, when handed

    def hand(link: Any, worker: Any) -> None:
        task = waiting.pop() if waiting else None
        link.send(task)
        if task is None:
            link.close()
        else:
            reading[link] = (worker, task, time.monotonic())

    def start() -> None:
        ours, theirs = context.Pipe()
        worker = context.Process(target=_work, args=(theirs,), daemon=True)
        worker.start()
        theirs.close()          # so that the pipe closes when the worker dies
        hand(ours, worker)

    try:
        for _ in range(jobs):
            start()
        while reading:
            ready = connection.wait(list(reading), timeout=5)
            for link, (worker, task, since) in list(reading.items()):
                if link not in ready and time.monotonic() - since > limit:
                    del reading[link]
                    worker.terminate()
                    link.close()
                    yield task[0], None, f"not read within {limit:.0f} seconds, so its worker was stopped"
                    if waiting:
                        start()
            for link in ready:
                worker, task, _ = reading.pop(link)
                try:
                    outcome = link.recv()
                except (EOFError, OSError):
                    link.close()
                    yield task[0], None, DIED
                    if waiting:
                        start()
                    continue
                yield outcome
                hand(link, worker)
    finally:
        for worker, *_ in reading.values():
            worker.terminate()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Join edgartools' sections to local blocks for each filing of a corpus manifest.")
    parser.add_argument("--manifest", required=True, type=Path, help="a manifest of linkgraph/annotation, whose paths are relative to it")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--slots", help="comma-separated slot names; all by default")
    parser.add_argument("--jobs", type=int, default=1, help="worker processes; each filing's join is the same whatever the number")
    parser.add_argument("--limit", type=float, default=600, help="with --jobs above 1, seconds one filing may take before it is failed")
    args = parser.parse_args(argv)
    slots = json.loads(args.manifest.read_text())["slots"]
    wanted = set(args.slots.split(",")) if args.slots else None
    tasks = []
    for name, slot in slots.items():
        primary = _primary(slot)
        if (wanted is None or name in wanted) and primary is not None:
            tasks.append((name, str(args.manifest.parent / primary["path"]), primary["name"], slot["form"]))
    jobs = max(1, min(args.jobs, len(tasks)))
    found: dict[str, SectionJoin] = {}
    failures: dict[str, str] = {}
    for name, joined, failure in (_pooled(tasks, jobs, args.limit) if jobs > 1 else map(_join_slot, tasks)):
        if joined is None:
            failures[name] = failure or ""
        else:
            found[name] = joined
        print(name, len(joined.rows) if joined else failure, flush=True)
    # In manifest order, so the report does not depend on which worker finished first.
    joins = {name: found[name] for name, *_ in tasks if name in found}
    report = {"summary": summary(joins), "failures": dict(sorted(failures.items())),
              "joins": {name: joined.to_mapping() for name, joined in joins.items()}}
    args.out.write_text(json.dumps(report, indent=1))
    print(json.dumps(report["summary"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
