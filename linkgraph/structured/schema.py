"""The items of each form, as data: what the validator holds a filing's sections against.

The item tables are those the project's own section rules used, carried over from them. Nothing here finds an item. A
date is given only where the project already relied on it; an item with no date here is taken to belong to its form at
every date, so its absence from an early filing raises no finding of a section "not in the form", and it is never listed
as expected.
"""

from __future__ import annotations

from datetime import date

PARTS_10K = {"I": ("1", "1A", "1B", "1C", "2", "3", "4"), "II": ("5", "6", "7", "7A", "8", "9", "9A", "9B", "9C"),
             "III": ("10", "11", "12", "13", "14"), "IV": ("15", "16")}
PARTS_10Q = {"I": ("1", "2", "3", "4"), "II": ("1", "1A", "2", "3", "4", "5", "5A", "6")}
# An 8-K has no parts. Its items as Form 8-K lists them; there is no 6.07 to 6.09.
ITEMS_8K = ("1.01", "1.02", "1.03", "1.04", "1.05", "2.01", "2.02", "2.03", "2.04", "2.05", "2.06", "3.01", "3.02", "3.03",
            "4.01", "4.02", "5.01", "5.02", "5.03", "5.04", "5.05", "5.06", "5.07", "5.08", "6.01", "6.02", "6.03", "6.04",
            "6.05", "6.06", "6.10", "7.01", "8.01", "9.01")
ITEMS_8K_BEFORE_2004 = tuple(str(number) for number in range(1, 13))
# Form 8-K took its decimal numbering for filings from this date; before it, its items ran from 1 to 12. The old section
# rules read an 8-K by this date, and it is the one date the schema holds.
DECIMAL_8K_FROM = date(2004, 8, 23)

ANNUAL = frozenset({"10-K", "10-K/A", "10-K405"})
QUARTERLY = frozenset({"10-Q", "10-Q/A"})
CURRENT = frozenset({"8-K", "8-K/A"})

SIGNATURES = "signatures"
STRUCTURAL = frozenset({"front_matter", "exhibit_other", SIGNATURES})
# Sections a filing of the form is expected to hold with text of its own, whatever its date.
EXPECTED = {"annual": ("item_1", "item_7", "item_8"), "quarterly": ("part_i_item_1", "part_i_item_2")}
# Part III of a 10-K is usually given by reference to the proxy statement, so a short section there is no finding.
USUALLY_BY_REFERENCE = frozenset({"item_10", "item_11", "item_12", "item_13", "item_14"})

# What each item of a 10-K is about, in the words of the form's own captions, for a reader of meaning to compare with.
DESCRIPTIONS_10K = {
    "item_1": "Business: what the company does, its products and services, customers, competition and employees",
    "item_1a": "Risk factors: the risks that could harm the company's business, results or share price",
    "item_2": "Properties: the plants, offices and other physical properties the company owns or leases",
    "item_3": "Legal proceedings: lawsuits and other proceedings the company is party to",
    "item_7": "Management's discussion and analysis of financial condition and results of operations, liquidity and capital resources",
    "item_7a": "Quantitative and qualitative disclosures about market risk: interest rates, currencies and commodity prices",
    "item_8": "Financial statements and supplementary data: balance sheets, income statements, cash flows and their notes",
    "item_9a": "Controls and procedures: disclosure controls and internal control over financial reporting",
    "item_15": "Exhibits and financial statement schedules: the list of exhibits filed with the report",
}


def family(form: str) -> str | None:
    upper = form.upper()
    return "annual" if upper in ANNUAL else "quarterly" if upper in QUARTERLY else "current" if upper in CURRENT else None


def ordered_keys(form: str, filed: date | None = None) -> tuple[str, ...] | None:
    """The form's section keys in the form's own order, or None for a form the schema does not hold, or for an 8-K with
    no filing date, whose numbering cannot be told."""
    kind = family(form)
    if kind == "annual":
        return tuple(f"item_{item.lower()}" for items in PARTS_10K.values() for item in items)
    if kind == "quarterly":
        return tuple(f"part_{part.lower()}_item_{item.lower()}" for part, items in PARTS_10Q.items() for item in items)
    if kind == "current" and filed is not None:
        if filed < DECIMAL_8K_FROM:
            return tuple(f"item_{item}" for item in ITEMS_8K_BEFORE_2004)
        return tuple(f"item_{item.replace('.', '_')}" for item in ITEMS_8K)
    return None


def expected_keys(form: str) -> tuple[str, ...]:
    return EXPECTED.get(family(form) or "", ())
