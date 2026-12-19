"""Checks of a name_entities run's answers against the names the filings write. An answer the filings contradict is replaced
by what they do say; every other answer stands. No rule holds a list of names or words, so a new corpus needs no upkeep."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping
from typing import Any

from ..annotation import short_forms
from ..reference.names import words

Answers = Mapping[str, Mapping[str, Mapping[str, Any]]]
Key = tuple[str, ...]

SELF = "answers naming a filer its own competitor"
SIBLING = "answers naming another firm the filing also names"
DROPPED = "answers naming no firm for a name most answers read as one"


def _rivals(text: str, given: Key) -> bool:
    """Whether two names begin alike and then differ in words that cannot be spellings of each other: "Flash Ventures" and
    "Flash Alliance", but not "Silicon Labs" and "Silicon Laboratories". A word written in lower case, as in "Ford
    affiliates", is not part of a name."""
    written = words(text)
    if not written or not given or written[0] != given[0]:
        return False
    lower = {word for word in text.split() if word[:1].islower()}
    ours = {word for word in set(written) - set(given) - lower if word[0].isalnum()}
    theirs = {word for word in set(given) - set(written) if word[0].isalnum()}
    return bool(ours and theirs) and not {word[0] for word in ours} & {word[0] for word in theirs}


def checked(slots: Mapping[str, Mapping[str, Any]], answers: Answers, accepted: Mapping[str, str]
            ) -> tuple[dict[str, dict[str, Mapping[str, Any]]], Counter[str]]:
    """The answers with each contradicted one replaced, and how many each check replaced. `accepted` is each slot's
    acceptance time, so a name never takes a business from a later filing's answer."""
    def uses() -> Iterator[tuple[str, str, Mapping[str, Any], str, Key, Mapping[str, Any]]]:
        for slot, found in answers.items():
            for ordinal, answer in found.items():
                link = slots[slot]["links"][int(ordinal)]
                written = short_forms.before_aside(link["counterparty"])
                yield slot, ordinal, link, written, words(written), answer

    named = {slot: {words(short_forms.before_aside(link["counterparty"])) for link in slots[slot]["links"]} for slot in answers}
    firms: dict[Key, list[tuple[str, str]]] = defaultdict(list)
    asked: Counter[Key] = Counter()
    rivals: Counter[tuple[Key, Key]] = Counter()
    pairs: Counter[tuple[Key, Key]] = Counter()
    for slot, _, _, written, key, answer in uses():
        asked[key] += 1
        if answer["entity"]:
            given = words(answer["entity"])
            firms[key].append((accepted[slot], answer["entity"]))
            pairs[key, given] += 1
            rivals[key, given] += given in named[slot] and _rivals(written, given)

    out: dict[str, dict[str, Mapping[str, Any]]] = {slot: dict(found) for slot, found in answers.items()}
    counts: Counter[str] = Counter()
    for slot, ordinal, link, written, key, answer in uses():
        # A name with no words of its own, such as "Company A", says nothing about the next one.
        if not key:
            continue
        given = words(answer["entity"])
        entity = None
        if not answer["entity"]:
            if answer["kind"] != "not_a_business" and 2 * len(firms[key]) > asked[key] and not short_forms.described(written):
                earlier = Counter(entity for at, entity in firms[key] if at <= accepted[slot])
                entity, check = earlier.most_common(1)[0][0] if earlier else written, DROPPED
        elif link["role"] == "competitor" and given == words(link["issuer"]) != key:
            entity, check = written, SELF
        elif 2 * rivals[key, given] > pairs[key, given]:
            entity, check = written, SIBLING
        if entity is not None:
            out[slot][ordinal] = {"kind": "company", "entity": entity}
            counts[check] += 1
    return out, counts
