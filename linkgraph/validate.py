"""Check one document as the pipeline read it, against the source index and the form's schema, and say what to do next.

A report is a pure function of the `Read`, the form and the filing date. It asks no model and no edgartools: it reads what
the joins recorded and holds it against the index, so it can tell where edgartools read less than the document holds. It
changes nothing and feeds no identifier. Every finding is collected; none stops the others.

The status is a plain rule, with no threshold learned from data, since no labelled filings exist to learn one from:
unresolved, where no section could be placed in a form that has items, or edgartools could not read the document at all;
partially resolved, where there is any finding that is more than a note; accepted otherwise. Accepted means nothing here
found a fault, not that the sections are right.
"""

from __future__ import annotations

import bisect
from collections import Counter
from dataclasses import dataclass
from datetime import date
from typing import Any, Mapping, Sequence

from .parsing.model import SourceIndex
from .pipeline import Read
from .structured import schema, section_join
from .structured import tables as table_join

VALIDATOR = "document_checks_v1"
ACCEPTED, PARTIAL, UNRESOLVED = "accepted", "partially_resolved", "unresolved"
NOTE, WARNING, FAILURE = "note", "warning", "failure"
# Under this many characters of its own, an expected section is reported as short. Carried from the old loader's notes;
# not calibrated.
SHORT_SECTION_CHARACTERS = 500
# A contents page that edgartools could have read: links of the document that land on, or just before, the starts of
# at least this many of the sections placed. Links that all go to one place, as "back to top" links do, are no such page.
CONTENTS_PAGE_SECTIONS = 3
BEFORE_A_SECTION = 3        # blocks an anchor may stand before the section it is for
# edgartools' contents-page reader drops what lies deeper than this many levels, with no error. This
# holds for edgartools.PINNED_VERSION only; a test fails when that pin moves, so that the depth is checked again.
EDGARTOOLS_DEPTH = 256


@dataclass(frozen=True)
class Finding:
    code: str
    check: str              # schema, boundaries, ordering, provenance, coverage, duplication, completeness or reader
    severity: str           # note, warning or failure
    detail: str
    where: Mapping[str, Any]

    def to_mapping(self) -> dict[str, Any]:
        return {"code": self.code, "check": self.check, "severity": self.severity, "detail": self.detail, "where": dict(self.where)}


@dataclass(frozen=True)
class Report:
    validator: str
    document: str
    content_sha256: str
    form: str
    filed: str | None
    status: str
    findings: tuple[Finding, ...]
    recovery_targets: tuple[Mapping[str, Any], ...]     # sections to look for again, each with the reason
    section_characters: Mapping[str, int]               # text under each section, for a reader to judge; no band is applied
    counts: Mapping[str, int]

    def to_mapping(self) -> dict[str, Any]:
        return {"validator": self.validator, "document": self.document, "content_sha256": self.content_sha256, "form": self.form,
                "filed": self.filed, "status": self.status, "findings": [finding.to_mapping() for finding in self.findings],
                "recovery_targets": [dict(target) for target in self.recovery_targets],
                "section_characters": dict(self.section_characters), "counts": dict(self.counts)}


def _index_findings(index: SourceIndex) -> list[Finding]:
    found = []
    blocks = index.blocks
    disorder = sum(1 for i in range(1, len(blocks)) if blocks[i].start <= blocks[i - 1].start)
    overlap = sum(1 for i in range(1, len(blocks)) if blocks[i].start < blocks[i - 1].end)
    if disorder or overlap:
        found.append(Finding("blocks_out_of_order", "boundaries", WARNING,
                             "some blocks are out of the document's order or overlap, as damaged table markup gives; their text "
                             "is right, and the order of passages there is not to be relied on", {"out_of_order": disorder, "overlapping": overlap}))
    if len({block.block_id for block in blocks}) != len(blocks):
        found.append(Finding("block_ids_repeat", "duplication", FAILURE, "two blocks have one id", {}))
    return found


def _contents_page(index: SourceIndex, starts: Sequence[int]) -> bool:
    """Whether the document's own links lead to the starts of the sections placed."""
    linked = {link.target[1:] for link in index.links if link.target.startswith("#") and not link.hidden}
    ends = [block.end for block in index.blocks]
    reached = set()
    for anchor in index.anchors:
        if anchor.name in linked and not anchor.hidden:
            at = bisect.bisect_right(ends, anchor.position)
            reached.update(start for start in starts if 0 <= start - at <= BEFORE_A_SECTION)
    return len(reached) >= CONTENTS_PAGE_SECTIONS


def _section_characters(read: Read) -> dict[str, int]:
    """Characters of text under each placed section, and under front_matter before the first."""
    index = read.index
    placed = sorted(read.sections.sections, key=lambda section: section.start_order) if read.sections is not None else []
    characters: Counter[str] = Counter()
    at = -1
    for block in index.blocks:
        while at + 1 < len(placed) and placed[at + 1].start_order <= block.order:
            at += 1
        if block.kind != "page_artifact":
            characters["front_matter" if at < 0 else placed[at].key] += len(block.text) + (block.table.text_characters if block.table else 0)
    return dict(characters)


