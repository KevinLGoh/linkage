"""
HTML table extraction, for presentation fidelity and for untagged numbers.

Four things distinguish this from a naive scrape.

1. A real occupancy grid. Financial tables use rowspan as well as colspan for
   stacked headers. Resolving only colspan shifts columns silently, producing a
   CSV that looks valid and is wrong.

2. Header detection that does not rely on <th>. A great deal of filing HTML
   styles every cell as <td>, so a th-only rule finds no header at all, labels
   the columns blank and then emits the header row itself as data.

3. Scale and currency read from the text preceding a table, not only from
   inside it. Filings routinely put "(In millions, except per-share amounts)"
   in a div above the table. The source of the scale is recorded rather than
   implied.

4. Values are never reduced to a bare number. Each cell keeps its raw text,
   display value, unit, scale and normalisation status, so a percentage can
   never be mistaken for a dollar amount downstream.

Arithmetic is Decimal throughout. Binary floats are the wrong representation
for money, and a tool whose purpose is retrieving exact figures should not
introduce representation error of its own.
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from typing import Any

from ..core import status as status_module
from ..core import evidence_ids as _ev
from . import warning_registry as _wr

__all__ = [
    "CELL_COLUMNS",
    "Table",
    "extract_tables",
    "clean_cell",
    "detect_scale",
    "locale_evidence",
    "row_kind",
]

CELL_COLUMNS = [
    # filing identity, duplicated onto every row so a facts CSV stays
    # self-describing if it is copied away from its manifest
    "cik", "company_name", "ticker", "form", "accession", "filing_date", "report_date",
    # position
    "table_id", "table_title", "row_index", "col_index",
    "row_label", "row_section", "row_kind", "col_label",
    # value
    "raw_text", "display_value", "normalized_value", "value_type", "unit",
    "currency_symbol", "currency_source",
    "scale", "scale_source", "normalization_status", "footnote", "flags",
    # provenance
    "source_document", "source_url", "source_sha256",
    "extraction_route", "source_type", "confidence",
    # v2.32, Stage 1b: additive four-state assurance, see status.py
    "status",
    # Stage 3: route-specific evidence identity (html_cell_v1), see evidence.py
    "evidence_id",
]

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
_STRIPPABLE = "$\u20ac\u00a3\u00a5\u20b9\u20a9%() "

# A row whose label ends in a colon, or reads as a heading, states the unit for
# the rows beneath it. "Earnings per share:" followed by "Basic" and "Diluted"
# is one of the most common layouts in a statement of operations.
SECTION_LABEL_RE = re.compile(r":\s*$")
# An explicit category heading. Peoples Bancorp's selected financial data
# (row 13 of the validation corpus) heads a block "Per Share Data" over the
# EPS rows, "Cash dividends paid on common shares", "Book value at end of
# period" and "Tangible book value at end of period", then the share
# counts. D20 ends a section at its first unrecognised row with values, so
# the two book-value rows were read as plain money and took the thousands
# scale: 19.80 became 19,800 (v2.21, D29). Only this whole-heading form
# persists across an unrecognised numeric row; the row still fails closed.
# A general rule ("no unrecognised row ends a section") was simulated over
# the corpus at review and resurrected the overreach D20 removed (a later
# "Total" under "Investments measured at NAV per share" inheriting per-share
# kind on row 10; wrapped "shares" labels on row 13 withholding equity
# money), so section lifetime is otherwise unchanged.
BALANCE_ROW_RE = re.compile(r"^\s*balances?\b", re.IGNORECASE)
# Sherwin-Williams heads the same rows "Per Share Information", with the diluted share count first.
CATEGORY_HEADING_RE = re.compile(r"^\s*per[\s-]share\s+(?:data|information)\s*:?\s*$", re.IGNORECASE)

# Labels that plausibly belong to the heading above them. A section states the
# meaning of its own rows, not of everything that follows it, so inheritance is
# opt-in. The vocabulary is deliberately narrow and should grow from real
# filings rather than from guesses: a label that does not match simply keeps
# its own meaning, which is the safe outcome.
#
# "Total" belongs to a section only as the whole label. As the first word of a longer one it begins a line of its
# own: ConocoPhillips prints "Total revenues and other income" after the two rows under "Earnings per share:", and
# its $58,574 million came out as 58,574, an amount per share that no scale reaches.
SECTION_CHILD_RE = re.compile(
    r"^\s*(?:(?:basic|diluted"
    r"|basic\s+and\s+diluted"
    r"|class\s+[A-Z0-9]+"
    r"|common\s+stock"
    r"|continuing\s+operations"
    r"|discontinued\s+operations"
    r"|net\s+income\s+per\s+share)\b"
    r"|total\s*:?\s*$)",
    re.I,
)
# Two categories, not one. "Shares used in computing earnings per share" and
# "Earnings per share" both contain "per share", but one is a count of shares
# that carries the table's scale and the other is a per-share amount that must
# never be scaled. A single regex classifies the first as the second and
# divides a 15,000 thousand share count by nothing while leaving it unscaled.
# Share counts are therefore tested first and win.
SHARE_COUNT_RE = re.compile(
    # "Shares used in computing ...", and Intuit's "Shares used in basic per share calculations" and Adobe's "Shares
    # used to compute basic net income per share", which say "per share" and are the number of shares: each was left
    # as 276 for 276,000,000.
    r"shares?\s+used\s+(?:in|to|for)\b"
    r"|number\s+of\s+shares"
    r"|shares?\s+outstanding"
    r"|shares?\s+issued"
    r"|average\s+(?:common\s+|diluted\s+|basic\s+)*shares"
    # The EPS-denominator rows between the basic and diluted counts, in the
    # four forms observed on rows 1, 2, 3, 7 and 9 of the validation corpus;
    # each reconciles to a shares-unit instance fact (v2.17, D18). Bounded:
    # "Tax benefit from equity awards" and "Dilutive effect of issuance of
    # common shares" are not counts. Meta writes "Effect of dilutive RSUs"
    # (row 11, v2.18, D22): the one newly observed word joins the family;
    # "options", "equity awards" and "restricted stock units" do not, until
    # a filing in the corpus writes them.
    r"|effect\s+of\s+dilutive\s+(?:securities|share-based\s+awards|stock-based\s+awards|RSUs)"
    r"|dilutive\s+effect\s+of\s+(?:stock|share)-based\s+awards"
    r"|common\s+stock\s+and\s+common\s+stock\s+equivalents"
    # Intuit's row under "Shares used in diluted per share calculations:", now that the heading is read as shares.
    r"|dilutive\s+potential\s+common\s+(?:equivalent\s+)?shares",
    re.I,
)
# A bounded set of share-class words that may sit between "per" and "share":
# "per common share", "per ordinary share", "per Class A share".
# Bounded on purpose: "per employee" and "per square foot" are not per-share
# values, and an open "per <word>" would sweep them in (v2.12, D6: Microsoft's
# "Cash dividends declared per common share" was scaled by a million).
# One qualifier word between "per" and "share". Berkshire writes "per average
# equivalent Class A share" and "per equivalent Class A common share": up to
# four qualifiers from this bounded set, in any order (v2.16, D15). Still
# bounded: "per employee" and "per square foot" are not per-share values.
_SHARE_CLASS = (
    r"(?:(?:common|ordinary|preferred|preference|diluted|basic|depositary|"
    r"average|equivalent|weighted|weighted-average|outstanding|"
    r"class\s+[a-z]|series\s+[a-z])\s+){1,4}"
)
PER_SHARE_VALUE_RE = re.compile(
    r"(?:earnings|income|loss|dividends?|distributions?)\s+per\s+(?:" + _SHARE_CLASS + r")?(?:share|unit)\b"
    r"|per[-\s]share\s+(?:amount|value|data)"
    r"|\bper\s+(?:" + _SHARE_CLASS + r")?(?:share|unit|diluted)\b"
    # Alibaba (row 16 of the validation corpus) reports earnings per ADS
    # beside earnings per ordinary share (one ADS is eight shares); the
    # instance carries them in CNY/share and USD/share (v2.22, D38).
    r"|\bper\s+ADS\b",
    re.I,
)
# The acronym. Meta's EPS note (row 11 of the validation corpus) labels its
# per-share rows "Basic EPS" and "Diluted EPS"; no "per" appears, so the
# free-search vocabulary above scaled 23.98 to 23,980,000 (v2.18, D21).
#
# This is a whole-label test, not a new alternative in PER_SHARE_VALUE_RE,
# because the same note also holds "Net income for diluted EPS" (money) and
# "Shares used in computation of basic EPS" (a count): a substring rule for
# "diluted EPS" would have turned 60,458,000,000 into an unscaled 60,458.
# The label is matched entire, after fused footnote marks are removed, with
# an optional trailing footnote mark and an optional colon ("Basic EPS:" is
# the heading of Meta's basic block). Only the two observed forms are
# admitted: a bare "EPS", "EPS, basic" and the like wait for a filing that
# writes them.
_LABEL_TRAILER = r"(?:\s*(?:\(\d{1,2}\)|\[\d{1,2}\]|[*\u2020\u2021]))*\s*:?\s*"
# Starbucks writes them the other way round, "EPS — basic" and "EPS — diluted", and its 0.92 was 920,000.
EPS_LABEL_RE = re.compile(r"^\s*(?:(?:basic|diluted)\s+EPS|EPS\s*[—–-]\s*(?:basic|diluted))" + _LABEL_TRAILER + r"$", re.I)


def _reads_as_caption(text: str) -> bool:
    return text.lower().count("except") <= MAX_EXCEPT_WORDS


@functools.lru_cache(maxsize=4096)
def without_exception_fragments(label: str) -> str:
    """A label without the caption fragments in it (D36), which are not its own words. Kept for the labels already seen,
    since every cell of a column asks about the same label."""
    return EXCEPTION_FRAGMENT_RE.sub(" ", label) if _reads_as_caption(label) else label


def named_currencies(text: str) -> set[str]:
    """Every currency a label names by ISO code or by the word vocabulary (v2.22, D41)."""
    if not text:
        return set()
    found = {m.upper() for m in CURRENCY_CODE_RE.findall(text)}
    for pattern, currency in CURRENCY_WORD_RES:
        if pattern.search(text):
            found.add(currency)
    return found


def is_per_share_label(text: str) -> bool:
    """A row or column label that names a per-share amount (D6/D15 forms or D21 acronym)."""
    if not text:
        return False
    # A note mark fused to the last word is not part of it: Coca-Cola's "Basic Net Income Per Share1" was not read as
    # per share, and under "(in millions, except per share data)" its 3.05 was $3,050,000.
    said = _strip_footnote_marks(text)
    return bool(PER_SHARE_VALUE_RE.search(said)) or bool(EPS_LABEL_RE.fullmatch(said)) or bool(AWARD_PRICE_RE.search(said))


# The price of one share or award, in the tables every annual report has of its stock awards: "Weighted-Average Grant
# Date Fair Value", "Weighted-average exercise price", "Grant price (dollars)". It is an amount for each one, as a
# per-share amount is, and the scale of the counts beside it is not its scale: Morgan Stanley's 88.64 was 88,640,000
# under "shares in millions". "Weighted-average grant date fair value of shares granted" names shares and is not a
# count of them, so this is asked before a share count is. A total says so and is not one of these: "Aggregate
# intrinsic value", "Total fair value of shares vested".
# Without "weighted-average" a price is one only where the label begins with it: Johnson & Johnson has a row "The
# diluted net earnings per share calculation excluded the following number of shares related to stock options, as the
# exercise price of these options was greater than ...", and it is the number of shares.
AWARD_PRICE_RE = re.compile(
    r"\bweighted[\s-]+average\s+(?:(?:grant|award)[\s-]+date\s+)?fair\s+value\b"
    r"|\bweighted[\s-]+average\s+(?:exercise|grant|strike)\s+price\b"
    r"|^\s*(?:exercise|grant|strike)\s+price\b",
    re.IGNORECASE,
)


# A capital account stated at par: "Common stock, $0.001 par value;
# 300,000,000 shares authorized; 64,542,461 shares issued and outstanding".
# The share phrases describe the stock; the row's value is the carrying
# amount in money (v2.14, D13 control from the AirSculpt balance sheet).
CAPITAL_ACCOUNT_RE = re.compile(
    r"^\s*(?:common|preferred|preference|treasury|ordinary|capital)\s+stock\b.*\bpar\s+value\b",
    re.IGNORECASE | re.DOTALL,
)


# "Investments measured at NAV per share", "Total investments valued using
# NAV per share": the phrase names the valuation method of the asset, not
# the unit of the amount. Con Edison's pension tables (row 10) are in
# millions of dollars and these rows were left unscaled, $3,119 for
# $3,119,000,000, while the heading form withheld the first investment row
# beneath it (v2.21, D32). Observed forms only; tested before the generic
# per-share vocabulary.
NAV_METHOD_RE = re.compile(r"\b(?:measured|valued)\s+(?:at|using)\s+NAV\s+per\s+share\b", re.IGNORECASE)

# "Net income attributable to ... – numerator for basic earnings per share":
# the phrase names the row's role in the EPS computation, not its unit.
# Deutsche Bank's EPS note (row 12... corpus row 4) left €5,846 million
# unscaled on six cells (v2.21, D33). The spelled-out form of what D21
# already keeps as money for "Net income for diluted EPS".
NUMERATOR_ROLE_RE = re.compile(
    r"\bnumerator\s+for\s+(?:basic|diluted)\s+earnings\s+per\s+share\b"
    # Alibaba's EPS note (row 16): "... for computing net income per
    # ordinary share — basic", CNY 72,509 million (v2.22, D39)
    r"|\bfor\s+computing\s+net\s+income\s+per\s+(?:ordinary\s+)?share\b",
    re.IGNORECASE)

# D40: "Adjustments for dilutive RSUs and share options (million shares)":
# the parenthetical states unit and scale; the row is a share count scaled
# by a million (row 16, v2.22). D36: a caption fragment inside a column
# label, "(in millions, except per share data)", is neither a per-share
# column nor a share column; it is removed before both column tests, as
# D23 removes "except percentages" before the percent test. D37: a first
# body row that is a lone "Note"/"Notes" cell is a header continuation.
MILLION_SHARES_ROW_RE = re.compile(r"\(million\s+shares\)\s*$", re.IGNORECASE)
# A caption says "except" once or twice: "(in millions, except per share data)". The patterns that read what a caption
# leaves out look from each "except" to the end of it, so a cell that says the word thousands of times took as long as
# its length multiplied by that. A text that says it more often than this is not a caption, and is not read as one.
MAX_EXCEPT_WORDS = 20
EXCEPTION_FRAGMENT_RE = re.compile(r"\([^()]*\bexcept\b[^()]*\)|\bexcept\b[^,;()]*?\bper[\s-](?:share|ADS)\b[^,;()]*", re.IGNORECASE)

# D34: a whole heading "Number of shares in million(s)" opens a local
# shares section scaled by a million; inside it two observed labels are
# share counts. D35: a column headed "Note"/"Notes" holds cross-references.
SHARE_SCALE_HEADING_RE = re.compile(r"^\s*number\s+of\s+shares\s+in\s+millions?\s*:?\s*$", re.IGNORECASE)
LOCAL_SHARE_ROW_RE = re.compile(r"^\s*(?:deferred\s+shares|dilutive\s+potential\s+common\s+shares)\s*$", re.IGNORECASE)
NOTE_COLUMN_RE = re.compile(r"^\s*notes?\s*$", re.IGNORECASE)

# "Cash dividends declared of $0.66 per common share", "Common stock
# dividends ($3.24 per share)": the label quotes the rate; the cell holds
# the total. Whether the row is a per-share row is decided from the row's
# own values (v2.21, D31): see Table._effective_row_kind.
QUOTED_RATE_RE = re.compile(r"\$\s?(\d+(?:\.\d+)?)\s+per\s+(?:" + _SHARE_CLASS + r")?(?:share|unit)\b", re.IGNORECASE)
# The rate after the words: MetLife's "Dividends on common stock (declared per share of $2.060)" and Coca-Cola's
# "Dividends (per share — $2.04, $1.94 and $1.84 in 2025, 2024 and 2023, respectively)", which quotes one for each year.
RATES_AFTER_RE = re.compile(r"\bper\s+(?:" + _SHARE_CLASS + r")?(?:share|unit)\s*(?:of|[\u2014\u2013:-])?\s*((?:\$\s?\d+(?:\.\d+)?(?:\s*,\s*|\s+and\s+)?)+)",
                            re.IGNORECASE)


def quoted_rates(label: str) -> list[Decimal]:
    """The per-share rates a label quotes, in either order: "($3.24 per share)" and "per share of $2.060"."""
    rates = [Decimal(rate) for rate in QUOTED_RATE_RE.findall(label)]
    for run in RATES_AFTER_RE.findall(label):
        rates += [Decimal(rate) for rate in re.findall(r"\$\s?(\d+(?:\.\d+)?)", run)]
    return rates


# A heading that gives the rate itself: "Cash dividends declared, per share: $0.86", over the rows "Common stock"
# and "Preferred stock" of Pfizer's statement of equity. The rate is stated, so what the rows hold is the totals,
# as D31 found for a rate quoted in a row's own label. Read as the heading of a per-share section, it left the
# dividends of $4,902 million as 4,902 per share.
RATE_IN_HEADING_RE = re.compile(r"\bper\s+(?:" + _SHARE_CLASS + r")?(?:share|unit)\s*:\s*\$\s?\d", re.IGNORECASE)


_WEIGHTED_AVERAGE_RE = re.compile(r"weighted[-\s]average", re.IGNORECASE)
_SHARES_RE = re.compile(r"shares", re.IGNORECASE)


def _weighted_average_shares(label: str) -> bool:
    """"weighted average" with "shares" somewhere after it on the same line: what the pattern "weighted average, then
    anything, then shares" finds. That pattern was the first of SHARE_COUNT_RE. For a label with the first words and not the last it looked from every
    "weighted average" to the end of the label, so a label that says it 4,000 times took a second and a half, at every
    row that had one. If "shares" follows any of them it follows the first, so the first is the only one looked from."""
    for line in label.split("\n"):
        first = _WEIGHTED_AVERAGE_RE.search(line)
        if first and _SHARES_RE.search(line, first.end()):
            return True
    return False


def row_kind(label: str) -> str:
    """Classify a row label as a share count, a per-share value, or neither."""
    if not label:
        return ""
    if CAPITAL_ACCOUNT_RE.search(label):
        return ""
    if NAV_METHOD_RE.search(label) or NUMERATOR_ROLE_RE.search(label):
        return ""
    if MILLION_SHARES_ROW_RE.search(_strip_footnote_marks(label)):
        return "share_count"
    if AWARD_PRICE_RE.search(_strip_footnote_marks(label)):
        return "per_share_value"
    if _weighted_average_shares(label) or SHARE_COUNT_RE.search(label):
        return "share_count"
    if is_per_share_label(label):
        return "per_share_value"
    return ""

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


# A value cell that is a bare four-digit year, in a column or row whose
# label says it holds years, is a period and not an amount: "Maturities
# (calendar year)" 2039 was scaled to 2,039,000,000 under an "(In millions)"
# caption (v2.14, D11). The shape alone is not evidence, so clean_cell keeps
# "2025" a number; the decision is made where the labels are known.
# A label that says the cells beneath or beside it *are* years, as a whole:
# "Year", "Fiscal Year", "Calendar Year", "Maturity Year", "Maturities
# (calendar year)", "Year ending December 31,", "Vintage", "Period". Not a
# label that merely contains such a word: "Current period expense",
# "Maturity amount" and "Vintage revenue" hold amounts.
STRUCTURAL_YEAR_LABEL_RE = re.compile(
    r"^\s*(?:"
    r"(?:(?:fiscal|calendar|financial)\s+)?years?(?:\s*\((?:calendar|fiscal)\s+year\))?"
    r"|years?\s+(?:ended|ending)\b.*"
    r"|maturit(?:y|ies)(?:\s+years?)?(?:\s*\((?:calendar|fiscal)\s+year\))?"
    r"|(?:vintage|period)(?:\s+years?)?"
    r")\s*[:,]?\s*$",
    re.IGNORECASE,
)


# "($000s, except for shares)", "(in $000s, except for shares and per share
# figures)": the caption's scale is for money and explicitly not for share
# counts. "per share" is a different exception (handled by row_kind), so a
# "shares" preceded by "per " does not count (v2.14, D13).
SCALE_EXCEPT_SHARES_RE = re.compile(r"\bexcept\b[^)]*?(?<!per )(?<!per-)\bshares?\b", re.IGNORECASE)
# A column whose label says it holds share counts: "Shares", "Common Stock
# Shares", "Number of shares". Not "per share", not "Amount".
# The plural, or the units and awards that are counted like shares: "Performance Share Units (In thousands)". Never
# the singular alone, which names a part of something: ExxonMobil's statement of equity, "(millions of dollars)", has
# columns under "ExxonMobil Share of Equity", and its earnings reinvested of $432,860 million came out as 432,860
# shares. BP's "bp share", Chevron's "Chevron Share 2025", "Market Share", "Share capital", "Share premium" and
# "Share price" are the same word, and none is a count.
# One singular form is a count: Daily Journal heads the two columns of each class of stock "Share" and "Amount", so
# "Common Stock Share" and "Treasury Stock Share" are counts, as "Common Stock Shares" is.
SHARE_COLUMN_RE = re.compile(r"\bshares\b|\bshare\s+(?:units|awards)\b|\bstock\s+share\b", re.IGNORECASE)
# An account of equity that is named with the plural, in the statements of SAP, BP, Shell and Parker Hannifin. Its
# column holds the account's amount. "Shares in Treasury", a count, is another form and is not matched. Wells Fargo's
# "Unearned ESOP shares" is another such account.
SHARE_NAMED_ACCOUNT_RE = re.compile(r"\btreasury\s+shares\b|\bshares\s+held\s+in\s+trust\b|\bunearned\s+esop\s+shares\b", re.IGNORECASE)
# The other accounts of a statement of equity, in the forms seen. A row of that statement can be named for shares,
# "Shares issued with merger" or "Treasury shares issued for share-based plans", and still hold money under these:
# Realty Income's $6,043,641 thousand of paid-in capital came out as 6,043,641,000 shares.
# A label that counts things other than shares: Realty Income's "Number of Properties", Travelers' "Cumulative Number
# of Reported Claims", Allstate's number of loans. Counts of shares and of what is counted like shares, options, units,
# awards and securities, are left to the rules for shares, and a number of days or years is a length of time.
COUNT_LABEL_RE = re.compile(
    r"(?:^|[^\w])(?:number|no\.|#)\s*of\s+(?!(?:\w+\s+)?(?:shares?|stock|options?|units?|rsus?|psus?|awards?|warrants?|"
    r"securities|adss?|days?|weeks?|months?|years?|hours?)\b)\w",
    re.IGNORECASE)
# A label that names its count with the word itself: Goldman Sachs' "Headcount at period-end", under "$ in millions",
# gave 47,500 people as 47,500,000,000. Walmart's "Unit counts at period end", under "(Amounts in millions, except unit
# counts)", and Sherwin-Williams' "Shareholders of record (total count)" are the other forms. Not a count of shares, a
# figure per head, or money named for one: "Net revenues per headcount", "Headcount-related expenses", "Headcount
# reductions". The things counted are not enough on their own: under a money caption the corpus's "Company-operated
# stores" (Starbucks), "U.S. offices" (Goldman Sachs), "National Accounts" (Travelers) and "Supervisory Board Members"
# (SAP) are all money, and the employees, branches and ATMs it does count are in tables whose scale is left uncertain.
COUNT_WORD_LABEL_RE = re.compile(
    r"^(?!.*\b(?:per|shares?|stock)\s+(?:\w+\s+)?(?:head\s*)?counts?\b)(?!.*\b(?:expenses?|costs?|charges?|reductions?|related)\b)"
    r".*(?:\bhead\s*count|\bcounts?)\b", re.IGNORECASE)
_SCALE_WORD_RE = re.compile(r"\b(?:thousands|millions|billions)\b", re.IGNORECASE)


@functools.lru_cache(maxsize=4096)
def _count_words(label: str) -> tuple[bool, bool]:
    """Whether a label names a count, and whether it names a scale. Kept for the labels already seen, since every cell
    of a column asks about the same label, and each pattern reads the whole of it."""
    return (bool(COUNT_LABEL_RE.search(label) or COUNT_WORD_LABEL_RE.search(label)), bool(_SCALE_WORD_RE.search(label)))


# A figure as a count prints it: whole, with no currency, no decimals and no percent sign.
_WHOLE_FIGURE_RE = re.compile(r"^\(?\d{1,3}(?:,\d{3})*\)?$|^\(?\d+\)?$")


def heads_counts(label: str) -> bool:
    """Whether a heading over rows says they are counts of things: Walmart's "Unit counts" over its segments' stores,
    Realty Income's "Number of properties:" over "Sold". Not a note under a table, "1 Gross wells represent the total
    number of wells ...", which begins with its mark and runs to a sentence."""
    text = _strip_footnote_marks(label).strip()
    names_count, names_scale = _count_words(text)
    return text[:1].isalpha() and len(text.split()) <= 8 and names_count and not names_scale


EQUITY_ACCOUNT_COLUMN_RE = re.compile(
    r"\bpaid[\s-]in\s+capital\b|\btreasury\s+stock\b|\b(?:share|stock)holders['\u2019]?\s+equity\b|\btotal\s+equity\b",
    re.IGNORECASE)
# The word says the column is in percent, as "Percentage change 2024 vs 2023" does (D23), and so does the sign, as in
# "% change" and "2025 % of total". Two forms use them and say something else. A number of one to three digits just
# before states a level: Bank of America heads the columns of its value-at-risk table "99 percent" and "95 percent",
# the confidence of the estimate, over figures in millions of dollars, and "10% decrease in rates" names a case. Such
# a level is taken out of the label before it is read (a year before the sign, "2025 %", is not one). And a
# "percentage point" is the size of a change that is assumed: "1-Percentage-Point Expense Increase" heads a column
# of dollar effects.
PERCENT_LEVEL_RE = re.compile(r"(?<![\d.,])\d{1,3}(?:\.\d+)?\s?(?:%|percent\b)", re.IGNORECASE)
PERCENT_COLUMN_WORD_RE = re.compile(r"\bpercent(?:age)?\b(?![\s-]*points?\b)", re.IGNORECASE)
# A row label that says its figures are percentages of something: "Net charge-offs as a percentage of average loans",
# "Compensation expense as percentage of total net revenue", "% of consolidated sales", "Percentage of net sales".
# Not a label that only has the word in it: "Change in percentage points", "Percentage rent".
PERCENT_ROW_RE = re.compile(r"\bas\s+(?:a\s+)?(?:percentage|percent|%)\s+of\b|^\s*(?:percentage|percent|%)\s+of\b", re.IGNORECASE)
# A row label that names percent as the unit of its figures: ExxonMobil's "Debt to capital (percent)" under "(millions
# of dollars)" was 14,000,000 dollars, and SAP's "Operating margin (in %)" and Hormel's "Effective tax rate %" were
# withheld as money of no known scale. The unit in parentheses, or a sign that ends the label after a word, with note
# marks after it.
# Not a sign after a figure, which is a rate in a name or a level: "3.45% Senior Notes", "Effect of discounting at 10%",
# "(0.75)%".
PERCENT_UNIT_ROW_RE = re.compile(
    r"\(\s*(?:in\s+)?(?:%|percent)\s*\)|(?:^|[^\W\d_])\s*%(?:\s*[(\[]\d{1,2}[)\]]|\s*\*+)*\s*$", re.IGNORECASE)
AMOUNT_COLUMN_RE = re.compile(r"\b(?:amount|value|dollars|\$)", re.IGNORECASE)
# A column that states its own unit in parentheses: Meta's intangible-assets
# note heads a column "Weighted-Average Remaining Useful Lives (in years)"
# and the table's "(in millions)" caption scaled 2.6 to 2,600,000 (row 11,
# v2.19, D25). The column's unit outranks the table's money scale: the cell
# is a plain number in years, unscaled. Only the observed form is admitted;
# months and days wait for a filing that writes them. The unit counterpart
# of D2's column-scoped scale, which already fails closed.
COLUMN_UNIT_RE = re.compile(r"\(\s*in\s+years\s*\)", re.IGNORECASE)
# Not when it is the maturities that are in years. Pfizer heads five columns of its investments "Maturities (in
# Years)", over "Within 1", "Over 1 to 5", "Over 5 to 10" and "Over 10": the years are the names of the columns, and
# the cells are millions of dollars. Read as a unit, 4,498 came out as 4,498 years.
MATURITY_BUCKETS_RE = re.compile(r"\bmaturities\s*\(\s*in\s+years\s*\)", re.IGNORECASE)
# A heading that is a unit and nothing else, set under a column's name as a scale is: Southern Company's "(miles)" and
# "(years)" beside its "(in millions)". Read only outside a caption's columns (Table._beyond_caption).
UNIT_CELL_RE = re.compile(r"^\(\s*(?:in\s+)?(?:years|months|days|miles)\s*\)$", re.IGNORECASE)
YEAR_FIGURE_RE = re.compile(r"(?:19|20)\d{2}")
# A table of the inputs to a fair value: the inputs are named in a column, or the sentence before the table names them,
# and the fair value itself is in a column of its own. Not the fair value hierarchy, whose "Significant Unobservable
# Inputs (Level 3)" column holds amounts: it has no column for a statistic of an input (_input_columns).
VALUATION_INPUTS_RE = re.compile(r"\bunobservable\s+inputs?\b|\bvaluation\s+techniques?\b", re.IGNORECASE)
FAIR_VALUE_COLUMN_RE = re.compile(r"\bfair\s+value\b|\bamount\b|\bbalance\b", re.IGNORECASE)
INPUT_STATISTIC_RE = re.compile(r"\b(?:ranges?|weighted[\s-]+average|average|median|low|high|minimum|maximum)\b", re.IGNORECASE)
# A column under one of those words that also names an amount holds the fair value: Goldman Sachs' "Amount or Range",
# Morgan Stanley's "Balance / Range (Average)".
NAMES_AN_AMOUNT_RE = re.compile(r"\b(?:amount|balance|value|notional|carrying|principal|cost|dollars?|thousands|millions|billions)\b|\$",
                                re.IGNORECASE)
