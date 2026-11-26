"""Facts and passages as one body of evidence, and a check that a citation says what the filing says.

A fact's evidence_id hashes the raw response, which SEC's delivery script changes on every fetch, so it cannot identify a fact
between fetches. fact_id hashes the document's content hash instead. evidence_id stays on each row, as accepted output."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Sequence

from ..core.errors import LinkgraphError

FACT_SCHEME = "fact_v1"
MAX_CITATIONS = 100
VERIFICATION_NOTICE = ("A verified citation means the quote or number is in the filing. It does not mean a claim drawn from it is right, "
                       "so the reasoning remains yours to check.")


def fact_id(content_sha256: str, row: Mapping[str, Any]) -> str:
    """Stable across fetches of the same document: the content hash, and the same occurrence core/evidence_ids.py uses."""
    element = str(row.get("source_element_id") or "")
    occurrence: dict[str, Any] = {"element_id": element} if element else {"source_order": int(row["source_order"])}
    canonical = json.dumps({"content_sha256": content_sha256, "occurrence": occurrence}, sort_keys=True, separators=(",", ":"))
    return f"{FACT_SCHEME}:{hashlib.sha256(canonical.encode()).hexdigest()}"


def _squeezed(text: str) -> str:
    return " ".join(str(text).split())


# A quote is a statement that the filing says these words and these numbers. One that begins or ends inside a word or a
# number says something the filing does not: "36.9 billion" is in "$136.9 billion" letter for letter, and is another figure.
PART_OF_A_PASSAGE = ("the quote is in this passage only as part of a longer word or number. Quote whole words and whole numbers: "
                     "begin and end the quote where the filing's own word or number begins and ends")
PART_OF_A_ROW = ("the quote is in a row of this table only as part of a longer word or number. Quote whole words and whole numbers: "
                 "begin and end the quote where the cell's own word or number begins and ends")


def _closed_up(text: str) -> str:
    """A table row, or a quote of one, with its white space made comparable. White space between two words or numbers is one
    space, so "3 250" is two cells and never the number 3250. Any other white space is taken out, so "$ 5,500" is "$5,500"."""
    words = str(text).split()
    return "".join(word if not at or not (words[at - 1][-1].isalnum() and word[0].isalnum()) else " " + word for at, word in enumerate(words))


def _inside(text: str, edge: int, step: int) -> bool:
    """Whether the character at `edge` and the text beyond it, in the direction of `step`, are parts of one word or number.
    A number goes on through one comma or point, as in 23,648,646 and 15.0."""
    beyond = edge + step
    if not text[edge].isalnum() or not 0 <= beyond < len(text):
        return False
    if text[beyond].isalnum():
        return True
    further = beyond + step
    return text[edge].isdigit() and text[beyond] in ",." and 0 <= further < len(text) and text[further].isdigit()


def _whole(text: str, quote: str) -> bool | None:
    """True if `quote` is in `text` somewhere as whole words and numbers, False if it is there only as part of a longer word
    or number, and None if it is not there at all."""
    found, at = None, text.find(quote) if quote else -1
    while at >= 0:
        if not _inside(text, at, -1) and not _inside(text, at + len(quote) - 1, 1):
            return True
        found, at = False, text.find(quote, at + 1)
    return found


def _check_passage(citation: Mapping[str, Any], passages: Mapping[str, Any], tables: Mapping[str, Sequence[str]]) -> dict[str, Any]:
    narrative_id, quote = citation.get("narrative_id"), citation.get("quote")
    passage = passages.get(narrative_id) if isinstance(narrative_id, str) else None
    if passage is None:
        return {"verified": False, "reason": "no such passage in this filing under this ruleset"}
    if not isinstance(quote, str) or not any(c.isalnum() for c in quote):
        return {"verified": False, "reason": "a passage citation needs a quote containing words"}
    if passage.kind == "table":
        rows = tables.get(narrative_id)
        if rows is None:
            return {"verified": False, "reason": "this table could not be read, so nothing can be verified against it"}
        # Cells are separated differently by different readers, as in "$ 5,500" and "$5,500", so white space beside a sign does
        # not count here. White space between two words or numbers does: it is all that keeps two cells apart.
        found = [_whole(_closed_up(row), _closed_up(quote)) for row in rows]
        if True not in found:
            return {"verified": False, "reason": PART_OF_A_ROW if False in found else "the quote is not in one row of this table"}
        return {"verified": True, "document": passage.document, "start": passage.start, "end": passage.end, "section": passage.section_key, "table": True}
    whole = _whole(_squeezed(passage.text), _squeezed(quote))
    if not whole:
        return {"verified": False, "reason": "the quote is not in this passage" if whole is None else PART_OF_A_PASSAGE}
    return {"verified": True, "document": passage.document, "start": passage.start, "end": passage.end, "section": passage.section_key}


def _decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _check_fact(citation: Mapping[str, Any], facts: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    identifier = citation.get("fact_id")
    fact = facts.get(identifier) if isinstance(identifier, str) else None
    if fact is None:
        return {"verified": False, "reason": "no such fact in this filing"}
    stated = _decimal(citation.get("value"))
    if stated is None:
        return {"verified": False, "reason": "a fact citation needs a numeric value"}
    actual = _decimal(fact.get("normalized_value"))
    if actual is None:
        return {"verified": False, "reason": "this fact has no normalised value, so it cannot be cited as a number"}
    if stated != actual:
        return {"verified": False, "reason": f"the fact's normalised value is {fact.get('normalized_value')}"}
    return {"verified": True, "concept": fact.get("concept"), "period_start": fact.get("period_start"), "period_end": fact.get("period_end"),
            "unit": fact.get("unit"), "source_document": fact.get("source_document")}


def check_citations(citations: Any, *, passages: Mapping[str, Any], facts: Mapping[str, Mapping[str, Any]],
                    tables: Mapping[str, Sequence[str]] | None = None) -> dict[str, Any]:
    """`passages` maps narrative_id to a passage, `facts` maps fact_id to a row, and `tables` maps the narrative_id of a table passage
    to the text of its rows. A citation names exactly one passage or fact."""
    if not isinstance(citations, (list, tuple)) or not citations:
        raise LinkgraphError("citations: give a non-empty list")
    if len(citations) > MAX_CITATIONS:
        raise LinkgraphError(f"citations: {len(citations)} is above the limit of {MAX_CITATIONS}")
    results = []
    for citation in citations:
        if not isinstance(citation, Mapping) or ("narrative_id" in citation) == ("fact_id" in citation):
            outcome: dict[str, Any] = {"verified": False, "reason": "a citation needs exactly one of narrative_id or fact_id"}
        elif "narrative_id" in citation:
            outcome = _check_passage(citation, passages, tables or {})
        else:
            outcome = _check_fact(citation, facts)
        results.append({"citation": citation, **outcome})
    return {"all_verified": all(r["verified"] for r in results), "verified": sum(r["verified"] for r in results), "total": len(results),
            "citations": results, "verification_notice": VERIFICATION_NOTICE}
