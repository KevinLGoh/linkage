"""Checks of a name_entities run's answers against the names the filings write. An answer the filings contradict is replaced
by what they do say; every other answer stands. No rule holds a list of names or words, so a new corpus needs no upkeep."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterator, Mapping
from typing import Any

from ..annotation import short_forms
from ..reference.names import first_word, legal_form, same_firm, tokens, words

Answers = Mapping[str, Mapping[str, Mapping[str, Any]]]
Key = tuple[str, ...]
_ASIDE = re.compile(r"\(([^()]+)\)")

SELF = "answers naming a filer its own competitor"
RENAMED = "answers naming the filer for a name it gave another firm"
SIBLING = "answers naming another firm the filing also names"
DROPPED = "answers naming no firm for a name most answers read as one"
SLIP = "answers naming no business where every other use of the name is read as one"
KNOWN = "answers naming no firm for a short form of a firm the filings name"
PROPER = "answers naming no firm for a name in words the filings use for nothing else"
FAMILY = "answers naming no firm for a group whose firms the filer names"
OWNED = "answers naming no firm for a name the filing gives a subsidiary"
JOINED = "answers naming no firm for joined names of which the filings know one"
DEFINED = "answers naming another firm than the one the filing defines the short form for"
APART = "answers giving a name the firm another name in its quote already has"
ELSEWHERE = "answers giving a name to a firm without it that other filers' answers give to the firm that has it"
USUAL = "answers repeating a short form other filers' answers read as a firm"
SHORT = "answers naming a firm the filing does not for the short form of a group it names"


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


def _initials_of(short: str, entity: str) -> bool:
    """Whether a short form's letters fall in order in the firm's words from the first, each word giving at least its first
    letter: "TSMC" for Taiwan Semiconductor Manufacturing Company, but not "MTC" for Murata Manufacturing Co., which would
    skip a word."""
    def fits(letters: str, rest: Key) -> bool:
        if not letters:
            return True
        if not rest:
            return False
        word, at = rest[0], 0
        for used in range(1, len(letters) + 1):
            at = (word.find(letters[used - 1], at) if used > 1 else word.find(letters[0], 0, 1)) + 1
            if not at:
                return False
            if fits(letters[used:], rest[1:]):
                return True
        return False

    return fits("".join(c for c in short.lower() if c.isalnum()), tokens(entity))


def _shortens(short: Key, full: Key) -> bool:
    """Whether a name of several words is another's first words with some cut down: "HH-Grace" for "HuaHong Grace
    Semiconductor"."""
    return 1 < len(short) < len(full) and short[-1] == full[len(short) - 1] and any(a == b for a, b in zip(short, full)) \
        and all(a == b or a[0] == b[0] and _initials_of(a, b) for a, b in zip(short, full))


def _a_name_throughout(text: str) -> bool:
    """Whether no word is in lower case, as in "Weikeng Group", but not "Cinos' shareholders" or "Intel and AMD"."""
    return not any(word[:1].islower() for word in text.split())


def _short_forms(text: str, written: Key, given: Key) -> Iterator[Key]:
    """The short forms a filing's name shows to mean the firm it was read as: the first words both share, "Delta" for "Delta
    Electronics", and one the name itself defines, "Real Time Metrology Inc. (“RTM”)"."""
    for length in range(1, len(written)):
        if written[:length] != given[:length]:
            break
        yield written[:length]
    yield from short_forms.defined(text)


def _abbreviates(short: Key, full: Key) -> bool:
    """Whether each word is the full name's or its letters in order from the first: "Fairchild Semiconductor Intl" for
    "Fairchild Semiconductor International"."""
    def shortens(a: str, b: str) -> bool:
        rest = iter(b)
        return 1 < len(a) < len(b) and a[0] == b[0] and all(letter in rest for letter in a)

    return len(short) == len(full) > 1 and short != full and all(a == b or shortens(a, b) for a, b in zip(short, full))


def _written_words(text: str) -> list[str]:
    """The words as the text writes them, capitals kept."""
    return "".join(c if c.isalnum() else " " for c in text).split()


def _proper(text: str, used: Collection[str]) -> bool:
    """Whether every word is only ever a name, given every word the filings use: "Luxsan", but not "Customer A", as they
    also write "customer", nor "OEM", as they also write "OEMs". A word of one character marks a label, "Buyer B", even where
    the filings are too few to write "buyer"."""
    return all(len(word) > 1 and word.lower() not in used and f"{word}s" not in used for word in _written_words(text))


