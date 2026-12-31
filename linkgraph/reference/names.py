"""The production key of a firm's name: its lower-case words, without punctuation, "the", or the ISO 20275 legal forms
(`legal_forms`) at its end.

Forms go only from the end, as many as there are, so "Hon Hai Precision Industry Co., Ltd." loses both while "AG", "SA" and
"Co" stay where they are words or parts of a name. The scorers keep the frozen `annotation/score_relations.words` on purpose,
so recorded scores stay comparable.
"""

from __future__ import annotations

import re
from typing import Sequence

from . import legal_forms


def _tokens(name: str) -> tuple[str, ...]:
    return tuple(w for w in re.sub(r"[^a-z0-9& ]", " ", name.lower()).split() if w != "the")


def _split(key: Sequence[str]) -> tuple[tuple[str, ...], list[tuple[str, ...]]]:
    """The key without its legal forms, and those forms from the last inwards, each the longest that fits."""
    forms_table = legal_forms.table()
    endings, longest = forms_table.endings, forms_table.longest
    stem, forms = tuple(key), []
    while stem:
        form = next((stem[-n:] for n in range(min(longest, len(stem)), 0, -1) if stem[-n:] in endings), None)
        if form is None:
            break
        forms.append(form)
        stem = stem[:-len(form)]
    return stem, forms


def tokens(name: str) -> tuple[str, ...]:
    """A name's lower-case words, legal forms kept: the key before `words` takes its forms off."""
    return _tokens(name)


def without_legal_form(key: Sequence[str]) -> tuple[str, ...]:
    """A key of name words without the legal forms at its end; a key without one is returned unchanged."""
    return _split(key)[0]


def words(name: str) -> tuple[str, ...]:
    return without_legal_form(_tokens(name))


def legal_form(name: str) -> tuple[str, ...] | None:
    """The legal form the name ends in, the longest the list has: "Co., Ltd." where it is listed whole, else "Ltd."."""
    forms = _split(_tokens(name))[1]
    return forms[0] if forms else None


def legal_forms_of(name: str) -> list[tuple[str, ...]]:
    """Every legal form `words` takes off the name's end."""
    return _split(_tokens(name))[1]


def _singular(name: str) -> tuple[str, ...]:
    return tuple(w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words(name))


def first_word(name: str) -> str | None:
    """The name's first word in the singular, as `same_firm` compares it: "Banks" gives "bank"."""
    singular = _singular(name)
    return singular[0] if singular else None


def same_firm(a: str, b: str) -> bool:
    """One name is the other, or its first words, ignoring a trailing plural "s": a filing that writes both "Applied
    Material" and "Applied Materials" means one firm."""
    x, y = _singular(a), _singular(b)
    if not x or not y:
        return False
    short, long = sorted((x, y), key=len)
    return long[:len(short)] == short


def one_slip(a: str, b: str) -> bool:
    """Whether two words differ by one letter added, dropped or changed, or by two neighbours swapped."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    start = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    if len(a) != len(b):
        short, long = sorted((a, b), key=len)
        return short[start:] == long[start + 1:]
    return a[start + 1:] == b[start + 1:] or a[start + 2:] == b[start + 2:] and a[start:start + 2] == b[start:start + 2][::-1]
