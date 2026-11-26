"""Rules arm of the extraction benchmark: customer and supplier relationships from one passage's text, each with a quote.

Each candidate quotes the sentence it came from, so it passes the source check by construction. Patterns were written from
development filings only (ANNOTATION.md, Holdout). They find names, roles, a status and an exposure; whether a candidate is
right is measured against the labelled sheet, never assumed."""

from __future__ import annotations

import re
from dataclasses import dataclass

# A lower-case word counts only before a legal suffix, as in "SK hynix Inc.", or as the suffix itself, as in "ARRIS plc".
NAME = (r"[A-Z][A-Za-z0-9&.'-]*(?:\s+(?:[A-Z][A-Za-z0-9&.'-]*|[a-z][a-z0-9-]*(?=\s+(?:Inc|Corp|Corporation|Ltd|Limited|Co|Company)\b)"
        r"|(?:plc|llc|inc|ltd|corp|gmbh|ag|nv|bv)\.?(?![a-z])|of|and|&)){0,5}")
LIST = rf"{NAME}(?:\s*[;,]\s*(?:and\s+)?{NAME})*(?:,?\s+and\s+{NAME})?"
# What may stand between a list of names and its verb: a dash, an adverb, a relative pronoun.
BEFORE_VERB = (r"(?:\s*[\u2014\u2013]\s*|,?\s+)(?:(?:worldwide|together|collectively|individually|each|alone|in the aggregate)\s+)?"
               r"(?:(?:who|which|that)\s+)?")
SHARE_VERB = (r"(?:accounted|accounting|represented|representing|comprised|comprising|constituted)\s+(?:for\s+)?"
              r"(?:approximately\s+|about\s+|more than\s+|over\s+|greater than\s+)?(?:\d|ten\b)")
# An aside in parentheses can separate the names of a list; patterns also read the sentence without them.
ASIDE = re.compile(r"\s*\([^()]{0,300}\)")
CUSTOMER_PATTERNS = (
    # "Revenue from Data Center" names a product line, not a buyer, so only "to" counts.
    re.compile(rf"\b(?i:sales|revenues?|shipments) to ({NAME})"),
    # Not after "from": "our supply from Inotera accounted for 38%" describes a supplier.
    re.compile(rf"(?<!from )({LIST})(?:\s*\([^)]{{0,80}}\))?{BEFORE_VERB}{SHARE_VERB}"),
    # "Apple, through sales to multiple distributors, ..., in the aggregate accounted for 51%"; a lookahead, so a name inside
    # an earlier match is still tried.
    re.compile(rf"(?=({NAME}),\s+[^.;]{{20,250}}?,\s+(?:(?:in the aggregate|together|collectively)\s+)?{SHARE_VERB})"),
    # "Revenue generated through Avnet Inc. and Weikeng Industrial Co. Ltd, two of our distributors, accounted for 13%"
    re.compile(rf"\b(?i:revenues?|sales)\s+(?:generated\s+|made\s+)?through\s+({LIST})"),
    re.compile(rf"\b(?i:distributors?|customers?)\s+(?:is|was|are|were)\s+({LIST})"),
    # "Customers accounting for greater than 10% of total revenues in fiscal year 2019 included Micron Technology, Inc.; ..."
    re.compile(rf"\b(?i:customers?)\b[^.;]{{0,120}}?\b(?:included|includes|include|were|are):?\s+({LIST})"),
    # "our largest end customer (Apple)", "our largest end customer, Apple Inc. ("Apple"), through ..."
    re.compile(rf"\b(?:end\s+)?customers?\s+\(({NAME})\)"),
    re.compile(rf"\b(?:largest|major|significant|primary)\s+(?:end\s+)?customers?,\s+({NAME})(?:\s*\([^)]{{0,30}}\))?,"),
    # "revenues from Apple, Samsung and Xiaomi each comprised 10% or more": with "each", the names are buyers, not product lines.
    re.compile(rf"\b(?i:revenues?|sales)\s+from\s+({LIST}),?\s+each\s+(?:comprised|accounted|represented|constituted)"),
    re.compile(rf"\b(?:largest|major|significant|top)\s+(?:OEM\s+)?customers?,?\s+(?:including|such as)\s+({LIST})"),
)
SUPPLIER_PATTERNS = (
    re.compile(rf"\b(?:rely|relies|depend|depends)\s+(?:primarily\s+|heavily\s+|substantially\s+|solely\s+|exclusively\s+)?"
               rf"(?:on|upon)\s+({NAME})"),
    re.compile(rf"({NAME})(?:\s*\([^)]{{0,60}}\))?,?\s+(?:manufactures|fabricates|produces|supplies|assembles)\s+"
               r"(?:all|substantially all|most|the majority|a significant portion|a substantial portion)\s+of\s+our"),
    re.compile(rf"\b(?:foundr(?:y|ies)|wafer suppliers?|suppliers?|subcontractors?),?\s+(?:including|such as)\s+({LIST})"),
    # Not "supply agreement with": it does not say who supplies whom.
    re.compile(rf"\b(?:foundry|wafer|purchase|sourcing)\s+"
               rf"(?:arrangements?|agreements?|contracts?|relationships?)\s+with\s+({LIST})"),
    re.compile(rf"\b(?:purchased?|purchases|bought|procured?)\b[^.;]{{0,80}}?\bfrom\s+({NAME})"),
    re.compile(rf"\bsupply\s+(?:of\s+[^.;]{{0,40}}?\s+)?from\s+({NAME})"),
)
# A capture starting with one of these words describes a firm rather than naming it.
NOT_A_NAME = frozenset("""
a an the our we us one two three four five ten no each any all other these this those such it they which none top largest
customer customers distributor distributors sales revenue revenues net total fiscal in for during as of and approximately
january february march april may june july august september october november december oem oems odm odms segment product
products direct end major significant certain inventory accounts receivable receivables third third-party outside foundry
foundries supplier suppliers subcontractors manufacturers contract independent u.s.-based u.s-based likely ems emss
ssd libor drc rest row within non-guarantor guarantor ii iii iv
""".split())
# A name made only of these words is a place, not a firm; "Taiwan Semiconductor" is still a name.
PLACES = frozenset("""
u.s u.s. united states kingdom international asia europe china japan korea south north taiwan germany singapore hong kong
israel india americas emea apac pacific middle east africa russia ukraine world japanese chinese taiwanese korean european
asian american
""".split())
LEGAL_ONLY = frozenset("inc inc. ltd ltd. llc corp corp. co co. company limited plc ag gmbh s.a. n.v.".split())
# Not after the abbreviations in company names, as in "Weikeng Industrial Co. Ltd".
SENTENCE_END = re.compile(r"(?<=[.!?])(?<!\bCo\.)(?<!\bInc\.)(?<!\bLtd\.)(?<!\bCorp\.)(?<!\bNo\.)(?<!U\.S\.)\s+(?=[A-Z(\u201c\"])")
PERCENT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s?%|\b(\d{1,3}(?:\.\d+)?|ten)\s+percent", re.IGNORECASE)
# "Ended" only where it is not a reporting period: "for the year ended December 29, 2018" ends nothing.
TERMINATED = re.compile(r"\bno longer\b|\bterminat|\bceased\b|(?<!year )(?<!years )(?<!quarter )(?<!period )(?<!months )(?<!weeks )"
                        r"(?<!then )\bended\b", re.IGNORECASE)
