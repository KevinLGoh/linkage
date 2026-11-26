"""Cleaning of cell text into figures, and the rounding arithmetic that compares printed figures."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from ._units import CURRENCY_SYMBOL_RE


SPLIT_OPEN_RE = re.compile(r"^\s*[$\u20ac\u00a3\u00a5\u20b9\u20a9]?\s*\(\s*[\d.,\s]*\d[\d.,\s]*\s*$")


def _split_closing(row: list[dict[str, Any]], c: int, locale: str) -> tuple[str, int]:
    """
    The text of the closing cell after cell `c`, and its column, where the two are one figure set in two cells: a
    negative, "(623" and ")", or a negative percentage, "(4" and ")%" or "(21.0" and "%)". Otherwise ("", c). Only a
    closing cell that is exactly one of these completes the figure, so an unmatched "(" stays text rather than becoming
    a guessed negative. Northern Trust and Walmart print their falls in percent as "(4" | ")%", and each was lost.
    Empty spacer cells may stand between the two, and nothing else: Southern Power prints its statutory rate "(21.0 |
    | %)", and the bare rates below it were taken for millions.
    """
    if not SPLIT_OPEN_RE.match(row[c]["text"].replace("\u00a0", " ")):
        return "", c
    after = next((k for k in range(c + 1, len(row)) if row[k]["origin"] and (row[k]["text"] or "").replace("\u00a0", " ").strip()), None)
    if after is None:
        return "", c
    text = row[after]["text"].replace("\u00a0", " ").strip()
    if text not in (")", ")%", "%)"):
        return "", c
    kind = "number" if text == ")" else "percent"
    return (text, after) if clean_cell(row[c]["text"] + text.replace("%)", ")%"), "", locale)["value_type"] == kind else ("", c)


_STRIPPABLE = "$\u20ac\u00a3\u00a5\u20b9\u20a9%() "

# Only bracketed digits are footnote markers. The previous version also treated
# a trailing "(N)" as a footnote, which silently turned the single-digit
# negative (2) into a blank while (12) parsed correctly as -12.
FOOTNOTE_RE = re.compile(r"\[\d+\]")

DASHES = {"\u2014", "\u2013", "\u2012", "-", "\u2212", ""}

# Locale patterns. "1.234,56" is 1234.56 in most of Europe and 1.23456 if you
# strip commas as thousands separators. The distinction that matters is not
# which separator appears but whether the shape settles the question:
#
#   1.234,56    settles it: comma is the decimal separator
#   1,234.56    settles it: dot is the decimal separator
#   1.234.567   settles it: two dot groups cannot be a decimal point
#   1,234,567   settles it: two comma groups cannot be a decimal point
#   1.234       does not: 1234 under one convention, 1.234 under the other
#   1,234       does not: 1234 under one convention, 1.234 under the other
#   1,23        does not: comma cannot be grouping, but that alone proves little
#
# Only the first four are evidence. The rest are decided by the table's
# established locale, or by the documented default when it has none.
_COMMA_DECIMAL_RE = re.compile(r"^\d{1,3}(\.\d{3})+(,\d+)?$|^\d+,\d+$")
_DOT_GROUPED_RE = re.compile(r"^\d{1,3}(\.\d{3}){2,}$")
_COMMA_GROUPED_RE = re.compile(r"^\d{1,3}(,\d{3}){2,}$")
_SINGLE_DOT_GROUP_RE = re.compile(r"^[1-9]\d{0,2}\.\d{3}$")
_SINGLE_COMMA_GROUP_RE = re.compile(r"^[1-9]\d{0,2},\d{3}$")
_THOUSANDS_RE = re.compile(r"^\d{1,3}(,\d{3})*(\.\d+)?$")

# A period label is the strongest non-<th> header signal. It must match the
# whole cell or a recognisable date phrase, not merely contain a digit run:
# a loose "contains 2025" rule would classify the value 20250 as a header.
# "shares purchased1", "Payout ratio2,3": footnote marks fused to a word by
# filers that do not use <sup>. Removed only when attached to a letter or a
# closing parenthesis, so "5.9 years" and "12 Months" keep their digits.
_FOOTNOTE_MARK_RE = re.compile(r"(?<=[A-Za-z)\u20ac%])\d{1,2}(?:\s*(?:,|&|and)\s*\d{1,2})*(?=\s|$)")


def _strip_footnote_marks(text: str) -> str:
    return _FOOTNOTE_MARK_RE.sub("", text or "")


# A note mark set apart after a word, "repurchased (1)" or "Fair value (2)(3)". Only after a letter, so "(1)" alone and
# "(1,565)" stay figures.
_SET_APART_MARK_RE = re.compile(r"(?<=[A-Za-z])(?:\s*[(\[]\d{1,2}[)\]])+")
# A note mark in a cell of its own, "(3)". Whether it is a mark or a negative is decided by its column and its row
# (_is_note_mark).
_LONE_MARK_RE = re.compile(r"^\(\d{1,2}\)$")


def _as_note_reference(parsed: dict[str, Any]) -> dict[str, Any]:
    """A cell that refers to a note: kept as text with its raw reference, never an amount (D35)."""
    return {**parsed, "value_type": "text", "display_value": None, "unit": "", "currency_symbol": "",
            "flags": [*parsed["flags"], "note_reference"]}


YEAR_TOKEN_RE = re.compile(r"\b(?:19|20)\d{2}\b")
# A column heading that is a period and nothing else: "2024", "December 31, 2024".
_PERIOD_HEADING_RE = re.compile(r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2},?\s+)?(?:19|20)\d\d", re.IGNORECASE)
PERIOD_LABEL_RE = re.compile(
    r"^(?:(?:fy|cy|q[1-4])\s*)?(?:19|20)\d{2}$"
    r"|^(?:19|20)\d{2}\s*(?:[-/]\s*(?:19|20)?\d{2})?$"
    r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2},?\s*(?:19|20)\d{2}"
    r"|(?:months?|weeks?|days?)\s+ended"
    r"|years?\s+ended|quarters?\s+ended|periods?\s+ended|as\s+of\b",
    re.IGNORECASE,
)


# ================================================================ cell values

def _tidy(value: Decimal) -> Decimal:
    """Drop a meaningless exponent without losing precision."""
    normalised = value.normalize()
    if normalised == normalised.to_integral_value():
        try:
            return normalised.quantize(Decimal(1))
        except InvalidOperation:
            return normalised
    return normalised


def locale_evidence(text: str) -> str | None:
    """
    What one cell proves about the table's number format, if anything.

    Only shapes carrying both separators, or two or more groups of one
    separator, are evidence. A single group proves nothing: "1.234" is 1234 in
    Europe and 1.234 in the US, and treating it as evidence let a table infer
    the wrong convention and then apply it to every genuinely ambiguous cell.
    """
    body = (text or "").replace(" ", "").replace("\u00a0", "")
    # A cell is evidence only if it holds exactly one number. Stripping every
    # non-separator character from prose fuses separate numbers into one token:
    # "$0.00001 par value: 12,600,000 shares authorized; 4,754,986 and
    # 5,126,201 shares issued" collapsed to ",0.0000112,600,0004,754,9865,126,201,"
    # which "contains both separators with a comma last" and voted comma-decimal
    # for Apple's FY2018 balance sheet (v2.10, D1). Numeric runs are therefore
    # isolated first, and a cell with more than one is prose, not evidence.
    runs = re.findall(r"\d[\d.,]*", body)
    if len(runs) != 1:
        return None
    body = runs[0].strip(".,")
    if not any(ch.isdigit() for ch in body):
        return None
    if "," in body and "." in body:
        return "comma_decimal" if body.rfind(",") > body.rfind(".") else "dot_decimal"
    if _DOT_GROUPED_RE.match(body):
        return "comma_decimal"          # repeated dot grouping implies comma decimals
    if _COMMA_GROUPED_RE.match(body):
        return "dot_decimal"            # repeated comma grouping implies dot decimals
    return None


def _to_decimal(text: str, locale: str = "") -> tuple[Decimal | None, list[str]]:
    """
    Parse a numeric string, refusing rather than guessing on locale ambiguity.

    locale is the table's convention, "comma_decimal" or "dot_decimal", and is
    consulted only where the cell alone is ambiguous. Where the cell is
    unambiguous the cell wins, because a stray "1,234.56" in an otherwise
    European table is far more likely to be a US-format figure than a parsing
    accident.
    """
    flags: list[str] = []
    body = text.replace(" ", "").replace("\u00a0", "")

    if "," in body and "." in body:
        if body.rfind(",") > body.rfind("."):
            flags.append("locale_comma_decimal")
            body = body.replace(".", "").replace(",", ".")
        else:
            body = body.replace(",", "")

    elif "." in body:
        if _DOT_GROUPED_RE.match(body):
            flags.append("locale_dot_grouped")
            body = body.replace(".", "")
        elif _SINGLE_DOT_GROUP_RE.match(body) and locale == "comma_decimal":
            # "1.234" is grouping only where the table has established that
            # dots group. Otherwise the dot is a decimal point and the value is
            # left alone, which is what stopped 0.375 becoming 375.
            flags.append("locale_dot_grouped")
            body = body.replace(".", "")

    elif "," in body:
        single_comma = body.count(",") == 1
        if _COMMA_GROUPED_RE.match(body):
            body = body.replace(",", "")
        elif _SINGLE_COMMA_GROUP_RE.match(body):
            # "1,234" is 1234 under the dot-decimal convention and 1.234 under
            # the comma-decimal one. The table decides; the documented default
            # is dot-decimal, which is what EDGAR filings overwhelmingly use.
            if locale == "comma_decimal":
                flags.append("locale_comma_decimal")
                body = body.replace(",", ".")
            else:
                body = body.replace(",", "")
        elif _THOUSANDS_RE.match(body):
            body = body.replace(",", "")
        elif _COMMA_DECIMAL_RE.match(body) and single_comma:
            # Shapes like "1,23": the comma cannot be a thousands separator,
            # but that alone does not establish a locale, so the table's
            # inference decides and its absence is a refusal.
            if locale == "comma_decimal":
                flags.append("locale_comma_decimal")
                body = body.replace(",", ".")
            elif locale == "dot_decimal":
                return None, ["malformed_grouping"]
            else:
                return None, ["ambiguous_separator"]
        else:
            return None, ["ambiguous_separator"]

    try:
        return Decimal(body), flags
    except InvalidOperation:
        return None, flags


_FIGURE_RUN_RE = re.compile(r"\d[\d.,]*")


def clean_cell(text: str, footnote: str = "", locale: str = "") -> dict[str, Any]:
    """
    Interpret one rendered cell.

    A "$" sets currency_symbol, not a currency. The symbol is shared by the US,
    Canada, Australia, Hong Kong, Singapore and others, and 20-F filers use it
    for their own currency, so equating it with USD is a guess dressed up as
    data. unit stays empty until something states the currency outright.

    Nothing is discarded: the flags record that a bracket meant a negative or
    that a percent sign was stripped, which is what lets a facts CSV keep a
    percentage distinguishable from a dollar figure.

    A dash-like cell becomes blank, never zero. In an untagged table a dash can
    mean nil, not applicable, immaterial or not disclosed, and the character
    alone does not say which. (An Inline XBRL fact with a fixed-zero transform
    is a different case entirely, handled in ixbrl.py.)

    A cell that holds more than one figure is text, never one number made of them.
    """
    raw = (text or "").replace("\u00a0", " ").strip()
    out: dict[str, Any] = {
        "raw_text": raw,
        "display_value": None,
        "unit": "",
        "currency_symbol": "",
        "value_type": "empty",
        "footnote": footnote,
        "flags": [],
    }
    if not raw:
        return out

    body = FOOTNOTE_RE.sub("", raw).strip()
    if body in DASHES or body.strip(_STRIPPABLE).strip() in DASHES:
        out["value_type"] = "blank"
        out["flags"].append("dash_or_empty")
        return out
    # Counted before the signs and spaces between figures are taken out. Capital One stacks four weighted averages
    # in one cell, "6% 7% 1% 55%", which read as 671.55 percent; Shell and BP list pages, "89 135" and "240, 391".
    # A space between digits is never taken for a thousands separator.
    several_figures = len(_FIGURE_RUN_RE.findall(body)) > 1

    negative = False
    if body.startswith("(") and body.endswith(")"):
        negative = True
        body = body[1:-1]
        out["flags"].append("paren_negative")
    symbol = CURRENCY_SYMBOL_RE.search(body)
    if symbol:
        # Whatever symbol was actually printed, not just "$". An IFRS filer's
        # "€ 1.234" used to fall through to value_type=text and lose the number
        # entirely, because only the dollar sign was ever stripped.
        out["currency_symbol"] = symbol.group(0)
        out["flags"].append("currency_symbol")
    if "%" in body:
        out["unit"] = "percent"
        out["flags"].append("percent")

    body = CURRENCY_SYMBOL_RE.sub("", body).replace("%", "").strip()
    if body.startswith("(") and body.endswith(")"):
        negative = True
        body = body[1:-1].strip()
        if "paren_negative" not in out["flags"]:
            out["flags"].insert(0, "paren_negative")

    if body.startswith(("-", "\u2212")):
        negative = True
        body = body[1:].strip()
    body = body.lstrip("+")

    if several_figures or not re.fullmatch(r"[\d.,\s\u00a0]+", body) or not any(ch.isdigit() for ch in body):
        out["value_type"] = "text"
        return out

    value, flags = _to_decimal(body, locale)
    out["flags"].extend(flags)
    if value is None:
        unresolved = {"ambiguous_separator", "malformed_grouping"} & set(flags)
        out["value_type"] = "unparsed_numeric" if unresolved else "text"
        return out

    out["display_value"] = -value if negative else value
    out["value_type"] = "percent" if out["unit"] == "percent" else "number"
    return out


def is_bare_year(text: str) -> bool:
    return bool(YEAR_TOKEN_RE.fullmatch((text or "").strip()))


MAX_TAG_POWER = 15      # a figure shown in thousands of trillions: no filing tags more, and a larger one is a mistake


def _tag_power(cell: dict[str, Any]) -> int | None:
    """The power of ten a cell's figure is shown in, by the Inline XBRL tag on it: 6 for millions, 0 for the figure as
    it is, -2 for one shown in hundredths. None for a cell with no tag, with two, or with a scale that is not one a
    filing uses."""
    tag = cell.get("ix")
    if not tag:
        return None
    try:
        power = int(tag["scale"] or 0)
    except ValueError:
        return None
    return power if power == -2 or 0 <= power <= MAX_TAG_POWER else None


def _tagged_percentage(cell: dict[str, Any]) -> bool:
    """
    Whether a cell's tag says its figure is a percentage: it is shown in hundredths, and its unit is a ratio.

    Hundredths alone are not enough. BP gives its dividends in pence per share and its earnings in cents per share,
    each tagged in hundredths of a pound or a dollar per share, and all 43 were read as percentages. So the unit is
    looked up where the filing defines it. An exhibit is a document of its own and leaves its units to
    the main one: there the unit is not known, and the figure is taken for a percentage unless its unit's name says
    it is money or per share, as every such figure in the corpus is (Wells Fargo's yields, 405 of them).
    """
    if _tag_power(cell) != -2:
        return False
    tag = cell["ix"]
    if tag.get("kind"):
        return tag["kind"] == "ratio"
    return not re.search(r"share|usd|eur|gbp|jpy|cny|chf|cad", tag.get("unit", ""), re.IGNORECASE)


def _rounding_interval(printed: Decimal) -> tuple[Decimal, Decimal]:
    """The values that round to a printed figure at its own places: 6 stands for 5.5 to 6.5, 2.47 for 2.465 to 2.475."""
    half = Decimal(5).scaleb(printed.as_tuple().exponent - 1)
    return printed - half, printed + half


def _change_interval(newer: Decimal, older: Decimal) -> tuple[Decimal, Decimal] | None:
    """The percentage changes from older to newer over the values each printed figure stands for, or None where older
    may be nought. A change from a figure below nought is measured against its size: Optum Health's 7,770 to (278) is
    (104)."""
    low_new, high_new = _rounding_interval(newer)
    low_old, high_old = _rounding_interval(older)
    if low_old <= 0 <= high_old:
        return None
    changes = [(new - old) / abs(old) * 100 for new in (low_new, high_new) for old in (low_old, high_old)]
    return min(changes), max(changes)


def _overlaps(one: tuple[Decimal, Decimal] | None, other: tuple[Decimal, Decimal]) -> bool:
    return one is not None and one[0] <= other[1] and other[0] <= one[1]


def _difference_scales(newer: Decimal, older: Decimal, change: Decimal) -> set[int]:
    """The scales at which a printed change may be the difference between two figures: 1 for points, or 100 for basis
    points of figures printed with places, as rates are: Capital One's "0.35 | 0.99 | (64)". A difference has no more
    places than its figures, so Johnson & Johnson's "(0.1)" between 697 and 698 is no difference."""
    low_new, high_new = _rounding_interval(newer)
    low_old, high_old = _rounding_interval(older)
    places = max(-newer.as_tuple().exponent, -older.as_tuple().exponent)
    printed_places = -change.as_tuple().exponent
    scales = ([1] if printed_places <= places else []) + ([100] if places and printed_places <= max(places - 2, 0) else [])
    return {scale for scale in scales
            if _overlaps(((low_new - high_old) * scale, (high_new - low_old) * scale), _rounding_interval(change))}
