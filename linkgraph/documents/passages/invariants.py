"""Invariants of a NarrativeDocument against its input. Each returns problems; an empty list means it holds."""

from __future__ import annotations

from typing import Sequence

from ..blocks.models import UnstructuredDocument
from .models import NarrativeDocument, PASSAGE_KINDS, SECTION_METHODS, SECTION_ROLES


def coverage_problems(result: NarrativeDocument, documents: Sequence[UnstructuredDocument]) -> list[str]:
    """Every non-artifact source block is in exactly one passage, and every page artifact is counted."""
    expected = [b.block_id for d in documents for b in d.blocks if b.block_type != "page_artifact"]
    used = [i for p in result.blocks for i in p.source_block_ids]
    problems = []
    if used != expected:
        problems.append(f"{len(expected)} source blocks, {len(used)} used, order or membership differs")
    artifacts = sum(b.block_type == "page_artifact" for d in documents for b in d.blocks)
    if artifacts != result.page_artifacts:
        problems.append(f"{artifacts} page artifacts in the source, {result.page_artifacts} counted")
    return problems


def text_problems(result: NarrativeDocument, documents: Sequence[UnstructuredDocument]) -> list[str]:
    """A passage's text is exactly its source blocks' text, so nothing is reworded."""
    by_id = {b.block_id: b for d in documents for b in d.blocks}
    return [f"passage {p.index} differs from its sources" for p in result.blocks
            if p.text != " ".join(by_id[i].text for i in p.source_block_ids)]


def provenance_problems(result: NarrativeDocument, documents: Sequence[UnstructuredDocument]) -> list[str]:
    """Each passage's span runs from its first source block to its last, in the document it names."""
    names = {d.source.name: {b.block_id: b for b in d.blocks} for d in documents}
    problems = []
    for p in result.blocks:
        blocks = names.get(p.document, {})
        if any(i not in blocks for i in p.source_block_ids):
            problems.append(f"passage {p.index} names a block outside {p.document}")
        elif (blocks[p.source_block_ids[0]].span.start, blocks[p.source_block_ids[-1]].span.end) != (p.start, p.end):
            problems.append(f"passage {p.index} span differs from its sources")
    return problems


def structure_problems(result: NarrativeDocument) -> list[str]:
    problems = []
    keys = {s.key for s in result.sections}
    for i, p in enumerate(result.blocks):
        if p.index != i:
            problems.append(f"passage at {i} has index {p.index}")
        if p.kind not in PASSAGE_KINDS:
            problems.append(f"passage {i} has kind {p.kind}")
        if p.section_key not in keys:
            problems.append(f"passage {i} names unknown section {p.section_key}")
        if not p.heading_path:
            problems.append(f"passage {i} has no heading path")
    for s in result.sections:
        if s.role not in SECTION_ROLES or s.method not in SECTION_METHODS:
            problems.append(f"section {s.key} has role {s.role} and method {s.method}")
    ids = [p.narrative_id for p in result.blocks]
    if len(ids) != len(set(ids)):
        problems.append("repeated narrative_id")
    return problems


def all_problems(result: NarrativeDocument, documents: Sequence[UnstructuredDocument]) -> dict[str, list[str]]:
    return {"coverage": coverage_problems(result, documents), "text": text_problems(result, documents),
            "provenance": provenance_problems(result, documents), "structure": structure_problems(result)}
