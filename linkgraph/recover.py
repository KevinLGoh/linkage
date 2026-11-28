"""Propose where a section the validator could not find may start, by meaning, and abstain when the evidence is thin.

For each section the report names as a target, the document's own headings are compared with what the item is about: a
heading and the text after it against the item's description, as vectors from a sentence encoder. The best heading is
proposed only if it is like the description and clearly more like it than the next best; otherwise nothing is proposed.

A proposal changes nothing. No labelled filings exist to say how often a proposal is right, so the two limits below are
not calibrated, and the sections of a document stay as edgartools gave them. The encoder is handed in by the caller, and
its name is recorded: the same document must not get other sections because a model happens to be installed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .parsing.document import block_text
from .pipeline import Read
from .structured import schema
from .validate import Report

RECOVERY = "section_proposals_v1"
# Not calibrated: no labelled filing exists to set them from.
MINIMUM_SCORE = 0.6         # likeness of the best heading to the item's description, as a cosine
MINIMUM_MARGIN = 0.05       # how far it must stand above the next best heading
CONTEXT_BLOCKS = 3          # a heading is read with the blocks after it
CONTEXT_CHARACTERS = 600


@dataclass(frozen=True)
class Proposal:
    section: str
    reason: str                 # why the validator named the section
    block_order: int | None     # the heading proposed as its start; None where nothing is proposed
    heading: str | None
    score: float | None         # of the best heading, proposed or not
    margin: float | None
    candidates: int
    outcome: str                # proposed, abstained, or no_description for a section the schema says nothing about
    model: str

    def to_mapping(self) -> dict[str, Any]:
        return dict(self.__dict__)


def _dot(one: Sequence[float], other: Sequence[float]) -> float:
    return float(sum(a * b for a, b in zip(one, other)))


def candidates(read: Read) -> list[tuple[int, str]]:
    """Each heading that is not already a section's start, with the text it is read with: itself and what follows it."""
    index = read.index
    taken = {section.start_order for section in read.sections.sections} if read.sections is not None else set()
    found = []
    for block in index.blocks:
        if block.kind == "heading" and block.order not in taken:
            after = " ".join(block_text(index, following) for following in index.blocks[block.order + 1:block.order + 1 + CONTEXT_BLOCKS])
            found.append((block.order, f"{block.text}. {after}"[:CONTEXT_CHARACTERS]))
    return found


def propose(read: Read, report: Report, encoder: Any, *, model: str,
            descriptions: Mapping[str, str] = schema.DESCRIPTIONS_10K) -> tuple[Proposal, ...]:
    """A proposal or an abstention for each of the report's recovery targets. `encoder` takes texts and `query`, as
    `search.dense` gives one, and returns one unit vector for each text; `model` names it in the result."""
    targets = [target for target in report.recovery_targets if target.get("section")]
    if not targets:
        return ()
    found = candidates(read)
    wanted = [target for target in targets if target["section"] in descriptions]
    scores: dict[str, list[float]] = {}
    if found and wanted:
        headings = encoder([text for _, text in found], query=False)
        about = encoder([descriptions[target["section"]] for target in wanted], query=True)
        scores = {target["section"]: [_dot(vector, heading) for heading in headings] for target, vector in zip(wanted, about)}
    out = []
    for target in targets:
        section = target["section"]
        if section not in descriptions:
            out.append(Proposal(section, target["reason"], None, None, None, None, len(found), "no_description", model))
            continue
        ranked = sorted(range(len(found)), key=lambda i: -scores[section][i]) if section in scores else []
        if not ranked:
            out.append(Proposal(section, target["reason"], None, None, None, None, 0, "abstained", model))
            continue
        best = scores[section][ranked[0]]
        margin = best - scores[section][ranked[1]] if len(ranked) > 1 else best
        sure = best >= MINIMUM_SCORE and margin >= MINIMUM_MARGIN
        order, _ = found[ranked[0]]
        out.append(Proposal(section, target["reason"], order if sure else None, read.index.blocks[order].text if sure else None,
                            round(best, 4), round(margin, 4), len(found), "proposed" if sure else "abstained", model))
    return tuple(out)