ROW_IN_YEARS_RE = re.compile(r"\(\s*(?:in\s+)?years\s*\)", re.IGNORECASE)
# A heading whose last word names a rate, "Weighted-average yield(1)", "Average interest rates", "Yield/ Rate", with a
# note mark in letters after it, JPMorgan's "Net charge-off/(recovery) rate(k)". Not one where the word names something
# else: "Cross-currency interest rate swaps", "Fixed Rate Debt". Citigroup heads its debt's rates "Weighted-average
# coupon", and Capital One its capital ratios "Capital Ratio" beside "Capital Amount".
RATE_HEADING_RE = re.compile(r"\b(?:yields?|rates?|returns?|coupons?|ratios?)(?:\s*\([a-z]\))*\s*$", re.IGNORECASE)
# A heading whose last word says the column shares out a whole, Southern's "Target Allocation" and "Actual Allocation"
# of its plan assets. Visa's "Income Allocation (A)(1)" is money, and no "%" signs its first figure.
ALLOCATION_HEADING_RE = re.compile(r"\ballocations?(?:\s*\([a-z]\))*\s*$", re.IGNORECASE)
# The row that closes a share of a whole: "Total", "Total net credit default protection", or no label at all, as
# Hormel's "100.0 %" under its classes of products. Not Simon's "62." beside an ownership of "100.0 %".
WHOLE_TOTAL_LABEL_RE = re.compile(r"(?:total\b.*)?", re.IGNORECASE)
HUNDRED_FIGURE_RE = re.compile(r"100(?:\.0+)?\s*%?")
# A row that names a rate itself: the sign on its figure is the row's, not the column's.
RATE_ROW_RE = re.compile(r"\b(?:yields?|rates?|returns?|coupons?|percent(?:age)?)\b|%", re.IGNORECASE)
# A heading over the change from one period to another: UnitedHealth's "Change" over "2025 vs. 2024", Northern Trust's
# "CHANGE 2013 / 2012", Capital One's bare "2025 vs. 2024", "Increase (Decrease)".
# A heading over a pair that compares two periods: its figures are changes, which the rules for change columns read, with
# their changes in points: UnitedHealth's "Change 2025 vs. 2024", "Fiscal 2025 over 2024".
COMPARISON_HEADING_RE = re.compile(r"\bchanges?\b|\bvs\b\.?|\bversus\b|\bincrease\b|\bdecrease\b|\bover\b", re.IGNORECASE)
CHANGE_HEADING_RE = re.compile(r"\bchanges?\b|\bvs\b\.?|\bversus\b|\bincrease\b|\bdecrease\b", re.IGNORECASE)
# A row whose change is in points or basis points, not percent: Capital One's "Net interest margin | 7.84 | 6.88 | 96"
# and "Efficiency ratio(10)" beside its percentage changes.
CHANGE_IN_POINTS_ROW_RE = re.compile(r"\b(?:margins?|ratios?|spreads?)\b", re.IGNORECASE)
# The cell after a figure that says it is in basis points: Citigroup's "Net interest margin | 2.47 | 2.40 | 7 | bps".
BASIS_POINTS_CELL_RE = re.compile(r"bps|basis\s+points?", re.IGNORECASE)
# A column label that names basis points as what its figures are in: Bank of America's "Short Rate (bps)" over "+100",
# and "Basis Point Increase / (Decrease) in Percentage of Net Sales", whose "Percentage" is what the points are of. Not
# a level, which names a case: "25 BASIS POINT INCREASE" heads a column of dollars, as "10% decrease in rates" does.
BASIS_POINTS_COLUMN_RE = re.compile(r"(?<![\d.,]\s)(?<![\d.,])\b(?:basis[\s-]+points?|bps)\b", re.IGNORECASE)
# The flags of a figure in points or basis points of a rate, which is no amount, or of a change that may as well be
# an amount as a percentage: no scale reaches it and it has no currency.
POINTS_FLAGS = ("basis_points_from_adjacent_cell", "basis_points_from_column_label", "change_in_points", "change_amount_or_percent")


