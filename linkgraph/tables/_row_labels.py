"""What a row's label says about the row: sections, share counts, per-share amounts and rates."""

from __future__ import annotations

import functools
import re
from decimal import Decimal

from ._cell_text import _strip_footnote_marks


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
