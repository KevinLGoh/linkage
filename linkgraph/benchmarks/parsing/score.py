"""U1 metrics (design section 11), scored against development ground truth only.

Anchors are matched after removing whitespace. "found" means the anchor's text sits inside one block; "exact" means the
block is that text and nothing more, ignoring a leading bullet or footnote marker. A candidate that finds text but merges
it with its neighbours scores on the first and not the second."""

from __future__ import annotations

import html
import re
from typing import Any

from ...annotation.check_truth import document_text, squeeze
from ...documents.blocks.rules import BULLETS, PROSE_TYPES, Block
from .trees import decode

_TAG = re.compile(r"<[^>]*>")
_LEADING_MARKER = re.compile(rf"^(?:[{BULLETS}]|\(?[0-9]{{1,2}}\)|\([a-z]{{1,3}}\)|[*†‡§])")
_NON_VISIBLE = re.compile(rb"<(head|script|style|ix:header)\b.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
_INVISIBLE = re.compile("[­]")
_NUMBER_TOKEN = re.compile(r"^[$€£¥(]*[\d,.]+[)%]*$")
RECALL_KINDS = ("heading", "paragraph", "list_item", "footnote")


def _clean(text: str) -> str:
    return _INVISIBLE.sub("", squeeze(text))


def _unmarked(text: str) -> str:
    return _LEADING_MARKER.sub("", text, count=1)


def _anchor_in(anchor: dict[str, Any], block: str) -> bool:
    if "text" in anchor:
        return _clean(anchor["text"]) in block
    start = block.find(_clean(anchor["starts_with"]))
    return start >= 0 and block.find(_clean(anchor["ends_with"]), start) >= 0


def _anchor_exact(anchor: dict[str, Any], block: str) -> bool:
    if "text" in anchor:
        return _unmarked(block) == _unmarked(_clean(anchor["text"]))
    return (_unmarked(block).startswith(_unmarked(_clean(anchor["starts_with"])))
            and block.endswith(_clean(anchor["ends_with"])))


def _ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def verifiable_spans(blocks: list[Block], raw: bytes) -> int:
    """Blocks whose text is reproduced by re-normalising the source bytes at their span."""
    _, encoding = decode(raw)
    good = 0
    for block in blocks:
        if block.start is None or block.end is None or block.type == "table":
            continue
        slice_text = raw[block.start:block.end].decode(encoding, "replace")
        if _clean(html.unescape(_TAG.sub("", slice_text))) == _clean(block.text):
            good += 1
    return good


def score_document(blocks: list[Block], raw: bytes, anchors: list[dict], boundaries: list[dict]) -> dict[str, Any]:
    cleaned = [(b.type, _clean(b.text)) for b in blocks]
    prose = [(t, x) for t, x in cleaned if t in PROSE_TYPES]
    counts: dict[str, Any] = {}
    misses: list[dict[str, str]] = []

    for kind in RECALL_KINDS:
        chosen = [a for a in anchors if a["kind"] == kind]
        found = exact = typed = 0
        for anchor in chosen:
            label = anchor.get("text") or anchor.get("starts_with", "")
            is_found = any(_anchor_in(anchor, x) for _, x in prose)
            is_exact = any(_anchor_exact(anchor, x) for _, x in prose)
            is_typed = any(t == kind and _anchor_exact(anchor, x) for t, x in prose)
            found += is_found
            exact += is_exact
            typed += is_typed
            if not is_typed:
                problem = "typed differently" if is_exact else "merged or split" if is_found else "missing"
                misses.append({"kind": kind, "problem": problem, "anchor": label[:70]})
        counts[kind] = {"total": len(chosen), "found": found, "exact": exact, "typed": typed}

    fine = [a for a in anchors if a["kind"] == "fine_print"]
    fine_found = [a for a in fine if any(_anchor_in(a, x) for _, x in prose)]
    counts["fine_print"] = {"total": len(fine), "found": len(fine_found)}
    misses += [{"kind": "fine_print", "problem": "missing", "anchor": (a.get("text") or a["starts_with"])[:70]}
               for a in fine if a not in fine_found]

    notes = [a for a in anchors if a["kind"] == "table_note"]
    notes_found = [a for a in notes if any(_anchor_in(a, x) for _, x in prose)]
    counts["table_note"] = {"total": len(notes), "found": len(notes_found)}
    misses += [{"kind": "table_note", "problem": "not in prose", "anchor": (a.get("text") or a["starts_with"])[:70]}
               for a in notes if a not in notes_found]

    absent = [a for a in anchors if a["kind"] == "absent"]
    leaked = [a for a in absent if any(_clean(a["text"]) in x for _, x in prose)]
    counts["table_leak"] = {"total": len(absent), "leaked": len(leaked)}
    misses += [{"kind": "absent", "problem": "leaked into prose", "anchor": a["text"][:70]} for a in leaked]

    order = [a for a in anchors if a["kind"] == "order"]
    ordered = 0
    for anchor in order:
        before = next((i for i, (_, x) in enumerate(cleaned) if _clean(anchor["before"]) in x), None)
        after = next((i for i, (_, x) in enumerate(cleaned) if _clean(anchor["after"]) in x), None)
        good = before is not None and after is not None and before <= after
        ordered += good
        if not good:
            misses.append({"kind": "order", "problem": "out of order or missing", "anchor": anchor["before"][:70]})
    counts["order"] = {"total": len(order), "correct": ordered}

    artifacts = [a for a in anchors if a["kind"] == "page_artifact"]
    counts["artifact_in_prose"] = sum(1 for _, x in prose if any(_anchor_exact(a, x) for a in artifacts))

    sections = 0
    for boundary in boundaries:
        target = _clean(boundary["first_block_starts_with"])
        if any(_unmarked(x) == _unmarked(target) or x.startswith(target) for t, x in prose if t == "heading"):
            sections += 1
        else:
            misses.append({"kind": "section", "problem": "no matching heading block", "anchor": target[:70]})
    counts["sections"] = {"total": len(boundaries), "found": sections}

    long_prose = [x for _, x in prose if len(x) >= 40]
    seen: set[str] = set()
    duplicate_chars = 0
    for text in long_prose:
        if text in seen:
            duplicate_chars += len(text)
        seen.add(text)
    prose_chars = sum(len(x) for x in long_prose)
    counts["duplicate_chars"] = duplicate_chars
    counts["prose_chars"] = prose_chars

    positioned = [b for b in blocks if b.start is not None and b.end is not None]
    counts["span_overlaps"] = sum(positioned[i].start < positioned[i - 1].end for i in range(1, len(positioned)))

    numeric = 0
    for block in blocks:
        if block.type in PROSE_TYPES:
            tokens = block.text.split()
            if len(tokens) >= 3 and sum(bool(_NUMBER_TOKEN.match(t)) for t in tokens) / len(tokens) >= 0.6:
                numeric += 1
    counts["numeric_prose_blocks"] = numeric

    visible = document_text(_NON_VISIBLE.sub(b"", raw))
    captured = sum(len(x) for _, x in cleaned) + sum(len(_clean(b.table_text)) for b in blocks)
    counts["visible_chars"] = len(_clean(visible))
    counts["captured_chars"] = captured

    span_blocks = [b for b in blocks if b.type != "table"]
    counts["span_verifiable"] = verifiable_spans(blocks, raw)
    counts["span_total"] = len(span_blocks)
    counts["blocks"] = len(blocks)
    counts["block_types"] = {t: sum(1 for b in blocks if b.type == t) for t in sorted({b.type for b in blocks})}
    return {"counts": counts, "misses": misses}


def summarise(documents: dict[str, dict]) -> dict[str, Any]:
    """Micro-averaged metrics over all scored documents."""
    def total(*path: str) -> int:
        result = 0
        for document in documents.values():
            value: Any = document["counts"]
            for key in path:
                value = value[key]
            result += value
        return result

    summary: dict[str, Any] = {}
    for kind in RECALL_KINDS:
        summary[f"{kind}_found"] = _ratio(total(kind, "found"), total(kind, "total"))
        summary[f"{kind}_exact"] = _ratio(total(kind, "exact"), total(kind, "total"))
        summary[f"{kind}_typed"] = _ratio(total(kind, "typed"), total(kind, "total"))
    summary["fine_print_found"] = _ratio(total("fine_print", "found"), total("fine_print", "total"))
    summary["table_note_found"] = _ratio(total("table_note", "found"), total("table_note", "total"))
    summary["span_overlaps"] = total("span_overlaps")
    summary["table_leak_count"] = total("table_leak", "leaked")
    summary["table_leak_total"] = total("table_leak", "total")
    summary["numeric_prose_blocks"] = total("numeric_prose_blocks")
    summary["order_accuracy"] = _ratio(total("order", "correct"), total("order", "total"))
    summary["artifact_in_prose"] = total("artifact_in_prose")
    summary["section_heading_found"] = _ratio(total("sections", "found"), total("sections", "total"))
    summary["duplicate_rate"] = _ratio(total("duplicate_chars"), total("prose_chars"))
    summary["span_verifiable"] = _ratio(total("span_verifiable"), total("span_total"))
    summary["coverage"] = _ratio(total("captured_chars"), total("visible_chars"))
    return summary