# A caption that says the table itself is about shares: "changes in shares of
# common stock", "shares of common stock activity", followed within the same
# caption by "(in thousands)". Bounded to "shares" appearing before the
# scale phrase with no parenthesis or symbol in between.
SHARES_TABLE_CAPTION_RE = re.compile(
    r"\b(?:changes\s+in\s+(?:the\s+)?(?:number\s+of\s+)?shares|shares\s+of\s+common\s+stock|share\s+activity)"
    r"[^()$]{0,80}\(\s*in\s+(?:thousands|millions|billions)\s*\)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _ColumnLabel:
    """What a column's label says of the cells under it. Every cell of a column asked the label the same questions, each
    with a pattern of its own, so a label was read a dozen times for each cell beneath it: one label of 56,000
    characters over a hundred cells took two seconds, and over ten thousand it would take minutes. A label is read
    once here (column_label keeps the last few thousand), and each cell is given the answers."""
    text: str               # the label without footnote marks fused to its words
    words: str              # and without a caption fragment, which is not its own words (D36)
    in_years: bool          # D25, and not the maturities that are in years
    per_share: bool
    equity_account: bool
    shares: bool            # it names a count of shares
    amount: bool
    dollar: bool            # a "$" among its own words
    prefixed_symbol: str    # "NT$", "US$" or "HK$", or ""
    named: frozenset[str]   # the currencies it names by code or by word
    percent: bool
    basis_points: bool      # BASIS_POINTS_COLUMN_RE, where no "%" says the column is in percent after all
    structural_year: bool   # its cells are years (D11)


# A title that says what a table works out, set over every column of it: Allstate's "Computation of basic and diluted
# earnings per common share" heads the net income, the share counts and the result alike, and each was read as an
# amount per share. The words are the table's subject and are taken out before a column is asked if it is per share.
COMPUTATION_TITLE_RE = re.compile(r"\b(?:computation|calculation|reconciliation)s?\s+of\b.*?\bper\s+(?:[a-z-]+\s+){0,4}?share\b", re.IGNORECASE)


@functools.lru_cache(maxsize=4096)
def column_label(label: str) -> _ColumnLabel:
    text = _strip_footnote_marks(label)
    words = without_exception_fragments(text)
    per_share = is_per_share_label(COMPUTATION_TITLE_RE.sub(" ", words))
    named_account = bool(SHARE_NAMED_ACCOUNT_RE.search(words))
    prefixed = PREFIXED_SYMBOL_RE.search(text)
    # A level is taken out before the percent sign and word are looked for: see PERCENT_LEVEL_RE.
    percent_words = PERCENT_LEVEL_RE.sub(" ", without_exception_fragments(label))
    return _ColumnLabel(
        text=text, words=words,
        in_years=bool(COLUMN_UNIT_RE.search(label)) and not MATURITY_BUCKETS_RE.search(label),
        per_share=per_share,
        equity_account=named_account or bool(EQUITY_ACCOUNT_COLUMN_RE.search(words)),
        shares=bool(SHARE_COLUMN_RE.search(words)) and not per_share and not named_account,
        amount=bool(AMOUNT_COLUMN_RE.search(text)), dollar="$" in words,
        prefixed_symbol=prefixed.group(0) if prefixed else "",
        named=frozenset(named_currencies(text)),
        percent="%" in percent_words or bool(PERCENT_COLUMN_WORD_RE.search(percent_words)),
        basis_points="%" not in percent_words and bool(BASIS_POINTS_COLUMN_RE.search(words)),
        structural_year=bool(STRUCTURAL_YEAR_LABEL_RE.match(text)),
    )


def scale_exceptions(text: str) -> set[str]:
    return {"shares"} if _reads_as_caption(text or "") and SCALE_EXCEPT_SHARES_RE.search(text or "") else set()


# "(Millions of Dollars, except per share amounts)": the caption says the
# table holds per-share amounts the scale does not reach (v2.19, D24).
SCALE_EXCEPT_PER_SHARE_RE = re.compile(r"\bexcept\b[^)]*?\bper[\s-]share\b", re.IGNORECASE)


def per_share_excepted(text: str) -> bool:
    return _reads_as_caption(text or "") and bool(SCALE_EXCEPT_PER_SHARE_RE.search(text or ""))


# What a caption says its scale leaves out, beyond shares and per-share amounts, and how a row that is one of them is
# known by its label: "(in millions, except ratios)" and "Overhead ratio", "except rates" and "Average rate",
# "except headcount" and "Headcount". JPMorgan's captions say this on most of its tables, and a ratio printed without
# a percent sign under one was read as that many millions of dollars. "Interest rate contracts" and "Exchange rate
# impact" are amounts of money named for a rate, so a row is a rate only where the word ends its label or a
# parenthesis follows it. A percentage is likewise one only where the label ends with the word or the sign:
# UnitedHealth lists its notes as "$500 1.25%, Jan 2026", and the figure beside each is its carrying value. Nor is
# a label that is a percentage itself: its "2%" heads the change in fair value if rates rose by that much.
# Employees counted by their role are employees too: under "(in millions, except ranking data, ratios and employees)"
# JPMorgan's "Number of Global Private Bank client advisors", 4,101, was 4,101,000,000. Not "Advisory" or "Advisor-led
# client assets", which are money.
_EMPLOYEE_ROW_RE = re.compile(r"\bheadcount\b|\bemployees\b|\badvisors\b", re.IGNORECASE)
# Ratios a filer names without the word, each in the one form the corpus prints it. JPMorgan's "Allowance for loan
# losses to period-end loans", 0.20, and "Return on assets", 1.29, were $200,000 and $1,290,000. Its "N.A. LCR
# (average)" and "Net charge-off rates", and Ford Credit's "Financial statement leverage (to 1)", were likewise read in
# the caption's millions or billions. A loan or loss must stand before the "to", and a period-end, total, average,
# retained or nonaccrual balance of loans after it: "Transfers to Level 3", "Additions to nonaccrual loans" and
# MetLife's "Repayments (issuances) of loans to subsidiaries", under "(In millions, except ratios)", are money. A return
# is on equity, assets, capital, an investment or sales, and ends the label but for a parenthesis or a dash: "Return of
# capital", a pension's "Return on plan assets" and Morgan Stanley's "Return on referenced investments" are money. Of
# rates only a charge-off or delinquency rate is taken for a ratio; other rates are left to "except rates". JPMorgan
# heads rows "30+ day delinquency rate" under "(in millions, except ratio data)", and its Card Services 2.16 was
# $2,160,000. "... coverage" is left out: no coverage ratio under such a caption lacks the word, and Allstate's "Auto
# insurance – physical damage coverage" is money.
_RATIO_ROW_RE = re.compile(
    r"\bratios?\b"
    r"|\b(?:losses|loans)\s+to\s+(?:(?:total|period-end|average|retained|nonaccrual)\s+)+loans\b"
    r"|^\s*return\s+on\s+(?!plan\b)(?:[\w’'-]+\s+){0,4}?(?:equity|assets|capital(?:\s+employed)?|investment|sales)\s*(?:\(|[-–—]|$)"
    r"|\b(?:LCR|SLR|NSFR)\s*(?:\(|$)"
    r"|\b(?:charge-off\S*|delinquency)\s+rates?\s*(?:\(|$)"
    r"|\(\s*to\s+1\s*\)", re.IGNORECASE)
SCALE_EXCEPTION_ROWS = {
    "ratio": _RATIO_ROW_RE,
    "rate": re.compile(r"\brates?\s*(?:\(|:|$)", re.IGNORECASE),
    "percent": re.compile(r"(?:[A-Za-z)][\s(]*%|\bpercent(?:age)?s?)\s*\)?\s*:?\s*$", re.IGNORECASE),
    "headcount": _EMPLOYEE_ROW_RE,
    "employee": _EMPLOYEE_ROW_RE,
    "ranking": re.compile(r"\brank(?:ing|ed)?s?\b", re.IGNORECASE),
}
SCALE_EXCEPTION_CLAUSE_RE = re.compile(r"\bexcept\b([^)]*)", re.IGNORECASE)
# The requirement a bank states for the percentage in the row above it: JPMorgan's TLAC table has "% of RWA | 27.6 %"
# and then "Regulatory requirements | 23.0", under "(in billions, except ratio)", and 23.0 was $23 billion. Citigroup
# writes "Regulatory requirement(1)(2)".
REQUIREMENT_ROW_RE = re.compile(r"^\s*regulatory\s+requirements?\s*(?:\(\d{1,2}\)\s*)*$", re.IGNORECASE)
# A label or heading that names a margin, a ratio or a rate, which a filer prints as a percentage without saying so:
# UnitedHealth's "Operating cost ratio", "Operating margin", "Tax rate" and "Net earnings margin (b)". The word ends the
# label but for a note mark, as with "except rates". A margin is as often money: Microsoft's "Gross margin | 62,559".
PERCENT_NAME_ROW_RE = re.compile(r"\b(?:margins?|ratios?|rates?)\s*(?:\(|:|$)", re.IGNORECASE)
# Measures that filers print as percentages and that no filing in the corpus prints as money, each named so in more
# than one filing: Bank of America's, Wells Fargo's, Citigroup's and Capital One's efficiency ratios, JPMorgan's, Bank of
# America's and Citigroup's supplementary leverage ratios, and Capital One's and Wells Fargo's effective tax rates. The
# whole label but for a note mark or a parenthesis: "Effective tax rate" also heads the amount of tax in a reconciliation,
# "Effective tax rate | $ 1,508 | 19.3 %", which _percent_cells_by_row leaves to its "$".
STRONG_PERCENT_ROW_RE = re.compile(
    r"^\s*(?:efficiency\s+ratio|supplementary\s+leverage\s+ratio|effective\s+(?:income\s+)?tax\s+rate)\b"
    r"(?:\s*\([^()]*\))*(?:\s+from\s+continuing\s+operations)?\s*$", re.IGNORECASE)
# A heading over a block of actuarial or valuation assumptions: Bank of America's "Weighted-average assumptions used to
# determine net cost for years ended December 31".
ASSUMPTIONS_HEADING_RE = re.compile(r"\bassumptions\b", re.IGNORECASE)
# A heading over rows of ratios: KeyCorp's "CAPITAL RATIOS", Bank of America's "Performance ratios", Allstate's "Expense
# ratio". Not one that names a ratio of one thing to another, which heads its own parts (_ratio_section_cells).
RATIO_SECTION_HEADING_RE = re.compile(r"\bratios?\b", re.IGNORECASE)
RATIO_OF_HEADING_RE = re.compile(r"^\s*ratios?\s+of\b", re.IGNORECASE)
# The numbered caption a filer sets just above a table, the end of the text before it: Capital One's "Table 12.1: Capital
# Ratios Under Basel III(1)(2)", Zions' "Schedule 33 CAPITAL RATIOS". Prose before a table is not a caption.
NUMBERED_CAPTION_RE = re.compile(r"(?<![a-z])(?:Table|TABLE|Schedule|SCHEDULE|Figure|FIGURE)\s+[\w.-]{0,6}\d[\w.-]{0,6}[:.]?\s+([A-Z][^:.]{2,99})$")
# A row of assumptions that names a percentage: Bank of America's "Expected return on plan assets" and "Rate of compensation
# increase". Not Ford's "Expected stock option term (years) | 7.1" below "Expected volatility | 30.0 %".
ASSUMED_RATE_ROW_RE = re.compile(r"\b(?:rates?|returns?|yields?)\b", re.IGNORECASE)
# A label that names a rate, a ratio or an assumption anywhere in it, whose row may sign its own figures
# (_percent_cells_by_row): Wells Fargo's "Prepayment speed assumption | 11.9 | % | 19.5".
ROW_RATE_NAME_RE = re.compile(r"\b(?:yields?|rates?|returns?|coupons?|ratios?|margins?|assumptions?)\b", re.IGNORECASE)
# A label that names a yield, rate or return anywhere in it: Capital One's "Average yield on loans". Such a row is as
# often money ("Interest rate contracts", "Return of capital"), so by this name it only continues a block of percentages
# or, printing a "%" on every figure, opens one (_percent_cells_by_name).
YIELD_NAME_ROW_RE = re.compile(r"\b(?:yields?|rates?|returns?)\b", re.IGNORECASE)
# A row that states its own scale in its label, "Third-party mortgage loans serviced (in billions)", is one of the
# rows a caption means by "except where otherwise noted", and says as much under any caption. ExxonMobil leaves out
# the "in": its "Number of regular employees at year-end (thousands)", under "(millions of dollars)", gave 57.9 as
# 57,900,000. A bare "(thousands)" is not read as a caption (SCALE_RE wants the "in"), so unlike "(in billions)" it
# leaves the table's own scale certain. Sherwin-Williams writes "Sales per employee (thousands of dollars)".
ROW_SCALE_RE = re.compile(r"\(\s*(?:\$\s*)?(?:in\s+)?(thousands|millions|billions)(?:\s+of\s+(?:u\.?s\.?\s+)?dollars)?\s*\)",
                          re.IGNORECASE)
# The same scale on a row of shares, which the caption's money scale does not reach: ExxonMobil's "Weighted-average
# number of common shares outstanding (millions)" and Sherwin-Williams' "Average shares outstanding - diluted
# (thousands)" were 4,305 and 94,988 shares. Only the bare form: a row "(in millions)" with no date in its label makes
# the table uncertain (_grid_caption_cells), and its shares are left withheld with everything else. No share row of
# the corpus with a date and "(in millions)" was left unscaled.
# ExxonMobil's note on earnings per share writes "(millions of shares)".
BARE_ROW_SCALE_RE = re.compile(r"\(\s*(thousands|millions|billions)(?:\s+of\s+shares)?\s*\)", re.IGNORECASE)
# A row that names times as the unit of its figures: ExxonMobil's "Ratio of current assets to current liabilities
# (times)", under "(millions of dollars)", gave 1.15 as 1,150,000. Only the unit in parentheses: MetLife names rows of
# loans by their coverage, "> 1.20x" and "1.00x - 1.20x", and the figures beside them are money.
RATIO_UNIT_ROW_RE = re.compile(r"\(\s*times\s*\)", re.IGNORECASE)
# The mark a filer prints after a figure in times: Sherwin-Williams' "Asset turnover | 0.9 | x".
TIMES_MARK_RE = re.compile(r"^(?:x|\u00d7|times)$", re.IGNORECASE)
# A ratio that is a multiple by its name, which the whole label must be but for a note mark: Sherwin-Williams' and
# Parker-Hannifin's "Current ratio | 1.0" under "(millions of dollars)" were $1,000,000, and Chevron's "Interest
# Coverage Ratio" and Ford Credit's "Financial statement leverage (to 1)" were withheld as money of no known scale.
# Shell's "Turnover" is its revenue, so a turnover must be of assets or inventory; "Auto insurance – physical damage
# coverage" is money, so a coverage must be of interest or fixed charges and end the label.
TIMES_NAME_ROW_RE = re.compile(
    r"^\s*(?:(?:current|quick|acid[\s-]+test)\s+ratio"
    r"|(?:total\s+)?(?:asset|inventory)\s+turnover"
    r"|(?:interest|fixed[\s-]+charges?)\s+coverage(?:\s+ratio)?"
    r"|(?:net\s+)?debt[\s-]+to[\s-]+(?:adjusted\s+)?ebitda(?:\s+ratio)?)\s*(?:\([a-z0-9]{1,2}\)\s*)*$"
    r"|\(\s*to\s+1\s*\)", re.IGNORECASE)


_EXCEPTED_COUNT_RE = re.compile(r"\bnumbers?\s+of\s+(?:[a-z]+\s+)?([a-z]+)", re.IGNORECASE)


def excepted_counts(caption: str) -> list[re.Pattern[str]]:
    """What a caption's scale leaves out as a count: MetLife's "(In millions, except number of claims)" leaves its
    claims as printed. Shares have rules of their own (scale_exceptions)."""
    clause = SCALE_EXCEPTION_CLAUSE_RE.search(caption or "")
    if not clause or not _reads_as_caption(caption):
        return []
    nouns = {match.group(1).lower().rstrip("s") for match in _EXCEPTED_COUNT_RE.finditer(clause.group(1))}
    return [re.compile(rf"\b{re.escape(noun)}s?\b", re.IGNORECASE) for noun in sorted(nouns) if noun != "share"]


def excepted_rows(caption: str) -> list[re.Pattern[str]]:
    """How to know the rows a caption's scale leaves out, from the words after its "except"."""
    clause = SCALE_EXCEPTION_CLAUSE_RE.search(caption or "")
    if not clause or not _reads_as_caption(caption):
        return []
    return [pattern for word, pattern in SCALE_EXCEPTION_ROWS.items() if re.search(rf"\b{word}", clause.group(1), re.IGNORECASE)]


NOTED_EXCEPTION_RE = re.compile(r"\b(?:as|where|unless)\s+(?:otherwise\s+)?noted\b", re.IGNORECASE)


def excepts_what_is_noted(caption: str) -> bool:
    """Whether a caption's scale leaves out what the table notes otherwise: Capital One's "(Dollars in millions, except
    as noted)", Citigroup's "except as otherwise noted"."""
    clause = SCALE_EXCEPTION_CLAUSE_RE.search(caption or "")
    return bool(clause and NOTED_EXCEPTION_RE.search(clause.group(1)) and _reads_as_caption(caption))


# A row named for basic or diluted earnings and nothing that makes it a count: "Basic", "Diluted:", "Diluted earnings",
# "Basic net income from continuing operations attributable to common stockholders". row_kind keeps a count a count.
BASIC_OR_DILUTED_ROW_RE = re.compile(r"^\s*(?:basic|diluted)\b(?!.*\bshares?\b)", re.IGNORECASE)
_CENTS_RE = re.compile(r"\d\.\d{2}(?!\d)")


def _in_cents(parsed: dict[str, Any]) -> bool:
    """Whether a figure is given to the cent and is under a thousand, as an amount per share is: 4.74, (2.09), $ 0.67."""
    value = parsed.get("display_value")
    text = parsed.get("raw_text") or ""
    return value is not None and abs(value) < 1000 and len(_CENTS_RE.findall(text)) == 1 and not re.search(r"\d\.\d{3}", text)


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
    looked up where the filing defines it (unit_kinds). An exhibit is a document of its own and leaves its units to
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


def unit_kinds(html: str) -> dict[str, str]:
    """The kind of each unit a document defines, by the unit's id (unit_definitions)."""
    return {unit: kind for unit, (kind, _) in unit_definitions(html).items()}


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


# ================================================================ parser

_FONT_WEIGHT_RE = re.compile(r"font-weight\s*:\s*(bold|bolder|[6-9]00)\b", re.IGNORECASE)


_VALIGN_SUPER_RE = re.compile(r"vertical-align\s*:\s*(super|text-top)\b", re.IGNORECASE)


def _css_super(style: str) -> bool:
    """True when an inline style raises the text as a superscript."""
    return bool(style) and bool(_VALIGN_SUPER_RE.search(style))


def _css_bold(style: str) -> bool:
    """True when an inline style declares a bold weight."""
    return bool(style) and bool(_FONT_WEIGHT_RE.search(style))


class _TableReader(HTMLParser):
    """
    Collects tables, keeping class, span and superscript information, plus the
    block text immediately preceding each table.
    """

    BLOCK_TAGS = {"div", "p", "span", "b", "strong", "font", "h1", "h2", "h3", "h4"}
    CONTEXT_CHARS = 400

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[dict[str, Any]] = []
        self._stack: list[list[list[dict[str, Any]]]] = []
        self._contexts: list[str] = []
        # What each open table was in the middle of when a table began inside one of its cells: its row, its cell and
        # that cell's text so far. See _begin_table.
        self._held: list[tuple[Any, ...]] = []
        # For each open table, what a table that begins inside it has before it: the table's own preceding text, then
        # the words of its cells so far. See _begin_table.
        self._said: list[list[str]] = []
        self._rows: list[list[dict[str, Any]]] | None = None
        self._row: list[dict[str, Any]] | None = None
        self._cell: dict[str, Any] | None = None
        self._buf: list[str] = []
        self._sup: list[str] = []
        self._in_sup = False
        self._sup_tags: list[str] = []
        self._outside: list[str] = []

    @staticmethod
    def _span(value: str | None) -> int:
        try:
            return max(1, min(int(value or 1), 200))
        except (TypeError, ValueError):
            return 1

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "table":
            self._begin_table()
            return
        if tag in ("tr", "td", "th") and self._said:
            self._said[-1].append(" ")
        if tag == "tr" and self._rows is not None:
            self._flush_row()
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._flush_cell()
            self._cell = {
                "class": a.get("class", ""),
                "colspan": self._span(a.get("colspan")),
                "rowspan": self._span(a.get("rowspan")),
                "header": tag == "th",
                "bold": _css_bold(a.get("style", "")),
            }
            self._buf, self._sup = [], []
        elif tag == "ix:nonfraction" and self._cell is not None:
            # The filer's own statement of what the figure in this cell is: its concept, its unit and the power of
            # ten it is shown in. Two figures tagged in one cell are two facts, and the cell is then left to the
            # caption as an untagged one is.
            self._cell["ix"] = None if "ix" in self._cell else {
                "name": a.get("name", ""), "unit": a.get("unitref", ""), "scale": a.get("scale", ""), "format": a.get("format", "")}
            if _css_bold(a.get("style", "")):
                self._cell["bold"] = True
        elif tag == "sup" and self._cell is not None:
            self._in_sup = True
            self._sup_tags.append(tag)
        elif self._cell is not None and _css_super(a.get("style", "")):
            # Footnote marks printed as <span style="vertical-align:super">
            # rather than <sup>: Deutsche Bank uses 1,515 of them and no
            # <sup>. Folding the mark into the value turned 29.1% into 29.18%
            # (v2.14, D12).
            self._in_sup = True
            self._sup_tags.append(tag)
            if _css_bold(a.get("style", "")):
                self._cell["bold"] = True
        elif tag in ("b", "strong") and self._cell is not None:
            self._cell["bold"] = True
        elif self._cell is not None and _css_bold(a.get("style", "")):
            # Filing agents bold a header with font-weight on a span or div,
            # not with <b>: "font-weight:700" on AirSculpt's and Microsoft's
            # column names (v2.14, D10).
            self._cell["bold"] = True
        elif tag in ("br", "p", "div") and self._cell is not None:
            self._buf.append(" ")

    def _begin_table(self) -> None:
        """
        Start a table, which may be inside a cell of another.

        The rows were kept one list to a table, but the row and the cell being read were kept once, for whichever
        table was innermost. So a table inside a cell took over the row its cell was in: the cells already read in
        that row, "Outer label" and "111", became the first row of the inner table, and when the inner table ended
        the outer one had no row left, so the cells after it in the same row, "999", were dropped. Both tables came
        out wrong, and each looked like a table.

        Each table now has its own row and cell. What the outer one was reading is put aside here and taken up again
        where the inner one ends (_end_table). The text of the inner table is the inner table's: it is not also the
        text of the cell it sits in.

        A table inside a cell had no preceding text, so an "(In millions)" in a row above it, in its own cell or above
        the table around it was never read, and its figures were taken as units. Its preceding text is now that of the
        table around it and that table's words up to here; a second table in the same one gets the words since the
        first, as tables one after another do outside any table.
        """
        before = self._said[-1] if self._said else self._outside
        preceding = re.sub(r"\s+", " ", "".join(before)).strip()[-self.CONTEXT_CHARS:]
        before.clear()
        self._said.append([preceding])
        self._held.append((self._row, self._cell, self._buf, self._sup, self._in_sup, self._sup_tags))
        self._row, self._cell, self._buf, self._sup, self._in_sup, self._sup_tags = None, None, [], [], False, []
        self._stack.append([])
        self._contexts.append(preceding)
        self._rows = self._stack[-1]

    def _end_table(self) -> None:
        """End the innermost open table, keep it if it has rows, and go back to what the table around it was reading."""
        self._flush_row()
        rows = self._stack.pop()
        context = self._contexts.pop()
        self._said.pop()
        if rows:
            self.tables.append({"rows": rows, "preceding_text": context})
        self._rows = self._stack[-1] if self._stack else None
        self._row, self._cell, self._buf, self._sup, self._in_sup, self._sup_tags = self._held.pop()

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            (self._sup if self._in_sup else self._buf).append(data)
        (self._said[-1] if self._said else self._outside).append(data)

    def _flush_cell(self) -> None:
        if self._cell is None:
            return
        self._cell["text"] = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        self._cell["footnote"] = re.sub(r"\s+", " ", "".join(self._sup)).strip()
        if self._row is not None:
            self._row.append(self._cell)
        self._cell = None
        self._buf, self._sup = [], []

    def _flush_row(self) -> None:
        self._flush_cell()
        if self._row and self._rows is not None:
            self._rows.append(self._row)
        self._row = None

    def handle_endtag(self, tag: str) -> None:
        if self._sup_tags and tag == self._sup_tags[-1]:
            self._sup_tags.pop()
            self._in_sup = bool(self._sup_tags)
        elif tag in ("td", "th"):
            self._sup_tags = []
            self._in_sup = False
            self._flush_cell()
        elif tag == "tr":
            self._flush_row()
        elif tag == "table":
            if self._stack:
                self._end_table()

    def close(self) -> None:
        while self._stack:          # a table the document never closed, and any it was inside: each keeps its own rows
            self._end_table()
        super().close()


MAX_GRID_CELLS = 1_000_000


def build_matrix(rows: list[list[dict[str, Any]]]) -> list[list[dict[str, Any]]]:
    """
    Resolve rowspan and colspan into a rectangular matrix.

    Each cell is placed at the first free column of its row, then reserved
    across every row and column it spans. Continuation positions carry the same
    text with origin=False so a caller can tell a real value from a span echo.
    """
    # A span is believed up to 200 either way, so one cell can claim 40,000 places in the grid, and a table of ninety
    # such cells, four kilobytes of markup, was laid out as 3.6 million of them. The largest table of the 75 filings
    # in the corpus is 23,103 places. A table that claims more than MAX_GRID_CELLS is not laid out, and is no table.
    if sum(cell["rowspan"] * cell["colspan"] for row in rows for cell in row) > MAX_GRID_CELLS:
        return []
    occupied: dict[tuple[int, int], dict[str, Any]] = {}
    max_col = 0

    for r, row in enumerate(rows):
        col = 0
        for cell in row:
            while (r, col) in occupied:
                col += 1
            for dr in range(cell["rowspan"]):
                for dc in range(cell["colspan"]):
                    occupied[(r + dr, col + dc)] = {
                        "text": cell["text"],
                        "footnote": cell.get("footnote", ""),
                        "class": cell["class"],
                        "header": cell["header"],
                        "bold": cell.get("bold", False),
                        # Carried through so a caller can tell a cell that
                        # genuinely spans the table from one that merely
                        # happens to be the only text in its row.
                        "colspan": cell["colspan"],
                        "rowspan": cell["rowspan"],
                        "origin": dr == 0 and dc == 0,
                        "ix": cell.get("ix") if dr == 0 and dc == 0 else None,
                    }
            col += cell["colspan"]
            max_col = max(max_col, col)

    height = max((r for r, _ in occupied), default=-1) + 1
    if height * max_col > MAX_GRID_CELLS:        # few places claimed, far apart: the rectangle around them is the cost
        return []
    blank = {"text": "", "footnote": "", "class": "", "header": False,
             "bold": False, "colspan": 1, "rowspan": 1, "origin": False, "ix": None}
    return [[occupied.get((r, c), dict(blank)) for c in range(max_col)] for r in range(height)]


# ================================================================ table model

class _SectionState:
    """Where a walk down a table's rows stands: the heading the rows are under and what it says about them, and whether
    a local shares section is open. Table.cell_facts moves it on a row at a time."""

    __slots__ = ("label", "kind", "confirmed", "persistent", "share_scale", "counted")

    def __init__(self) -> None:
        self.share_scale = 0        # a local "Number of shares in million" section (D34)
        self.counted = ""           # a heading of counts of things, "Unit counts", over the rows that are its counts
        self.close()

    def close(self) -> None:
        """No section is open. A local shares section, which outlives a nested subheading, is left as it is, and so is
        a heading of counts, whose rows are each unrecognised and would otherwise close it."""
        self.label = ""
        self.kind = ""
        self.confirmed = False      # has a recognised child been seen yet?
        self.persistent = False     # an explicit category heading (D29)


class Table:
    """One parsed table, as a display grid plus normalised cell facts."""

    MAX_HEADER_ROWS = 6
    MAX_PERIOD_HEADING = 60     # characters: "Three Months Ended September 27, 2026" is 37, and a sentence is more

    def __init__(self, table_id: str, matrix: list[list[dict[str, Any]]],
                 source: dict[str, Any] | None = None, preceding_text: str = "") -> None:
        self.table_id = table_id
        self.matrix = matrix
        self.source = source or {}
        self.preceding_text = preceding_text
        self.title = ""
        self.scales: list[tuple[str, int]] = []
        self.scale_source = "none"
        self.table_currency = ""
        self.currency_symbol = ""
        self.currency_source = "none"
        self.number_locale = ""
        self.locale_source = "none"
        self.header_rows = 0
        self.caption_rows: set[int] = set()     # header rows that are a caption over the periods, not a column's name
        self.warnings: list[str] = []
        # v2.32, Stage 1b: the registry code of each entry in self.warnings, parallel by index.
        self.warning_codes: list[str] = []
        self._analyse()

    # -- structure ------------------------------------------------------

    def _row_has_data(self, row: list[dict[str, Any]]) -> bool:
        """Any non-empty cell beside the label, dashes included; a note reference is not data (D35)."""
        notes = self.note_columns
        return any(c["origin"] and (c["text"] or "").strip() for i, c in enumerate(row) if i > 0 and i not in notes)

    @property
    def note_columns(self) -> set[int]:
        """
        Columns whose whole label is "Note" or "Notes" (v2.21, D35), from the
        final column labels. Recomputed whenever the labels change: the
        first candidate cached this while the leading header block was
        still being decided, when no "Note" label existed yet, and so
        missed the column for good on three corpus tables (review).
        """
        key = tuple(self.column_labels)
        if getattr(self, "_note_columns_key", None) != key:
            self._note_columns = {c for c, lab in enumerate(key)
                                  if c > 0 and NOTE_COLUMN_RE.match(_strip_footnote_marks(lab or ""))}
            self._note_columns_key = key
        return self._note_columns

    def _borrowed_label_columns(self) -> set[int]:
        """
        Columns with no header cell of their own: every header cell over one also spans a column that has one more.
        Visa sets its note marks in such columns, under "Nine Months Ended June 30, 2026" but beside "Series B", or
        under nothing but "(in millions, except per share data)".
        """
        width = len(self.matrix[0]) if self.matrix else 0
        cells: list[set[tuple[int, int]]] = []
        for c in range(width):
            over = set()
            for h in range(self.header_rows):
                row = self.matrix[h]
                text = (row[c]["text"] or "").strip()
                if not text:
                    continue
                # Each column under a spanning cell holds a copy of it, so the cell is known by where it starts.
                start = c
                while start > 0 and not row[start]["origin"] and row[start - 1]["text"] == row[c]["text"] \
                        and c - start + 1 < row[c]["colspan"]:
                    start -= 1
                over.add((h, start))
            cells.append(over)
        return {c for c in range(1, width) if any(cells[c] < cells[d] for d in range(1, width))}

    def _mark_columns(self, labels: list[str]) -> set[int]:
        """
        Columns that no label of their own names and that hold nothing but untagged "(n)": where Wells Fargo sets its
        note marks, beside a figure, "$ | 3,803 | (3)", or beside an input's name, "Default rate | (4) | 0.3". A column
        under a label of its own counts if its marks are set wider than the figures (_marks_set_wider_than_figures). Only
        candidates: _is_note_mark decides each cell by the row it is in.
        """
        key = (self.header_rows, tuple(labels))
        if getattr(self, "_mark_columns_key", None) != key:
            found: set[int] = set()
            borrowed = None
            for c in range(1, len(labels)):
                # A cell spanning into the column counts as what the column holds, unless it runs from the row's label:
                # a heading, or the note itself, as Exxon closes its reserves table with "(1) See previous pages ..."
                # across every column.
                rows = [row for row in self.body_rows if c < len(row) and (row[c]["text"] or "").strip()
                        and not (not row[c]["origin"] and row[0]["origin"] and row[0]["colspan"] > c)]
                filled = [row[c] for row in rows]
                if not filled or not all(not cell.get("ix") and _LONE_MARK_RE.match(cell["text"].strip()) for cell in filled):
                    continue
                if labels[c].strip():
                    borrowed = self._borrowed_label_columns() if borrowed is None else borrowed
                    if c not in borrowed and not self._marks_set_wider_than_figures(rows, c):
                        continue
                found.add(c)
            self._mark_columns_found, self._mark_columns_key = found, key
        return self._mark_columns_found

    def _marks_set_wider_than_figures(self, rows: list[list[dict[str, Any]]], c: int) -> bool:
        """
        Whether each "(n)" in column `c` of `rows` is set in a cell wider than every figure beside it, with the figure's
        currency symbol, as words are and figures are not. American Tower's Schedule III sets "(3)" across all three
        columns under "Initial cost to company", where its figures take two, "$ | 1,800.0 | " or "7,683.4 | ". A change
        is set as the figures beside it are: Procter & Gamble's "Foreign Exchange Impact" of "(3)" is as wide as the "4"
        and "1" in its row, and a change with no "$" takes the column the figures' "$" is in.
        """
        compared = False
        for row in rows:
            start = c
            while start > 0 and not row[start]["origin"]:
                start -= 1
            # Other marks are no measure of the figures: American Tower's "(2)" and "(5)" are as wide as its "(3)".
            widths = [cell["colspan"] + (row[i - 1]["colspan"] if self._carrier(row, i) else 0) for i, cell in enumerate(row)
                      if i > 0 and i != start and cell["origin"] and (cell.get("ix") or self._is_value_cell(cell))
                      and not (not cell.get("ix") and _LONE_MARK_RE.match((cell["text"] or "").strip()))]
            if not widths:
                continue
            if row[start]["colspan"] <= max(widths):
                return False
            compared = True
        return compared

    def _is_note_mark(self, row: list[dict[str, Any]], c: int, labels: list[str]) -> bool:
        """
        Whether cell `c` is a note mark in a column of marks (_mark_columns), by the row's other figures: each stands
        under a named column, or, where the header was not found, each is tagged and the mark is not. A negative in a
        column with no name has a figure with no name beside it: in a table that names no column, a 2007 10-K's
        "34 | (13) | 21", or in a row set out of line with its header, Pfizer's "Int'l. | 244 | 253 | (3)", where 244
        stands under no label and the "(3)" is a change of three percent.

        Under a label, borrowed from a spanning header (_borrowed_label_columns) or its own, only the tags count, and a
        currency symbol before the mark makes it money. A row with no other figure follows the rest of its column, so
        Wells Fargo's "(4)" beside its column names, set in the body, is a mark as the "(5)" further down is; or, with
        no label, it opens a note, "(1) | The amounts in this column reflect ...". Otherwise it is left as it is.
        """
        marks = self._mark_columns(labels)
        if c not in marks:
            return False
        by_row = self._note_mark_by_row(row, c, labels, marks)
        if by_row is not None:
            return by_row
        after = [cell for cell in row[c + 1:] if cell["origin"] and (cell["text"] or "").strip()]
        if not any((cell["text"] or "").strip() for cell in row[:c]) and after \
                and clean_cell(after[0]["text"], "", self.number_locale)["value_type"] == "text" \
                and sum(ch.isalpha() for ch in after[0]["text"]) > 1:
            return True
        decided = [self._note_mark_by_row(other, c, labels, marks) for other in self.body_rows
                   if c < len(other) and other[c]["origin"] and (other[c]["text"] or "").strip()]
        decided = [d for d in decided if d is not None]
        return bool(decided) and all(decided)

    def _note_mark_by_row(self, row: list[dict[str, Any]], c: int, labels: list[str], marks: set[int]) -> bool | None:
        """Whether the row's other figures make cell `c` a note mark (_is_note_mark), or None if it has none."""
        # The open half of a negative split over two cells, "(31" | ")", is a figure too, and so is a tagged dash.
        others = [(i, cell) for i, cell in enumerate(row)
                  if i > 0 and i not in marks and cell["origin"]
                  and (cell.get("ix") or self._is_value_cell(cell) or SPLIT_OPEN_RE.match(cell["text"] or ""))]
        if not others:
            return None
        tagged = all(cell.get("ix") for _, cell in others)
        if c < len(labels) and labels[c].strip():
            return tagged and not self._carrier(row, c)
        return tagged or all(i < len(labels) and labels[i].strip() for i, _ in others)

    @staticmethod
    def _is_note_continuation_row(row: list[dict[str, Any]]) -> bool:
        texts = [(c["text"] or "").strip() for c in row if c["origin"] and (c["text"] or "").strip()]
        return (len(texts) == 1 and bool(NOTE_COLUMN_RE.match(_strip_footnote_marks(texts[0])))
                and not (row[0]["text"] or "").strip())

    @staticmethod
    def _row_has_raw_values(row: list[dict[str, Any]]) -> bool:
        """Any numeric-looking cell beside the label, before any semantics (used while headers are decided)."""
        return any(
            clean_cell(c["text"])["value_type"] in ("number", "percent")
            for c in row[1:] if c["origin"]
        )

    def _row_has_values(self, row: list[dict[str, Any]]) -> bool:
        notes = self.note_columns
        return any(
            clean_cell(c["text"])["value_type"] in ("number", "percent")
            for i, c in enumerate(row) if i > 0 and c["origin"] and i not in notes
        )

    def _whole_figures(self, row: list[dict[str, Any]]) -> bool:
        """Whether every cell beside the label is a whole figure or a dash, as a row of counts prints them."""
        texts = [c["text"].strip() for i, c in enumerate(row)
                 if i > 0 and c["origin"] and i not in self.note_columns and c["text"].strip()]
        return all(text in DASHES or _WHOLE_FIGURE_RE.match(text) for text in texts)

    def _effective_row_kind(self, row: list[dict[str, Any]]) -> str:
        """
        The row's kind from its label and, for one form, its own values
        (v2.21, D31). A label that quotes a rate, "Common stock dividends
        ($3.24 per share)" or "Cash dividends declared of $0.66 per common
        share", reads as a per-share label; in Con Edison's and Peoples
        Bancorp's equity statements the cells beside it are the dividend
        totals in millions or thousands, left unscaled as -1,127 and -6,901.
        The filing itself settles it: the table carries a money scale with a
        per-share exception, the row has parsed numbers, and none of them is
        the quoted rate, so the rate is descriptive and the row is money.
        Apple's "declared at $2.18 per share or RSU" rows, whose values do
        not parse, are left as they are. Used by cell_facts and by
        _per_share_block_rows alike, so a descriptive row is never a D24
        anchor.
        """
        label = row[0]["text"] if row else ""
        kind = row_kind(label)
        if kind != "per_share_value":
            return kind
        # The values are the evidence, whatever the caption says or does not say: Chevron's statement of equity has
        # no caption the reader finds, and Alphabet's does not except per-share amounts, and in both "Cash dividends
        # ($6.04 per share) | (11,336)" is the total. Where the table has no scale the row then has no value, which
        # is better than 11,336 dollars a share.
        rates = quoted_rates(_strip_footnote_marks(label))
        if not rates:
            return kind
        values = []
        for c, cell in enumerate(row):
            if c == 0 or not cell["origin"] or not (cell["text"] or "").strip():
                continue
            parsed = clean_cell(cell["text"], cell.get("footnote", ""), self.number_locale)
            if parsed["value_type"] == "number":
                values.append(abs(parsed["display_value"]))
        if values and all(v not in rates for v in values):
            return ""
        return kind

    def label_blocks(self) -> dict[int, list[str]]:
        """Where the column labels change partway down the table, by the body row its heading starts on: the labels from
        that row on, one for each column of the grid. The rows of each block's own heading are in local_header_rows."""
        found = self._local_header_blocks()
        return {self._heading_starts.get(r, r): labels for r, labels in found.items()}

    def _local_header_blocks(self) -> dict[int, list[str]]:
        """
        Column labels re-stated by a header block inside the table body
        (v2.20, D27). Returns {first data row index after the block: labels}.

        TSMC's hedge tables (row 12 of the validation corpus) hold two
        sections in one HTML table: "Hedging Instruments" with a "Contract
        Amount (US$ in Millions)" column, then "Hedged Items" with its own
        header rows, "Asset Carrying Amount" / "NT$" / "(In Millions)". The
        initial column label leaked into the second section, and D26 then
        asserted USD on an NT$3,129.2 million carrying amount that the
        instance tags in TWD. Local column evidence outranks stale
        table-initial column evidence.

        Narrow, as observed: a block is a run of consecutive body rows with
        no values, immediately before a row with values, in which one row is
        a symbol row (every non-empty cell beside the label is a standalone
        currency symbol, at least one of them prefixed, "NT$" / "US$"). The
        block's cell texts are joined top-down per column into the new
        labels; a column the block does not mention gets an empty label and
        so fails closed rather than keeping the old one.

        The rows of a recognised block are header rows, not data: they are
        recorded in self.local_header_rows and cell_facts() does not emit
        them, exactly as the table's leading header rows are not emitted
        (D10 treats header strings surfacing as text facts as a defect; a
        header block inside the body is no different, and its "(In
        Millions)" cells were coming out as paren_negative text; D28).
        """
        out: dict[int, list[str]] = {}
        self._heading_starts: dict[int, int] = {}    # the first data row of a block -> the first row of its heading
        self.local_header_rows: set[int] = set()
        width = len(self.matrix[0]) if self.matrix else 0
        pending: list[tuple[int, list[dict[str, Any]]]] = []
        for r, row in enumerate(self.body_rows):
            if self._row_has_values(row):
                if pending and any(self._is_symbol_row(p) for _, p in pending):
                    labels = [""] * width
                    for c in range(1, width):
                        parts = [(p[c]["text"] or "").strip() for _, p in pending if c < len(p) and p[c]["origin"]]
                        labels[c] = " ".join(x for x in parts if x)
                    labels[0] = "line_item"
                    out[r] = labels
                    self._heading_starts[r] = pending[0][0]
                    self.local_header_rows.update(i for i, _ in pending)
                pending = []
            elif self._row_has_data(row):
                pending.append((r, row))
            # an empty spacer row (TSMC prints one between the block and
            # its first data row) neither joins nor ends the block
        self.period_block_rows: set[int] = set()
        for rows, labels in self._period_blocks() + self._one_period_blocks() + self._label_column_blocks():
            if self.local_header_rows.isdisjoint(rows) and rows[-1] + 1 not in out:
                out[rows[-1] + 1] = labels
                self._heading_starts[rows[-1] + 1] = rows[0]
                self.local_header_rows.update(rows)
                self.period_block_rows.update(rows)
        return out

    def _period_cells(self, row: list[dict[str, Any]]) -> list[tuple[int, int, str]] | None:
        """The cells of a row beside its label, as (first column, columns spanned, text), if each names one period and
        nothing else: "December 31, 2024", "2024", "Years ended December 31,". None for any other row."""
        found = []
        for c, cell in enumerate(row):
            text = (cell["text"] or "").strip() if cell["origin"] else ""
            if not c or not text:
                continue
            if len(text) > self.MAX_PERIOD_HEADING or self._is_value_cell(cell) and not YEAR_TOKEN_RE.fullmatch(text):
                return None
            if not (YEAR_TOKEN_RE.fullmatch(text) or PERIOD_LABEL_RE.search(text)) or len(YEAR_TOKEN_RE.findall(text)) > 1:
                return None
            found.append((c, cell.get("colspan", 1), text))
        return found or None

    def _label_column_blocks(self) -> list[tuple[list[int], list[str]]]:
        """
        The blocks inside the body whose period is set in the label column, where the header sets it there too.

        BP heads a table "At 31 December 2025" in its label column, and halfway down puts "At 31 December 2024" there,
        alone, over the same rows a year earlier. JPMorgan repeats its whole header row, "December 31, 2024 (in
        millions) | Consumer | Credit card | Wholesale", with the earlier date in the label column. The labels of the
        value columns name no date, so the label column's is the only one, and it said 2025 over 220 figures of 2024
        in the corpus.

        The heading is the header's own text in the label column with other years in it, and nothing else: "At 31
        December 2024" for "At 31 December 2025", "2024" for "2025". Beside it the row has nothing, or the words of
        that header row in the same order. Rows just above or below it that repeat another header row belong to it.
        Exactly one header row may set a period in the label column, and the block needs figures below it. Its labels
        are the header's, with the label column's text put in place of that row's.
        """
        body = self.body_rows
        header = [r for r in range(self.header_rows) if r not in self.caption_rows]
        if not header or not body:
            return []

        def norm(text: str) -> str:
            return re.sub(r"[\s\u200b\ufeff\u00a0]+", " ", text or "").strip()

        def beside(row: list[dict[str, Any]]) -> list[str]:
            return [norm(cell["text"]) for c, cell in enumerate(row) if c and cell["origin"] and norm(cell["text"])]

        def template(text: str) -> str:
            """The text with its periods taken out: years, and quarters written as "4Q25"."""
            return re.sub(r"\b[1-4]Q\d{2}\b", "QQ", YEAR_TOKEN_RE.sub("YYYY", text))

        def dated_in(rows: list[int]) -> list[int]:
            return [h for h in rows if len(YEAR_TOKEN_RE.findall(norm(self.matrix[h][0]["text"]))) == 1]

        # Acme United titles each block "For the twelve months ended December 31, 2025" alone in the label column, a
        # caption, and its header rows name no period. The caption's date is then the label column's period.
        dated = dated_in(header) or dated_in(sorted(self.caption_rows))
        if len(dated) != 1:
            return []
        swapped = dated[0]
        in_force = norm(self.matrix[swapped][0]["text"])
        names = beside(self.matrix[swapped])
        name_cells = [c for c, cell in enumerate(self.matrix[swapped]) if c and cell["origin"] and norm(cell["text"])]
        others = [beside(self.matrix[h]) for h in header if h != swapped and beside(self.matrix[h])]
        captions = {norm(self.matrix[h][0]["text"]) for h in self.caption_rows if h != swapped} - {""}

        def repeats_another_header_row(row: list[dict[str, Any]]) -> bool:
            if self._is_label_only(row):
                return norm(row[0]["text"]) in captions
            return not norm(row[0]["text"]) and bool(beside(row)) and beside(row) in others

        blocks: list[tuple[list[int], list[str]]] = []
        for r, row in enumerate(body):
            label = norm(row[0]["text"]) if row and row[0]["origin"] else ""
            if not label or label == in_force or template(label) != template(in_force) or len(label) > self.MAX_PERIOD_HEADING + 40:
                continue
            # Beside it: nothing, or the header row's names again, whose own periods may move on too: Citigroup's
            # "4Q25 NCL ratio" is "4Q24 NCL ratio" a year earlier.
            said = beside(row)
            if said and [template(t) for t in said] != [template(t) for t in names]:
                continue
            rows = [r]
            j = r - 1
            while j >= 0 and len(rows) < self.MAX_HEADER_ROWS:
                if not any(norm(c["text"]) for c in body[j] if c["origin"]):
                    j -= 1
                    continue
                if not repeats_another_header_row(body[j]):
                    break
                rows.insert(0, j)
                j -= 1
            j = r + 1
            while j < len(body) and len(rows) < self.MAX_HEADER_ROWS and repeats_another_header_row(body[j]):
                rows.append(j)
                j += 1
            if blocks and set(rows) & set(blocks[-1][0]):
                continue
            if not any(self._row_has_values(body[k]) for k in range(rows[-1] + 1, len(body))):
                continue
            in_force = label
            width = len(self.matrix[0])
            labels = [""] * width
            for h in range(self.header_rows):
                for c in range(width):
                    if c and h in self.caption_rows:
                        continue
                    text = self.matrix[h][c]["text"]
                    if h == swapped and c == 0:
                        text = label
                    elif h == swapped and said:
                        # a spanned cell's echoes carry its text, so each column takes the name of the cell it is under
                        start = max((n for n in name_cells if n <= c and self.matrix[h][c]["text"] == self.matrix[h][n]["text"]), default=None)
                        if start is not None:
                            text = said[name_cells.index(start)]
                    if text and text != self.title and text not in labels[c]:
                        labels[c] = f"{labels[c]} {text}".strip()
            labels[0] = labels[0] or "line_item"
            blocks.append((rows, labels))
        return blocks

    def _one_period_blocks(self) -> list[tuple[list[int], list[str]]]:
        """
        The blocks inside the body under a heading that names one period, or one measure, where a row of the header
        named another.

        Bank of America sets a table's figures at December 31, 2025, then a row with nothing in it but "December 31,
        2024", spanning the same columns as the header's "December 31, 2025", then the same figures a year earlier.
        _period_blocks wants two periods or more in a heading, so the earlier block kept the header's date: 349 figures
        in 15 tables of the corpus said 2025 and were tagged 2024. Before the header was found, they said nothing.

        J&J does the same with lengths of time: "Fiscal Third Quarter Ended" over its segments, and partway down a row
        "Fiscal Nine Months Ended", spanning the same columns, over the nine months. Every label said the third quarter.

        The heading's row has nothing in its label column, and each of its cells sits exactly where a cell of one header
        row does, the same columns spanned, and is a period of the same kind: a year where the header has a year, a
        date or phrase with a year where it has one, a length of time with no year where it has one. Or it is words
        where the header has words: Bank of America heads its credit derivatives "Carrying Value", and partway down
        sets "Maximum Payout/Notional" over the same columns, and those rows were labelled carrying values. The block's labels are the header's with that row's cells put in
        place of the header's, joined as the header's labels are; a heading this does not match makes no block. Rows
        just below that repeat a header row exactly, as Realty Income repeats "U.S. | U.K. | Other | Total", belong to
        the heading. Like the header, a block has at most MAX_HEADER_ROWS rows, and it needs figures below it.
        """
        body = self.body_rows
        header = [r for r in range(self.header_rows) if r not in self.caption_rows]
        width = len(self.matrix[0]) if self.matrix else 0
        if not header or not body:
            return []

        def kind(text: str) -> str:
            if YEAR_TOKEN_RE.fullmatch(text):
                return "year"
            return "dated" if YEAR_TOKEN_RE.search(text) else "length" if PERIOD_LABEL_RE.search(text) else "words"

        def heading_cells(row: list[dict[str, Any]]) -> list[tuple[int, int, str]] | None:
            """The cells beside the label, if none is a figure: what a heading partway down can be."""
            found = []
            for c, cell in enumerate(row):
                text = (cell["text"] or "").strip() if c and cell["origin"] else ""
                if not text:
                    continue
                # Words only: a row of dashes or of "n/a" is a row with nothing to report, and a caption such as
                # "(Dollars in millions)" says what the figures are counted in, not which ones these are.
                if len(text) > self.MAX_PERIOD_HEADING or self._is_value_cell(cell) and not YEAR_TOKEN_RE.fullmatch(text) \
                        or len(YEAR_TOKEN_RE.findall(text)) > 1:
                    return None
                if kind(text) == "words" and (sum(ch.isalpha() for ch in text) < 2 or CAPTION_CELL_RE.match(text) or detect_scale(text)):
                    return None
                found.append((c, cell.get("colspan", 1), text))
            return found or None

        def spans(row: list[dict[str, Any]]) -> dict[tuple[int, int], str]:
            return {(c, cell.get("colspan", 1)): (cell["text"] or "").strip() for c, cell in enumerate(row) if c and cell["origin"] and (cell["text"] or "").strip()}

        header_spans = {r: spans(self.matrix[r]) for r in header}
        blocks: list[tuple[list[int], list[str]]] = []
        # The period each header cell stands for at the row reached: the header's own, until a heading changes it. A
        # third block can go back to the header's period, and its labels are then the header's again, not the second's.
        current: dict[tuple[int, int, int], str] = {}
        for r, row in enumerate(body):
            label = (row[0]["text"] or "").strip() if row and row[0]["origin"] else ""
            cells = None if label else heading_cells(row)
            # One period or one name, in one cell or repeated across several. A row of other years is a list, or a
            # heading for _period_blocks: First Republic's "2024 | 2027" beside each director is the year appointed
            # and the year the term ends.
            if not cells or len({text for _, _, text in cells}) != 1:
                continue
            # Words name what the figures under them are, so there must be figures under them. Over a column of words,
            # they are a section of the rows or one of the column's own entries: Hormel's "Refrigerated Foods" under
            # "Principal Segment", Kellogg's "Liability Derivatives:" under "Balance Sheet Location".
            if kind(cells[0][2]) == "words" and not all(
                    any(self._is_value_cell(body[j][k]) for j in range(r + 1, min(len(body), r + 1 + self.MAX_HEADER_ROWS * 2))
                        for k in range(c, min(width, c + span)) if body[j][k]["origin"]) for c, span, _ in cells):
                continue
            # The one header row in which every cell of the heading sits where a cell of its kind does.
            rows_matching = [h for h in header if all((c, span) in header_spans[h] and kind(header_spans[h][(c, span)]) == kind(text)
                                                      for c, span, text in cells)]
            if len(rows_matching) != 1:
                continue
            swapped = rows_matching[0]
            if all(current.get((swapped, c, span), header_spans[swapped][(c, span)]) == text for c, span, text in cells):
                continue                                  # the period already in force: nothing changes here
            block = [r]
            for j in range(r + 1, min(len(body), r + self.MAX_HEADER_ROWS)):
                if not any(c["text"] for c in body[j] if c["origin"]):
                    continue
                said = spans(body[j])
                repeated = [h for h in header if said == header_spans[h]] if said and not (body[j][0]["text"] or "").strip() else []
                if repeated:
                    block.append(j)
                    continue
                break
            if not any(self._row_has_values(body[j]) for j in range(block[-1] + 1, len(body))):
                continue
            for j in block[1:]:
                # A header row said again is the header's own again: Bank of America's "Carrying Value" under
                # "December 31, 2024", after a block under "Maximum Payout/Notional".
                for h in header:
                    if spans(body[j]) == header_spans[h]:
                        current = {key: text for key, text in current.items() if key[0] != h}
            current.update({(swapped, c, span): text for c, span, text in cells})
            put = {(h, c + k): text for (h, c, span), text in current.items() for k in range(span)}
            labels = [""] * width
            for h in range(self.header_rows):
                for c in range(width):
                    if c and h in self.caption_rows:
                        continue
                    text = put.get((h, c), self.matrix[h][c]["text"])
                    if text and text != self.title and text not in labels[c]:
                        labels[c] = f"{labels[c]} {text}".strip()
            labels[0] = labels[0] or "line_item"
            if labels == (blocks[-1][1] if blocks else self.column_labels):
                continue                                  # the labels in force already: the heading changes nothing
            blocks.append((block, labels))
        return blocks

    def _restates_periods(self, row: list[dict[str, Any]], top: list[str]) -> bool:
        """
        Whether a body row names the periods of the columns again, as the
        header did: every cell beside the label is a year or a date, and
        there are at least two.

        A row of years is not always that. ExxonMobil lists the tax years
        still open in each country, "Kazakhstan | 2020 | 2025", Citigroup the
        "Year in which the ultimate rate is reached | 2036 | 2031", Southern
        the "Beginning year" of a decommissioning. Each of those has a line
        item in its label column, and every restated header in the corpus
        with other periods than the header's has none. So the label decides:
        it is empty; or it is a caption, as the label column of a header is
        ("(Dollars in millions)", "Year ended December 31,"); or the row says
        exactly what the header said, column for column, whatever its label.

        Headings of changes may follow the periods: Capital One sets "December
        31, 2025 | December 31, 2024 | Change" under its yearly figures.
        """
        cells = [(c, cell["text"].strip()) for c, cell in enumerate(row)
                 if c and cell["origin"] and cell["text"] and cell["text"].strip() not in DASHES]
        periods = [c for c, text in cells if YEAR_TOKEN_RE.fullmatch(text) or (
            PERIOD_LABEL_RE.search(text) and YEAR_TOKEN_RE.search(text) and not self._is_value_cell(row[c]))]
        if len(periods) < 2 or not all(c in periods or (c > periods[-1] and CHANGE_HEADING_RE.search(text)
                                                        and len(text) <= self.MAX_PERIOD_HEADING
                                                        and not self._is_value_cell(row[c]))
                                       for c, text in cells):
            return False
        label = _strip_footnote_marks((row[0]["text"] or "").strip()) if row[0]["origin"] else ""
        if not label or CAPTION_CELL_RE.match(label) or detect_scale(label) \
                or STRUCTURAL_YEAR_LABEL_RE.match(label) or PERIOD_LABEL_RE.search(label):
            return True
        return all(c < len(top) and text in top[c] for c, text in cells)

    def _heads_a_block(self, row: list[dict[str, Any]], r: int, top: list[str]) -> bool:
        """
        Whether a body row beside a row that restates the periods is part of
        the same header: it has words beside its label, none of them a value,
        and it would have been a header row at the top of the table. A row
        with a line item in its label column must show it another way too:
        bold or header cells, a caption for a label, or the header's own
        words again in the same columns.
        """
        if not self._row_has_data(row) or self._row_has_raw_values(row) or self._has_split_negative(row) \
                or not self._looks_like_header(row, r):
            return False
        label = _strip_footnote_marks((row[0]["text"] or "").strip()) if row[0]["origin"] else ""
        if not label or CAPTION_CELL_RE.match(label) or detect_scale(label) or PERIOD_LABEL_RE.search(label):
            return True
        if any(cell["header"] or cell["bold"] for cell in row if cell["origin"] and cell["text"]):
            return True
        return all(c < len(top) and cell["text"].strip() in top[c] for c, cell in enumerate(row) if c and cell["origin"] and cell["text"])

    def _period_blocks(self) -> list[tuple[list[int], list[str]]]:
        """
        The header blocks inside the body that name the periods again, each
        as (its rows, the column labels it gives).

        A table is often several tables set one under another, each with its
        own heading. Starbucks sets a segment's revenue for the quarters
        ended "Jun 28, 2026 | Jun 29, 2025" and beneath it, under a second
        heading, its long-lived assets at "Jun 28, 2026 | Sep 28, 2025": the
        second heading was read as a row of text, and the assets of
        September 28 were labelled June 29. Bank of America's second block
        adds a third year, which was labelled 2024 for 2023 or not at all;
        its segment tables name two businesses over each block of years, and
        every block's figures were labelled with the first two; Visa's and
        Pfizer's second block is for nine months and was labelled three. In
        the 75 filings of the corpus, 52 tables do this.

        A block is found from the row that restates the periods
        (_restates_periods). The rows directly above it and below it that
        would be header rows at the top of the table belong to it: the names
        over the periods, "(In millions)" under them. A row with only a
        label is not one: "Assets" under the periods is the heading of the
        rows that follow, as it would be anywhere. Like the header, a block
        has at most MAX_HEADER_ROWS rows, and a spacer is none of them. The
        labels are joined as the header's are, and a column the block does
        not name has no label: its old one said something the block no
        longer says. The block's rows are header rows and are not reported
        as facts (local_header_rows).
        """
        body = self.body_rows
        top = self.column_labels
        width = len(self.matrix[0]) if self.matrix else 0
        blocks: list[tuple[list[int], list[str]]] = []
        last = -1

        def says_something(row: list[dict[str, Any]]) -> bool:
            return any(cell["text"] for cell in row if cell["origin"])

        for r, row in enumerate(body):
            if r <= last or not self._restates_periods(row, top):
                continue
            # A run of rows of years that are other years is a list: the country beside each is the line item.
            years = self._bare_years(row)
            neighbours = [n for n in (next((body[j] for j in range(r - 1, last, -1) if says_something(body[j])), None),
                                      next((body[j] for j in range(r + 1, len(body)) if says_something(body[j])), None)) if n]
            if years and any(self._bare_years(n) not in ([], years) for n in neighbours):
                continue
            rows = [r]
            for step in (-1, 1):
                j = r + step
                while last < j < len(body) and len(rows) < self.MAX_HEADER_ROWS:
                    if says_something(body[j]):
                        if not self._heads_a_block(body[j], self.header_rows + j, top):
                            break
                        rows.append(j)
                    j += step
            rows.sort()
            if not any(self._row_has_values(body[j]) for j in range(rows[-1] + 1, len(body))):
                continue                                  # nothing under it to label
            labels = [""] * width
            for j in rows:
                for c in range(1, width):
                    text = body[j][c]["text"]
                    if text and text not in labels[c]:
                        labels[c] = f"{labels[c]} {text}".strip()
            if labels:
                labels[0] = "line_item"
            blocks.append((rows, labels))
            last = rows[-1]
        return blocks

    @staticmethod
    def _is_symbol_row(row: list[dict[str, Any]]) -> bool:
        texts = [(c["text"] or "").strip() for c in row[1:] if c["origin"] and (c["text"] or "").strip()]
        return bool(texts) and all(CURRENCY_SYMBOL_RE.fullmatch(t) for t in texts) and any(PREFIXED_SYMBOL_RE.fullmatch(t) for t in texts)

    def _per_share_block_rows(self) -> set[int]:
        """
        Rows that belong to a per-share reconciliation block (v2.19, D24).

        Con Edison's adjusted-earnings table, "(Millions of Dollars, except
        per share amounts)", reconciles reported to adjusted earnings twice:
        first in millions, then per share, with the same row labels in the
        same order. The per-share block is bracketed by two recognised
        per-share rows ("Reported earnings per share ... (basic)" $5.66 and
        "Adjusted earnings per share (Non-GAAP)" $5.70); the 28 cells between
        them are not recognised and took the millions scale: 0.18 became
        180,000 (row 10 of the validation corpus).

        The document states the block's meaning four ways, and all four are
        required: the caption excepts per-share amounts; a recognised
        per-share row opens the block; another closes it; and the block
        reads as a reconciliation of the money block above it, at least half
        of its labels having already appeared above the opening row. The
        block is then taken whole, so a shortened label ("Net mark-to-market
        effects" for "... (net of tax)") is inside it too. Recognised row
        semantics keep precedence: a share-count row inside the bracket stays
        a count (Meta's EPS note repeats "Shares used in computation of basic
        EPS" after a per-share row). A bracket with no repeated labels, such
        as a selected-data table with a money row between two per-share
        rows, is not a block and is left alone.
        """
        if not getattr(self, "per_share_excepted", False):
            return set()
        kinds = [self._effective_row_kind(row) for row in self.body_rows]
        has_values = [self._row_has_values(row) for row in self.body_rows]
        anchors = [i for i, k in enumerate(kinds) if k == "per_share_value" and has_values[i]]
        out: set[int] = set()
        label_of = lambda i: (self.body_rows[i][0]["text"] or "").strip()
        for n, (start, end) in enumerate(zip(anchors, anchors[1:])):
            inside = [i for i in range(start + 1, end) if has_values[i]]
            candidates = [i for i in inside if kinds[i] == ""]
            if not candidates:
                continue
            # D30 (v2.21) bound: a reconciliation block restates the money
            # block immediately above it, so its repeated labels must come
            # from the rows between the previous anchor (or the table start)
            # and the opening anchor, in the same order; and no "Balance"
            # row (an opening or closing balance is never a per-share
            # reconciliation line) may lie inside the bracket. Peoples
            # Bancorp's equity statement, whose year blocks repeat every
            # label around two dividend rows, fails both; Con Edison's
            # adjusted-earnings table passes both.
            if any(BALANCE_ROW_RE.match(label_of(i)) for i in range(start + 1, end)):
                continue
            source_start = anchors[n - 1] + 1 if n else 0
            source = [label_of(i) for i in range(source_start, start) if label_of(i)]
            inside_labels = [label_of(i) for i in inside]
            pos = 0
            repeated = 0
            ordered = True
            for lab in inside_labels:
                if lab in source:
                    j = next((k for k in range(pos, len(source)) if source[k] == lab), None)
                    if j is None:
                        ordered = False
                        break
                    pos = j + 1
                    repeated += 1
            if ordered and repeated * 2 >= len(inside):
                out.update(candidates)
        return out

    def _ratio_rows_by_heading(self) -> dict[int, str]:
        """
        Rows a heading or the row above names as ratios, where the caption's scale leaves ratios or percentages out:
        "percent" where it says "% of", "excepted" where it only names what the caption excepts.

        JPMorgan prints the sign on a block's first figure only. Under "(in millions, except per share data and
        ratios)" its "Capital ratios - Standardized" heads "CET1 capital | 14.6 %", "Tier 1 capital | 15.5" and "Total
        capital | 17.4", and the last two were millions of dollars. Allstate's "Expense ratio" heads the same labels
        as the money above it, "Amortization of DAC | 12.1". A heading reaches the rows below it until a blank row,
        another heading or a row with a printed currency symbol, which is money: MetLife's "Ratio of free cash flow to
        adjusted earnings:" heads the "$ 4,890" and "$ 5,943" it is worked out from. "Tier 1 capital" and "Total
        capital" are money everywhere else, so the row's own label never decides it.

        A heading that says "% of" says it under any caption: Amazon's "Percent of Net Sales:", under "(in millions)",
        heads "Fulfillment | 15.4", which was $15.4 million. The rest needs a caption that excepts something.
        """
        excepts = bool(self.excepted_rows)
        out: dict[int, str] = {}
        heading = ""
        previous_percent = False
        for r, row in enumerate(self.body_rows):
            label = _strip_footnote_marks(row[0]["text"] if row else "")
            if r in self.local_header_rows or not any((c["text"] or "").strip() for c in row):
                heading, previous_percent = "", False
                continue
            if label and not self._row_has_values(row) and not self._row_has_data(row):
                heading = ("percent" if PERCENT_ROW_RE.search(label)
                           else ("ratio" if RATIO_SECTION_HEADING_RE.search(label) else "excepted")
                           if excepts and any(pattern.search(label) for pattern in self.excepted_rows) else "")
                previous_percent = False
                continue
            money = any(c["origin"] and (CURRENCY_SYMBOL_RE.fullmatch((c["text"] or "").strip())
                                         or clean_cell(c["text"] or "", "", self.number_locale)["currency_symbol"])
                        for c in row[1:])
            if money:
                heading = ""
            elif heading:
                out[r] = heading
            elif excepts and previous_percent and REQUIREMENT_ROW_RE.match(label):
                out[r] = "percent"
            previous_percent = bool(PERCENT_ROW_RE.search(label)) and not money
        return out

    def _percent_cells_by_name(self) -> dict[int, frozenset[int]]:
        """
        The columns of each row whose bare figures are percentages signed on the block's first figure, where the
        caption's scale leaves percentages out, or whatever is noted otherwise, and the row's label or heading names a
        margin, ratio or rate (PERCENT_NAME_ROW_RE). Capital One's "(Dollars in millions, except as noted)" is over
        "30+ day performing delinquency rate | 3.93 | %" and then "30+ day delinquency rate | 3.94", which was $3.94
        million. A row named for a yield, rate or return anywhere in its label (YIELD_NAME_ROW_RE) continues a block,
        so "Net interest margin | 7.84" heads "Return on average assets(5) | 0.35", which was $350,000, and JPMorgan's
        "Return on common equity | 17 %" heads "Return on tangible common equity | 20". Printing the sign on every
        figure but its changes in basis points, it opens one: "Average yield on loans | 17.95 | %" heads "Total net
        revenue margin | 17.40", which was $17.4 million. The signs alone are not enough without the name, so "Total
        debt to capitalization | 71.5 %" does not sign Sherwin-Williams' "Current ratio | 1.0" below it.

        UnitedHealth prints the sign on the first and last rows of a block only. Under "(in millions, except
        percentages and per share data)", "Medical care ratio (a) | 89.1 %" heads "Operating cost ratio | 13.3",
        "Operating margin | 4.2" and "Tax rate | 12.9", which were $13,300,000, $4,200,000 and $12,900,000; under its
        "Operating margin" heading, "UnitedHealthcare | 2.7 %" heads "Optum Health | (0.3)". A figure is one only where
        the first figure of the block in its own column carries the "%" and has as many decimal places, so Microsoft's
        "Gross margin | 62,559 | 53,630 | 17%", whose sign is its change's, stays money, as does an "Operating margin |
        612" below a "40.0 %". A block runs while every row is so named and none prints a currency symbol, and ends at a
        blank row or a heading. A figure of a thousand or more is never one. Nor is any in a block where a figure is
        marked in times (TIMES_MARK_RE): Sherwin-Williams' "Financial Ratios" opens with "Return on sales | 6.3 %" and
        has "Asset turnover | 0.9 | x" and "Current ratio | 1.0" among its rows, and a block of two units signs neither.
        """
        if SCALE_EXCEPTION_ROWS["percent"] not in self.excepted_rows and not self.excepts_noted:
            return {}
        out: dict[int, set[int]] = {}
        # Each column's first figure in the block: its decimal places if it carries the sign, else None.
        signed: dict[int, int | None] = {}
        heading_named = False
        # The rows read in the block so far, and whether one of its figures is marked in times.
        block: set[int] = set()
        timed = False

        def end_block() -> None:
            nonlocal block, timed
            if timed:
                for r in block:
                    out.pop(r, None)
            block, timed = set(), False

        for r, row in enumerate(self.body_rows):
            label = _strip_footnote_marks(row[0]["text"] if row else "")
            if r in self.local_header_rows or not self._row_has_data(row):
                signed = {}
                end_block()
                heading_named = r not in self.local_header_rows and bool(PERCENT_NAME_ROW_RE.search(label))
                continue
            figures: list[tuple[int, dict[str, Any], bool]] = []
            money = False
            for c, cell in enumerate(row):
                text = (cell["text"] or "").strip()
                if c == 0 or not cell["origin"] or not text or c in self.note_columns:
                    continue
                parsed = clean_cell(text, "", self.number_locale)
                if CURRENCY_SYMBOL_RE.fullmatch(text) or parsed["currency_symbol"]:
                    money = True
                if parsed["value_type"] in ("number", "percent"):
                    after = next((later["text"].strip() for later in row[c + 1:] if later["origin"] and later["text"]), "")
                    figures.append((c, parsed, parsed["value_type"] == "percent" or after == "%"))
                    timed = timed or bool(TIMES_MARK_RE.match(after))
            if money:
                signed, heading_named = {}, False
                end_block()
                continue
            if not (heading_named or PERCENT_NAME_ROW_RE.search(label) or (block and YIELD_NAME_ROW_RE.search(label))):
                signed = {}
                end_block()
                # A change in basis points neither signs nor spoils: Capital One's "(111)bps" or "57 | bps".
                if not (figures and YIELD_NAME_ROW_RE.search(label)
                        and all(has_sign or BASIS_POINTS_CELL_RE.fullmatch(self._next_text(row, c)) for c, _, has_sign in figures)):
                    continue
            block.add(r)
            if TIMES_NAME_ROW_RE.search(label):
                continue
            for c, parsed, has_sign in figures:
                places = -parsed["display_value"].as_tuple().exponent
                if has_sign:
                    signed[c] = places
                elif signed.setdefault(c, None) == places and abs(parsed["display_value"]) < 1000:
                    out.setdefault(r, set()).add(c)
                else:
                    signed[c] = None
        end_block()
        return {r: frozenset(columns) for r, columns in out.items()}

    def _percent_cells_by_row(self, row: list[dict[str, Any]], row_label: str, labels: list[str]) -> frozenset[int]:
        """
        The bare figures of a row named for a rate, a ratio, a margin or an assumption (ROW_RATE_NAME_RE) whose first
        figure carries a "%": Wells Fargo's "Ratio of MSRs to related loans serviced for others | 0.79 | % | 0.94" and
        "Discount rate assumption | 7.2 | % | 12.8 | 4.0 | 2.9", Bank of America's "Supplementary leverage ratio | 5.7
        % | 5.0" and PepsiCo's "Operating margin | 12.2 % | 14.0". Not in a column of changes, where PepsiCo's "(1.8)" is
        in points and left to the rules for change columns (_percent_change_cells). Only where every other figure in the row
        is printed to the same places as the first and lies within a hundred, and nothing in the row carries a currency
        symbol or a mark in times or basis points. Shell's "Discount rate for pension plans | 4.9% | 4.5% | 8,283 |
        (6,705)" gives the change in its obligation beside each rate, and a debt table's "4.82% | 9,922 | 7,389" its
        balances.

        A row named for a measure that is a percentage by its name (STRONG_PERCENT_ROW_RE) needs no sign: its figures
        are percentages where none carries a sign or a currency symbol and each lies within a hundred. Capital One's
        "Efficiency ratio(10) | 57.08 | 54.93 | 55.23", after a blank row in its selected data, was $57,080,000.
        """
        name = _strip_footnote_marks(row_label)
        strong = bool(STRONG_PERCENT_ROW_RE.match(name))
        if not strong and not ROW_RATE_NAME_RE.search(name):
            return frozenset()
        figures: list[tuple[int, dict[str, Any], bool]] = []
        for c in range(1, len(row)):
            cell = row[c]
            text = (cell["text"] or "").strip()
            if not cell["origin"] or not text or c in self.note_columns:
                continue
            if CURRENCY_SYMBOL_RE.search(text):
                return frozenset()
            parsed, last = self._figure_at(row, c)
            if parsed["value_type"] not in ("number", "percent"):
                continue
            after = self._next_text(row, last)
            if TIMES_MARK_RE.match(after) or BASIS_POINTS_CELL_RE.fullmatch(after):
                return frozenset()
            if not CHANGE_HEADING_RE.search(labels[c] if c < len(labels) else ""):
                figures.append((c, parsed, parsed["value_type"] == "percent" or after == "%"))
        if strong and figures and not any(signed for _, _, signed in figures) \
                and all(abs(parsed["display_value"]) < 100 for _, parsed, _ in figures):
            return frozenset(c for c, _, _ in figures)
        if len(figures) < 2 or not figures[0][2]:
            return frozenset()
        places = -figures[0][1]["display_value"].as_tuple().exponent
        bare = [(c, parsed) for c, parsed, signed in figures[1:] if not signed]
        if not all(-parsed["display_value"].as_tuple().exponent == places and abs(parsed["display_value"]) < 100 for _, parsed in bare):
            return frozenset()
        return frozenset(c for c, _ in bare)

    def _percent_cells_by_assumptions(self) -> dict[int, frozenset[int]]:
        """
        The columns of each row whose bare figures are percentages under a heading of assumptions (ASSUMPTIONS_HEADING_RE)
        whose first row signs them, under any caption. Bank of America heads "Discount rate | 5.67 | % | 5.13 | %" and
        then "Expected return on plan assets | 6.50 | 6.50" with "Weighted-average assumptions used to determine net cost",
        and "(Dollars in millions)" made each 6.50 $6.5 million; the same label above the heading, "Expected return on
        plan assets | (1,188)", is money. A column is signed by the block's first figure in it, and a bare figure below
        is a percentage where it has as many decimal places and lies within a hundred. The block ends at a blank row,
        another heading or a row that prints a currency symbol. Only a row named for a rate, return or yield is read:
        Ford's "Expected stock option term (years) | 7.1" sits below "Expected volatility | 30.0 %".
        """
        cells = self._section_cells(lambda label: bool(ASSUMPTIONS_HEADING_RE.search(label)),
                                    lambda label: bool(ASSUMED_RATE_ROW_RE.search(label)), ratios=False)
        return {r: frozenset(columns) for r, columns in cells.items()}

    def _ratio_section_cells(self) -> dict[int, dict[int, str]]:
        """
        What each bare figure is under a heading that names ratios (RATIO_SECTION_HEADING_RE), under any caption: "percent"
        or "times" where the section's first figure in its column carries a "%" or a mark in times and it is printed to
        as many places, and "unknown" where nothing in the section says which. KeyCorp heads "CAPITAL RATIOS" over "Tier 1
        risk-based capital | 13.46 | %" and then "Total risk-based capital | 15.70", which "Dollars in millions" made
        $15.7 million. A heading says the rows are ratios, not whether in percent or times, so a column with no mark, or
        with both, is withheld as a ratio of unknown unit rather than read as money. A heading "Ratio of … to …" heads
        its own parts, as MetLife's "Ratio of free cash flow to adjusted earnings:" heads its dollars. The section ends
        as a block of assumptions does, and also at a row that is not a ratio by its kind or its size
        (_ends_ratio_section). Columns of changes are left to the rules for changes.
        """
        made = (self.header_rows, len(self.caption_rows))
        if getattr(self, "_ratio_sections_made", None) != made:
            self._ratio_sections = self._section_cells(
                lambda label: bool(RATIO_SECTION_HEADING_RE.search(label)) and not RATIO_OF_HEADING_RE.match(label),
                lambda label: True, ratios=True)
            self._ratio_sections_made = made
        return self._ratio_sections

    def _section_cells(self, opens: Any, reads: Any, ratios: bool) -> dict[int, dict[int, str]]:
        """
        The bare figures of the sections that a heading opens (`opens`), in the rows it reads (`reads`), by the section's
        first figure in each column: a percentage where that figure carries a "%" and the bare one is printed to as many
        places and lies within a hundred (within a thousand for ratios). A section ends at a blank row, another heading or
        a row that prints a currency symbol. For ratios also "times", and "unknown" where the column is unmarked or marked
        both ways; elsewhere a mark in times or basis points ends the section.
        """
        out: dict[int, dict[int, str]] = {}
        signed: dict[int, tuple[str, int] | None] | None = None
        section: list[int] = []
        mixed: set[int] = set()

        def close() -> None:
            nonlocal signed, section, mixed
            for r in section:
                for c in [c for c in out.get(r, {}) if c in mixed]:
                    if ratios:
                        out[r][c] = "unknown"
                    else:
                        del out[r][c]
            signed, section, mixed = None, [], set()

        labels = self.column_labels
        blocks = self._local_header_blocks()
        for r, row in enumerate(self.body_rows):
            labels = blocks.get(r, labels)
            label = _strip_footnote_marks(row[0]["text"] if row else "")
            if r in self.local_header_rows or not self._row_has_data(row):
                close()
                if r not in self.local_header_rows and opens(label):
                    signed = {}
                continue
            if signed is None:
                continue
            figures: list[tuple[int, dict[str, Any], str]] = []
            ended = False
            for c in range(1, len(row)):
                text = (row[c]["text"] or "").strip()
                if not row[c]["origin"] or not text or c in self.note_columns:
                    continue
                if CURRENCY_SYMBOL_RE.search(text):
                    ended = True
                    break
                parsed, last = self._figure_at(row, c)
                if parsed["value_type"] not in ("number", "percent"):
                    continue
                if ratios and CHANGE_HEADING_RE.search(labels[c] if c < len(labels) else ""):
                    continue
                after = self._next_text(row, last)
                if BASIS_POINTS_CELL_RE.fullmatch(after) or (TIMES_MARK_RE.match(after) and not ratios):
                    if ratios:
                        continue
                    ended = True
                    break
                mark = "x" if TIMES_MARK_RE.match(after) else "%" if parsed["value_type"] == "percent" or after == "%" else ""
                figures.append((c, parsed, mark))
            if ended or (ratios and self._ends_ratio_section(row, label, figures)):
                close()
                continue
            if not reads(label):
                continue
            section.append(r)
            for c, parsed, mark in figures:
                places = -parsed["display_value"].as_tuple().exponent
                if c not in signed:
                    signed[c] = (mark, places) if mark else None
                    if not mark and ratios:
                        out.setdefault(r, {})[c] = "unknown"
                elif mark:
                    if signed[c] and signed[c][0] != mark:
                        mixed.add(c)
                else:
                    anchor = signed[c]
                    if anchor and anchor[1] == places and abs(parsed["display_value"]) < (1000 if ratios else 100):
                        out.setdefault(r, {})[c] = "percent" if anchor[0] == "%" else "times"
                    elif ratios:
                        out.setdefault(r, {})[c] = "unknown"
        close()
        return out

    def _ends_ratio_section(self, row: list[dict[str, Any]], label: str, figures: list[tuple[int, dict[str, Any], str]]) -> bool:
        """Whether a row under a heading of ratios is something else, and the section has ended: a count or an amount of
        shares or per share, a row that states its own scale, a count of employees, or a figure of a thousand or more,
        as JPMorgan's "Headcount | 317,233" under "Selected ratios and metrics"."""
        return (self._effective_row_kind(row) in ("share_count", "per_share_value")
                or bool(ROW_SCALE_RE.search(label) or BARE_ROW_SCALE_RE.search(label) or _EMPLOYEE_ROW_RE.search(label))
                or any(abs(parsed["display_value"]) >= 1000 for _, parsed, _ in figures))

    def _percent_marker(self, row: list[dict[str, Any]], c: int,
                        labels: list[str]) -> str:
        """
        Why a bare number should be read as a percentage, or "" if it should not.

        Two deterministic signals, no guessing. The immediately following cell
        holding nothing but "%" is the layout filings actually use. A column
        label carrying "%" covers the other common shape, where the marker sits
        in the header instead of beside every value.
        """
        # The column label is deterministic evidence and is checked first. The
        # adjacent-cell walk used to run first and returned "" as soon as it
        # met any non-empty cell, so the first "in %" column of a table with a
        # second monetary comparison group to its right was read as money and
        # multiplied by a million (v2.13, D9, Deutsche Bank income statement:
        # 3 became 3,000,000 EUR).
        # A caption fragment in the label is not the column's name: "(In millions, except % and per share data)" says
        # what the scale leaves out, and it made every column beneath it a percentage. It is taken out first, as D36
        # takes it out before the per-share and share tests.
        column = column_label(labels[c] if c < len(labels) else "")
        if column.percent and not column.basis_points:
            return "percent_from_column_label"
        # The word has the same standing as the symbol. Berkshire heads its
        # MD&A comparison columns "Percentage change 2024 vs 2023" and prints
        # the "%" beside the first row's value only, so every later cell in
        # the column was read as money and scaled: (5.5) became -5,500,000
        # on 61 cells over 7 tables (row 8, v2.19, D23). Whole word, singular
        # only: Meta's column labels carry the caption fragment "(in
        # millions, except percentages)" and those columns hold money. Both the
        # sign and the word are read once for a label, in column_label.
        for cell in row[c + 1:]:
            if not cell["origin"] or not cell["text"]:
                continue
            return "percent_from_adjacent_cell" if cell["text"].strip() == "%" else ""
        return ""

    @staticmethod
    def _next_text(row: list[dict[str, Any]], c: int) -> str:
        """The text of the next printed cell after cell `c`, or ""."""
        return next((later["text"].strip() for later in row[c + 1:] if later["origin"] and later["text"]), "")

    def _figure_at(self, row: list[dict[str, Any]], c: int) -> tuple[dict[str, Any], int]:
        """
        Cell `c` cleaned, and the last cell it takes up. A figure set as two cells, "(36" and ")", is put back
        together as _row_cells puts it (_split_closing), and ends at the ")". Northern Trust prints its falls in percent
        this way, and a rule that read "(36" by itself saw no figure there.
        """
        closing, last = _split_closing(row, c, self.number_locale)
        if closing:
            return clean_cell(row[c]["text"] + closing.replace("%)", ")%"), "", self.number_locale), last
        return clean_cell(row[c]["text"], "", self.number_locale), c

    @staticmethod
    def _carrier(row: list[dict[str, Any]], c: int) -> str:
        """The currency symbol printed in a cell of its own just before cell `c`, as in "$" | "64", or ""."""
        if c > 0 and row[c - 1]["origin"]:
            before = (row[c - 1]["text"] or "").strip()
            if before and CURRENCY_SYMBOL_RE.fullmatch(before):
                return before
        return ""

    def _is_value_cell(self, cell: dict[str, Any]) -> bool:
        """True when a cell holds a parseable number or percentage."""
        return clean_cell(cell["text"], "", self.number_locale)["value_type"] in (
            "number", "percent"
        )

    def _looks_like_header(self, row: list[dict[str, Any]], r: int) -> bool:
        """
        Decide headerness from several signals, in order of reliability.

        <th> alone is not enough: a great deal of filing HTML styles every cell
        as <td>, and a th-only rule then finds no header, labels every column
        blank and emits the header row itself as numeric data.

        Period labels are checked before the numeric test because a bare year
        is both. "2025" in a top row is a column heading; 167,045 is not.

        The period test tolerates non-numeric text beside the years. Requiring
        *every* non-first cell to be a period label meant a real header such as
        `| 2025 | 2024 | Change |` was rejected over the word "Change", after
        which the years were emitted as facts worth 2,025,000,000 and every
        column label came out blank. A header is therefore a row containing at
        least one period label and no cell that parses as a value.
        """
        cells = [c for c in row if c["origin"]]
        non_first = [c for c in row[1:] if c["origin"] and c["text"]]

        if not any(c["text"] for c in cells):
            return True                                   # spacer row
        label = (row[0]["text"] or "").strip() if row and row[0]["origin"] else ""
        if non_first:
            periods = [c for c in non_first if PERIOD_LABEL_RE.search(c["text"])]
            others = [c for c in non_first if c not in periods]
            if periods and not any(self._is_value_cell(c) for c in others):
                # A single bare year beside a plain label is not a header:
                # "Revenue | 2025" as the first data row of an "(In millions)"
                # table is an amount worth 2,025,000,000, and v2.14's first
                # candidate swallowed it as a header row. A lone period label
                # needs one more piece of evidence: an empty label column, a
                # label that itself names a period ("Fiscal Year"), two or
                # more period cells, other column names beside the year
                # ("Item | 2025 | Note"), or header/bold styling.
                if (not label or len(periods) >= 2 or STRUCTURAL_YEAR_LABEL_RE.match(label)
                        or any(c["header"] or c["bold"] for c in cells)
                        or any(c["text"] for c in others)
                        or not all(YEAR_TOKEN_RE.fullmatch(c["text"].strip()) for c in periods)):
                    return True                           # 2025 | 2024 | Change
            # A grouped heading, "2025 increase (decrease) from 2024", names
            # periods inside longer text. v2.12 stopped at such a row and the
            # period row beneath it became data: 2025, 2024 and 2023 were
            # emitted as EUR facts on eleven Deutsche Bank tables (v2.13, D7).
            # A leading row with no value cell and a year or period phrase
            # somewhere in a non-first cell is a header.
            if (not any(self._is_value_cell(c) for c in non_first)
                    and any(YEAR_TOKEN_RE.search(c["text"]) or PERIOD_LABEL_RE.search(c["text"])
                            for c in non_first)):
                return True
        if self._row_has_raw_values(row):
            return False                                  # real data, stop
        if all(c["header"] or not c["text"] for c in row):
            return True                                   # genuine <th> row
        if r < 2 and any(c["bold"] for c in row):
            return True                                   # bolded <td> header
        # v2.14, D10. The leading header block is decided from what is
        # visible, in order of reliability, and only while no value row has
        # been met (this method is not called after the first data row):
        #  - a caption cell anywhere in the row ("(In millions) (Unaudited)"
        #    alone, or beside column names);
        #  - a bold row that names columns (bold on a label-only row is a
        #    section heading, which stays data);
        #  - an empty label column with text beside it: "[blank] | Common
        #    Stock | Additional Paid-In Capital", "December 31,", "Page".
        # A row with a label in column 0 and plain text beside it, with no
        # bold, caption or period evidence, is data: "Weighted-average
        # remaining lease term | 5.9 years | 6.6 years".
        if any(CAPTION_CELL_RE.match((c["text"] or "").strip()) for c in cells):
            return True
        if non_first and any(c["bold"] for c in cells):
            return True
        if non_first and not (row[0]["origin"] and row[0]["text"]):
            return True
        # A leading row in which nothing is a value and no non-first cell
        # holds a digit names the columns: "Month | Total number of shares
        # purchased | Average price paid per share" (Deutsche Bank, no bold,
        # label in column 0). This method is only reached while every row
        # above was a header, and the digit test keeps "Weighted-average
        # remaining lease term | 5.9 years" as data. Footnote marks fused to
        # a word ("purchased1", "programs2 & 3") are not digits of a value,
        # and nor are marks set apart in brackets after a word: Wells Fargo's
        # "Calendar month | repurchased (1)" and Bank of America's "Weighted
        # Average (1)" ended the header above the row that names the columns.
        if non_first and not any(any(ch.isdigit() for ch in _SET_APART_MARK_RE.sub("", _strip_footnote_marks(c["text"])))
                                 for c in non_first):
            return True
        return False

    def _has_split_negative(self, row: list[dict[str, Any]]) -> bool:
        """
        Whether the row holds a negative set as two cells, "(14,451" and ")",
        which _row_cells puts back together (D5). Neither cell is a number
        on its own, so a row whose only figures are set this way had no
        value that the header scan could see. Microsoft bolds the current
        period's column, and a bold row with no value in it names columns:
        four rows of its market-risk table, each with a figure such as
        "(14,451" | ")", were taken into the header.
        """
        return any(c and cell["origin"] and cell["text"] and _split_closing(row, c, self.number_locale)[0]
                   for c, cell in enumerate(row))

    @staticmethod
    def _bare_years(row: list[dict[str, Any]]) -> list[str]:
        """The years of a row whose cells beside the label are bare years, two or more, and nothing else but dashes.
        Empty for any other row."""
        texts = [c["text"].strip() for c in row[1:] if c["origin"] and c["text"] and c["text"].strip() not in DASHES]
        return texts if len(texts) >= 2 and all(YEAR_TOKEN_RE.fullmatch(text) for text in texts) else []

    @staticmethod
    def _is_label_only(row: list[dict[str, Any]]) -> bool:
        """A row with words in its label column and nothing at all beside them."""
        return bool(row and row[0]["origin"] and row[0]["text"]) and not any(c["origin"] and c["text"] for c in row[1:])

    def _captions_the_periods_below(self, r: int, said: int) -> bool:
        """
        Whether row `r`, which has words in its label column and nothing
        beside them, sits above the row that names the periods, and so is
        part of the header. `said` is how many rows with something in them
        the header scan has read, this one included.

        JPMorgan heads a table "Year ended December 31," on one row, alone in
        the label column, and prints "(in millions) | 2025 | 2024 | 2023" on
        the next. A label with nothing beside it is a section heading
        anywhere else, so the scan stopped there, and the row of years came
        out as three amounts of about two billion dollars each. SLB does the
        same with "(Stated in millions)" over "December 31, | 2025 | 2024",
        Shell with a table's title, and Chevron with a title and a caption.

        The row below is the evidence, and it is required: such a row is a
        header only if the rows after it, read by the same rules, reach a
        header row that names a period beside its label before they reach a
        row of data, and within the header's allowance of rows. A heading
        over data, "Assets:" above "Cash | 3,036", is left as the section
        heading it is.
        """
        return self._is_label_only(self.matrix[r]) and self._periods_follow(r, said)

    def _names_columns_above_the_periods(self, r: int, said: int) -> bool:
        """
        Whether row `r`, which the other rules took for data, names columns
        and so is part of the header. `said` is as for
        _captions_the_periods_below.

        JPMorgan heads three pairs of columns "Securitized assets | 90 days
        past due | Net liquidation losses" and prints the years on the next
        row. A row with a line item in its label column and words beside it
        is a header only if none of those words holds a digit, since
        "Weighted-average remaining lease term | 5.9 years" is data, and "90
        days" holds one. The header ended above it: the names were reported
        as text and the columns had no names.

        As for a caption, the row below is the evidence, and it is required,
        and more is asked of it than of the row below a caption: the next row
        that says anything is the row of periods itself, with nothing beside
        its label but years, dates and phrases such as "Fiscal Year Ended",
        each as short as a column heading is. A later row that only mentions
        a year is not that: Home Depot's list of exhibits has "31.2 | * |
        Certification of ... pursuant to Rule 13a-14(a)" above a description
        with a date in it, and BP sets "$13-13.5bn, weighted to the first
        half" above a sentence about 2026. Unlike a caption, the row's words
        are the names of its columns, and go into their labels.
        """
        row = self.matrix[r]
        if not any(c["origin"] and c["text"] for c in row[1:]) or self._row_has_raw_values(row) or self._has_split_negative(row):
            return False
        if said >= self.MAX_HEADER_ROWS:
            return False
        below = next((j for j in range(r + 1, len(self.matrix)) if any(c["text"] for c in self.matrix[j] if c["origin"])), None)
        if below is None:
            return False
        said_below = [c["text"].strip() for c in self.matrix[below][1:] if c["origin"] and c["text"] and c["text"].strip() not in DASHES]
        return (bool(said_below) and self._looks_like_header(self.matrix[below], below)
                and all(len(text) <= self.MAX_PERIOD_HEADING and (YEAR_TOKEN_RE.fullmatch(text) or PERIOD_LABEL_RE.search(text))
                        for text in said_below))

    def _titles_the_columns_below(self, r: int, said: int) -> bool:
        """
        Whether row `r`, which has words in its label column and nothing
        beside them, and nothing but such rows and spacers above it, is a
        title over the row that names the columns. `said` is as for
        _captions_the_periods_below.

        A title on the table's first row is part of the header whatever
        follows. Bank of America sets two empty rows above each title, so
        its titles fell to the caption rule, which asks for periods below.
        Its preferred stock summary names columns, "Liquidation Preference
        per Share" and "Dividend per Share", and no period: the scan stopped
        at the title, no column had a label, and the amounts per share were
        read as millions of dollars.

        The rows below are the evidence, as for a caption: the next row with
        anything beside its label must be a header row by the header's own
        rules, within the header's allowance of rows, and figures must follow
        it. A table of words alone, such as ExxonMobil's signatures or Wells
        Fargo's glossary of acronyms, has bold rows of names that pass for
        headers one after another, so its title stays where it was. A row
        holding a negative set as two cells is data however it looks.
        """
        if not self._is_label_only(self.matrix[r]):
            return False
        if not all(self._is_label_only(row) or not any(c["text"] for c in row if c["origin"]) for row in self.matrix[:r]):
            return False
        names = None
        for j in range(r + 1, len(self.matrix)):
            row = self.matrix[j]
            if not any(c["text"] for c in row if c["origin"]):
                continue                                  # spacer row
            if said >= self.MAX_HEADER_ROWS * (1 if names is None else 2):
                return False
            said += 1
            if self._has_split_negative(row):
                return names is not None
            if names is None:
                if not self._is_label_only(row):
                    if not self._looks_like_header(row, j):
                        return False
                    names = j
            elif self._row_has_values(row):
                return True
            elif not (self._is_label_only(row) or self._looks_like_header(row, j)):
                return False
        return False

    def _periods_follow(self, r: int, said: int) -> bool:
        """Whether the rows after `r`, read by the header's rules, reach a header row that names a period beside its
        label before they reach a row of data, and within the header's allowance of rows."""
        for j in range(r + 1, len(self.matrix)):
            row = self.matrix[j]
            if not any(c["text"] for c in row if c["origin"]):
                continue                                  # spacer row
            if said >= self.MAX_HEADER_ROWS:
                return False
            said += 1
            if self._looks_like_header(row, j):
                if any(PERIOD_LABEL_RE.search(c["text"]) or YEAR_TOKEN_RE.search(c["text"]) for c in row[1:] if c["origin"] and c["text"]):
                    return True
            elif not self._is_label_only(row):
                return False
        return False

    def _analyse(self) -> None:
        if not self.matrix:
            return
        width = len(self.matrix[0])

        # MAX_HEADER_ROWS is an allowance of rows that say something. A spacer
        # row does not use it up: Bank of America sets every table with two or
        # three empty rows above its title and two more beneath it, so the
        # sixth row was reached before the row of years, which then came out
        # as data: 2025 as an amount worth 2,025,000,000, and every figure
        # below it with no period in its column label (67 tables of its 10-K,
        # and Citigroup's and Wells Fargo's the same way).
        said, header_years = 0, []
        for r, row in enumerate(self.matrix):
            if any(c["text"] for c in row if c["origin"]):
                if said >= self.MAX_HEADER_ROWS:
                    break
                said += 1
            elif r >= self.MAX_HEADER_ROWS:
                continue                                  # a spacer this far down is header only if a header row follows

            # A caption is a cell that actually spans the table, or one sitting
            # alone in the label column. Treating "the only text in row 0" as a
            # caption ate the year from a single-period table: the row
            # ["", "2025"] became title="2025" and left the column unlabelled,
            # so every fact in a one-year note lost its period.
            if r == 0:
                labelled = [(c, i) for i, c in enumerate(row) if c["origin"] and c["text"]]
                if len(labelled) == 1 and width > 1:
                    cell, index = labelled[0]
                    if cell.get("colspan", 1) >= width or index == 0:
                        self.title = cell["text"]
                        self.header_rows = 1
                        continue

            if self._has_split_negative(row):
                break                                     # "(14,451" and ")": a value, whatever else the row looks like
            if self._looks_like_header(row, r):
                # A header names its years once. A second row of bare years that are other years is data:
                # ExxonMobil's "Kazakhstan | 2020 | — | 2025" after "Canada | 2001 | — | 2025", under "Country of
                # Operation | Open Tax Years", and the row for each country after it. The same years again are
                # the header still: Mexco sets "2026 | 2025" above "Year Ended March 31" and again below it.
                years = self._bare_years(row)
                if years:
                    if header_years and years != header_years:
                        break
                    header_years = years
                self.header_rows = r + 1
            elif self._captions_the_periods_below(r, said):
                self.header_rows = r + 1
                self.caption_rows.add(r)
            elif self._names_columns_above_the_periods(r, said):
                self.header_rows = r + 1
            elif self._titles_the_columns_below(r, said):
                self.header_rows = r + 1
                self.caption_rows.add(r)
            else:
                break
        # D37 (v2.22): Alibaba prints the column heading "Notes" as a lone
        # cell on the row just after the header block; it belongs to the
        # header, its spanned columns are note columns (D35), and it is not
        # a fact.
        if self.header_rows < len(self.matrix) and self._is_note_continuation_row(self.matrix[self.header_rows]):
            self.header_rows += 1

        self._resolve_locale()
        self._resolve_scale()
        self._resolve_currency()

    def _resolve_locale(self) -> None:
        """
        Infer the number format from the table as a whole.

        A locale is a property of a document, not of a cell, and one cell
        rarely carries enough evidence. Reading "1,23" in isolation is a coin
        flip; reading it in a table that elsewhere contains "1.234,56" is not.
        Evidence is collected across every body cell, and a table containing
        both conventions is left undecided rather than forced.

        A table with no evidence at all falls back to the dot-decimal
        convention, recorded as such rather than assumed silently. That is what
        the overwhelming majority of EDGAR filings use, and the alternative is
        refusing every "1,234" in an ordinary US filing.
        """
        votes = {"comma_decimal": 0, "dot_decimal": 0}
        for row in self.body_rows:
            for c, cell in enumerate(row):
                # Column 0 is the label column and is never read as a value
                # (cell_facts skips it), so it must not vote on how values
                # are punctuated either: a par-value caption is prose about
                # shares, not a number in the table's convention (v2.10, D1).
                if c == 0 or not cell["origin"]:
                    continue
                found = locale_evidence(cell["text"])
                if found:
                    votes[found] += 1

        if votes["comma_decimal"] and votes["dot_decimal"]:
            self.locale_source = "conflicting"
            self._warn("TABLE_LOCALE_CONFLICT")
        elif votes["comma_decimal"] or votes["dot_decimal"]:
            self.number_locale = max(votes, key=lambda k: votes[k])
            self.locale_source = "table_inference"
        else:
            self.number_locale = "dot_decimal"
            self.locale_source = "default_edgar_convention"

    def _stacked_column_scales(self) -> dict[tuple[int, int], tuple[list[tuple[str, int]], range]]:
        """
        Header cells that give one column its scale from beneath its name, by (row, column), with the scale and the
        columns the cell spans. American Tower heads a column "Total NRSF (1)" and sets "(in thousands)" in the cell
        under it, over the same columns, and "Number of Data Centers" beside it has none: as the table's caption it made
        30 data centers 30,000. Microsoft's "(In millions)" under the dollar value of its buyback made 2,921,818 shares
        purchased 2.9 trillion, and Ford's "(In thousands)" under "Shares" gave its "Aggregate intrinsic value (In
        millions)" in thousands. Empty unless a column holding figures has no such cell over it, or two such cells
        differ: where every column carries the same one, it is the table's caption, as it always was.
        """
        found = {}
        for r, row in enumerate(self.matrix[: self.header_rows]):
            if len({(cell["text"] or "").strip() for cell in row}) == 1:
                continue
            for c, cell in enumerate(row):
                text = (cell["text"] or "").strip()
                if c == 0 or not cell["origin"] or not text or not _caption_safe(text):
                    continue
                symbol = SYMBOL_SCALE_CELL_RE.match(text)
                if symbol:
                    scales = [(symbol.group(1), SCALE_WORDS[symbol.group(2).lower()])]
                elif CAPTION_CELL_RE.match(text) or REVERSE_SCALE_RE.search(text):
                    scales = detect_scale(text)
                else:
                    continue
                name = next((self.matrix[up][c] for up in range(r - 1, -1, -1) if (self.matrix[up][c]["text"] or "").strip()), None)
                # A date over the cell is a heading for the period, which names no column.
                if (name is not None and name["origin"] and name["colspan"] == cell["colspan"]
                        and not CAPTION_CELL_RE.match(name["text"].strip()) and not YEAR_TOKEN_RE.search(name["text"])):
                    found[(r, c)] = (scales, range(c, c + cell["colspan"]))
        if not found:
            return {}
        covered = {c for _, columns in found.values() for c in columns}
        with_figures = {c for row in self.body_rows for c, cell in enumerate(row)
                        if c and cell["origin"] and cell["text"]
                        and clean_cell(cell["text"], "", self.number_locale)["value_type"] == "number"}
        if with_figures <= covered and len({tuple(scales) for scales, _ in found.values()}) == 1:
            return {}
        return found

    def _grid_caption_cells(self) -> list[str]:
        """
        Cells that can carry the table's own caption: any header-row cell and
        the label column of the body. Only cells without digits qualify, so a
        data value can never be read as a caption.
        """
        cells = []
        full_width = []
        after_period = []
        stacked = self._stacked_column_scales()
        for scales, columns in stacked.values():
            self.column_scales.update(dict.fromkeys(columns, scales))
        narrow: dict[str, set[int]] = {}
        for r, row in enumerate(self.matrix[: self.header_rows]):
            texts = [(c["text"] or "").strip() for c in row]
            if len(set(texts)) == 1 and texts[0]:
                # One cell spanning the whole table is its caption, whatever
                # else the text says: "SEGMENT RESULTS - USD ($) $ in Millions".
                full_width.append(texts[0])
            else:
                cells += [cell["text"] for c, cell in enumerate(row) if cell["origin"] and (r, c) not in stacked]
                for c, cell in enumerate(row):
                    if c and cell["origin"] and texts[c] and (r, c) not in stacked:
                        narrow.setdefault(texts[c], set()).update(range(c, c + cell["colspan"]))
        wide = set(full_width) | {(row[0]["text"] or "").strip() for row in self.matrix if row and row[0]["origin"]}
        wide |= {(cell["text"] or "").strip() for row in self.body_rows for cell in row[1:] if cell["origin"]}
        self._narrow_captions = {text: columns for text, columns in narrow.items() if text not in wide}
        body_labels = [row[0]["text"] for row in self.body_rows if row and row[0]["origin"]]
        # A row's label that ends in its own scale names that row's, not the table's: Sherwin-Williams' "Sales per
        # employee (thousands of dollars)" was read as the caption of its financial summary, whose text before says
        # millions, and every amount in it came out a thousand times too small. In the label column the reversed
        # order is a caption only where it opens the cell, as Con Edison's "(Millions of Dollars)" does.
        cells += [text for text in body_labels
                  if not (REVERSE_SCALE_RE.search(text or "") and not (text or "").lstrip().startswith("("))]
        # The label column may also give the caption after its period (PERIOD_CAPTION_RE). Such a cell is the table's
        # caption and is not then also read as a scale for one column.
        for row in self.matrix:
            text = (row[0]["text"] or "").strip() if row and row[0]["origin"] else ""
            if text and not CAPTION_CELL_RE.match(text) and PERIOD_CAPTION_RE.match(text):
                after_period.append(text)
        cells = [text for text in cells if (text or "").strip() not in after_period]
        # Some filers print the caption to the right of a section label
        # ("Fiscal Year 2025 | (In millions)"), so the rest of the grid is
        # consulted after the header and label column.
        cells += [c["text"] for row in self.body_rows for c in row[1:] if c["origin"]]
        out = [t for t in full_width if _caption_safe(t)]
        for text in cells:
            text = (text or "").strip()
            if not text or not _caption_safe(text):
                continue
            if CAPTION_CELL_RE.match(text) or REVERSE_SCALE_RE.search(text):
                out.append(text)
            elif SCALE_RE.search(text) or ABBREV_SCALE_RE.search(text) or THOUSANDS_000S_RE.search(text) or REVERSE_SCALE_RE.search(text):
                # A label that carries a scale ("Number of RSUs (in
                # thousands)") scopes it to that column or row. Recorded so
                # the table fails closed rather than multiplying everything.
                self.column_scoped_scales += detect_scale(text)
        return out + after_period

    def _resolve_scale(self) -> None:
        """
        Take the scale from the table's own caption first, then the title,
        then text preceding the table.

        The caption is often inside the grid: Workiva-built filings print
        "(In millions, except per share amounts)" as the table's top-left
        cell, and v2.10 never looked there. Every number in such a table was
        then reported under a status that asserted it was already absolute
        (v2.11, D3). A scale that is not established is now unresolved and the
        normalised value is withheld; absence of evidence is not evidence of
        absoluteness.
        """
        self.column_scoped_scales: list[tuple[str, int]] = []
        self.column_scales: dict[int, list[tuple[str, int]]] = {}      # a column's own, outranking the table's
        sources = [(text, "table_grid") for text in self._grid_caption_cells()]
        sources += [(self.title, "table_title"), (self.preceding_text, "preceding_text")]
        self.scale_exceptions: set[str] = set()
        self.excepted_rows: list[re.Pattern[str]] = []
        self.excepted_counts: list[re.Pattern[str]] = []
        self.excepts_noted = False
        self.per_share_excepted = any(per_share_excepted(text) for text, _ in sources)
        for text, origin in sources:
            found = detect_scale(text)
            if found:
                self.scales, self.scale_source = found, origin
                self.scale_exceptions = scale_exceptions(text)
                self.excepted_rows = excepted_rows(text)
                self.excepts_noted = excepts_what_is_noted(text)
                self.excepted_counts = excepted_counts(text)
                # "The following table shows the changes in shares of common
                # stock ... (in thousands)": the caption names shares as what
                # the table holds and no money at all, so the generic scale
                # is a shares scale and every plain number is a count. Apple's
                # share-activity table was USD on all twelve cells (v2.17,
                # D18, table level).
                caption = SHARES_TABLE_CAPTION_RE.search(text or "")
                if found == [("value", found[0][1])] and caption:
                    # the caption sentence: from the previous sentence boundary
                    # to the scale phrase. "amounts paid to repurchase shares of
                    # common stock (in millions)" is a money table.
                    start = max((text or "").rfind(".", 0, caption.start()), (text or "").rfind(":", 0, caption.start())) + 1
                    sentence = (text or "")[start:caption.end()]
                    if not re.search(r"\$|\bdollars?\b|\bamounts?\b|\bpaid\b|\bcost\b", sentence, re.IGNORECASE):
                        self.scales = [("shares", found[0][1])]
                break
        # The columns under the header cells the caption was read from, when it was read from no cell wider than them.
        captions = [(text or "").strip() for text, origin in sources if origin == "table_grid" and detect_scale(text)]
        self.caption_columns: set[int] | None = None
        if (self.scale_source == "table_grid" and captions and all(text in self._narrow_captions for text in captions)
                and all(detect_scale(text) == self.scales for text in captions)):
            self.caption_columns = set().union(*(self._narrow_captions[text] for text in captions))

        if len(self.scales) > 1:
            self._warn("TABLE_SCALE_MULTIPLE")
        if self.scale_source == "preceding_text":
            self._warn("TABLE_SCALE_FROM_PRECEDING_TEXT")
        if self.column_scoped_scales:
            self._warn("TABLE_SCALE_COLUMN_SCOPED")
        if not self.scales and not self.column_scoped_scales and self._has_plain_numbers():
            self._warn("TABLE_SCALE_UNRESOLVED")

    def _has_plain_numbers(self) -> bool:
        """Does any value cell outside a column with its own scale hold a plain number that a scale would apply to?"""
        for row in self.body_rows:
            for c, cell in enumerate(row[1:], 1):
                if cell["origin"] and cell["text"] and c not in self.column_scales:
                    parsed = clean_cell(cell["text"], "", self.number_locale)
                    if parsed["value_type"] == "number" and not parsed["unit"]:
                        return True
        return False

    def _resolve_currency(self) -> None:
        """
        Separate the printed symbol from an established currency.

        Filings print the symbol only on the first row of a block, so most
        cells in a money column carry no symbol at all and the caption has to
        supply the unit. What the caption supplies varies in strength: "USD"
        or "U.S. dollars" settles it, "$ in millions" does not. Both are
        recorded, and currency_source says which kind of evidence was used, so
        a 20-F filer reporting in Canadian dollars is never relabelled USD.
        """
        # The scale declaration usually carries the symbol: "$ in Millions".
        # Failing that, the first row of a money column prints it.
        subjects = [s for s, _ in self.scales]
        candidates = [self.title, self.preceding_text, " ".join(subjects)]
        # Header rows carry the caption on many tables ("in € m. (unless
        # stated otherwise)"); v2.12 never looked there and the balance sheet
        # lost its visible € without a flag (v2.13, D8). Header cells count
        # only when they agree on one symbol: a header with a $ column and a
        # € column establishes nothing table-wide.
        header_symbols = {sym for row in self.matrix[: self.header_rows]
                          for c in row if c["origin"]
                          for sym in CURRENCY_SYMBOL_RE.findall(c["text"] or "")}
        if len(header_symbols) == 1:
            candidates.append(next(iter(header_symbols)))
        elif len(header_symbols) > 1:
            self._warn("TABLE_CURRENCY_MIXED_HEADER_SYMBOLS")
        candidates += [c["text"] for row in self.body_rows for c in row if c["origin"]]
        for text in candidates:
            match = CURRENCY_SYMBOL_RE.search(text or "")
            if match:
                self.currency_symbol = match.group(0)
                break

        # A caption such as "in EUR m." names the currency by code; the scale
        # subject carries it, and it is as explicit as a code in the title.
        for text, origin in ((self.title, "table_title"),
                             (self.preceding_text, "preceding_text"),
                             (" ".join(subjects), "table_grid")):
            # Every currency the source names is gathered, and a source that
            # names more than one decides nothing: "NT dollar- and U.S.
            # dollar-denominated corporate bonds" used to settle a table as
            # USD because the U.S.-dollar phrase was matched first (v2.20,
            # D26). Word-list order never decides.
            named_set = {m.upper() for m in CURRENCY_CODE_RE.findall(text or "")}
            for pattern, currency in CURRENCY_WORD_RES:
                if pattern.search(text or ""):
                    named_set.add(currency)
            if len(named_set) != 1:
                if len(named_set) > 1:
                    self._warn("TABLE_CURRENCY_MIXED_NARRATIVE")
                continue
            named = named_set.pop()
            if symbol_compatible(self.currency_symbol, named):
                self.table_currency, self.currency_source = named, origin
                return
            # The narrative names a currency the table's own symbol cannot
            # denote. A passing mention is not evidence about this table
            # (v2.11, D4); record the conflict and keep looking.
            if "TABLE_CURRENCY_TEXT_SYMBOL_CONFLICT" not in self.warning_codes:   # site-level dedupe, as frozen
                self._warn("TABLE_CURRENCY_TEXT_SYMBOL_CONFLICT")

        if self.currency_symbol in UNAMBIGUOUS_SYMBOLS:
            self.table_currency = UNAMBIGUOUS_SYMBOLS[self.currency_symbol]
            self.currency_source = "symbol_unambiguous"
            return

        # Supplied by the caller, typically reconciled against the filing's own
        # XBRL monetary units. Trusted, but recorded as a separate source, and
        # only where the table's own symbol could denote it.
        # The filing's single currency resolves a bare "$"; it does not turn
        # a table with no currency evidence into money. v2.16 labelled
        # contents page numbers, ages, ratios and engine counts USD on
        # single-currency filings (v2.17, D19). A printed symbol is required.
        given = str(self.source.get("filing_currency", "")).upper()
        if given and self.currency_symbol and symbol_compatible(self.currency_symbol, given):
            self.table_currency = given
            self.currency_source = self.source.get("currency_source", "filing_context")
        elif self.currency_symbol:
            self._warn("TABLE_CURRENCY_SYMBOL_WITHOUT_CURRENCY")

    @property
    def column_labels(self) -> list[str]:
        """The label of each column, from the header rows. Every cell asks for these, so they are worked out once for a
        header and kept: joining them again for each cell cost the length of every label, each time."""
        made = (self.header_rows, len(self.caption_rows), self.title)
        if getattr(self, "_labels_made", None) != made:
            self._labels, self._labels_made = self._join_column_labels(), made
        return list(self._labels)

    def _header_row_shifts(self) -> dict[int, int]:
        """
        The upper header rows set off to the left of the columns they name, by how far. Capital One draws "Year Ended
        December 31" and "Change" twelve grid columns left of "2025 | 2024 | 2023" and "2025 vs. 2024 | 2024 vs.
        2023", so "Change" stood over 2024 and 2023 and labelled them "Change 2024", while the changes had no heading
        above them. A row is set off where a cell naming a change stands over periods alone, and columns further right
        whose own heading names a change have nothing above them in that row; it moves right to the first of those.
        """
        if self.header_rows < 2:
            return {}
        width = len(self.matrix[0])
        low = self.matrix[self.header_rows - 1]
        lowest = [(low[c]["text"] or "").strip() for c in range(width)]
        shifts: dict[int, int] = {}
        for r, row in enumerate(self.matrix[: self.header_rows - 1]):
            for c in range(1, width):
                cell = row[c]
                text = (cell["text"] or "").strip()
                if not cell["origin"] or not text or len(text) > 40 or not CHANGE_HEADING_RE.search(text):
                    continue
                under = {lowest[k] for k in range(c, min(c + cell["colspan"], width)) if lowest[k]}
                if not under or not all(_PERIOD_HEADING_RE.fullmatch(u) for u in under):
                    continue
                bare = next((k for k in range(c + cell["colspan"], width) if lowest[k] and CHANGE_HEADING_RE.search(lowest[k])
                             and not (row[k]["text"] or "").strip()), None)
                if bare is not None:
                    shifts[r] = bare - c
                break
        return shifts

    def _join_column_labels(self) -> list[str]:
        if not self.matrix:
            return []
        width = len(self.matrix[0])
        labels = [""] * width
        shifts = self._header_row_shifts()
        for r, row in enumerate(self.matrix[: self.header_rows]):
            shift = shifts.get(r, 0)
            for c in range(width):
                # A caption over the periods, "Year ended December 31," or a sentence set across the whole table,
                # says nothing of any one column. In a column's label its words would be read as that column's
                # unit: "(in years)" or "%" in a title would make every figure beneath it years or a percentage.
                if c and r in self.caption_rows:
                    continue
                if c and shift and c - shift < 1:
                    continue
                text = row[c - shift if c else c]["text"]
                if text and text != self.title and text not in labels[c]:
                    labels[c] = f"{labels[c]} {text}".strip()
        labels[0] = labels[0] or "line_item"
        return labels

    @property
    def body_rows(self) -> list[list[dict[str, Any]]]:
        return self.matrix[self.header_rows:]

    # -- outputs --------------------------------------------------------

    def display_grid(self) -> tuple[list[str], list[list[str]]]:
        """Faithful human-readable view: raw text exactly as rendered."""
        rows = [[cell["text"] for cell in row] for row in self.body_rows]
        return self.column_labels, [r for r in rows if any(r)]

    def cell_facts(self) -> list[dict[str, Any]]:
        """
        One record per non-empty cell, with value semantics preserved.

        normalization_status explains what happened to the scale:
          applied                 one unambiguous scale, multiplied
          ambiguous               several scales declared, nothing multiplied
          ambiguous_section_unit  an unrecognised row inside an open section,
                                  where applying the scale and withholding it
                                  are equally defensible
          not_applicable          percentages, per-share rows, unparsed cells
          scale_unresolved        no scale established; normalised value withheld

        The work is done a row at a time and then a cell at a time, in this
        order: what the row is (_row_meaning), what each cell says
        (_row_cells), what kind of value that is (_cell_class), its currency
        (_cell_currency), and its scale (_cell_scale).
        """
        labels = self.column_labels
        local_labels = self._local_header_blocks()
        base = self._fact_base()

        facts: list[dict[str, Any]] = []
        state = _SectionState()
        self._share_scale_rows: set[int] = set()
        block_rows = self._per_share_block_rows()
        ratio_rows = self._ratio_rows_by_heading()
        named_percent_cells = self._percent_cells_by_name()
        for r, columns in self._percent_cells_by_assumptions().items():
            named_percent_cells[r] = named_percent_cells.get(r, frozenset()) | columns
        sections = self._ratio_section_cells()
        for r, kinds in sections.items():
            named_percent_cells[r] = named_percent_cells.get(r, frozenset()) | {c for c, kind in kinds.items() if kind == "percent"}
        percent_change_cells, withheld_change_cells = self._percent_change_cells()
        for r, row in enumerate(self.body_rows):
            if r in local_labels:
                # A later header block inside the same table replaces the
                # column labels from here on (v2.20, D27).
                labels = local_labels[r]
            if r in self.local_header_rows:
                # the block's own rows are headers, not facts (v2.20, D28)
                state.counted = ""
                if r in self.period_block_rows:
                    # Whatever section was open belongs to the block above. The row of periods ended it before, as
                    # a row of figures under no known heading.
                    state.close()
                    state.share_scale = 0
                continue
            meaning = self._row_meaning(r, row, state, block_rows)
            if meaning is None:
                continue
            meaning["ratio_by_heading"] = ratio_rows.get(r, "")
            meaning["section"] = sections.get(r, {})
            for c, parsed in self._row_cells(row, meaning["row_label"], labels, meaning["ratio_by_heading"] == "percent",
                                             named_percent_cells.get(r, frozenset()) | percent_change_cells.get(r, frozenset()),
                                             withheld_change_cells.get(r, {})):
                facts.append(self._cell_fact(base, meaning, r, c, row, parsed, labels))
                # v2.32, Stage 1b: the additive status is a function of three
                # fields of the record just built, so it is derived from that
                # record rather than from the working variables.
                facts[-1]["status"] = status_module.html_status(facts[-1])
                # Stage 3: positional identity of the cell in this document.
                facts[-1]["evidence_id"] = _ev.evidence_id("html_cell_v1", _ev.html_identity(facts[-1]))
        return facts

    def _fact_base(self) -> dict[str, Any]:
        """The fields every record of this table carries: which table, and which document it was read from."""
        base = {
            "table_id": self.table_id,
            "table_title": self.title,
            "scale_source": self.scale_source,
            "source_document": self.source.get("source_document", ""),
            "source_url": self.source.get("source_url", ""),
            "source_sha256": self.source.get("source_sha256", ""),
            "extraction_route": self.source.get("extraction_route", "html_table"),
            "source_type": self.source.get("source_type", "html_numeric_parse"),
            "confidence": self.source.get("confidence", "medium"),
        }
        for key in ("cik", "company_name", "ticker", "form", "accession",
                    "filing_date", "report_date"):
            base[key] = self.source.get(key, "")
        return base

    def _row_meaning(self, r: int, row: list[dict[str, Any]], state: "_SectionState",
                     block_rows: set[int]) -> dict[str, Any] | None:
        """
        What row `r` is, given the headings above it: its section, its kind
        and the share scale that applies to it. `state` is the walk down the
        rows so far, and is moved on by this row. None for a row that is only
        the heading of a local shares section, which has no cells to report.
        """
        row_label = row[0]["text"] if row else ""
        # A heading of counts is not a section above: its rows are unrecognised, each of which closes one. It ends at
        # any other row without figures, a blank one included, so that it reaches only the block printed under it.
        if not self._row_has_values(row):
            state.counted = row_label if row_label and not self._row_has_data(row) and heads_counts(row_label) else ""
        # D34 (v2.21): a whole heading "Number of shares in million(s)"
        # opens a local shares section, scaled by a million, that the
        # table's money scale does not touch. Deutsche Bank's EPS note
        # prints it between the numerator block and the denominator
        # block; the section outlives the nested "Effect of dilutive
        # securities:" subheading and ends at a per-share row, at an
        # unrecognised row with values, or at the table's end.
        if row_label and not self._row_has_values(row) and not self._row_has_data(row) \
                and SHARE_SCALE_HEADING_RE.match(_strip_footnote_marks(row_label)):
            state.share_scale = 1_000_000
            state.close()
            return None
        if state.share_scale:
            self._share_scale_rows.add(r)

        # A label with no values beside it is a heading, not data, and it
        # states the unit for the rows below it. Without this, the "Basic"
        # and "Diluted" rows under "Earnings per share:" look like plain
        # numbers and get multiplied by the table's millions scale.
        # A heading has nothing beside it at all. A row whose cells are
        # dashes ("Add: Effect of dilutive securities | — | —") is a data
        # row with nothing to report, not a heading; once D18 made its
        # label a recognised kind, v2.17's first candidate promoted it to
        # a section and stamped every row beneath it (D20).
        if row_label and not self._row_has_values(row) and not self._row_has_data(row):
            heading_kind = row_kind(row_label)
            if heading_kind == "per_share_value" and RATE_IN_HEADING_RE.search(_strip_footnote_marks(row_label)):
                heading_kind = ""                        # the heading gives the rate, so its rows are the totals
            if SECTION_LABEL_RE.search(row_label) or heading_kind:
                state.label, state.kind = row_label, heading_kind
                state.confirmed = False
                state.persistent = bool(CATEGORY_HEADING_RE.match(_strip_footnote_marks(row_label)))
            else:
                state.close()

        # The row speaks for itself where it can. Where it cannot, the
        # section supplies the meaning, but only to labels that plausibly
        # belong to it. Inheriting by default let "Earnings per share:"
        # claim every row after it, so a Revenue line further down came out
        # unscaled at 100 instead of 100,000,000.
        #
        # A section ends at the first numeric row that is not one of its
        # children. Whether that row is trustworthy depends on whether the
        # section was ever understood:
        #
        #   heading -> Basic -> Revenue      Basic confirms the section had
        #                                    recognised members, so Revenue
        #                                    is an ordinary continuation
        #   heading -> Per ADS, basic        nothing confirmed it, so this
        #                                    row may well be a child written
        #                                    in wording the vocabulary does
        #                                    not know
        #
        # The second case fails closed. Applying the scale and withholding
        # it differ by six orders of magnitude, and the parser has just
        # read "Earnings per share:" immediately above, so it has real
        # reason to doubt itself. The section ends either way.
        row_section = state.label
        own_kind = self._effective_row_kind(row)
        if state.share_scale and not own_kind and LOCAL_SHARE_ROW_RE.match(_strip_footnote_marks(row_label)):
            own_kind = "share_count"
        if state.share_scale and self._row_has_values(row) and own_kind != "share_count":
            state.share_scale = 0
        # Walmart's "Unit counts" ends its table, but a block of counts can be followed by money with no heading
        # between, as Coca-Cola's shares outstanding are by "Common Stock". A row of another kind, or one that prints
        # a currency, a decimal or a percent, is not a count, and the counts have ended.
        if state.counted and self._row_has_values(row) and (own_kind or r in block_rows or not self._whole_figures(row)):
            state.counted = ""
        counted = state.counted if self._row_has_values(row) else ""
        if counted and re.match(r"\s*total\b", row_label, re.IGNORECASE):
            # The total closes the block: Walmart prints "Retail square feet at period end", in millions, straight
            # under its count of units in its segment tables.
            state.counted = ""
        bare_scale = BARE_ROW_SCALE_RE.search(_strip_footnote_marks(row_label))
        row_share_scale = (1_000_000 if MILLION_SHARES_ROW_RE.search(_strip_footnote_marks(row_label))
                           else SCALE_WORDS[bare_scale.group(1).lower()] if bare_scale else 0)
        ambiguous_section = False
        if own_kind:
            kind = own_kind
            # A section states the meaning of its own rows, not of
            # everything after it. It takes the kind of its first
            # recognised row ("Denominator:" becomes a share-count
            # section at "Weighted-average basic shares"), keeps rows of
            # that kind, and ends at a recognised row of another kind:
            # "Basic earnings per share" is not part of "Denominator:"
            # (v2.17, D20).
            if state.label and not state.kind:
                state.kind = own_kind
            elif state.label and own_kind != state.kind:
                row_section = ""
                # A whole heading for data per share also holds the share count its amounts are computed on.
                # Sherwin-Williams' "Per Share Information" begins with "Average shares outstanding - diluted
                # (thousands)", and the book value of 40.07 below it was taken as money.
                if not (state.persistent and own_kind == "share_count"):
                    state.close()
        elif r in block_rows:
            # An unrecognised row inside a per-share reconciliation
            # block (v2.19, D24): see _per_share_block_rows.
            kind = "per_share_value"
        elif state.kind and SECTION_CHILD_RE.search(row_label):
            kind = state.kind
            state.confirmed = True
        elif state.kind == "per_share_value" and self._in_cents(row):
            # Under a heading for amounts per share, a row whose figures are all given to the cent is one of them:
            # Citigroup's "Net income | 7.11 | 6.03" under "Basic earnings per share" was $7,110,000.
            kind = "per_share_value"
            state.confirmed = True
        else:
            kind = ""
            if self._row_has_values(row):
                if state.kind and not state.confirmed:
                    kind, ambiguous_section = "unknown", True
                else:
                    row_section = ""
                if not (state.persistent and ambiguous_section):
                    # D20: an unrecognised row ends the section. D29: an
                    # explicit "Per Share Data" heading outlives it; the
                    # row itself still fails closed above.
                    state.close()

        per_share = kind == "per_share_value"
        from_block = per_share and r in block_rows
        from_section = per_share and not own_kind and not from_block
        return {"row_label": row_label, "row_section": row_section or counted, "counted": counted, "kind": kind,
                "ambiguous_section": ambiguous_section, "per_share": per_share, "from_block": from_block, "from_section": from_section,
                "share_scale_local": state.share_scale, "row_share_scale": row_share_scale}

    def _row_cells(self, row: list[dict[str, Any]], row_label: str, labels: list[str], percent_by_heading: bool = False,
                   signed_by_block: frozenset[int] = frozenset(), withheld_changes: dict[int, str] | None = None):
        """
        Each cell of a row that has something to report, as (column, what
        the cell says): its text parsed, a negative split over two cells put
        back together, and a note reference, a year or a percentage told
        apart from an amount, or from a figure in basis points (POINTS_FLAGS).
        """
        consumed: set[int] = set()
        signed_by_row = self._percent_cells_by_row(row, row_label, labels)
        for c, cell in enumerate(row):
            if c == 0 or not cell["text"] or not cell["origin"] or c in consumed:
                continue
            text = cell["text"]
            split_flag = ""
            # A negative is often typeset as two cells, "(623" and ")". The
            # opening cell alone is text to clean_cell and the value was
            # lost without a trace (v2.11, D5).
            closing, last = _split_closing(row, c, self.number_locale)
            if closing:
                text, split_flag = text + closing.replace("%)", ")%"), "paren_split"
                consumed.add(last)
            parsed = clean_cell(text, cell.get("footnote", ""), self.number_locale)
            if split_flag:
                parsed["flags"].append(split_flag)
            if parsed["value_type"] == "empty":
                continue
            if c in self.note_columns and parsed["value_type"] != "empty" and "dash_or_empty" not in parsed["flags"]:
                # A cell under a column headed "Note"/"Notes" is a
                # cross-reference, never the row's amount (v2.21, D35):
                # Deutsche Bank's "Provision for credit losses | 19" was
                # €19,000,000. Kept as text with the raw reference.
                parsed = _as_note_reference(parsed)
            if (parsed["value_type"] == "number" and not parsed["currency_symbol"]
                    and is_bare_year(text)
                    and (column_label(labels[c] if c < len(labels) else "").structural_year
                         or STRUCTURAL_YEAR_LABEL_RE.match(_strip_footnote_marks(row_label)))):
                parsed["value_type"] = "period"          # v2.14, D11
                parsed["flags"].append("year_token")

            # Filings routinely put the digit and its "%" in adjacent
            # cells: <td>6</td><td>%</td>. Detecting percentages only
            # inside a cell body then leaves the digit looking like an
            # ordinary number, and it inherits the table's scale: a 6%
            # change was reported as 6,000,000 with
            # normalization_status=applied. Confidently wrong, and not even
            # flagged as ambiguous.
            if parsed["value_type"] == "number":
                source_of_percent = self._percent_marker(row, c, labels)
                # The cell's own currency symbol outranks a word in its column's label: "$ (13,582)" is money, and
                # under a label with "percentage" in it was reported as -135.82 percent. The symbol may be printed
                # in the cell or in a cell of its own just before it.
                if source_of_percent == "percent_from_column_label" and (parsed["currency_symbol"] or self._carrier(row, c)):
                    source_of_percent = ""
                # The filer's own tag says so: a ratio shown in hundredths is a percentage. Southern prints its plan
                # assets as "30 | 12 | 9" under "(in millions)", with no sign anywhere, and tags each as 0.30.
                if not source_of_percent and _tagged_percentage(cell):
                    source_of_percent = "percent_from_inline_xbrl"
                # The row's own label says so where neither the column nor the cell does: "Allowance for loan losses
                # as a percentage of total loans | 0.99 | % | 1.03 | 1.15", with the sign beside the first figure or
                # beside none. A figure with a currency symbol is money whatever the label says.
                if not source_of_percent and any(pattern.search(_strip_footnote_marks(row_label))
                                                 for pattern in (PERCENT_ROW_RE, PERCENT_UNIT_ROW_RE)) \
                        and not (parsed["currency_symbol"] or self._carrier(row, c)):
                    source_of_percent = "percent_from_row_label"
                if not source_of_percent and percent_by_heading:
                    source_of_percent = "percent_from_heading"
                if not source_of_percent and c in signed_by_row:
                    source_of_percent = "percent_from_row_first_figure"
                if not source_of_percent and (c in self._rate_columns() or c in signed_by_block):
                    source_of_percent = "percent_from_first_figure"
                if source_of_percent:
                    parsed["value_type"] = "percent"
                    parsed["unit"] = "percent"
                    parsed["flags"].append(source_of_percent)
                elif BASIS_POINTS_CELL_RE.fullmatch(self._next_text(row, c)):
                    parsed["flags"].append("basis_points_from_adjacent_cell")
                elif (column_label(labels[c] if c < len(labels) else "").basis_points
                      and not (parsed["currency_symbol"] or self._carrier(row, c))):
                    parsed["flags"].append("basis_points_from_column_label")
                elif withheld_changes and c in withheld_changes:
                    parsed["flags"].append(withheld_changes[c])
            # After the percent tests: American Tower prints a change shifted out from under its label, "68.4 | 74.1 |
            # (8) | %", and the "%" beside it makes it a figure.
            if parsed["value_type"] == "number" and self._is_note_mark(row, c, labels):
                parsed = _as_note_reference(parsed)
            yield c, parsed

    def _cell_fact(self, base: dict[str, Any], meaning: dict[str, Any], r: int, c: int, row: list[dict[str, Any]],
                   parsed: dict[str, Any], labels: list[str]) -> dict[str, Any]:
        """The record of one cell: what kind of value it is, in what currency and at what scale. cell_facts adds
        the record's status and its evidence identity, which are both worked out from the finished record."""
        cls = self._cell_class(meaning, c, row, parsed, labels)
        symbol, currency_source = self._cell_currency(parsed, cls)
        normalized, status, scale_used = self._cell_scale(parsed, meaning, cls)
        value = parsed["display_value"]
        scale = cls["scales"][0][1] if len(cls["scales"]) == 1 else None
        scale = (scale_used if cls["share_cell"] or scale_used != "" else meaning.get("row_scale") or scale) if status == "applied" else ""
        # A figure the filer tagged says itself what power of ten it is shown in, which is what a caption can only
        # say of a whole table and with exceptions it leaves to the reader: "(in millions, except ratios, headcount
        # and where otherwise noted)". Where the tag and the caption agree, nothing changes. Where no scale was
        # found, or the caption's gave another value, the tag's is used: Travelers' counts of claims were each a
        # million times too large, and 38,199 tagged figures in the corpus had no value at all. A figure tagged in
        # hundredths that is still a number here is no percentage (_tagged_percentage) but money in its hundredths:
        # BP's dividends of "6.1761" pence per share are 0.061761 pounds, and were 6.1761 pounds.
        # A count the table shows is as printed, which its tag multiplies by a thousand or more, is not settled by the
        # tag: MetLife tags its "Cumulative Number of Reported Claims" in millions, so 221,367 claims were 221 billion.
        # Neither is overruled, and the figure is withheld.
        power = _tag_power(row[c])
        counted = any(flag in parsed["flags"] for flag in ("monetary_scale_not_applied_to_count", "count_excepted_from_scale"))
        if power is not None and power >= 3 and counted and parsed["value_type"] == "number" and value is not None:
            normalized, status, scale = "", "scale_unresolved", ""
            parsed["flags"].append("inline_xbrl_scale_conflicts_with_table_unit")
        elif power is not None and parsed["value_type"] == "number" and value is not None:
            tagged = _tidy(value * Decimal(1).scaleb(power))
            if normalized == "" or normalized != tagged:
                normalized, status, scale = tagged, "applied", Decimal(1).scaleb(power) if power < 0 else 10 ** power
                parsed["flags"] = [flag for flag in parsed["flags"] if flag not in ("excepted_from_scale", "valuation_input", "beyond_caption",
                                                                                    "ratio_unit_unresolved", *POINTS_FLAGS)] + ["scale_from_inline_xbrl"]
                if parsed["unit"] == "ratio":
                    parsed["unit"] = ""
        cell_kind = "" if "note_reference" in parsed["flags"] else cls["cell_kind"]
        symbol, currency_source, cell_kind = self._unit_from_tag(row[c], parsed, symbol, currency_source, cell_kind)
        return {
            **base,
            **({"scale_source": "table_grid"} if cls["own_scale"] else {}),
            "row_index": r,
            "col_index": c,
            "row_label": meaning["row_label"],
            "row_section": meaning["row_section"],
            "row_kind": cell_kind,
            "col_label": labels[c] if c < len(labels) else "",
            "raw_text": parsed["raw_text"],
            "display_value": "" if value is None else value,
            "normalized_value": normalized,
            "value_type": parsed["value_type"],
            "unit": parsed["unit"],
            "currency_symbol": symbol,
            "currency_source": currency_source,
            "scale": scale,
            "normalization_status": status,
            "footnote": parsed["footnote"],
            "flags": ";".join(parsed["flags"]),
        }

    def _cell_class(self, meaning: dict[str, Any], c: int, row: list[dict[str, Any]], parsed: dict[str, Any],
                    labels: list[str]) -> dict[str, Any]:
        """
        What kind of value a cell holds, from its column and its row: a
        number of years, a ratio, an amount per share, a count of shares, an
        input to a fair value, or money.
        """
        kind, per_share = meaning["kind"], meaning["per_share"]
        symbol = parsed["currency_symbol"]
        # A column that declares its own unit (v2.19, D25): the
        # value is a plain number in that unit, not money, and the
        # table's scale does not reach it.
        column = column_label(labels[c] if c < len(labels) else "")
        years_col = parsed["value_type"] == "number" and column.in_years
        if years_col:
            parsed["unit"] = "years"
            parsed["flags"].append("unit_from_column_label")
        # An input to a fair value is not an amount, and the table's money scale does not reach it: Goldman Sachs'
        # weighted average "Duration (years)" of 3.6 was 3,600,000, Bank of America's price input "$53" was $53 million.
        input_cell = (parsed["value_type"] == "number" and c in self._input_columns()
                      and c < len(self._labels) and labels[c] == self._labels[c])
        if input_cell and not years_col and ROW_IN_YEARS_RE.search(_strip_footnote_marks(meaning["row_label"])):
            years_col = True
            parsed["unit"] = "years"
            parsed["flags"].append("unit_from_row_label")
        # A row that names times as its unit holds a ratio, which has no currency and no scale, and so does a figure
        # marked in times: Sherwin-Williams' "Asset turnover | 0.9 | x" was 900,000 dollars. A currency symbol in the
        # cell outranks either, as it does a percent in one.
        plain = parsed["value_type"] == "number" and not years_col and not symbol and not self._carrier(row, c)
        named_times = plain and bool(RATIO_UNIT_ROW_RE.search(meaning["row_label"])
                                     or TIMES_NAME_ROW_RE.search(_strip_footnote_marks(meaning["row_label"])))
        marked_times = plain and not named_times and bool(TIMES_MARK_RE.match(self._next_text(row, c)))
        section = meaning.get("section", {}).get(c, "")
        section_times = plain and not named_times and not marked_times and section == "times"
        ratio_row = named_times or marked_times or section_times
        if named_times:
            parsed["flags"].append("ratio_from_row_label")
        if marked_times:
            parsed["flags"].append("ratio_from_times_mark")
        if section_times:
            parsed["flags"].append("ratio_from_section_anchor")
        # A share count is not money: it takes no currency, and the
        # caption's monetary scale applies to it only when the caption
        # does not except shares. "($000s, except for shares)" left
        # 56,181,689 shares as 56,181,689,000 USD (v2.14, D13);
        # Microsoft's "(In millions, except per share amounts)" really
        # does report 7,434 million shares and still scales.
        col_text = column.text
        # A per-share column, "Dividend Per Share" over date rows, is
        # the mirror of a per-share row. v2.14 read per-share meaning
        # from the row label only and scaled Microsoft's 0.83 to
        # 830,000 under "(In millions)" (v2.15, D14). The cell's
        # kind is written out so a reader never has to rediscover it
        # from the column label.
        # The column label is tested with the same predicate as the
        # row label, acronym included (v2.18, D21 symmetry).
        # A caption fragment in the label is taken out before these tests (D36, v2.22): column.words.
        # Two things a per-share column is not. A row that is itself a count of shares: Allstate's "Weighted average
        # common shares outstanding" under such a column was 267.1 for 267,100,000. And a column under a heading that
        # says "per share" beside another under the same heading whose own name says it (_beside_a_per_share_column).
        beside = c in self._beside_a_per_share_column() and c < len(self._labels) and labels[c] == self._labels[c]
        per_share_col = parsed["value_type"] == "number" and not per_share and column.per_share and kind != "share_count" and not beside
        # A row named only for basic or diluted earnings, with no heading that says per share: MetLife's "Basic |
        # 4.74 | 5.98" under its net income, SLB's "Basic | 3,374 | 1,421 | 2.38" whose last figure is the earnings
        # per share. Where the caption says its scale leaves amounts per share out, a figure there given to the cent,
        # and under a thousand, is one. The others in the row are as they were.
        per_share_cell = (parsed["value_type"] == "number" and not per_share and not per_share_col and kind != "share_count"
                          and self.per_share_excepted and BASIC_OR_DILUTED_ROW_RE.match(_strip_footnote_marks(meaning["row_label"]))
                          and _in_cents(parsed))
        per_share_col = per_share_col or per_share_cell
        cell_kind = "per_share_value" if per_share_col else kind
        equity_account, share_column = column.equity_account, column.shares
        if beside:
            # Its label says "per share" only through the heading over it, which is what kept a column that names
            # shares from being one: "Basic Earnings Per Share" over "Weighted-Average Shares Outstanding (B)".
            share_column = bool(SHARE_COLUMN_RE.search(column.words)) and not SHARE_NAMED_ACCOUNT_RE.search(column.words)
        # A bare currency symbol in the cell just before the value is
        # its carrier ("$" | "64"): the value is money whatever the
        # row label says about shares.
        carrier = self._carrier(row, c)
        # A scale set under the column's own name (_stacked_column_scales) holds only while the header's labels do.
        own = c < len(self._labels) and labels[c] == self._labels[c] and self.column_scales.get(c)
        scales = own or self.scales
        shares_table = len(scales) == 1 and scales[0][0] == "shares"
        # A "$" in the label of a column that names shares says its cells are money: Shell heads a column of its
        # buyback table "Euro shares Weighted average price ($)", and 32.91 came out as a count of shares. A caption
        # fragment in the label, "($000s, except for shares)", is not the column's own words. A row that is itself
        # a count of shares stays one under any label: BP's weighted average number of shares sits under "$ million".
        share_cell = (parsed["value_type"] == "number" and not symbol and not carrier and not years_col and not ratio_row
                      and not input_cell and not column.amount
                      and ((share_column and not column.dollar) or (kind == "share_count" and not equity_account) or shares_table))
        return {"symbol": symbol, "years_col": years_col, "ratio_row": ratio_row, "col_text": col_text, "column": column,
                "ratio_unknown": plain and section == "unknown",
                "scales": scales, "own_scale": bool(own),
                "beyond_caption": not own and c in self._beyond_caption() and c < len(self._labels) and labels[c] == self._labels[c],
                "per_share_col": per_share_col, "per_share_cell": per_share_cell, "cell_kind": cell_kind, "shares_table": shares_table,
                "share_cell": share_cell, "input_cell": input_cell,
                "count_cell": self._is_count(parsed, meaning, self._own_column(c, labels, column), symbol or carrier,
                                             share_cell or per_share_col or years_col or ratio_row or input_cell)}

    def _own_column(self, c: int, labels: list[str], column: Any) -> Any:
        """
        Column c's label without the headings set over every column, which name the table and not the column:
        Allstate titles a table "Gross unrealized losses and fair value by type …" over its "Number of issues", and
        the title's "value" made the issues an amount, a million times too many. Under a block's own labels, the
        column as labelled.
        """
        own = self._own_headings()
        if c >= len(self._labels) or labels[c] != self._labels[c] or c not in own:
            return column
        return column_label(" ".join(own[c]))

    def _excepted_count(self, meaning: dict[str, Any], cls: dict[str, Any]) -> bool:
        """Whether a plain figure is a count the caption's scale leaves out (excepted_counts), by its row's label or
        its column's own headings."""
        if not self.excepted_counts or cls["symbol"] or cls["share_cell"] or cls["per_share_col"] or cls["column"].dollar:
            return False
        if meaning["per_share"] or cls["years_col"] or cls["ratio_row"] or cls["input_cell"]:
            return False
        texts = (_strip_footnote_marks(meaning["row_label"]), cls["column"].words)
        return any(pattern.search(text) for pattern in self.excepted_counts for text in texts)

    @staticmethod
    def _is_count(parsed: dict[str, Any], meaning: dict[str, Any], column: Any, money: Any, other_kind: bool) -> bool:
        """Whether a figure is a count of things other than shares, by its row's or its column's label, which states no
        scale of its own."""
        if parsed["value_type"] != "number" or money or other_kind or column.amount or column.dollar:
            return False
        labels = [_count_words(_strip_footnote_marks(meaning["row_label"])), _count_words(column.words)]
        # ExxonMobil's "Number of regular employees (thousands)" says its own scale, without "in". A heading of counts
        # over the row (heads_counts) has already been read for both.
        return ((bool(meaning.get("counted")) or any(names_count for names_count, _ in labels))
                and not any(names_scale for _, names_scale in labels))

    # What the reader may have said of a figure's unit that its tag then replaces.
    _UNIT_FLAGS = frozenset({"currency_unresolved", "unit_from_table_title", "currency_from_column_label", "unit_from_column_label", "unit_from_row_label",
                             "share_count", "shares_excepted_from_scale", "monetary_scale_not_applied_to_shares",
                             "shares_scale_from_local_heading", "shares_scale_from_row_label", "ratio_from_row_label",
                             "ratio_from_times_mark"})

    def _unit_from_tag(self, cell: dict[str, Any], parsed: dict[str, Any], symbol: str, currency_source: str,
                       cell_kind: str) -> tuple[str, str, str]:
        """
        The unit of a figure the filer tagged, where the reader's differs: (currency symbol, where the currency was
        learned, the cell's kind). The unit and the flags are written into `parsed`.

        A table says "$" and seldom which dollar. The reader will not guess, and is told the filing's currency only
        when the filing has one: 24 of the corpus's 52 tagged filings report in two or more, so every table of Duke
        Energy's, MetLife's and Shell's had no currency, 60,777 figures in all. And a table's currency is not every
        figure's: 354 counts of shares and 203 volumes and exchange rates were given the table's dollars. The tag's
        unit is each figure's own, defined in the filing (unit_definitions): its currency, or that it is a count of
        shares, an amount per share, or neither money nor shares.

        Where the reader already says what the tag says, nothing changes. An exhibit's units are defined in the
        main document, so its figures are left to the reader.
        """
        tag = cell.get("ix")
        if not tag or not tag.get("kind") or parsed["value_type"] != "number":
            return symbol, currency_source, cell_kind
        kind, currency = tag["kind"], tag.get("currency", "")
        printed = parsed["currency_symbol"]            # the cell's own, which is what the filing shows whatever the unit
        said = parsed["unit"]
        is_currency = len(said) == 3 and said.isupper()
        if kind in ("money", "per_share"):
            wanted_kind = "per_share_value" if kind == "per_share" else ("" if cell_kind in ("share_count", "per_share_value") else cell_kind)
            if said == currency and cell_kind == wanted_kind:
                return symbol, currency_source, cell_kind
            if symbol and not symbol_compatible(symbol, currency):
                symbol = printed if printed and symbol_compatible(printed, currency) else ""
            unit, cell_kind = currency, wanted_kind
            if said != currency:
                currency_source = "inline_xbrl"         # where the reader had the currency, how it learned it stands
        elif kind == "shares":
            if said == "shares" and not symbol:
                return symbol, currency_source, cell_kind
            unit, symbol, currency_source = "shares", "", ""
            cell_kind = cell_kind if cell_kind == "share_count" else "share_count"
        else:
            if not is_currency and (not symbol or symbol == printed):
                return symbol, currency_source, cell_kind     # the reader gave it no currency either
            unit, symbol, currency_source = ("" if is_currency else said), printed, ""
        parsed["unit"] = unit
        dropped = self._UNIT_FLAGS | ({"symbol_from_table_title"} if not symbol or symbol == printed else set())
        if kind == "shares":
            dropped = dropped - {"share_count"}
        parsed["flags"] = [flag for flag in parsed["flags"] if flag not in dropped] + ["unit_from_inline_xbrl"]
        if kind == "shares" and "share_count" not in parsed["flags"]:
            parsed["flags"].insert(-1, "share_count")
        return symbol, currency_source, cell_kind

    def _in_cents(self, row: list[dict[str, Any]]) -> bool:
        """Whether every figure beside a row's label is given to the cent and under a thousand, and there is one."""
        figures = [clean_cell(cell["text"], "", self.number_locale) for c, cell in enumerate(row) if c and cell["origin"] and cell["text"]]
        figures = [parsed for parsed in figures if parsed["value_type"] == "number"]
        return bool(figures) and all(_in_cents(parsed) for parsed in figures)

    def _beside_a_per_share_column(self) -> set[int]:
        """
        The columns that sit under a heading that says "per share" but are not themselves amounts per share: beside
        them, under the same heading, is a column whose own name says it.

        Visa sets "Basic Earnings Per Share" over three columns, "Income Allocation (A)", "Weighted-Average Shares
        Outstanding (B)" and "Earnings per Share = (A)/(B)". A column's label is every heading above it joined, so
        all three said "per share", and the income and the shares were left as printed: 4,966 for $4,966 million.
        The heading names what the three work out together, and the third column is the one that is it.

        Where no column under the heading says so itself, the heading is all there is and speaks for each of them:
        Morgan Stanley's "Weighted Average Award Date Fair Value" over "Unvested" and "Vested". A cell as wide as
        the heading or wider is not one column's own name: the years, or a caption across the table.
        """
        made = (self.header_rows, len(self.caption_rows))
        if getattr(self, "_beside_made", None) == made:
            return self._beside
        self.column_labels                      # the header's labels are kept as self._labels
        beside: set[int] = set()
        width = len(self.matrix[0]) if self.matrix else 0

        def says(text: str) -> bool:
            return is_per_share_label(without_exception_fragments(_strip_footnote_marks(text)))

        for r, row in enumerate(self.matrix[: self.header_rows]):
            if r in self.caption_rows:
                continue
            for first, heading in enumerate(row):
                span = heading.get("colspan", 1)
                if not heading["origin"] or span < 2 or not heading["text"] or not says(heading["text"]):
                    continue
                own: dict[int, str] = {}
                for c in range(first, min(width, first + span)):
                    below = [self.matrix[under][c] for under in range(r + 1, self.header_rows) if under not in self.caption_rows]
                    own[c] = " ".join(cell["text"] for cell in below if cell["text"] and cell.get("colspan", 1) < span)
                if any(says(name) for name in own.values()):
                    beside.update(c for c, name in own.items() if name.strip() and not says(name))
        self._beside, self._beside_made = beside, made
        return beside

    def _input_columns(self) -> set[int]:
        """
        The columns of a table of fair value inputs that hold a statistic of an input: its range, its weighted average,
        its low or its high. The table must name the inputs (VALUATION_INPUTS_RE) in a column or in the sentence before
        it, and have a column for the fair value or the amount. The statistic is read from a column's own words: a
        heading set over every column, Capital One's "Quantitative Information about Level 3 Fair Value Measurements",
        is the table's subject and not the column's.
        """
        made = (self.header_rows, len(self.caption_rows))
        if getattr(self, "_inputs_made", None) == made:
            return self._inputs
        labels = self.column_labels
        inputs: set[int] = set()
        named = [*labels[1:], self.title, self.preceding_text[-300:]]
        if any(VALUATION_INPUTS_RE.search(text) for text in named) and any(FAIR_VALUE_COLUMN_RE.search(label) for label in labels[1:]):
            width = len(labels)
            parts: list[list[str]] = [[] for _ in range(width)]
            for r, row in enumerate(self.matrix[: self.header_rows]):
                if r in self.caption_rows:
                    continue
                for c in range(1, width):
                    text = row[c]["text"]
                    if text and text != self.title and text not in parts[c]:
                        parts[c].append(text)
            data = [c for c in range(1, width) if parts[c] and labels[c] != labels[0]]
            shared = set.intersection(*(set(parts[c]) for c in data)) if len(data) > 1 else set()
            for c in data:
                own = _strip_footnote_marks(" ".join(text for text in parts[c] if text not in shared))
                if INPUT_STATISTIC_RE.search(own) and not NAMES_AN_AMOUNT_RE.search(own):
                    inputs.add(c)
        self._inputs, self._inputs_made = inputs, made
        return inputs

    def _rate_columns(self) -> set[int]:
        """
        The columns of rates that print their sign on the first figure only, as a column of amounts prints its "$".
        Citigroup heads a column "Weighted-average yield(1)" beside the amortized cost and fair value of its
        securities, and prints "4.56 | %" on the first row of each block and on its total but "3.90" on the rows
        between, which "In millions of dollars" made $3.9 million.

        A column is one when one of its own headings ends in a word that names a rate (RATE_HEADING_RE), its first
        figure carries a "%", in the cell or in the cell after it, and none of its figures carries a currency symbol. A
        heading set over every column is the table's subject and not a column's. A first figure in a row that names a
        rate has the row's sign and not the column's: BP's "Interest rate | 5.64%" heads a column of exchange rates.
        A table of stacked blocks is left as it was.

        So is a column whose own heading ends in "Allocation" (ALLOCATION_HEADING_RE) and whose figures all lie from 0
        to 100. Southern Company prints the target and actual allocations of its plan assets "41%" for equity, then
        "30" for fixed income and "12" for real estate, beside its fair values "(in millions)".

        So is any column of a table whose caption names ratios (_caption_names_ratios), whose figures are all printed to the
        same places: Capital One's "Table 12.1: Capital Ratios Under Basel III" heads "Minimum Capital Adequacy | 4.5 %"
        and then "6.0", "8.0", which were millions of dollars, and "Well-Capitalized | N/A" and then "6.0%" and "10.0".
        This is Capital One's alone among the filings read, and Zions' "Schedule 33 CAPITAL RATIOS" in one read by hand.

        So is a column that shares out a whole, whatever its heading says (_adds_up_to_a_hundred). Citigroup heads its
        corporate credit portfolio by rating "December 31, 2025" and prints "49 | %" for AAA/AA/A, "29" for BBB and
        "100 | %" on the total, with no scale at all.
        """
        made = (self.header_rows, len(self.caption_rows))
        if getattr(self, "_rates_made", None) == made:
            return self._rates
        labels = self.column_labels
        width = len(labels)
        rates: set[int] = set()
        own = self._own_headings()
        named = {c for c in own if any(RATE_HEADING_RE.search(text) for text in own[c])}
        allotted = {c for c in own if any(ALLOCATION_HEADING_RE.search(text) for text in own[c])}
        # Only a table with a figure of 100 in some cell can share out a whole, which spares the walk below for most.
        whole = any(HUNDRED_FIGURE_RE.fullmatch(cell["text"].strip()) for row in self.body_rows for cell in row[1:]
                    if cell["origin"] and cell["text"])
        paired = SCALE_EXCEPTION_ROWS["percent"] in self.excepted_rows
        captioned = self._caption_names_ratios()
        signs = paired or any((cell["text"] or "").strip() == "%" for row in self.body_rows for cell in row[1:] if cell["origin"])
        if (named or allotted or whole or signs or captioned) and not self._local_header_blocks():
            start = 1
            while start < width:
                end = start
                while end + 1 < width and labels[end + 1] == labels[start]:
                    end += 1
                column = range(start, end + 1)
                if ((start in named or (start in allotted and self._within_a_hundred(column))
                     or (whole and labels[start] != labels[0] and self._adds_up_to_a_hundred(column))
                     or (captioned and labels[start] != labels[0] and self._printed_alike(column)))
                        and self._signed_on_first_figure(column)):
                    rates.update(column)
                elif signs and labels[start] != labels[0] and not any(COMPARISON_HEADING_RE.search(text) for text in own.get(start, [])):
                    rates.update(self._percent_beside_amount(column, bookended=not paired))
                start = end + 1
        self._rates, self._rates_made = rates, made
        return rates

    def _caption_names_ratios(self) -> bool:
        """Whether the table's title, or the numbered caption at the end of the text before it (NUMBERED_CAPTION_RE), names
        ratios."""
        caption = NUMBERED_CAPTION_RE.search(" ".join((self.preceding_text or "")[-160:].split()))
        return any(RATIO_SECTION_HEADING_RE.search(text) for text in (self.title, caption.group(1) if caption else ""))

    def _printed_alike(self, column: range) -> bool:
        """Whether every figure in these grid columns is printed to the same places, as a column of ratios under one
        caption is: Capital One's "Minimum Capital Adequacy" prints "4.5 %", "6.0", "8.0"."""
        places = {clean_cell(row[c]["text"], "", self.number_locale)["display_value"].as_tuple().exponent
                  for row in self.body_rows for c in column if row[c]["origin"] and row[c]["text"]
                  and clean_cell(row[c]["text"], "", self.number_locale)["value_type"] in ("number", "percent")}
        return len(places) == 1

    def _percent_beside_amount(self, column: range, bookended: bool = False) -> range:
        """
        The right-hand grid columns of a pair under one heading, an amount and its percentage, where the percentage is
        signed on its first figure only and its partner there on "$": Southern Company sets "$ | 1,050 | 21.0 | %" for
        its federal statutory rate under each company, then "254 | 5.1" for state income tax, and "(in millions,
        except percentages)" made the 5.1 $5.1 million. Under a caption that excepts percentages that is enough; a row
        named for a rate may sign it, since its "$" partner says the "%" is the column's. Empty where it is no such pair. A pair
        under a heading that compares periods is a change, and is left to the rules for change columns
        (_percent_change_cells), which know a change in points from one in percent.

        Under any other caption the pair must also close as it opened (`bookended`): the last figure in the right-hand
        columns carries a "%" and its partner a "$". Allstate's reconciliation, under "($ in millions)", opens with "U.S.
        federal statutory tax rate | $ | 2,763 | 21.0 | %" and closes with "Effective tax rate | $ | 2,890 | 22.0 | %",
        and its "State income taxes | 54 | 0.9" was $900,000; Alphabet's revenues by geography close with "Total revenues
        | $ | 307,394 | 100 | %", and its EMEA's 30 was $30 million.
        """
        rows = list(range(len(self.body_rows)))
        part = self._percent_part(column, rows)
        if not part or part[0] == column[0]:
            return range(0)
        left = range(column[0], part[0])
        for row in self.body_rows:
            figures = [(c, *self._figure_at(row, c)) for c in part if row[c]["origin"] and row[c]["text"]]
            figures = [(c, parsed, last) for c, parsed, last in figures if parsed["value_type"] in ("number", "percent")]
            if not figures:
                if any(row[c]["origin"] and row[c]["text"] and CURRENCY_SYMBOL_RE.search(row[c]["text"]) for c in part):
                    return range(0)
                continue
            if not (self._signed_beside_money(row, part, left) and self._no_currency_in(part)):
                return range(0)
            if not bookended:
                return part
            closing = next(row for row in reversed(self.body_rows)
                           if any(row[c]["origin"] and row[c]["text"] and self._figure_at(row, c)[0]["value_type"] in ("number", "percent")
                                  for c in part))
            return part if closing is not row and self._signed_beside_money(closing, part, left) else range(0)
        return range(0)

    def _signed_beside_money(self, row: list[dict[str, Any]], part: range, left: range) -> bool:
        """Whether the row's first figure in the grid columns `part` carries a "%" and a figure in `left` a "$"."""
        figures = [(c, *self._figure_at(row, c)) for c in part if row[c]["origin"] and row[c]["text"]]
        figures = [(c, parsed, last) for c, parsed, last in figures if parsed["value_type"] in ("number", "percent")]
        if not figures:
            return False
        _, parsed, last = figures[0]
        signed = parsed["value_type"] == "percent" or self._next_text(row, last) == "%"
        return signed and any(row[k]["origin"] and row[k]["text"] and (CURRENCY_SYMBOL_RE.search(row[k]["text"]) or self._carrier(row, k))
                              for k in left)

    def _no_currency_in(self, part: range) -> bool:
        """Whether no figure in these grid columns carries a currency symbol, in its cell or in one of its own."""
        return not any(row[c]["origin"] and row[c]["text"] and (CURRENCY_SYMBOL_RE.search(row[c]["text"]) or self._carrier(row, c))
                       for row in self.body_rows for c in part)

    def _own_headings(self) -> dict[int, list[str]]:
        """The header texts of each data column but the label column's, less a heading set over every column, which is
        the table's subject and not a column's, and less the note marks."""
        made = (self.header_rows, len(self.caption_rows), self.title)
        if getattr(self, "_own_made", None) != made:
            self._own, self._own_made = self._join_own_headings(), made
        return self._own

    def _join_own_headings(self) -> dict[int, list[str]]:
        labels = self.column_labels
        width = len(labels)
        parts: list[list[str]] = [[] for _ in range(width)]
        shifts = self._header_row_shifts()
        for r, row in enumerate(self.matrix[: self.header_rows]):
            if r in self.caption_rows:
                continue
            shift = shifts.get(r, 0)
            for c in range(1 + shift, width):
                text = row[c - shift]["text"]
                if text and text != self.title and text not in parts[c]:
                    parts[c].append(text)
        data = [c for c in range(1, width) if parts[c] and labels[c] != labels[0]]
        shared = set.intersection(*(set(parts[c]) for c in data)) if len(data) > 1 else set()
        return {c: [_SET_APART_MARK_RE.sub("", _strip_footnote_marks(text)) for text in parts[c] if text not in shared] for c in data}

    def _percent_change_cells(self) -> tuple[dict[int, frozenset[int]], dict[int, dict[int, str]]]:
        """
        The cells of each row whose bare figures are changes signed on the column's first figure only: those that are
        percentages, and those withheld, by the flag that says why: changes in points of a rate, and changes that may
        as well be amounts (_changes_between_figures). UnitedHealth heads
        "$ 43,419 | 14 %" for premiums "Change 2025 vs. 2024", then prints "3,154 | 6" for products and "(8,048) |
        (104)" for Optum Health's earnings, and "(in millions, except percentages)" made each 6 and (104) millions.

        The column's own heading names a change (CHANGE_HEADING_RE), and its first figure carries a "%" and none of
        its figures a currency symbol (_signed_on_first_figure), or the first figure to carry a "%" lies further
        down, with no currency symbol above it (_signed_further_down). Where the heading is over two figures in a row,
        the change in dollars and the change in percent, only the right one is read. Johnson & Johnson's "Operations
        Change", which is no change between the figures beside it, is read where it and "Currency Change" add up to
        the row's change (_parts_of_a_change).

        A table of stacked blocks is read block by block, each under its own labels and judged on its own rows (the
        top block on the table's own headings): Capital One sets "December 31, 2025 | December 31, 2024 | Change" under
        its yearly figures, and its period-end changes sit under the yearly table's 2023 amounts, signed "$".
        """
        made = (self.header_rows, len(self.caption_rows))
        if getattr(self, "_changes_made", None) == made:
            return self._changes
        percents: dict[int, set[int]] = {}
        withheld: dict[int, dict[int, str]] = {}
        own = self._own_headings()
        blocks = self._local_header_blocks()
        starts = sorted(blocks)
        ends = [self._heading_starts[r] for r in starts] + [len(self.body_rows)]
        stacked = [(self.column_labels, {c for c in own if any(CHANGE_HEADING_RE.search(text) for text in own[c])},
                    range(0, ends[0]))]
        for start, end in zip(starts, ends[1:]):
            labels = blocks[start]
            data = [c for c in range(1, len(labels)) if labels[c] and labels[c] != labels[0]]
            named = {c for c in data if CHANGE_HEADING_RE.search(labels[c])}
            # A change named over every column is the block's subject, as Citigroup's "One-percentage-point decrease".
            stacked.append((labels, named if len(named) < len(data) else set(), range(start, end)))
        for labels, changed, rows in stacked:
            if not changed:
                continue
            rows = [r for r in rows if r not in self.local_header_rows]
            width = len(labels)
            signed: list[range] = []
            further_down: set[int] = set()
            start = 1
            while start < width:
                end = start
                while end + 1 < width and labels[end + 1] == labels[start]:
                    end += 1
                if start in changed:
                    column = self._percent_part(range(start, end + 1), rows)
                    if column and self._signed_on_first_figure(column, rows):
                        signed.append(column)
                    elif column and self._signed_further_down(column, rows):
                        signed.append(column)
                        further_down.add(column[0])
                start = end + 1
            # Only the changes themselves are left out of the figures they are worked from. Capital One sets its
            # "Change" heading over its 2024 figures, which are still the ones its "2025 vs. 2024" is worked from.
            others = {c for column in signed for c in column}
            for column in signed:
                for r, c, kind in self._changes_between_figures(column, others, rows, column[0] in further_down):
                    if kind == "percent":
                        percents.setdefault(r, set()).add(c)
                    else:
                        withheld.setdefault(r, {})[c] = kind
            self._parts_of_a_change(signed, percents, rows)
        self._changes = ({r: frozenset(columns) for r, columns in percents.items()},
                         withheld)
        self._changes_made = made
        return self._changes

    def _signed_further_down(self, column: range, rows: list[int]) -> bool:
        """
        Whether the first figure in these grid columns and body rows to carry a "%" signs the column, as
        _signed_on_first_figure asks of the rows from it on, and no figure above it carries a currency symbol. Capital
        One prints the change in its average auto loans bare, "80,009 | 74,692 | 7", and first signs the column on its
        average deposits, "25%". For columns of changes only, whose bare figures are each checked against the figures
        beside them.
        """
        for i, r in enumerate(rows):
            row = self.body_rows[r]
            for c in column:
                if not row[c]["origin"] or not row[c]["text"]:
                    continue
                parsed, last = self._figure_at(row, c)
                after = self._next_text(row, last)
                if parsed["value_type"] == "percent" or (parsed["value_type"] == "number" and after == "%"):
                    above = [self.body_rows[e][k]["text"] for e in rows[:i] for k in column
                             if self.body_rows[e][k]["origin"] and self.body_rows[e][k]["text"]]
                    return i > 0 and self._signed_on_first_figure(column, rows[i:]) and not any(
                        CURRENCY_SYMBOL_RE.fullmatch(text.strip())
                        or clean_cell(text, "", self.number_locale)["currency_symbol"] for text in above)
        return False

    def _parts_of_a_change(self, signed: list[range], out: dict[int, set[int]], rows: list[int]) -> None:
        """
        Add to `out` the figures of two signed change columns that add up to their row's change in percent, in these
        body rows. Johnson & Johnson splits its "Total Change" into "Operations Change" and "Currency Change", "18.8 |
        17.0 | 1.8" for DARZALEX, and neither part is a change between the figures beside it, so each was millions.
        Where a row has exactly three such figures and one is already its change in percent, the other two are
        percentages where they add up to it, to the places they are printed.
        """
        for r in rows:
            row = self.body_rows[r]
            figures = []
            for column in signed:
                cells = [c for c in column if row[c]["origin"] and row[c]["text"]]
                parsed = [(c, self._figure_at(row, c)[0]) for c in cells]
                parsed = [(c, p) for c, p in parsed if p["value_type"] in ("number", "percent")]
                if len(parsed) == 1:
                    figures.append(parsed[0])
            if len(figures) != 3:
                continue
            known = [i for i, (c, p) in enumerate(figures) if p["value_type"] == "percent" or c in out.get(r, ())]
            if len(known) != 1:
                continue
            total = figures[known[0]][1]
            parts = [figures[i] for i in range(3) if i != known[0]]
            if any(p["value_type"] != "number" for _, p in parts):
                continue
            slack = sum(Decimal(5).scaleb(p["display_value"].as_tuple().exponent - 1)
                        for p in (total, *(p for _, p in parts)))
            if abs(sum(p["display_value"] for _, p in parts) - total["display_value"]) <= slack:
                out.setdefault(r, set()).update(c for c, _ in parts)

    def _percent_part(self, column: range, rows: list[int]) -> range | None:
        """The grid columns of the right-hand figure where one of these body rows has two under one heading, or all of
        them where none has; None where a row has more than two, or the left figure of a row lies among the right
        ones."""
        found = [[c for c in column if row[c]["origin"] and row[c]["text"]
                  and self._figure_at(row, c)[0]["value_type"] in ("number", "percent")]
                 for row in (self.body_rows[r] for r in rows)]
        pairs = [figures for figures in found if len(figures) == 2]
        if any(len(figures) > 2 for figures in found):
            return None
        if not pairs:
            return column
        split = min(right for _, right in pairs)
        if any(left >= split for left, _ in pairs):
            return None
        return range(split, column[-1] + 1)

    def _changes_between_figures(self, column: range, changes: set[int], rows: list[int],
                                 signed_further_down: bool = False) -> list[tuple[int, int, str]]:
        """
        The cells of these grid columns and body rows whose bare figure is a change between two figures side by side
        earlier in the row, outside the columns of changes, either way round, as (row, column, what it is: "percent",
        or the flag it is withheld under, "change_in_points" or "change_amount_or_percent"). Each figure stands for any value that rounds to it, so a change worked from the filer's unrounded
        amounts still agrees.

        A figure may be the percentage change, or the difference itself (_difference_scales). What the row's own
        figures are tells which:
          - a rate, by its label (RATE_ROW_RE, CHANGE_IN_POINTS_ROW_RE) or a "%" on one of its figures: a difference is
            a change in points. Capital One's "Net interest margin | 7.84 | 6.88 | 96" is 96 basis points, and its
            "Common dividend payout ratio | 64.52% | 20.67% | 44" is 44 points, not a rise of 212%. One that is only the
            percentage change is read as that where the label names no rate.
          - an amount: the difference of two amounts is an amount, and a column signed with a "%" and no currency
            holds none, so the figure is a percentage. Northern Trust's treasury management fees, "69.0 | 67.4 | 2",
            rose 2.4%, and differ by 1.6 millions. Not where the figure is their difference in hundredths, which is
            how a change in basis points of rates printed without a sign reads: "Loans past due | 0.35 | 0.99 | (64)"
            is a fall of 64.6% and of 64 basis points, and is taken to be in points. A difference in hundredths of
            figures printed to one place is weak, and gives way to a percentage that another pair agrees with:
            Northern Trust's "Banking Service Fees | 50.9 | 55.0 | 54.9 | (7)" fell 7.5%, and 55.0 against 54.9 is
            anything from 0 to 20 hundredths. With nothing to outweigh it, Capital One's "Tier 1 capital | 15.3 |
            14.8 | 14.2 | 50" is still 50 basis points.

        In a column signed only further down (_signed_further_down), whose first figures carry no sign, an amount's
        change that is also their plain difference is withheld: "Royalties | 106 | 100 | 6" is 6% and $6 million
        alike, and nothing above it says which.
        """
        found: list[tuple[int, int, str]] = []
        for r in rows:
            row = self.body_rows[r]
            label = _strip_footnote_marks(row[0]["text"] if row else "")
            named = bool(RATE_ROW_RE.search(label) or CHANGE_IN_POINTS_ROW_RE.search(label))
            cells = [(c, self._figure_at(row, c)[0]) for c in column if row[c]["origin"] and row[c]["text"]]
            cells = [(c, parsed) for c, parsed in cells if parsed["value_type"] == "number"]
            if len(cells) != 1:
                continue
            c, parsed = cells[0]
            earlier = [self._figure_at(row, e) for e in range(1, column[0])
                       if e not in changes and row[e]["origin"] and row[e]["text"]]
            gone = self._fell_to_nothing([figure for figure, _ in earlier], parsed)
            earlier = [(last, figure) for figure, last in earlier if figure["value_type"] in ("number", "percent")]
            rate = named or any(figure["value_type"] == "percent" or self._next_text(row, last) == "%" for last, figure in earlier)
            figures = [figure["display_value"] for _, figure in earlier]
            printed = _rounding_interval(parsed["display_value"])
            agrees = False
            scales: set[int] = set()
            firm_hundredths = False
            for one, other in zip(figures, figures[1:]):
                pair_agrees = False
                pair_scales: set[int] = set()
                for newer, older in ((one, other), (other, one)):
                    # A cost printed below nought changes by its size: UnitedHealth's provision for income taxes,
                    # "(4,829)" to "(1,890)", is a fall of 61%.
                    pair_agrees = pair_agrees or _overlaps(_change_interval(newer, older), printed) or (
                        newer < 0 and older < 0 and _overlaps(_change_interval(-newer, -older), printed))
                    # Any pair, not only the one that agrees: in "2.43 | 2.40 | 2.46 | 3" the 3 is 3 basis points
                    # for 2025 against 2024, and 2.40 to 2.46 is a rise of 2.5%.
                    pair_scales |= _difference_scales(newer, older, parsed["display_value"])
                agrees = agrees or pair_agrees
                scales |= pair_scales
                # Figures to one place may each be 5 hundredths out, so their difference in hundredths spans 20.
                places = min(-one.as_tuple().exponent, -other.as_tuple().exponent)
                firm_hundredths = firm_hundredths or (100 in pair_scales and (pair_agrees or places >= 2))
            in_points = bool(scales) if rate else firm_hundredths or (100 in scales and not agrees)
            if in_points:
                found.append((r, c, "change_in_points"))
            elif agrees and not named:
                found.append((r, c, "change_amount_or_percent" if signed_further_down and 1 in scales else "percent"))
            elif gone and not agrees and not scales and not named and not signed_further_down:
                found.append((r, c, "percent"))
        return found

    @staticmethod
    def _fell_to_nothing(cells: list[dict[str, Any]], change: dict[str, Any]) -> bool:
        """
        Whether a change printed as 100 or (100), with no currency symbol, stands beside exactly one pair of cells side
        by side of which one is a dash and the other a figure other than nought: an amount that went to nothing, which
        no arithmetic on the figures can show. Northern Trust's "Visa Indemnification Benefit | – | (23.1) | (100)" went
        from (23.1) to none in 2012. The sign is the filer's. A dash beside a word, "N/M" or "N/A", is no such pair.
        """
        if change["currency_symbol"] or change["display_value"] is None or abs(change["display_value"]) != 100 \
                or change["display_value"].as_tuple().exponent != 0:
            return False
        # The closing cell of a figure set in two, "(23.1" | ")", and a sign in a cell of its own are part of a figure.
        cells = [cell for cell in cells if cell["raw_text"].strip() not in (")", ")%", "%)", "%")]
        marks = [cell for cell in cells if "dash_or_empty" in cell["flags"] or cell["value_type"] in ("number", "percent")]
        if len(marks) != len(cells):
            return False
        pairs = [(one, other) for one, other in zip(marks, marks[1:])
                 if ("dash_or_empty" in one["flags"]) != ("dash_or_empty" in other["flags"])]
        return len(pairs) == 1 and all(cell["display_value"] != 0 for cell in pairs[0] if "dash_or_empty" not in cell["flags"])

    def _beyond_caption(self) -> set[int]:
        """
        The columns outside the header cells the caption was read from (caption_columns) that show they are in another
        unit, which the caption does not reach. Southern Company sets "(in millions)" under its capital expenditures
        only: beside them "Program Duration (years)" made 18 years 18,000,000, and "Last Year of Program" made 2029
        2,029,000,000, as its "Maturity" did 2077. MetLife sets "(Dollars in millions)" under every column but "NAIC
        Designation", whose 1 to 6 were millions of dollars. Southern's pension tables set it under the levels of fair
        value, and its target and actual allocations beside them, "41%" on the first row and "30" below, were millions
        wherever the tag was not read. A caption's cell is often drawn short of the columns it is
        for, so a column outside it with no such sign still takes it: Southern's "Total" beside "(in millions)" over its
        levels of fair value, and Travelers' IBNR reserves beside "(dollars in millions)" over its first years, are
        millions. A column with a figure whose tag agrees with the caption is never one.
        """
        made = (self.header_rows, len(self.caption_rows))
        if getattr(self, "_beyond_made", None) == made:
            return self._beyond
        beyond: set[int] = set()
        covered = self.caption_columns
        if covered and len(self.scales) == 1:
            power = len(str(self.scales[0][1])) - 1
            labels = self.column_labels
            width = len(labels)
            start = 1
            while start < width:
                end = start
                while end + 1 < width and labels[end + 1] == labels[start]:
                    end += 1
                column = range(start, end + 1)
                if labels[start] != labels[0] and not covered.intersection(column) and self._in_another_unit(column, power):
                    beyond.update(column)
                start = end + 1
        self._beyond, self._beyond_made = beyond, made
        return beyond

    def _in_another_unit(self, column: range, power: int) -> bool:
        """Whether these grid columns, which share a label, show their figures are not in the caption's power of ten: a
        heading of their own names a unit, every figure is a year, the figures count 1, 2, 3 down the rows as a rating's
        grades do, or the first figure is signed "%"."""
        figures = [cell for row in self.body_rows for cell in (row[c] for c in column)
                   if cell["origin"] and cell["text"] and clean_cell(cell["text"], "", self.number_locale)["value_type"] == "number"]
        if not figures:
            return False
        tags = [_tag_power(cell) for cell in figures if _tag_power(cell) is not None]
        if power in tags:
            return False
        texts = [cell["text"].strip() for cell in figures]
        headings = {(row[c]["text"] or "").strip() for row in self.matrix[: self.header_rows] for c in column}
        return (any(UNIT_CELL_RE.match(text) for text in headings)
                or all(YEAR_FIGURE_RE.fullmatch(text) for text in texts)
                or (len(texts) >= 3 and texts == [str(n) for n in range(1, len(texts) + 1)])
                or self._signed_on_first_figure(column))

    def _signed_on_first_figure(self, column: range, rows: list[int] | None = None) -> bool:
        """Whether the first figure in these grid columns, which share a label, carries a "%", none of the figures
        carries a currency symbol, in the cell or in a cell of its own, and no row has two figures in them: in these
        body rows, or in all of them."""
        first: bool | None = None
        places: int | None = None
        for row in self.body_rows if rows is None else (self.body_rows[r] for r in rows):
            figures = 0
            for c in column:
                cell = row[c]
                if not cell["origin"] or not cell["text"]:
                    continue
                if CURRENCY_SYMBOL_RE.fullmatch(cell["text"].strip()):
                    return False
                parsed, last = self._figure_at(row, c)
                after = self._next_text(row, last)
                # Northern Trust's first yield in a column is "— | %": the dash carries the column's sign.
                signed_dash = "dash_or_empty" in parsed["flags"] and after == "%"
                if parsed["value_type"] not in ("number", "percent") and not signed_dash:
                    continue
                figures += 1
                # Simon prints a note mark after the rate, "3.80 | % | (44)": a second figure under the heading.
                if parsed["currency_symbol"] or self._carrier(row, c) or figures > 1:
                    return False
                exponent = parsed["display_value"].as_tuple().exponent if parsed["display_value"] is not None else None
                if first is None:
                    # A "$" on a figure before the column says the row is amounts and the sign is the column's: Wells
                    # Fargo's "Statutory federal income tax expense and rate | $ | 4,978 | 21.0 | %" under "Amount" and "Rate".
                    # Every figure below must then be printed as that one is: Realty Income's "Interest rate swaps | $ |
                    # 2,105.0 | 3.47%" heads note marks, "(5)" and "(6)", under "Weighted Average Strike Rate".
                    named = bool(RATE_ROW_RE.search(_strip_footnote_marks(row[0]["text"])))
                    priced = named and any(row[k]["origin"] and row[k]["text"] and CURRENCY_SYMBOL_RE.search(row[k]["text"]) for k in range(1, column[0]))
                    first = (parsed["value_type"] == "percent" or after == "%") and (priced or not named)
                    places = exponent if priced else None
                elif places is not None and exponent is not None and exponent != places:
                    return False
        return bool(first)

    def _within_a_hundred(self, column: range) -> bool:
        """Whether every figure in these grid columns, which share a label, lies from 0 to 100, as a share of a whole
        does."""
        for row in self.body_rows:
            for c in column:
                cell = row[c]
                if not cell["origin"] or not cell["text"]:
                    continue
                parsed = clean_cell(cell["text"], "", self.number_locale)
                if parsed["value_type"] in ("number", "percent") and not 0 <= parsed["display_value"] <= 100:
                    return False
        return True

    def _adds_up_to_a_hundred(self, column: range) -> bool:
        """
        Whether these grid columns, which share a label, share out a whole: their first figure carries a "%", and so
        does a total of exactly 100 in a row labelled "Total" or not labelled at all (WHOLE_TOTAL_LABEL_RE), and the
        figures above each such total, back to the one before, add up to exactly 100. A dash counts as nought, and a
        figure below nought counts against the others: Coca-Cola's Corporate takes "(13.2)" of its operating income.
        The first figure after a total carries a "%" of its own, and figures after the last total must each lie from 0
        to 100, as Citigroup's clusters of International, "16 | %" for Europe and "7" for LATAM, do. The "%" must be in
        the cell or in a cell of its own within the column or just after it, never further along the row. Shares
        rounded to a total of 99 or 101 are not read.

        A line can be followed by its own parts, which then count once: Citigroup's corporate credit by industry gives
        "Real estate | 11" and beneath it "Commercial | 8" and "Residential | 3", and its lines add up to 111. Where the
        lines come to more than 100, some of those followed by two or more lines that add up to them exactly must
        account for the excess exactly (_parts_account_for).
        """
        first, closed, block, after_last, values = True, 0, Decimal(0), True, []
        for row in self.body_rows:
            figures = [(c, clean_cell(row[c]["text"], "", self.number_locale)) for c in column
                       if row[c]["origin"] and row[c]["text"]]
            figures = [(c, parsed) for c, parsed in figures if parsed["value_type"] in ("number", "percent")]
            if len(figures) != 1:
                continue
            c, parsed = figures[0]
            value = parsed["display_value"]
            signed = parsed["value_type"] == "percent" or self._percent_beside(row, c, column)
            if first and not signed:
                return False
            first = False
            if value == 100 and signed and WHOLE_TOTAL_LABEL_RE.fullmatch(_strip_footnote_marks(row[0]["text"]).strip()):
                if block != 100 and not self._parts_account_for(values, block - 100):
                    return False
                first, closed, block, after_last, values = True, closed + 1, Decimal(0), True, []
                continue
            block += value
            values.append(value)
            after_last = after_last and 0 <= value <= 100
        return closed > 0 and after_last

    @staticmethod
    def _parts_account_for(values: list[Decimal], excess: Decimal) -> bool:
        """Whether some lines above nought, each followed by two or more lines that add up to it exactly, and none
        overlapping another, come to exactly `excess`. A chance match can stand beside the real one: Citigroup's
        "Asset managers and funds | 3" is followed by "2" and "1", so the lines are tried in sets, not all at once."""
        candidates = [(i, k) for i in range(len(values)) if values[i] > 0
                      for k in range(i + 3, len(values) + 1) if sum(values[i + 1:k]) == values[i]]
        def search(start: int, after: int, left: Decimal) -> bool:
            if left == 0:
                return True
            return any(search(n + 1, k, left - values[i]) for n, (i, k) in enumerate(candidates[start:], start)
                       if i >= after and values[i] <= left)
        return excess > 0 and len(candidates) <= 12 and search(0, 0, excess)

    @staticmethod
    def _percent_beside(row: list[dict[str, Any]], c: int, column: range) -> bool:
        """Whether the next cell printed after grid column c is a "%" of its own, within the column or just after it."""
        later = next((i for i in range(c + 1, len(row)) if row[i]["origin"] and row[i]["text"].strip()), None)
        return later is not None and later <= column[-1] + 1 and row[later]["text"].strip() == "%"

    def _cell_currency(self, parsed: dict[str, Any], cls: dict[str, Any]) -> tuple[str, str]:
        """
        The currency of a cell: its symbol, and where its unit was learned
        from. The cell's own column outranks the table as a whole. The unit
        and the flags that say how it was found are written into `parsed`.
        """
        symbol, share_cell = cls["symbol"], cls["share_cell"]
        # years, times, an input or points: not money
        own_unit = (cls["years_col"] or cls["ratio_row"] or cls["input_cell"]
                    or any(flag in parsed["flags"] for flag in POINTS_FLAGS))
        currency_source = ""
        # A currency stated in the cell's own column label ("(in NT$
        # millions)", an "NT$" / "US$" header cell) is resolved per
        # column and outranks anything said about the table as a
        # whole; a table whose columns name two currencies resolves
        # each on its own and never takes one currency for both
        # (v2.20, D26). Only the prefixed, unambiguous symbols do
        # this; a bare "$" in a column label still decides nothing.
        col_symbol = cls["column"].prefixed_symbol
        if (parsed["value_type"] == "number" and not share_cell and not own_unit
                and col_symbol and not parsed["unit"]
                and (not symbol or symbol == "$" or symbol == col_symbol)):
            symbol = col_symbol
            parsed["unit"] = PREFIXED_SYMBOL_CURRENCY[col_symbol]
            currency_source = "column_label"
            parsed["flags"].append("currency_from_column_label")
        # A currency the cell's own column label names by code or by
        # word, "Year ended March 31, 2025 RMB (in millions)", outranks
        # table-wide evidence (v2.22, D41): Alibaba's 1,619 RMB-column
        # cells carried no unit, 565 of them a US$ symbol inherited
        # from the table title. D26 generalised from the prefixed
        # symbols to the vocabulary the table-level path already had.
        # Exactly one named currency; share counts are untouched.
        col_named = set(cls["column"].named) if parsed["value_type"] == "number" and not share_cell and not own_unit else set()
        # Bound: when the table's own caption states a money unit by
        # symbol ("in € m.") that the column's currency word does not
        # match, the column names a denomination, not the unit:
        # Deutsche Bank's funding breakdown "in EUR / in USD / in GBP"
        # under "in € m." is euros throughout (row 4, found by the
        # candidate diagnostic), and the table-wide unit stands.
        table_money_symbol = self.scales[0][0] if self.scales and self.scales[0][0] not in ("value", "shares", "units") else ""
        if (len(col_named) == 1 and not parsed["unit"] and self.table_currency != next(iter(col_named))
                and not (table_money_symbol and not symbol_compatible(table_money_symbol, next(iter(col_named))))):
            # where the table-wide path already resolves the same
            # currency, it keeps its provenance (rows 1-15 unchanged)
            named = next(iter(col_named))
            if not symbol or symbol_compatible(symbol, named):
                parsed["unit"] = named
                currency_source = "column_label"
                parsed["flags"].append("currency_from_column_label")
        if parsed["value_type"] == "number" and not share_cell and not own_unit:
            if not symbol and self.currency_symbol and (not parsed["unit"] or symbol_compatible(self.currency_symbol, parsed["unit"])):
                symbol = self.currency_symbol
                parsed["flags"].append("symbol_from_table_title")
            if not parsed["unit"] and self.table_currency:
                parsed["unit"] = self.table_currency
                currency_source = self.currency_source
                parsed["flags"].append("unit_from_table_title")
            elif not parsed["unit"] and symbol:
                # Magnitude is known, currency is not. Saying so beats
                # guessing USD and beats dropping the symbol.
                parsed["flags"].append("currency_unresolved")
        return symbol, currency_source

    def _cell_scale(self, parsed: dict[str, Any], meaning: dict[str, Any], cls: dict[str, Any]) -> tuple[Any, str, Any]:
        """
        A cell's value with the table's scale applied, or the reason it was
        not: (normalised value, normalization_status, the scale used for a
        share count). The flags that say why are written into `parsed`.
        """
        scales = cls["scales"]
        scale = scales[0][1] if len(scales) == 1 else None
        # Several table-wide scales, or a scale in a label that names one
        # column or row: nothing is multiplied, because which cells it reaches
        # is not known. Only a cell set under a column's own name says that.
        ambiguous = len(scales) > 1 or bool(self.column_scoped_scales)
        years_col, per_share_col, share_cell = cls["years_col"], cls["per_share_col"], cls["share_cell"]
        share_scale_local, row_share_scale = meaning["share_scale_local"], meaning["row_share_scale"]

        value = parsed["display_value"]
        normalized: Any = ""
        scale_used: Any = ""
        if value is None:
            status = "not_applicable"
        elif parsed["value_type"] == "period":
            normalized, status = value, "not_applicable"
        elif parsed["value_type"] == "percent":
            normalized, status = value / Decimal(100), "not_applicable"
        elif meaning["ambiguous_section"]:
            # The displayed figure is reported; the normalised one is
            # withheld because applying or withholding the scale would
            # be a coin flip. An agent sees the layout it does not
            # understand instead of a confident wrong number.
            status = "ambiguous_section_unit"
            parsed["flags"].append("section_child_unrecognized")
        elif years_col or cls["ratio_row"]:
            normalized, status = value, "not_applicable"
        elif meaning["per_share"] or per_share_col:
            normalized, status = value, "not_applicable"
            if meaning["from_section"]:
                parsed["flags"].append("per_share_from_section")
            if meaning["from_block"]:
                parsed["flags"].append("per_share_from_block")
            if cls["per_share_cell"]:
                parsed["flags"].append("per_share_from_cents")
            elif per_share_col:
                parsed["flags"].append("per_share_from_column")
        elif cls["input_cell"]:
            # Its unit is the input's, which a row names in words if at all: a price, a rate, a spread, a multiple.
            # Wells Fargo prints "2.1 - 6.4 %" with the sign at the high end only, and tags the low end 0.021.
            status = "scale_unresolved"
            parsed["flags"].append("valuation_input")
        elif any(flag in parsed["flags"] for flag in POINTS_FLAGS):
            # Points of a rate are in no unit the table states: Citigroup's 7 basis points of net interest margin
            # were $7 million under "In millions of dollars".
            status = "scale_unresolved"
        elif share_cell:
            parsed["unit"] = "shares"
            parsed["flags"].append("share_count")
            # Several declared scales still fail closed (v2.10 D2
            # policy): a shares scale beside a money scale is not
            # attributed row by row here.
            # The scale's subject names its unit class: "$ in
            # thousands" and "in € m." scale money, not share counts;
            # a generic "(In millions)" scales everything it does not
            # except. "except for shares" excepts them explicitly.
            money_scale = bool(scales) and scales[0][0] not in ("value", "shares", "units")
            # Money scales set under other columns' names say of shares what a money caption does: Chevron's
            # "(Billions of dollars)" under the dollar value of its buyback leaves the shares bought as printed.
            money_columns = (not scales and bool(self.column_scales)
                             and all(subject not in ("value", "shares", "units") for own in self.column_scales.values() for subject, _ in own))
            if share_scale_local or row_share_scale:
                local = share_scale_local or row_share_scale
                normalized, status, scale_used = _tidy(value * Decimal(local)), "applied", local
                parsed["flags"].append("shares_scale_from_local_heading" if share_scale_local else "shares_scale_from_row_label")
            elif ambiguous:
                status = "ambiguous"
            elif cls["shares_table"] and scale:
                normalized, status, scale_used = _tidy(value * Decimal(scale)), "applied", scale
            elif "shares" in self.scale_exceptions or (scale and money_scale) or money_columns:
                normalized, status, scale_used = value, "applied", 1
                parsed["flags"].append("shares_excepted_from_scale" if "shares" in self.scale_exceptions
                                       else "monetary_scale_not_applied_to_shares")
            elif scale:
                normalized, status, scale_used = _tidy(value * Decimal(scale)), "applied", scale
            else:
                status = "scale_unresolved"
        elif ambiguous:
            status = "ambiguous"
        elif cls["count_cell"] and scale and scales[0][0] not in ("value", "shares", "units"):
            # A count under "($ in millions)": the caption scales money, as it does not scale shares. Travelers' 21,090
            # reported claims were 21,090,000,000. A generic "(In millions)" still reaches it.
            normalized, status, scale_used = value, "applied", 1
            parsed["flags"].append("monetary_scale_not_applied_to_count")
        elif scale and self._excepted_count(meaning, cls):
            # The caption names the count its scale leaves out: MetLife's 57,601 "Asbestos personal injury claims at
            # year end", under "(In millions, except number of claims)", were 57,601,000,000.
            normalized, status, scale_used = value, "applied", 1
            parsed["flags"].append("count_excepted_from_scale")
        elif cls["ratio_unknown"]:
            # A ratio by its section, in a unit nothing in the section gives (_ratio_section_cells): withheld as a ratio,
            # neither money nor a guessed percentage.
            status = "scale_unresolved"
            parsed["unit"] = "ratio"
            parsed["flags"].append("ratio_unit_unresolved")
        elif ROW_SCALE_RE.search(meaning["row_label"]):
            # The row states its own scale, which is the one it is in whatever the table's is. This is reached only
            # where the table's own scale is certain or there is none. A label such as "Risk-weighted assets (in
            # billions)" otherwise leaves the whole table uncertain, as it did, and that is kept: letting the table's
            # scale through for the other rows gave Bank of America's capital ratios, printed with no sign, as
            # millions of dollars. With no scale at all the row's is the only one: ExxonMobil's "Net income (loss)
            # attributable to ExxonMobil (millions of dollars)" in its note on earnings per share.
            own = SCALE_WORDS[ROW_SCALE_RE.search(meaning["row_label"]).group(1).lower()]
            normalized, status = _tidy(value * Decimal(own)), "applied"
            if own != scale:
                parsed["flags"].append("scale_from_row_label")
                meaning["row_scale"] = own
        elif scale and (meaning.get("ratio_by_heading") or any(pattern.search(_strip_footnote_marks(meaning["row_label"]))
                                                               for pattern in self.excepted_rows)):
            # The caption says its scale does not reach this row, by its label or its heading (_ratio_rows_by_heading),
            # and does not say what the row is in. Nothing is multiplied: a ratio as that many millions of dollars is
            # worse than a ratio with no value.
            status = "scale_unresolved"
            parsed["flags"].append("excepted_from_scale")
            # A row under a heading of ratios is a ratio whose unit is not given. A label that only contains the word is not
            # enough: MetLife's "Add: Incremental debt to be at or below target leverage ratios | 437" is $437 million.
            if meaning.get("ratio_by_heading") == "ratio":
                parsed["unit"] = "ratio"
                parsed["flags"].append("ratio_unit_unresolved")
        elif scale and cls["beyond_caption"]:
            # The caption is set over other columns, and this one shows it is in another unit (_beyond_caption) without
            # always saying which.
            status = "scale_unresolved"
            parsed["flags"].append("beyond_caption")
        elif scale:
            normalized, status = _tidy(value * Decimal(scale)), "applied"
        else:
            # No scale established anywhere. v2.10 called this
            # "no_scale, display is absolute", which is an assertion
            # about the filing that nothing supported (v2.11, D3).
            status = "scale_unresolved"
        return normalized, status, scale_used

    def numeric_cell_count(self) -> int:
        """
        Numeric-looking evidence for table selection. A note reference that
        parsed as a number before D35 made it text still counts here, so a
        table that is only a listing of note references (Peoples Bancorp's
        contractual-obligations index) is kept and exported as references
        rather than dropped (review of the first v2.21 candidate).
        """
        n = 0
        for f in self.cell_facts():
            if f["value_type"] in ("number", "percent"):
                n += 1
            elif "note_reference" in f["flags"] and clean_cell(f["raw_text"])["value_type"] in ("number", "percent"):
                n += 1
        return n

    def _warn(self, code: str, **params: Any) -> None:
        """v2.32, Stage 1b: the only way a table warning is emitted. The prose
        comes from the registry and is byte-identical to the frozen literal;
        the code is kept in the parallel list."""
        self.warnings.append(_wr.render(code, **params))
        self.warning_codes.append(code)

    def _section_warnings(self) -> tuple[list[str], list[str]]:
        # Raw labels; the registry owns the sort and dedupe of the rendering.
        labels = [
            f["row_label"] for f in self.cell_facts()
            if f["normalization_status"] == "ambiguous_section_unit"
        ]
        if not labels:
            return [], []
        return ([_wr.render("TABLE_SECTION_ROW_UNRECOGNISED", labels=labels)],
                ["TABLE_SECTION_ROW_UNRECOGNISED"])

    def all_warning_codes(self) -> list[str]:
        """Codes parallel to the parse_warnings string, section warning last."""
        return self.warning_codes + self._section_warnings()[1]

    def manifest_entry(self) -> dict[str, Any]:
        header, rows = self.display_grid()
        return {
            "table_id": self.table_id,
            "title": self.title or self.preceding_text[-120:],
            "row_count": len(rows),
            "column_count": len(header),
            "header_rows": self.header_rows,
            "scale_notes": "; ".join(
                [f"{s}:{v}" for s, v in self.scales]
                + [f"column:{s}:{v}" for s, v in self.column_scoped_scales]),
            "scale_source": self.scale_source,
            "table_currency": self.table_currency,
            "currency_symbol": self.currency_symbol,
            "currency_source": self.currency_source,
            "number_locale": self.number_locale,
            "locale_source": self.locale_source,
            "numeric_cells": self.numeric_cell_count(),
            # Counted here so an unfamiliar layout is visible in the manifest,
            # not only in a flag on a row somebody may never read.
            "ambiguous_section_cells": sum(
                1 for f in self.cell_facts()
                if f["normalization_status"] == "ambiguous_section_unit"
            ),
            "parse_warnings": ";".join(self.warnings + self._section_warnings()[0]),
            "source_document": self.source.get("source_document", ""),
            "source_url": self.source.get("source_url", ""),
            "source_sha256": self.source.get("source_sha256", ""),
            "extraction_route": self.source.get("extraction_route", "html_table"),
        }


def extract_tables(html: str, source: dict[str, Any] | None = None,
                   min_numeric_cells: int = 3) -> list[Table]:
    """Parse every table in a document, dropping layout tables."""
    reader = _TableReader()
    reader.feed(html)
    reader.close()
    units = unit_definitions(html) if "nonfraction" in html.lower() else {}

    tables: list[Table] = []
    for i, found in enumerate(reader.tables):
        for row in found["rows"]:
            for cell in row:
                if cell.get("ix"):
                    cell["ix"]["kind"], cell["ix"]["currency"] = units.get(cell["ix"]["unit"], ("", ""))
        matrix = build_matrix(found["rows"])
        if not matrix or len(matrix[0]) < 2:
            continue
        table = Table(f"table_{i:03d}", matrix, source, found.get("preceding_text", ""))
        if table.numeric_cell_count() >= min_numeric_cells:
            tables.append(table)
    return tables