def checked(slots: Mapping[str, Mapping[str, Any]], answers: Answers, accepted: Mapping[str, str],
            shared: Collection[str] = frozenset(),
            definitions: Callable[[str], Mapping[Key, Collection[str]]] | None = None) -> tuple[dict[str, dict[str, Mapping[str, Any]]], Counter[str]]:
    """The answers with each contradicted one replaced, and how many each check replaced. `accepted` is each slot's
    acceptance time, so a name never takes a business from a later filing's answer. `shared` holds the first words that
    begin several listed firms' names (`load.shared_first_words`), which show neither that two firms are one group nor which
    firm a short form means. `definitions` gives the short forms each slot's filing defines (`short_forms.defined`)."""
    def uses() -> Iterator[tuple[str, str, Mapping[str, Any], str, Key, Mapping[str, Any]]]:
        for slot, found in answers.items():
            for ordinal, answer in found.items():
                link = slots[slot]["links"][int(ordinal)]
                written = short_forms.before_aside(link["counterparty"])
                yield slot, ordinal, link, written, words(written), answer

    used = {word for slot in slots.values() for link in slot["links"] for text in (link["quote"], link["counterparty"])
            for word in _written_words(text)}
    named = {slot: {words(short_forms.before_aside(link["counterparty"])) for link in slots[slot]["links"]} for slot in answers}
    owned = {slot: {tokens(short_forms.before_aside(link["counterparty"])) for link in slots[slot]["links"]
                    if link["role"] == "subsidiary"} for slot in answers}
    firms: dict[Key, list[tuple[str, str]]] = defaultdict(list)
    told: dict[tuple[str, Key], list[tuple[str, str]]] = defaultdict(list)
    asked: Counter[Key] = Counter()
    # By the whole name, legal form kept: "Analog Devices Foundation" is not another use of "Analog Devices".
    whole: Counter[Key] = Counter()
    whole_read: Counter[Key] = Counter()
    spelled: dict[str, list[tuple[str, str]]] = defaultdict(list)
    rivals: Counter[tuple[Key, Key]] = Counter()
    pairs: Counter[tuple[Key, Key]] = Counter()
    known: dict[Key, list[tuple[str, str]]] = defaultdict(list)
    families: dict[tuple[str, str], list[tuple[str, Key]]] = defaultdict(list)
    # The names a filing gives each firm its answers name.
    given_names: dict[tuple[str, Key], set[str]] = defaultdict(set)
    read_in: dict[tuple[Key, Key], set[tuple[str, str]]] = defaultdict(set)
    read_by: dict[tuple[Key, Key], set[str]] = defaultdict(set)
    filings: dict[str, set[str]] = defaultdict(set)
    # The short form a filing gives in parentheses after a name, `Taiwan Sumida Electronics, Inc. ("TSE")`, by filing.
    asides: dict[str, dict[Key, dict[Key, str]]] = defaultdict(lambda: defaultdict(dict))
    for slot, _, link, written, key, answer in uses():
        asked[key] += 1
        filings[link["issuer"]].add(slot)
        if answer["kind"] == "company":
            for aside in map(words, _ASIDE.findall(link["counterparty"])):
                if aside and aside not in (key, words(answer["entity"])):
                    asides[slot][aside][words(answer["entity"])] = answer["entity"]
        whole[tokens(written)] += 1
        whole_read[tokens(written)] += bool(answer["entity"])
        if answer["entity"]:
            given = words(answer["entity"])
            given_names[slot, given].add(written)
            read_in[key, given].add((slot, link["quote"]))
            read_by[key, given].add(link["issuer"])
            firms[key].append((accepted[slot], answer["entity"]))
            told[link["issuer"], key].append((accepted[slot], answer["entity"]))
            pairs[key, given] += 1
            rivals[key, given] += given in named[slot] and _rivals(written, given)
            if key and given and key[0] == given[0] and first_word(written) not in shared:
                families[link["issuer"], key[0]].append((accepted[slot], given))
            if answer["kind"] == "company":
                if given:
                    spelled[given[0]].append((accepted[slot], answer["entity"]))
                for short in _short_forms(link["counterparty"], key, given):
                    known[short].append((accepted[slot], answer["entity"]))

    def usual(key: Key, slot: str, written: str) -> str:
        """The firm most answers give the name in filings accepted by the slot's, else the name as written."""
        earlier = Counter(firm for at, firm in firms[key] if at <= accepted[slot])
        return earlier.most_common(1)[0][0] if earlier else written

    def commonly(slot: str, issuer: str, written: str, key: Key, given: Key) -> str | None:
        """The firm most answers so far read a short form as, where this one only repeats the short form: Advanced Micro
        Devices for "AMD". At least two other filers must be read so, as one filer's initials may be its own."""
        firm = usual(key, slot, written)
        if given != key or words(firm) == key or short_forms.long_form(written, firm) is None:
            return None
        meant = [at for at, found in firms[key] if at <= accepted[slot] and words(found) == words(firm)]
        return firm if 2 * len(meant) > asked[key] and len(read_by[key, words(firm)] - {issuer}) > 1 else None

    def before_renamed(slot: str, issuer: str, key: Key, entity: str) -> str | None:
        """The firm the filer's filings so far mostly give a name that this answer reads as the filer: a firm it bought
        and renamed, so "Quantum Research Group" became "Atmel Technologies Ireland"."""
        if not same_firm(entity, issuer) or same_firm(" ".join(key), issuer):
            return None
        firm = Counter(firm for at, firm in told[issuer, key] if at <= accepted[slot]).most_common(1)[0][0]
        return None if same_firm(firm, issuer) else firm

    def joined(slot: str, written: str) -> set[str]:
        """The firms earlier filings give the names a slash joins: Grace Semiconductor for "GRACE/HHNEC", and both firms
        for "IMFT/IMFS". A shared first word by itself says too little to name one."""
        parts = written.split("/")
        keys = {words(part): part for part in parts if len(parts) > 1 and words(part)}
        return {usual(key, slot, "") for key, part in keys.items() if 2 * len(firms[key]) > asked[key]
                and not (len(key) == 1 and first_word(part) in shared)} - {""}

    meanings: dict[tuple[str, Key], dict[Key, str]] = {}

    def meaning(slot: str, key: Key) -> dict[Key, str]:
        """The firms one filing defines a short form for, as its answers read the names it gives in full."""
        if (slot, key) not in meanings:
            meant = dict(asides[slot].get(key, {}))
            longs = {words(full) for full in (definitions(slot).get(key, ()) if definitions else ())} - {()}
            for ordinal, answer in answers[slot].items() if longs else ():
                full = words(short_forms.before_aside(slots[slot]["links"][int(ordinal)]["counterparty"]))
                # The words before a definition can miss the start of the name: "Building Administration" of "Maskhouse Building
                # Administration".
                if full != key and answer["entity"] and any(full[-len(long):] == long for long in longs):
                    meant[words(answer["entity"])] = answer["entity"]
            meanings[slot, key] = meant
        return meanings[slot, key]

    def defined(slot: str, issuer: str, written: str, entity: str) -> str | None:
        """The firm the filing itself defines the short form for, or else the filer's last earlier filing that defines it, where
        that filing also names the firm in full and that name was read as another firm than `entity`: Tejas Silicon for Atmel's
        "TSI", read as TSMC, and Taiwan Sumida Electronics for a later "TSE" of Monolithic Power. A short form other filers use
        as the firm's name is left alone: "ZTE", which one filing defines as Zhongxing Telecommunications Equipment."""
        key, given = words(written), words(entity)
        # A name that ends in what may be a legal form, "ATIC II", is not the short form the rest of it is.
        if tokens(written) != key or given == key and read_by[key, given] != {issuer}:
            return None
        so_far = sorted((at for at in filings[issuer] if accepted[at] <= accepted[slot]),
                        key=lambda at: (at == slot, accepted[at], at), reverse=True)
        meant = next(filter(None, (meaning(at, key) for at in so_far)), {})
        firm = next(iter(meant.values())) if len(meant) == 1 else None
        # An answer that names the filer for its joint venture, "PDMC" of Photronics, would make the link one to itself.
        return firm if firm and not same_firm(firm, entity) and not same_firm(firm, issuer) else None

    def bears(text: str, entity: str) -> bool:
        """Whether a written name reads as the firm's own: its first words, or its letters in order, "HLMC" for "Shanghai
        Huali Microelectronics Corporation"."""
        return same_firm(text, entity) or short_forms.long_form(text, entity) is not None

    def another_has_it(key: Key, written: str, given: Key, entity: str) -> bool:
        """Whether every quote this name was read as the firm in also holds another name that is plainly the firm's, which
        this one is not: "HH-Grace" beside "HLMC", both read as Shanghai Huali. A list names each firm once. Beside the firm's
        name in full, though, a short name may be its other one, "Foxconn" for Hon Hai, so only a name in full is another firm."""
        full = legal_form(written) is not None
        plainly = same_firm(written, entity) or _initials_of(written, entity)
        return written.split()[0] != entity.split()[0] and not plainly and all(
            any(words(other) != key and (full or words(other) != given) and bears(other, entity)
                for other in given_names[slot, given] if other in quote)
            for slot, quote in read_in[key, given])

    def filing_firm(slot: str, key: Key) -> str | None:
        """The one firm a filing names in full by a name whose first words this name cuts down (`_shortens`)."""
        meant = {}
        for ordinal, answer in answers[slot].items():
            if answer["entity"] and _shortens(key, words(short_forms.before_aside(slots[slot]["links"][int(ordinal)]["counterparty"]))):
                meant[words(answer["entity"])] = answer["entity"]
        return next(iter(meant.values())) if len(meant) == 1 else None

    def named_elsewhere(slot: str, issuer: str, written: str, key: Key, entity: str) -> str | None:
        """The firm whose name holds the written one and that most answers so far, at least two other filers' among them, give
        it, where this answer's firm shares no word with it: Koninklijke Philips for a "Philips" read as NXP."""
        given = words(entity)
        if set(key) & set(given) or bears(written, entity) or tokens(written) != key:
            return None
        firm = usual(key, slot, written)
        meant = words(firm)
        return firm if meant != given and set(key) <= set(meant) and len(read_by[key, meant] - {issuer}) > 1 \
            and 2 * pairs[key, meant] > asked[key] else None

    out: dict[str, dict[str, Mapping[str, Any]]] = {slot: dict(found) for slot, found in answers.items()}
    counts: Counter[str] = Counter()
    groups: dict[str, dict[Key, str]] = defaultdict(dict)
    for slot, ordinal, link, written, key, answer in uses():
        # A name with no words of its own, such as "Company A", says nothing about the next one.
        if not key:
            continue
        given = words(answer["entity"])
        entity = None
        if not answer["entity"]:
            if answer["kind"] != "not_a_business" and 2 * len(firms[key]) > asked[key] and not short_forms.described(written):
                entity, check = usual(key, slot, written), DROPPED
            elif answer["kind"] == "not_a_business" and whole[tokens(written)] - 1 == whole_read[tokens(written)] > 1:
                entity, check = usual(key, slot, written), SLIP
            elif answer["kind"] == "unnamed" and first_word(written) not in shared and _a_name_throughout(written):
                full = known.get(key) or [(at, firm) for at, firm in spelled[key[0]] if _abbreviates(key, words(firm))]
                if full:
                    meant = {words(firm): firm for at, firm in full if at <= accepted[slot]}
                    entity, check = next(iter(meant.values())) if len(meant) == 1 else written, KNOWN
                elif _proper(written, used):
                    entity, check = usual(key, slot, written), PROPER
            elif answer["kind"] == "several" and _a_name_throughout(written):
                # A group is several firms by the model's reading, but one counterparty by the filing's.
                group = {firm for at, firm in families[link["issuer"], key[0]] if at <= accepted[slot]}
                if len(group) > 1:
                    entity, check = written, FAMILY
                    groups[slot][key] = written
                elif tokens(written) in owned[slot]:
                    entity, check = written, OWNED
                elif len(parts := joined(slot, written)) == 1:
                    # With two known, one link cannot stand for both.
                    entity, check = parts.pop(), JOINED
        elif link["role"] == "competitor" and given == words(link["issuer"]) != key:
            entity, check = written, SELF
        elif answer["kind"] == "company" and (firm := before_renamed(slot, link["issuer"], key, answer["entity"])):
            entity, check = firm, RENAMED
        elif 2 * rivals[key, given] > pairs[key, given]:
            entity, check = written, SIBLING
        elif answer["kind"] == "company" and (firm := defined(slot, link["issuer"], written, answer["entity"])):
            entity, check = firm, DEFINED
        elif answer["kind"] == "company" and another_has_it(key, written, given, answer["entity"]):
            entity, check = filing_firm(slot, key) or written, APART
        elif answer["kind"] == "company" and (firm := commonly(slot, link["issuer"], written, key, given)):
            entity, check = firm, USUAL
        elif answer["kind"] == "company" and (firm := named_elsewhere(slot, link["issuer"], written, key, answer["entity"])):
            entity, check = firm, ELSEWHERE
        if entity is not None:
            out[slot][ordinal] = {"kind": "company", "entity": entity}
            counts[check] += 1

    # With no firm to give for a group, the model may make one up for its short form: "Weikeng Electronics" for "Weikeng".
    for slot, ordinal, _, _, key, _ in uses():
        given = words(out[slot][ordinal]["entity"])
        if not key or key == given or given[:len(key)] != key or given in named[slot]:
            continue
        longer = [group for name, group in groups.get(slot, {}).items() if name != key and name[:len(key)] == key]
        if len(longer) == 1:
            out[slot][ordinal] = {"kind": "company", "entity": longer[0]}
            counts[SHORT] += 1
    return out, counts