def validate(read: Read, form: str, filed: date | None = None) -> Report:
    """The report on one document. `filed` is the filing's date; without it an 8-K's item numbering cannot be told, so
    its sections are not held against the form, and the report says so."""
    index = read.index
    findings = _index_findings(index)
    targets: list[dict[str, Any]] = []
    joined = read.sections
    characters = _section_characters(read)

    if read.sections is None and read.tables is None and read.notes:
        findings.append(Finding("read_without_edgartools", "reader", FAILURE, read.notes[0], {}))
    if max((block.path.count("/") for block in index.blocks), default=0) > EDGARTOOLS_DEPTH:
        findings.append(Finding("deeper_than_edgartools_reads", "reader", WARNING,
                                f"the document nests deeper than {EDGARTOOLS_DEPTH} levels, below which edgartools' contents-page "
                                "reader drops text with no error", {}))

    known = schema.ordered_keys(form, filed)
    expected = schema.expected_keys(form)
    if joined is not None:
        placed = [section.key for section in joined.sections]
        if known is None and schema.family(form) == "current":
            findings.append(Finding("form_numbering_unknown", "schema", NOTE,
                                    "no filing date was given, so an 8-K's sections were not held against the form's items", {}))
        elif known is not None:
            for key in placed:
                if key not in known and key not in schema.STRUCTURAL:
                    findings.append(Finding("section_not_in_form", "schema", WARNING,
                                            f"{key} is not an item of a {form}" + (f" filed on {filed}" if filed else ""), {"section": key}))
            ranks = [known.index(key) for key in placed if key in known]
            if ranks != sorted(ranks):
                findings.append(Finding("sections_out_of_order", "ordering", WARNING,
                                        "the sections placed do not follow the form's order of items", {"placed": placed}))
        for row in joined.rows:
            if row.mapping_method == "unresolved":
                findings.append(Finding("section_unresolved", "provenance", WARNING,
                                        "edgartools names this section, and neither its anchor nor its opening text was found in the index",
                                        {"section": row.key, "external_section": row.external_section}))
                targets.append({"section": row.key, "reason": "edgartools named it and it could not be placed"})
            elif row.mapping_method in section_join.WEAK:
                findings.append(Finding("section_placed_weakly", "provenance", WARNING,
                                        "placed by its anchor alone, or by a text found more than once",
                                        {"section": row.key, "method": row.mapping_method, "block_order": row.block_order}))
                targets.append({"section": row.key, "reason": f"placed weakly, by {row.mapping_method}"})
        starts = Counter(section.start_order for section in joined.sections)
        together = [section.key for section in joined.sections if starts[section.start_order] > 1]
        if together:
            findings.append(Finding("sections_start_together", "duplication", WARNING,
                                    "several sections were placed on one block, so all but the last of them are empty", {"sections": together}))
        if known is None and schema.family(form) is None:
            findings.append(Finding("form_has_no_schema", "schema", NOTE,
                                    f"the schema holds no items for a {form}, so its sections were held against nothing", {}))
        if not joined.sections:
            findings.append(Finding("no_section_placed", "completeness", FAILURE,
                                    "edgartools names no section of this form that could be placed; every passage is under front_matter", {}))
        elif joined.sections:
            for key in expected:
                if key not in placed:
                    findings.append(Finding("expected_section_missing", "completeness", WARNING,
                                            f"a {form} is expected to hold {key}, and no such section was placed", {"section": key}))
                    targets.append({"section": key, "reason": "expected in this form and not placed"})
                elif characters.get(key, 0) < SHORT_SECTION_CHARACTERS and key not in schema.USUALLY_BY_REFERENCE:
                    findings.append(Finding("expected_section_short", "completeness", WARNING,
                                            f"{key} holds {characters.get(key, 0)} characters; its text may be under another section, "
                                            "or given by reference to another document", {"section": key, "characters": characters.get(key, 0)}))
                    targets.append({"section": key, "reason": "placed, with almost no text under it"})
        if not any("toc" in row.detection_method for row in joined.rows) \
                and _contents_page(index, [section.start_order for section in joined.sections]):
            findings.append(Finding("contents_page_not_used", "reader", WARNING,
                                    "the document has a contents page with links that find their anchors, and edgartools placed no "
                                    "section through it, which is what it does when it falls back with no error", {}))

    if read.tables is not None:
        with_text = [table for table in read.tables.tables if table.method != table_join.NO_TEXT]
        lost = [table for table in with_text if table.method == table_join.UNRESOLVED and table.characters >= table_join.SHORT_TABLE]
        by_place = [table for table in with_text if table.method == table_join.ORDER_ONLY]
        if with_text and all(table.method == table_join.UNRESOLVED for table in with_text) and lost:
            findings.append(Finding("no_table_from_edgartools", "reader", FAILURE,
                                    f"the index has {len(with_text)} tables with text and edgartools has none of them; every row of "
                                    "every table is read with no header named", {"tables": len(with_text)}))
        elif lost:
            findings.append(Finding("tables_not_in_edgartools", "reader", WARNING,
                                    f"{len(lost)} tables of the index have no table of edgartools'; their rows are read with no header named",
                                    {"tables": [table.table for table in lost][:50], "count": len(lost)}))
        if by_place:
            findings.append(Finding("tables_paired_by_place_only", "provenance", NOTE,
                                    f"{len(by_place)} tables were paired with edgartools' by their place alone, so no row of them is named",
                                    {"tables": [table.table for table in by_place][:50], "count": len(by_place)}))

    severities = {finding.severity for finding in findings}
    codes = {finding.code for finding in findings}
    if codes & {"no_section_placed", "read_without_edgartools"}:
        status = UNRESOLVED
    elif severities & {WARNING, FAILURE}:
        status = PARTIAL
    else:
        status = ACCEPTED
    seen: set[str | None] = set()
    unique_targets = [target for target in targets if not (target["section"] in seen or seen.add(target["section"]))]
    counts = {"blocks": len(index.blocks), "tables": len(index.tables),
              "sections_placed": len(joined.sections) if joined is not None else 0, **Counter(finding.code for finding in findings)}
    return Report(VALIDATOR, index.name, index.content_sha256, form, filed.isoformat() if filed else None, status,
                  tuple(findings), tuple(unique_targets), characters, counts)
