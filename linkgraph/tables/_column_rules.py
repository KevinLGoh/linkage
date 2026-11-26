"""What a column's label says about its cells, and which rows a caption excepts from its scale."""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass
from typing import Any

from ._units import PREFIXED_SYMBOL_RE, named_currencies
from ._cell_text import _strip_footnote_marks
from ._row_labels import _reads_as_caption, is_per_share_label, without_exception_fragments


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