NEGATED = re.compile(r"\bno (?:single |other )?customer\b|\bdid not have any\b|\bnone of our customers\b", re.IGNORECASE)
PROPOSED = re.compile(r"\bpropos|\bpending\b|\bdefinitive agreement\b|\bexpect(?:s|ed)? to (?:acquire|enter)\b", re.IGNORECASE)


TRANSPOSED = re.compile(r"^(?:(?:fiscal\s+)?(?:19|20)\d\d\s*){2,}$|^year ended\b", re.IGNORECASE)
# Sentences about rivals or joint ventures name firms that are not suppliers, even beside supply words.
NOT_SUPPLY = re.compile(r"\bcompet\w*|\bjoint venture\b|\brivals?\b", re.IGNORECASE)
# A table of customers is recognised by the sentence that introduces it, which names customers and a share of sales.
TABLE_SUBJECT = re.compile(r"\b(?:customers?|distributors?)\b", re.IGNORECASE)
TABLE_SHARE = re.compile(r"\b10\s?%|\bten percent\b|\b10 percent\b|\baccounted for\b|\bas a percentage of\b|\bgreater than\b",
                         re.IGNORECASE)
# A row's firm is everything before its first figure, less a footnote mark: "Applied Materials, Inc. (1) 35 % 38 %".
ROW_NAME = re.compile(r"^(.*?)(?:\s*\(\d\)|\s*\*+)*(?=\s+(?:\$|\*|\u2014|\u2013|--|\(?\d)|$)")
# Anonymous rows ("Customer A"), totals, labels ending in a colon, and footnotes below the table ("* Less than 10%").
ANONYMOUS_ROW = re.compile(r"^(?:(?:customer|company|distributor|oem|end customer|licensee)s?(?:/\w+)?\s+(?:[A-Z0-9]\b|\([a-z0-9]\))"
                           r"|total\b|\*|\(\d\)|\(\w\)\s)|:$",
                           re.IGNORECASE)


@dataclass(frozen=True)
class Candidate:
    counterparty: str
    role: str                 # customer or supplier, as ANNOTATION.md defines them
    status: str
    exposure: str
    quote: str


def _names(capture: str) -> list[str]:
    parts = re.split(r"\s*;\s*|,\s+and\s+|\s+and\s+(?=[A-Z])|,\s+(?=[A-Z])", capture)
    out = []
    for part in parts:
        name = re.sub(r"^and\s+|\s+(?:of|and|&)$", "", part.strip(" .,;'"))
        words = name.lower().split()
        if len(name) < 2 or not words or words[0].rstrip(".,'") in NOT_A_NAME or words[-1].endswith("-based") or all(w in LEGAL_ONLY for w in words) \
                or all(w.rstrip(".,'") in PLACES | {"and"} for w in words):
            continue
        out.append(name)
    return out


