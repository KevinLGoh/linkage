"""The short forms a filing defines for the names it uses: `Taiwan Semiconductor Manufacturing Company Limited ("TSMC")`,
`GLOBALFOUNDRIES Inc. (GF)`.

A short form is the text in parentheses after a name, quoted or not. It counts as defined only when its letters occur in
the words before it, in order, the first at the start of a word: the long-form match of Schwartz and Hearst (2003, "A
simple algorithm for identifying abbreviation definitions in biomedical text"), whose window of words it also keeps. The
long form runs from that word to the parenthesis. So "(the WSA)" after "Wafer Supply Agreement" is a definition, of
something no registrant is called, and "(Note 5)" or "(formerly known as TJ Texas, Inc.)" is none.
"""

from __future__ import annotations

import re

from ..reference.names import tokens, words

# Quoted, a short form may be several words ("ST Micro"); unquoted, only one, as an unquoted phrase is usually an aside.
_DEFINED = re.compile(r"\(\s*(?:the\s+)?(?:[\"“]\s*([^\"“”()]{1,60}?)\s*[\"”]|([A-Za-z0-9][\w&.\-]*))\s*\)")
_POSSESSIVE = re.compile(r"['’]s$")
# "its", never "their", which would follow two firms. Words may stand before "affiliates" only after "its", so "Toshiba and
# Panasonic affiliates" keeps both firms.
_AFFILIATES = re.compile(r"(?<=\S)(?:,?\s+(?:and/or|and|or|including)|,)\s+(?:(?:(?:over\s+)?[\w,]+\s+of\s+)?its\s+"
                         r"(?:[\w.-]+\s+){0,2})?(?:affiliates|subsidiaries)(?:\s+(?:and|or)\s+(?:affiliates|subsidiaries))?"
                         r"[\s,]*$", re.IGNORECASE)
_AFFILIATES_LENGTH = 100        # characters before a parenthesis searched for such an ending
_KINDS_OF_FIRM = frozenset({"oems", "odms", "idms", "osats", "foundries", "customers", "distributors", "resellers", "suppliers",
                            "vendors", "manufacturers"})
_LOWER_CASE_WORD = re.compile(r"[a-z][a-z-]*")
_INITIALISM_OF_A_KIND = re.compile(r"(?:OEM|ODM|IDM|OSAT)s?")


def _window(short: str) -> int:
    return min(len(short) + 5, len(short) * 2)


def _clause_before(text: str, end: int, count: int) -> str:
    """At most the last `count` words of `text[:end]`, and none before a parenthesis or semicolon, found from `end`
    backwards so a long document is never copied."""
    at, seen = end, 0
    while at > 0 and seen <= count and text[at - 1] not in "();":
        at -= 1
        if text[at].isspace() and at + 1 < end and not text[at + 1].isspace():
            seen += 1
    return text[at:end]


def long_form(short: str, before: str) -> str | None:
    """The words at the end of `before` that `short` abbreviates, or None where its letters are not there in order."""
    letters = [c.lower() for c in short if c.isalnum()]
    if not letters:
        return None
    text = " ".join(before.split()[-_window(short):])
    at = len(text) - 1
    for i in range(len(letters) - 1, -1, -1):
        # The first letter must begin a word; the others may fall anywhere.
        while at >= 0 and (text[at].lower() != letters[i] or (i == 0 and at > 0 and text[at - 1].isalnum())):
            at -= 1
        if at < 0:
            return None
        at -= 1
    start = text.rfind(" ", 0, at + 2) + 1
    found = _POSSESSIVE.sub("", text[start:].strip(" ,"))
    return found or None


def without_affiliates(name: str) -> str:
    """The firm named, where the name ends by counting its affiliates or subsidiaries with it: "Arrow Electronics, Inc." for
    "Arrow Electronics, Inc. including its affiliates"."""
    return _AFFILIATES.sub("", name)


def defined(text: str) -> dict[tuple[str, ...], set[str]]:
    """Each short form the text defines, keyed as a mention is (`reference.names.words`), to the long forms it is given."""
    out: dict[tuple[str, ...], set[str]] = {}
    for match in _DEFINED.finditer(text):
        short = match.group(1) or match.group(2)
        # Unquoted, only a capitalised form is a name's: "(GF)", never "(benefit)" or "(1)".
        if not match.group(1) and not any(c.isupper() for c in short):
            continue
        tail = text[max(0, match.start() - _AFFILIATES_LENGTH):match.start()]
        end = match.start() - len(tail) + len(without_affiliates(tail))
        full = long_form(short, _clause_before(text, end, _window(short)))
        key = words(short)
        if full and key and words(full) != key:
            out.setdefault(key, set()).add(full)
    return out


