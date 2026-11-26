"""Scale and currency vocabulary that tables print in captions and cells."""

from __future__ import annotations

import re


SCALE_WORDS = {"thousands": 1_000, "millions": 1_000_000, "billions": 1_000_000_000}
# The subject of a scale phrase. "shares in thousands" is the common form;
# Apple writes "number of shares which are reflected in thousands", which
# v2.9.1 recorded as a second anonymous value scale (v2.10, D2). Any subject
# that names shares is normalised to "shares" by detect_scale; the count of
# declared scales, which is what decides whether normalisation is applied, is
# unchanged by this.
# A subject that names what is measured keeps counts of things and shares out of the scale, as "$" does: a count of
# warehouses is not sales and a count of properties is not square feet. Costco captions its table of warehouses
# "(Sales In Millions)", and the 25 warehouses it opened in 2026 were 25,000,000; Realty Income gives its properties
# "(square footage in thousands)", and 503 in Alabama were 503,000. "Sales" counts only as a caption's whole subject,
# just after its parenthesis: "unit sales in millions" counts things.
SCALE_RE = re.compile(
    r"(\$|(?:u\.?s\.?\s+)?dollars?|(?:number\s+of\s+)?shares(?:,?\s+(?:which|that)\s+are\s+"
    r"(?:reflected|presented|stated|shown|expressed))?|units|values|amounts|(?<=\()\s*sales|"
    r"(?:dollars\s+and\s+)?square\s+(?:footage|feet))?"
    r"\s*in\s+(thousands|millions|billions)",
    re.IGNORECASE,
)
# Abbreviated, caption-qualified scales: "in € m.", "in EUR m. (unless stated
# otherwise)", "in $ bn.", "in £ k". European filers write these on nearly
# every table (v2.13, Deutsche Bank). The "in" prefix and the currency are
# both required, so a free-standing "m" is never millions; the currency
# captured here also feeds currency resolution, so one caption cell
# establishes both.
ABBREV_SCALE_RE = re.compile(
    r"\bin\s+([\u20ac$\u00a3\u00a5]|EUR|USD|GBP|CHF|JPY)\s*(k|m|mn|bn)\b\.?",
    re.IGNORECASE,
)
ABBREV_SCALE_WORDS = {"k": 1_000, "m": 1_000_000, "mn": 1_000_000, "bn": 1_000_000_000}
# "(Millions of Dollars)", "(Thousands of Dollars, except per share amounts)":
# the reverse word order, used by Con Edison on 92 tables. Caption-qualified
# by the opening parenthesis, so "thousands of suits total billions of
# dollars" in prose is never a scale (v2.17).
REVERSE_SCALE_RE = re.compile(
    r"\(\s*(thousands|millions|billions)\s+of\s+(?:u\.?s\.?\s+)?dollars\b",
    re.IGNORECASE,
)
# Thousands written as "000s": "($000s, except for shares)", "(in $000s …)",
# "($ in 000s)", "(in 000's)". Caption-qualified: an opening parenthesis or
# "in" must precede it, so "000s" in prose is never a scale (v2.14).
THOUSANDS_000S_RE = re.compile(
    r"(?:\(\s*|\bin\s+)(\$?)\s*(?:in\s+)?000\s*['\u2019]?s\b",
    re.IGNORECASE,
)
# A currency is established by an explicit code or an explicit name. A symbol
# is recorded but does not establish one: "$" is used by the US, Canada,
# Australia, Hong Kong and Singapore among others, and a 20-F filer reporting
# in Canadian dollars prints exactly the same character as a 10-K filer.
CURRENCY_CODE_RE = re.compile(
    r"\b(USD|EUR|GBP|JPY|CAD|CHF|AUD|CNY|HKD|SGD|SEK|NOK|DKK|INR|BRL|MXN|KRW|ZAR|NZD)\b"
)
CURRENCY_WORD_RES = [
    (re.compile(r"\b(?:u\.?\s?s\.?|united\s+states)\s+dollars?\b", re.I), "USD"),
    (re.compile(r"\b(?:nt|new\s+taiwan)\s+dollars?\b", re.I), "TWD"),
    (re.compile(r"\bcanadian\s+dollars?\b", re.I), "CAD"),
    (re.compile(r"\baustralian\s+dollars?\b", re.I), "AUD"),
    (re.compile(r"\bhong\s+kong\s+dollars?\b", re.I), "HKD"),
    (re.compile(r"\bsingapore\s+dollars?\b", re.I), "SGD"),
    (re.compile(r"\beuros?\b", re.I), "EUR"),
    (re.compile(r"\bpounds?\s+sterling\b|\bbritish\s+pounds?\b", re.I), "GBP"),
    (re.compile(r"\bjapanese\s+yen\b", re.I), "JPY"),
    (re.compile(r"\bswiss\s+francs?\b", re.I), "CHF"),
    (re.compile(r"\brenminbi\b|\bchinese\s+yuan\b|\brmb\b", re.I), "CNY"),
]
# Longest match first: a prefixed dollar is not a dollar. TSMC prints "NT$"
# and "US$"; with the bare "$" alone in the vocabulary the prefix was lost,
# every symbol in the filing became "$", and a narrative sentence naming
# U.S. dollars put USD on a table whose every column says "(in NT$
# millions)" (row 12, v2.20, D26). Only the two observed prefixed forms are
# admitted; each denotes exactly one currency.
# Alibaba's grant-date fair values are quoted in HK$ (row 16, v2.22, D42):
# the third observed prefixed form, HKD/share in the instance.
CURRENCY_SYMBOL_RE = re.compile(r"NT\$|US\$|HK\$|[$\u20ac\u00a3\u00a5\u20b9\u20a9]")
PREFIXED_SYMBOL_CURRENCY = {"NT$": "TWD", "US$": "USD", "HK$": "HKD"}
PREFIXED_SYMBOL_RE = re.compile(r"NT\$|US\$|HK\$")
# "(623" or "$ (1,234.5": an opening parenthesis with a numeric body and no
# closing parenthesis. Completed only by a following cell that is exactly ")".
# A grid cell that is a caption and nothing else: "(In millions, except per
# share amounts) (Unaudited)", "$ in Millions", "Dollars in thousands". A
# column label that merely carries a scale, "Number of RSUs (in thousands)",
# does not match: that scale belongs to one column, not the table, and
# applying it table-wide multiplied per-unit fair values by 1,000 in the first
# v2.11 candidate.
CAPTION_CELL_RE = re.compile(
    r"^\(?\s*(?:\$\s*|dollars\s+|amounts\s+|(?:number\s+of\s+)?shares\s+|units\s+)?"
    r"in\s+(?:thousands|millions|billions)\b"
    r"|^\(?\s*in\s+(?:[\u20ac$\u00a3\u00a5]|EUR|USD|GBP|CHF|JPY)\s*(?:k|m|mn|bn)\b"
    r"|^\(\s*(?:in\s+)?\$?\s*(?:in\s+)?000\s*['\u2019]?s\b"
    r"|^\(\s*(?:thousands|millions|billions)\s+of\s+(?:u\.?s\.?\s+)?dollars\b",
    re.IGNORECASE,
)
# The same caption after the period it is for, in the label column: "Year ended December 31, (in millions, except
# ratios)", "December 31 (In millions)", "(for the year ended December 31, in millions)", "Years Ended (In Millions)",
# and "(Stated in millions)". CAPTION_CELL_RE wants the scale at the start of the cell, and a cell with a digit in it
# was not looked at for a caption at all, so "December 31" kept the scale from being found: 392 tables of the corpus
# had no scale for this reason, 188 of them JPMorgan's. Everything before the scale must be the period and nothing
# else, so "Carrying value (in millions)" and "By remaining maturity at December 31, (in millions)" are still the
# names of what they head.
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
PERIOD_CAPTION_RE = re.compile(
    r"^\(?\s*(?:(?:as\s+of(?:\s+(?:and|or)\s+for)?|at|for)\s+)?(?:the\s+)?"
    r"(?:(?:fiscal\s+)?(?:years?|quarters?|(?:three|six|nine|twelve|\d{1,2})\s+(?:months?|weeks?))\s+ended\s*)?"
    r"(?:" + _MONTH + r"\s+\d{1,2})?\s*,?\s*(?:(?:19|20)\d{2})?\s*,?\s*\(?\s*(?:stated\s+)?"
    r"(?=(?:\$\s*|dollars\s+|amounts\s+)?in\s+(?:thousands|millions|billions)\b)",
    re.IGNORECASE,
)