def _merge_suffixes(names: list[str]) -> list[str]:
    """Rejoin a legal suffix that a comma split off its name: "Micron Technology" and "Inc" become one."""
    out: list[str] = []
    for name in names:
        if out and name.lower().rstrip(".") in LEGAL_ONLY:
            out[-1] = f"{out[-1]}, {name}"
        else:
            out.append(name)
    return out


def _key_words(name: str) -> tuple[str, ...]:
    # A trailing plural "s" is ignored: one filing writes both "Applied Material" and "Applied Materials".
    return tuple(w[:-1] if len(w) > 3 and w.endswith("s") else w
                 for w in re.sub(r"[^a-z0-9& ]", " ", name.lower()).split() if w not in LEGAL_ONLY)


def _without_tails(candidates: list[Candidate]) -> list[Candidate]:
    """One candidate per firm and role: the fullest of names that differ only in legal suffixes, and none that is the start or
    the tail of another, as "Avnet" of "Avnet Electronics" or "Systems Inc." of "Cisco Systems Inc."."""
    fullest: dict[tuple[tuple[str, ...], str], Candidate] = {}
    for c in candidates:
        key = (_key_words(c.counterparty), c.role)
        if key not in fullest or len(c.counterparty) > len(fullest[key].counterparty):
            fullest[key] = c
    keys = list(fullest)
    return [c for (words, role), c in fullest.items()
            if not any(r == role and len(w) > len(words) and words in (w[-len(words):], w[:len(words)]) for w, r in keys if words)]


def _exposure(sentence: str) -> str:
    match = PERCENT.search(sentence)
    if not match:
        return "named"
    value = match.group(1) or ("10" if (match.group(2) or "").lower() == "ten" else match.group(2))
    base = "receivables" if re.search(r"receivable", sentence, re.IGNORECASE) and not re.search(r"revenue|sales", sentence, re.IGNORECASE) \
        else "revenue"
    return f"{value}% {base}"


def _status(sentence: str) -> str:
    if NEGATED.search(sentence):
        return "negated"
    if TERMINATED.search(sentence):
        return "terminated"
    if PROPOSED.search(sentence):
        return "proposed"
    return "current"


def table_intro(context: str) -> str | None:
    """The sentence before a table, if it introduces a table of customers."""
    sentences = [part.strip() for part in SENTENCE_END.split(context.strip()) if part.strip()]
    last = sentences[-1] if sentences else ""
    return last if TABLE_SUBJECT.search(last) and TABLE_SHARE.search(last) else None


def extract_table(rows: list[str], context: str, issuer: str = "") -> list[Candidate]:
    """Customers named in the rows of a table that the passage before it introduces as a table of customers. Each quotes its
    row, as the table reader gives it, so the source check can find it in one row. Anonymous rows ("Customer A") and totals
    give nothing."""
    intro = table_intro(context)
    # A table with its firms under year columns ("2019 2018 2017", then a row of names per rank) cannot be read row by row.
    if intro is None or any(TRANSPOSED.match(row.strip()) for row in rows):
        return []
    base = "receivables" if re.search(r"receivable", intro, re.IGNORECASE) and not re.search(r"revenue|sales", intro, re.IGNORECASE) \
        else "revenue"
    own = issuer.lower().split()[0] if issuer else ""
    found: dict[str, Candidate] = {}
    for text in (row.strip() for row in rows):
        match = ROW_NAME.match(text)
        if not text or ANONYMOUS_ROW.search(text) or not match:
            continue
        for name in _merge_suffixes(_names(match.group(1))):
            if (own and name.lower().split()[0] == own) or name.lower() in found:
                continue
            percent = PERCENT.search(text)
            exposure = f"{percent.group(1) or percent.group(2)}% {base}" if percent else "named"
            found[name.lower()] = Candidate(name, "customer", "current", exposure, text)
    return list(found.values())


def extract(text: str, issuer: str = "") -> list[Candidate]:
    """Every candidate in the passage, one per (counterparty, role), from the first sentence that names it. The issuer's own
    name is never a counterparty."""
    own = issuer.lower().split()[0] if issuer else ""
    found: dict[tuple[str, str], Candidate] = {}
    for sentence in (part.strip() for part in SENTENCE_END.split(text)):
        if not sentence:
            continue
        for role, patterns in (("customer", CUSTOMER_PATTERNS), ("supplier", SUPPLIER_PATTERNS)):
            if role == "supplier" and NOT_SUPPLY.search(sentence):
                continue
            for pattern in patterns:
                for match in (m for variant in dict.fromkeys((sentence, ASIDE.sub("", sentence))) for m in pattern.finditer(variant)):
                    for name in _merge_suffixes(_names(match.group(1))):
                        if own and name.lower().split()[0] == own:
                            continue
                        key = (name.lower(), role)
                        if key not in found:
                            found[key] = Candidate(name, role, _status(sentence), _exposure(sentence) if role == "customer" else "named",
                                                   sentence)
    return _without_tails(list(found.values()))