def expanded(name: str, definitions: dict[tuple[str, ...], set[str]]) -> str:
    """The long form a filing gives for `name`, so its short form and its full name read as one firm: "GF" for
    "GLOBALFOUNDRIES Inc.", or "Ajax Foresight Global Manufacturing Sdn", cut short inside the long form "Ajax Foresight
    Global Manufacturing Sdn. Bhd.". The name as it is where the filing defines nothing for it, or more than one firm.

    A short form whose words already begin its long form is the same firm named more briefly, so it stays as it is:
    "GlobalFoundries" defined for "GLOBALFOUNDRIES Singapore Pte. Ltd." keeps the shorter name every filing uses."""
    key = words(name)
    if not key:
        return name
    # Spellings of one long form are one firm; the first in sorted order names it, so the choice never depends on set order.
    longs: dict[tuple[str, ...], str] = {}
    for full in sorted(definitions.get(key, ())):
        if words(full)[:len(key)] != key:
            longs.setdefault(words(full), full)
    if len(longs) == 1:
        return next(iter(longs.values()))
    written = tokens(name)
    cut_short: dict[tuple[str, ...], str] = {}
    for full in sorted(full for fulls in definitions.values() for full in fulls):
        if len(written) < len(tokens(full)) and tokens(full)[:len(written)] == written and written[:len(words(full))] == words(full):
            cut_short.setdefault(words(full), full)
    return next(iter(cut_short.values())) if len(cut_short) == 1 else name


def only_long_form(name: str, definitions: dict[tuple[str, ...], set[str]]) -> str:
    """The one firm's long form a filing gives for `name`, a single word, even where `name` begins it, which
    `expanded` leaves alone: "Arrow Electronics, Inc." for "Arrow". The name as it is where the filing gives none, or more
    than one firm's, or where it has more words: "UBS AG" is not the "UBS" a filing defines as UBS Bank USA."""
    if len(tokens(name)) != 1:
        return name
    fulls = sorted(definitions.get(words(name), ()))
    return fulls[0] if len({words(full) for full in fulls}) == 1 else name


def before_aside(name: str) -> str:
    """The name before its first parenthesis, where words come before it: "Taiwan Semiconductor Manufacturing Company
    Limited ("TSMC")", "Wolfspeed, Inc. (f/k/a Cree)" and "Hon Hai Precision Industry Co., Ltd. ("Foxconn"), its affiliates"
    are each the firm named before the parenthesis. The text in it defines a short form, or is an aside, not the name."""
    cut, _, rest = name.partition("(")
    cut = cut.rstrip(" ,;:-")
    inside = rest.split(")", 1)[0].strip(" \"“”'‘’")
    # "our largest end customer (Apple)": a description, in lower case, before a capitalised name in the parenthesis.
    if words(cut) and not described(cut) or not (inside and words(inside) and not described(inside)):
        return cut if words(cut) else name
    return inside


def _is_kind_of_firm(name: str) -> bool:
    """Whether the text gives a kind of firm, not one firm: a first word in lower case and a plural kind last, "certain OEMs",
    or an initialism of a kind alone, "OEMs", which `before_aside` may find in "certain manufacturers (OEMs)". The kind alone
    would not do, as a firm's name may end in one, and nor would the lower case, as "ams AG" begins with it."""
    # Words, not one pattern: scanning long text for the pattern is quadratic, which tests/test_pattern_speed.py rejects.
    parts = name.strip(" .,;:").split()
    if len(parts) == 1:
        return _INITIALISM_OF_A_KIND.fullmatch(parts[0]) is not None
    return len(parts) > 1 and parts[-1].lower() in _KINDS_OF_FIRM and _LOWER_CASE_WORD.fullmatch(parts[0]) is not None


def described(name: str) -> bool:
    """Whether the text is a description rather than a name: a firm's name is written with capitals ("STMicroelectronics",
    "eBay"), and "third-party foundries" or "numerous smaller companies" has none. A possessive followed by a word in lower
    case describes others by their tie to the firm, "Apple's contract manufacturers", where a name that holds a possessive
    goes on in capitals, "Dick's Sporting Goods". Capitals do not make a name of a kind of firm, "certain OEMs"."""
    if not any(c.isupper() for c in name) or _is_kind_of_firm(name):
        return True
    parts = name.replace("’", "'").split()
    return any(word.endswith("'s") and following[:1].islower() for word, following in zip(parts, parts[1:]))


def shortened(name: str, definitions: dict[tuple[str, ...], set[str]]) -> str:
    """The short form a filing defines for `name`, where the short form begins it and so names the same firm more briefly:
    "ASML Holding N.V." defined as "ASML" reads as "ASML", so both spellings are one firm. The name as it is where no
    definition, or more than one short form, does that."""
    key = words(name)
    shorts = {words(short): short for short_key, fulls in definitions.items() for full in fulls
              for short in [" ".join(short_key)] if words(full) == key and key[:len(short_key)] == short_key and short_key != key}
    return next(iter(shorts.values())) if len(shorts) == 1 else name