# A column's scale with its currency's symbol, as SAP sets it under "Carrying Amount": "(in € millions)". Read only from
# under a column's name (Table._stacked_column_scales); no caption of the corpus is written this way.
SYMBOL_SCALE_CELL_RE = re.compile(r"^\(\s*in\s+([\u20ac\u00a3\u00a5$])\s*(thousands|millions|billions)\s*\)$", re.IGNORECASE)


def _caption_safe(text: str) -> bool:
    """Digits mark a data cell, except the "000s" spelling of thousands and a parenthesised "(Millions of Dollars)" inside
    a dated header ("As of December 31, 2025 (Millions of Dollars)")."""
    return not any(ch.isdigit() for ch in text) or bool(THOUSANDS_000S_RE.search(text)) or bool(REVERSE_SCALE_RE.search(text))


# Symbols with only one plausible reading in a filing context.
UNAMBIGUOUS_SYMBOLS = {"\u20ac": "EUR", "\u00a3": "GBP", "\u20b9": "INR", "\u20a9": "KRW"}
# Which currencies a printed symbol is compatible with. "$" is not USD; it is
# any of the dollar and peso currencies that print it. A currency named in the
# text that the table's own symbol cannot denote is a conflict, not evidence
# (v2.11, D4: "except for the Euro-denominated debt" preceding a $ table).
SYMBOL_COMPATIBLE = {
    "$": {"USD", "CAD", "AUD", "HKD", "SGD", "NZD", "MXN", "BRL", "TWD", "ARS", "CLP", "COP"},
    "NT$": {"TWD"},
    "US$": {"USD"},
    "HK$": {"HKD"},
    "\u20ac": {"EUR"},
    "\u00a3": {"GBP"},
    "\u00a5": {"JPY", "CNY"},
    "\u20b9": {"INR"},
    "\u20a9": {"KRW"},
}


def symbol_compatible(symbol: str, currency: str) -> bool:
    """True when the symbol could denote the currency, or when either is absent."""
    if not symbol or not currency:
        return True
    allowed = SYMBOL_COMPATIBLE.get(symbol)
    return allowed is None or currency.upper() in allowed


def named_currencies(text: str) -> set[str]:
    """Every currency a label names by ISO code or by the word vocabulary (v2.22, D41)."""
    if not text:
        return set()
    found = {m.upper() for m in CURRENCY_CODE_RE.findall(text)}
    for pattern, currency in CURRENCY_WORD_RES:
        if pattern.search(text):
            found.add(currency)
    return found


_UNIT_RE = re.compile(r"<(?:\w+:)?unit\b[^>]*?\bid\s*=\s*[\"']([^\"']+)[\"'][^>]*>(.*?)</(?:\w+:)?unit\s*>", re.DOTALL | re.IGNORECASE)
_MEASURE_RE = re.compile(r"<(?:\w+:)?measure\s*>\s*([^<\s]+)\s*</(?:\w+:)?measure\s*>", re.IGNORECASE)
_DENOMINATOR_RE = re.compile(r"<(?:\w+:)?unitDenominator\b", re.IGNORECASE)


def unit_definitions(html: str) -> dict[str, tuple[str, str]]:
    """
    What each unit a document defines is, by the unit's id: its kind, "ratio", "money", "shares", "per_share" or
    "other", and for money and an amount per share the currency it is in.

    An Inline XBRL figure names its unit by an id the filer chose, "usd", "number", "U_UnitedStatesOfAmericaDollars
    Share", and the id is defined once in the document's header by its measures: xbrli:pure for a ratio, an ISO 4217
    currency for money, xbrli:shares for a count of shares, and money over shares for an amount per share.
    """
    found: dict[str, tuple[str, str]] = {}
    for unit, body in _UNIT_RE.findall(html):
        over = _DENOMINATOR_RE.split(body, maxsplit=1)
        top = [m.lower() for m in _MEASURE_RE.findall(over[0])]
        below = [m.lower() for m in _MEASURE_RE.findall(over[1])] if len(over) > 1 else []
        local = top[0].rsplit(":", 1)[-1] if len(top) == 1 else ""
        currency = local.upper() if len(top) == 1 and top[0].startswith("iso4217:") and len(local) == 3 and local.isalpha() else ""
        if below:
            per_share = bool(currency) and [m.rsplit(":", 1)[-1] for m in below] == ["shares"]
            found[unit] = ("per_share", currency) if per_share else ("other", "")
        elif local in ("pure", "rate", "percent"):
            found[unit] = ("ratio", "")
        elif currency:
            found[unit] = ("money", currency)
        else:
            found[unit] = ("shares" if local == "shares" else "other", "")
    return found


def detect_scale(text: str) -> list[tuple[str, int]]:
    """
    Find every scale declaration in a piece of text.

    A list, because captions routinely say "$ in Millions, shares in
    Thousands". More than one entry means the scale varies by row, which is
    exactly when automatic multiplication becomes dangerous.
    """
    found = []
    for subject, word in SCALE_RE.findall(text or ""):
        subject = subject.strip()
        if "shares" in subject.lower():
            subject = "shares"
        elif "dollar" in subject.lower() and "square" not in subject.lower():
            # "(dollars in millions except per share amounts)" names money
            # by word; recorded as the money subject "$" so the scale does not
            # reach share counts (v2.16, D16: Berkshire's 1,437,720 shares
            # became 1.44e12 under a generic value scale).
            subject = "$"
        found.append((subject or "value", SCALE_WORDS[word.lower()]))
    for currency, abbr in ABBREV_SCALE_RE.findall(text or ""):
        found.append((currency.upper() if currency.isalpha() else currency,
                      ABBREV_SCALE_WORDS[abbr.lower()]))
    for dollar in THOUSANDS_000S_RE.findall(text or ""):
        found.append(("$" if dollar else "value", 1_000))
    for word in REVERSE_SCALE_RE.findall(text or ""):
        found.append(("$", SCALE_WORDS[word.lower()]))
    return found
