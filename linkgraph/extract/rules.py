"""Rules arm of the extraction benchmark: customers, suppliers, competitors and partners from one passage's text, each with a
quote, and customers from the rows of customer tables.

Each candidate quotes the sentence it came from, so it passes the source check by construction. Patterns were written from
development filings only (ANNOTATION.md, Holdout). They find names, roles, a status and an exposure; whether a candidate is
right is measured against the labelled sheet, never assumed."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any, Iterator

# A lower-case word counts only before a legal suffix, as in "SK hynix Inc.", or as the suffix itself, as in "ARRIS plc".
NAME = (r"[A-Z][A-Za-z0-9&.'-]*(?:\s+(?:[A-Z][A-Za-z0-9&.'-]*|[a-z][a-z0-9-]*(?=\s+(?:Inc|Corp|Corporation|Ltd|Limited|Co|Company)\b)"
        r"|(?:plc|llc|inc|ltd|corp|gmbh|ag|nv|bv)\.?(?![a-z])|of"
        # "and" after a legal form starts the next firm: "Samsung Electronics Company Limited and Taiwan Semiconductor ..."
        r"|(?<!Limited\s)(?<!Ltd\.\s)(?<!Inc\.\s)(?<!Corporation\s)(?<!Incorporated\s)(?<!Bhd\.\s)and|&)){0,5}")
# The last firm may keep its legal form after a comma: "Avnet, Inc. and Arrow Electronics, Inc., accounted for 15% and 10%".
LIST = rf"{NAME}(?:\s*[;,]\s*(?:and\s+)?{NAME})*(?:,?\s+and\s+{NAME})?(?:,\s+(?:Inc|Ltd|Corp|Co|LLC|Limited|Incorporated)\b\.?)?"
# What may stand between a list of names and its verb: a dash, an adverb, a relative pronoun.
BEFORE_VERB = (r"(?:\s*[\u2014\u2013]\s*|,?\s+)(?:(?:worldwide|together|collectively|individually|each|alone|in the aggregate)\s+)?"
               r"(?:(?:who|which|that)\s+)?")
SHARE_VERB = (r"(?:accounted|accounting|represented|representing|comprised|comprising|constituted)\s+(?:for\s+)?"
              r"(?:approximately\s+|about\s+|more than\s+|over\s+|greater than\s+)?(?:\d|ten\b)")
# An aside in parentheses can separate the names of a list; patterns also read the sentence without them.
ASIDE = re.compile(r"\s*\([^()]{0,300}\)")
# Not after "from": "our supply from Inotera accounted for 38%" describes a supplier, and in "revenue from Data Center
# accounted for 52%" the match that starts at "Center" is a product line (FROM_PHRASE).
# It starts at a word's start, never inside one: "revenues from HTC constituted" gives no "TC".
# Where no share follows a list, the second branch consumes its names, with group 1 empty, so the search does not start
# again at each name inside it, which made the pattern quadratic in the list's length. Nothing is lost: a list from a
# later name with a share after it is also the tail of a list from the first. The branch ignores "from", since "from"
# stops a list starting at that word without making the names after it fail.
_SHARE_TAIL = rf"(?:\s*\([^)]{{0,80}}\))?{BEFORE_VERB}{SHARE_VERB}"
SHARE_SUBJECT = re.compile(rf"(?<![\w&.'-])(?:(?<!from )({LIST}){_SHARE_TAIL}|(?!{LIST}{_SHARE_TAIL})(?:{NAME}\s*[;,]\s*(?:and\s+)?)+)")
FROM_PHRASE = re.compile(r"\bfrom\s+(?:[A-Z][\w&.'-]*\s+)+$")
CUSTOMER_PATTERNS = (
    # "Revenue from Data Center" names a product line, not a buyer, so only "to" counts.
    # A list: "sales to Apple Inc. and Cisco Systems, Inc." names two buyers.
    re.compile(rf"\b(?i:sales|revenues?|shipments) to ({LIST})"),
    SHARE_SUBJECT,
    # "Apple, through sales to multiple distributors, ..., in the aggregate accounted for 51%"; a lookahead, so a name inside
    # an earlier match is still tried, though never one starting inside a word ("SM International" of "ASM International").
    re.compile(rf"(?<![\w&.'-])(?=({NAME}),\s+[^.;]{{20,250}}?,\s+(?:(?:in the aggregate|together|collectively)\s+)?{SHARE_VERB})"),
    # "Revenue generated through Avnet Inc. and Weikeng Industrial Co. Ltd, two of our distributors, accounted for 13%"
    re.compile(rf"\b(?i:revenues?|sales)\s+(?:generated\s+|made\s+)?through\s+({LIST})"),
    re.compile(rf"\b(?i:distributors?|customers?)\s+(?:is|was|are|were)\s+({LIST})"),
    # "Customers accounting for greater than 10% of total revenues in fiscal year 2019 included Micron Technology, Inc.; ..."
    # Not "customers to help them develop ... devices that includes Ultrabook": a product line, not a buyer. "Customers
    # shipping devices incorporating our products include Apple" still names buyers.
    re.compile(rf"\b(?i:customers?)\b(?:(?!\b(?:devices?|products?|platforms?)\s+(?:that|which)\s+includ)[^.;]){{0,120}}?"
               rf"\b(?:included|includes|include|were|are):?\s+({LIST})"),
    # "our largest end customer (Apple)", "our largest end customer, Apple Inc. ("Apple"), through ..."
    re.compile(rf"\b(?:end\s+)?customers?\s+\(({NAME})\)"),
    re.compile(rf"\b(?:largest|major|significant|primary|existing|key)\s+(?:end\s+)?customers?,\s+({NAME})(?:\s*\([^)]{{0,30}}\))?,"),
    # "revenues from Apple, Samsung and Xiaomi each comprised 10% or more": with "each", the names are buyers, not product lines.
    re.compile(rf"\b(?i:revenues?|sales)\s+from\s+({LIST}),?\s+each\s+(?:comprised|accounted|represented|constituted)"),
    # Without "each", a legal form in the list marks firms, where "revenue from Data Center" names a product line.
    # The gaps may hold the full stops of "Co., Ltd., its affiliates"; a sentence is read at a time, so they stay in it.
    re.compile(rf"\b(?i:revenues?|sales)\s+from\s+(?=[^;]{{0,120}}?\b(?:Inc|Corp|Corporation|Incorporated|Co\.|Ltd|Limited|plc|N\.V)\b)"
               rf"({LIST})[^;]{{0,160}}?\b(?:comprised|constituted|accounted\s+for|represented)\s+(?:more than\s+|approximately\s+)?\d"),
    re.compile(rf"\b(?:largest|major|significant|top)\s+(?:OEM\s+)?customers?,?\s+(?:including|such as)\s+({LIST})"),
)
# Not stakes or businesses bought: "three test facilities from Fujitsu". Securities are caught by sentence (SECURITIES).
PURCHASED_FROM = re.compile(rf"\b(?:purchased?|purchases|bought|procured?)\b(?:(?!\b(?:interests?|stakes?|assets|"
                            rf"business(?:es)?|operations|divisions?|facilit(?:y|ies))\b)[^.;]){{0,80}}?\bfrom\s+({LIST})")
# A sentence about securities bought ("the auction rate securities we purchased from UBS") is not about supplies.
SECURITIES = re.compile(r"\b(?:securities|ARS|auction rate|bonds|debentures|shares|stock)\b")
RELY_ON = re.compile(rf"\b(?:rely|relies|depend|depends)\s+(?:primarily\s+|heavily\s+|substantially\s+|solely\s+|exclusively\s+)?"
                     rf"(?:on|upon)\s+({NAME})")
# Not "supply agreement with": it does not say who supplies whom.
# Not an "asset purchase agreement": that buys a business, not supplies.
SUPPLY_AGREEMENT = re.compile(rf"\b(?<!asset )(?<!stock )(?<!share )(?<!equity )(?:foundry|wafer|purchase|sourcing)\s+"
                              rf"(?:arrangements?|agreements?|contracts?|relationships?)\s+with\s+({LIST})")
SUPPLY_FROM = re.compile(rf"\bsupply\s+(?:of\s+[^.;]{{0,40}}?\s+)?from\s+({NAME})")
SUPPLIER_PATTERNS = (
    RELY_ON,
    re.compile(rf"({NAME})(?:\s*\([^)]{{0,60}}\))?,?\s+(?:manufactures|fabricates|produces|supplies|assembles)\s+"
               r"(?:all|substantially all|most|the majority|a significant portion|a substantial portion)\s+of\s+our"),
    re.compile(rf"\b(?:foundr(?:y|ies)|wafer suppliers?|suppliers?|subcontractors?),?\s+(?:including|such as)\s+({LIST})"),
    SUPPLY_AGREEMENT,
    PURCHASED_FROM,
    SUPPLY_FROM,
)
# These supply patterns do not say who takes the supply, so a possessive on the supply itself or the nearest subject before
# the verb in its clause decides: "our supply from Inotera" is the issuer's; "Intel's supply from IMFT", "Intel notified us
# of its election to receive supply from IMFT" and "IMFT depends on Micron" are another firm's, and give the issuer no
# supplier. "Its" is passed over for the subject it refers to, and "us" is an object. With no subject at all, the issuer's is
# assumed, as a 10-K speaks for its issuer.
SUPPLY_WITHOUT_TAKER = (RELY_ON, SUPPLY_AGREEMENT, PURCHASED_FROM, SUPPLY_FROM)
ISSUER_ACTOR = re.compile(r"\b(?:[Ww]e|[Oo]ur|[Tt]he Company)\b")
NAMED_SUBJECT = re.compile(rf"(?<![\w&.'-])({NAME})\s+(?:(?:has|have|had|will|would|may|also)\s+)?"
                           rf"(?P<verb>[a-z]+ed|relies|depends|receives|buys|sources|obtains)\b")
# Any other verb makes a subject only after a comma ("In 2009, Qimonda filed ..."): at a sentence's start, a capitalised word
# before a verb is as often a noun ("Shipments increased").
TAKING_VERBS = frozenset("""
agreed elected notified entered signed committed contracted received purchased bought sourced obtained procured ordered
relied depended relies depends receives buys sources obtains
""".split())
NAMED_POSSESSIVE = re.compile(rf"(?<![\w&.'-])({NAME})['’]s\s+(?:[\w-]+\s+){{0,2}}$")
PASSIVE_AGENT = re.compile(rf"\bby\s+(?:us|the Company|({NAME}))\s+from\b")
# "Wafers purchased from Inotera": the word before a participle followed by "from" is what was bought, not who bought it.
PARTICIPLE_FROM = re.compile(r"\w+ed\s+from\b")
WORD = re.compile(r"\w+")
# Rivals and partners are read only where the issuer is a party: "we compete with", "our competitors include", "our joint
# venture with". Others' relationships ("Mubadala's joint venture with", "a joint venture between Fujitsu and UMC") give nothing.
FIRST_PERSON = r"(?:[Ww]e|[Tt]he Company|[Oo]ur|[Ii]ts)"
_NOT_LIMITED = r"(?:,?\s*(?:but (?:are|is) not limited to|among others),?)?:?"
# "contract foundries, such as TSMC", "companies such as Broadcom": a kind of firm, then the firms of that kind.
_OF_A_KIND = (r"(?:(?:[a-z][\w-]*\s+){0,2}(?:companies|firms|vendors|foundries|suppliers|manufacturers|providers),?\s+"
              r"(?:such as|including|like)\s+)?")
# A business segment's own rivals are the issuer's: "QCT's current competitors include". Only a short all-capital code
# counts, so another firm's rivals ("Apple's competitors include") still give nothing.
_SEGMENT = r"[A-Z]{2,5}['’]s"
COMPETITOR_PATTERNS = (
    re.compile(rf"\b(?:[Ww]e|[Tt]he Company)\s+(?:(?:also|primarily|principally|mainly|directly|currently|often|generally|will|may|"
               rf"continue to|expect to)\s+){{0,3}}compete[sd]?\s+(?:primarily\s+|principally\s+|mainly\s+|directly\s+)?(?:with|against)\s+"
               rf"{_OF_A_KIND}({LIST})"),
    re.compile(rf"\b(?:{FIRST_PERSON}|[Tt]he Company['’]s|[Oo]ther|{_SEGMENT})\s+(?:[\w-]+\s+){{0,3}}?competitors?,?(?:\s+(?:in|for)\s+[^.;:,]{{1,60}}?)?\s+"
               rf"(?:include|includes|included|are|were|is|was|such as|including){_NOT_LIMITED}\s+{_OF_A_KIND}({LIST})"),
    re.compile(rf"\b[Cc]ompanies\s+(?:that|who|which)\s+compete\s+(?:directly\s+)?with\s+(?:us|our\s+[a-z ]{{1,40}}?)\s+"
               rf"(?:include|includes|included){_NOT_LIMITED}\s+({LIST})"),
)
# "We" or "the Company" before an article, or "our", so that "a joint venture with" belongs to the issuer.
_OWN_ARTICLE = rf"(?:(?:\b[Ww]e\b|\b[Tt]he Company\b)[^.;]{{0,80}}?\b(?:an?|the|two)|\b[Oo]ur)\s+(?:[A-Za-z][\w&-]*\s+){{0,3}}?"
# A merger or definitive agreement the issuer signed: the counterparty is a proposed partner until the deal completes.
AGREEMENT = re.compile(rf"\b(?:[Ww]e|[Tt]he Company)\s+(?:\w+\s+){{0,2}}?(?:entered into|signed|executed)\s+(?:a|an|the)\s+"
                       rf"(?i:merger agreement|agreement and plan of merger|definitive agreement)(?:\s+(?:to acquire|with))?\s+({NAME})")
# An agreement the issuer made to acquire a firm, however it is worded: "the agreement we entered into during 2022 to acquire
# Tower". Like AGREEMENT, a proposed partner, or terminated if the sentence says so. An acquirer named before "to acquire" is
# the party: in "a definitive agreement for Intel to acquire LSI's Axxia business" or "under which Micron agreed to acquire
# Numonyx", the target is another firm's acquisition, not the issuer's partner.
ACQUISITION = re.compile(rf"\b(?:[Ww]e|[Tt]he Company)\b[^.;]{{0,80}}?\bagreement\b[^.;]{{0,60}}?"
                         rf"(?:\b(?P<for>for\s+)?(?P<party>{NAME})\s+(?(for)|(?:(?:has|had)\s+)?(?:agreed|proposed|offered)\s+))?"
                         rf"\bto acquire\s+(?P<name>{NAME})")
PARTNER_PATTERNS = (
    re.compile(rf"{_OWN_ARTICLE}joint ventures?(?:\s+(?:relationship|arrangement|company|entity))?\s+with\s+({LIST})"),
    # Two parties or more: "a joint venture between Amkor, Toshiba and J-Devices' predecessor, Nakaya Microdevices".
    re.compile(rf"\bjoint venture\s+(?:[\w-]+\s+){{0,3}}?between\s+(?P<party>us|the Company|[A-Z][\w.&-]*),?\s+(?:and\s+)?(?P<name>{LIST})"),
    re.compile(rf"\b(?:[Ww]e|[Tt]he Company)\s+(?:\w+\s+){{0,2}}?invested\s+in\s+({NAME}),\s+(?:a|an|our)\s+(?:[\w-]+\s+){{0,2}}?"
               rf"joint venture"),
    re.compile(rf"{_OWN_ARTICLE}(?:partnerships?|alliances?|collaborations?)(?:\s+agreements?)?\s+with\s+({LIST})"),
    re.compile(rf"\b(?:[Ww]e|[Tt]he Company)\s+(?:(?:have|has|also|recently|previously)\s+){{0,2}}(?:partnered|collaborated|teamed up)\s+"
               rf"with\s+({LIST})"),
    AGREEMENT,
    ACQUISITION,
)
# A sentence about a person ("he served as ... at foundries, including UMC") names an employer, not a customer or supplier.
# The pronoun must be followed by a lowercase word: "He Jian Technology" is a foundry.
ABOUT_A_PERSON = re.compile(r"\b(?:[Hh]e|[Ss]he|[Hh]is|[Hh]er)\s+(?=[a-z])|\b(?:Mr|Ms|Mrs|Dr)\.\s")
# Plural acronyms such as "OEMs" and "CSPs" name a kind of firm, not a firm.
GENERIC_PLURAL = re.compile(r"[A-Z]{2,}s")
# Long lists of rivals run past a sentence break that SENTENCE_END keeps after "Inc." or "Ltd.": "... Texas Instruments, Inc. We".
# A legal form after a full stop ("Co. Ltd") continues the name.
UNSPLIT_SENTENCE = re.compile(r"\.\s+(?=(?:The|This|These|Our|We|In|Its|Such|As|For|With|An?)\b|"
                              r"(?!(?:Ltd|Inc|Co|Corp|Limited|Llc|Plc|Pte|Bhd|Sdn)\b)[A-Z][a-z]+(?:\s+[a-z]|$))")
LEADING_SUFFIX = re.compile(r"^(?:Inc|Ltd|Corp|Co|LLC|plc)\.?,?\s+")
# A capture starting with one of these words describes a firm rather than naming it.
NOT_A_NAME = frozenset("""
a an the our we us one two three four five ten no each any all other these this those such it they which none top largest
customer customers distributor distributors sales revenue revenues net total fiscal in for during as of and approximately
january february march april may june july august september october november december oem oems odm odms segment product
products direct end major significant certain inventory accounts receivable receivables third third-party outside foundry
foundries supplier suppliers subcontractors manufacturers contract independent u.s.-based u.s-based likely ems emss
ssd libor drc rest row within non-guarantor guarantor ii iii iv
soi sige gaas gan sic cmos bicmos finfet mems ldmos
""".split())
# A name made only of these words is a place, not a firm; "Taiwan Semiconductor" is still a name.
PLACES = frozenset("""
u.s u.s. united states kingdom international asia europe china japan korea south north taiwan germany singapore hong kong
israel india americas emea apac pacific middle east africa russia ukraine world japanese chinese taiwanese korean european
asian american belarus canada mexico brazil vietnam malaysia philippines thailand indonesia france italy netherlands ireland
switzerland
""".split())
# A name made only of these words is a business segment or a section, not a firm: Texas Instruments' "Analog and Embedded
# Processing represented 86 percent of revenue", "as reflected in Item 1. Business, accounted for 92%". Nothing in such a
# sentence tells a segment from a customer, so this is a list, of the words development filings show; "Analog Devices" is
# still a name.
SEGMENTS = frozenset("analog embedded processing business".split())
LEGAL_ONLY = frozenset("inc inc. ltd ltd. llc corp corp. co co. company limited plc ag gmbh s.a. n.v.".split())
# Not after the abbreviations in company names, as in "Weikeng Industrial Co. Ltd", nor before a legal form, which never
# starts a sentence: "Orly Electronics Sdn. Bhd.", "Bexa Systems Pte. Ltd.".
SENTENCE_END = re.compile(r"(?<=[.!?])(?<!\bCo\.)(?<!\bInc\.)(?<!\bLtd\.)(?<!\bCorp\.)(?<!\bNo\.)(?<!U\.S\.)\s+(?=[A-Z(\u201c\"])"
                          r"(?!(?:Ltd|Inc|Corp|LLC|Pte|Sdn|Bhd)\b|Co\.)")
# A short form in quotes after a name, as in 'Apple Inc. ("Apple")', is not part of it.
SHORT_FORM = re.compile(r"\s*\((?:the\s+)?[\"\u201c][^\"\u201c\u201d()]{1,60}[\"\u201d]\)")
# A descriptor before a name, as in "China-based Orly Mobile", is not part of it.
BASED = re.compile(r"^[\w.&'-]+-based\s+")
PERCENT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s?%|\b(\d{1,3}(?:\.\d+)?|ten)\s+percent", re.IGNORECASE)
# One figure, or a range: "7% to 9%", "10-15%", "between 10% and 15%".
FIGURE = re.compile(r"(?:\bbetween\s+(\d{1,3}(?:\.\d+)?)\s?%?\s+and\s+|\b(\d{1,3}(?:\.\d+)?)\s?%?\s*(?:-|–|to)\s*)?"
                    r"\b(\d{1,3}(?:\.\d+)?|ten)\s?(?:%|percent\b)", re.IGNORECASE)
# What may join the figures of one list: "22 percent, 19 percent, and 11 percent".
FIGURE_JOIN = re.compile(r"\s*,?\s*(?:(?:and|or)\s+)?(?:(?:approximately|about)\s+)?", re.IGNORECASE)
SHARE_BEFORE = re.compile(r"\b(?:accounted|accounting|represented|representing|comprised|comprising|constituted|constituting|"
                          r"totall?ed|amounted)\b", re.IGNORECASE)
COPULA = re.compile(r"\b(?:were|was|is|are|of)\s+(?:(?:approximately|about)\s+)?$", re.IGNORECASE)
SHARE_AFTER = re.compile(r"^[^.;%]{0,20}?\bof\b[^.;%]{0,60}?\b(?:revenues?|sales|receivables?|purchases|production|shipments)\b",
                         re.IGNORECASE)
BASES = (("receivables", re.compile(r"receivabl", re.IGNORECASE)), ("revenue", re.compile(r"\brevenues?\b|\bsales\b|\bshipments\b", re.IGNORECASE)),
         ("purchases", re.compile(r"\bpurchases\b", re.IGNORECASE)), ("production", re.compile(r"\bproduction\b", re.IGNORECASE)))
YEAR = re.compile(r"\b(?:19|20)\d\d\b")
LIST_JOIN = re.compile(r"\s*(?:[,;]\s*(?:and\s+)?|\s+and\s+)")
OF_SOMETHING = re.compile(r"^\W*(?:respectively\W*)?of\b", re.IGNORECASE)
QUALIFIERS = (("more than", re.compile(r"\b(?:more than|greater than|over|in excess of|exceeding|above)\s+$", re.IGNORECASE)),
              ("less than", re.compile(r"\b(?:less than|under|below)\s+$", re.IGNORECASE)),
              ("at least", re.compile(r"\bat least\s+$", re.IGNORECASE)),
              ("approximately", re.compile(r"\b(?:approximately|about|nearly|roughly|almost)\s+$", re.IGNORECASE)))
# "17% of our revenues were generated from Avnet": the figure's firm comes after it, not before. Not after "and", which goes
# on about the subject: "Dell represented 11% of our revenue and was attributable to the GPU business".
OWNER_AFTER = re.compile(r"^[^.;]{0,60}?(?<!\band )\b(?:were|was|is|are)\s+(?:generated|derived|made|attributable)\b", re.IGNORECASE)
# "Five customers, including Hewlett-Packard, accounted for 58%": the figure is the group's.
GROUP_INCLUDING = re.compile(r"\b(?:two|three|four|five|six|seven|eight|nine|ten|\d+|several)\s+(?:[\w-]+\s+){0,2}?(?:customers|distributors)"
                             r",?\s+(?:including|such as)\s+$", re.IGNORECASE)
# "Customers accounting for greater than 10% of revenues included A, B and C": a threshold before a list holds for each.
THRESHOLD_BEFORE = re.compile(r"\bcustomers?\s+(?:(?:that|which|who)\s+)?(?:accounting|accounted|representing|represented)\s+for\s+"
                              r"(?:(more than|greater than|over|in excess of|at least)\s+)?(\d{1,3}(?:\.\d+)?|ten)\s?(?:%|percent\b)(\s+or more)?"
                              r"[^.;%]{0,80}?\b(?:included|includes|include|were|are|was|is)\b:?\s*$", re.IGNORECASE)
OR_MORE = re.compile(r"^\s*or\s+(?:more|greater|higher)\b", re.IGNORECASE)
# One figure for several names is theirs together, unless each has it: ANNOTATION.md, Groups.
EACH = re.compile(r"\beach\b|\bindividually\b", re.IGNORECASE)
MAJOR = {"customer": re.compile(r"\b(?:largest|larger|biggest|most significant|significant|major|principal|primary|top(?:\s+\w+)?)\s+"
                                r"(?:(?:single|end|OEM|direct|semiconductor|equipment)\s+){0,3}(?:customers?|distributors?)\b", re.IGNORECASE),
         "supplier": re.compile(r"\b(?:largest|larger|biggest|most significant|significant|major|principal|primary|top(?:\s+\w+)?)\s+"
                                r"(?:(?:single|wafer|semiconductor|outside)\s+){0,2}(?:suppliers?|foundr(?:y|ies)|vendors?|subcontractors?)\b",
                                re.IGNORECASE)}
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


# The cells of a table row after its firm's name: a dollar amount, a number (perhaps a percentage), a "*" or a dash.
CELL = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s?%?|\*+|[—–]|--")
FOOTNOTE_MARK = re.compile(r"\(\d\)")
LESS_THAN = re.compile(r"\bless than (\d{1,3})\s?%", re.IGNORECASE)
PERCENT_TABLE = re.compile(r"%|\bpercent", re.IGNORECASE)


@dataclass(frozen=True)
class Candidate:
    counterparty: str
    role: str                 # customer, supplier, competitor or partner, as ANNOTATION.md defines them
    status: str
    exposure: str
    quote: str


def _names(capture: str) -> list[str]:
    parts = re.split(r"\s*;\s*|,\s+and\s+|\s+and\s+(?=[A-Z])|,\s+(?=[A-Z])", capture)
    out = []
    for part in parts:
        name = re.sub(r"^and\s+|\s+(?:of|and|&)$", "", SHORT_FORM.sub("", part).strip(" .,;'"))
        name = BASED.sub("", name)
        words = name.lower().split()
        # A slash joins alternatives: "Customer/licensee" is a customer.
        if len(name) < 2 or not words or words[0].rstrip(".,'").split("/")[0] in NOT_A_NAME or words[-1].endswith("-based") \
                or all(w in LEGAL_ONLY for w in words) or all(w.rstrip(".,'") in PLACES | {"and"} for w in words) \
                or all(w.rstrip(".,'") in SEGMENTS for w in words):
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


# (rank, year, value, revenue first): a figure ranks 2, "major" 1, "named" 0; a figure shared with other firms ranks 0 with its year.
Strength = tuple[float, ...]


def _stronger(a: Strength, b: Strength) -> bool:
    """Figures compare by period only when both have one, since a sentence may leave its year to the one before."""
    if a[0] != b[0] or a[0] < 2:
        return a[0] > b[0]
    if a[1] and b[1] and a[1] != b[1]:
        return a[1] > b[1]
    return a[2:] > b[2:]


def _better(a: tuple[Candidate, Strength], b: tuple[Candidate, Strength]) -> bool:
    """Whether a is the link to keep over b for one firm: present state before historical exposure, then stronger exposure."""
    if (a[0].status == "past") != (b[0].status == "past"):
        return b[0].status == "past"
    return _stronger(a[1], b[1])


def _period_status(status: str, role: str, strength: Strength, fiscal_year: int | None) -> str:
    """Past, when a customer's or supplier's share is given only for a year before the filing's fiscal year: "In fiscal
    2017, Samsung accounted for 12%" in a fiscal 2019 10-K. A share with no year, or none without a known fiscal year,
    keeps the status the sentence gives."""
    if status == "current" and fiscal_year and role in ("customer", "supplier") and len(strength) > 1 and 0 < strength[1] < fiscal_year:
        return "past"
    return status


def fiscal_year_of(report_date: str | None) -> int | None:
    """The fiscal year a 10-K covers, from its period of report: that date's year, but the year before for a period ending in
    the first week of January ("fiscal 2010" ended January 2, 2011). It agrees with the filing's own dei:DocumentFiscalYearFocus
    on 226 of the 228 inline-XBRL filings of the corpus."""
    match = re.match(r"(\d{4})-(\d{2})-(\d{2})", report_date or "")
    if not match:
        return None
    year, month, day = (int(part) for part in match.groups())
    return year - 1 if month == 1 and day <= 7 else year


def _without_tails(candidates: list[tuple[Candidate, Strength]]) -> list[Candidate]:
    """One candidate per firm and role: the fullest of names that differ only in legal suffixes, and none that is the start or
    the tail of another, as "Avnet" of "Avnet Electronics" or "Systems Inc." of "Cisco Systems Inc.". The one kept carries the
    strongest exposure any of them had, with that sentence's quote and status."""
    fullest: dict[tuple[tuple[str, ...], str], tuple[Candidate, Strength]] = {}
    best: dict[tuple[tuple[str, ...], str], tuple[Candidate, Strength]] = {}
    for c, strength in candidates:
        key = (_key_words(c.counterparty), c.role)
        if key not in fullest or len(c.counterparty) > len(fullest[key][0].counterparty):
            fullest[key] = (c, strength)
        if key not in best or _better((c, strength), best[key]):
            best[key] = (c, strength)
    keys = list(fullest)

    def longer(key: tuple[tuple[str, ...], str]) -> tuple[tuple[str, ...], str] | None:
        words, role = key
        return next(((w, r) for w, r in keys if words and r == role and len(w) > len(words) and words in (w[-len(words):], w[:len(words)])),
                    None)
    for key in keys:
        target = longer(key)
        if target is not None and key[0] != target[0][:len(key[0])]:
            continue
        while target is not None and longer(target) is not None:
            target = longer(target)
        if target is not None and _better(best[key], best[target]):
            best[target] = best[key]
    out = []
    for key in keys:
        if longer(key) is not None:
            continue
        name, (c, strength) = fullest[key][0].counterparty, best[key]
        out.append(fullest[key][0] if strength == fullest[key][1] else Candidate(name, c.role, c.status, c.exposure, c.quote))
    return out


def _same_name(a: str, b: str) -> bool:
    x, y = sorted((_key_words(a), _key_words(b)), key=len)
    return bool(x) and y[:len(x)] == x


def _figure_lists(text: str, start: int, end: int) -> list[dict]:
    """The lists of figures between start and end, each with its values in order, as "7-9" for a range."""
    lists: list[dict] = []
    for m in FIGURE.finditer(text, start, end):
        value = "10" if m.group(3).lower() == "ten" else m.group(3)
        low = m.group(1) or m.group(2)
        shown = f"{low}-{value}" if low and float(low) < float(value) else value
        if lists and FIGURE_JOIN.fullmatch(text, lists[-1]["end"], m.start()):
            lists[-1]["values"].append(shown)
            lists[-1]["end"] = m.end()
        else:
            lists.append({"start": m.start(), "end": m.end(), "values": [shown]})
    return lists


# A share verb's figure belongs to its whole subject, read back from the verb, even where the patterns matched only part of
# it: in "revenues from Samsung Electronics and HTC comprised 26%", only HTC. "A, its affiliates and other suppliers to B" is
# one owner, A's sales, of which B is the end customer; "A, C and suppliers to B" are three, and "A and from B" two.
SUBJECT_VERB = re.compile(rf"{SHARE_BEFORE.pattern}|\b(?:were|was|is|are)\b", re.IGNORECASE)
SUPPLY_CHAIN = re.compile(r"(?:(?P<own>(?:,\s+its\s+affiliates)?(?:,?\s+and)?\s+(?:other|its))|,?\s+and)\s+(?:suppliers|"
                          r"contract\s+manufacturers|manufacturers|distributors)(?:\s+(?:to|for)(?=\s))?", re.IGNORECASE)
# "Hon Hai Precision Industry Co., Ltd./Foxconn" is one firm under two names.
ALIAS = re.compile(r"/[A-Z][\w&.'-]*")
TOKEN = re.compile(r"\S+")
# What may stand between a subject and its verb: "A and B each accounted", "A, B and C, in the aggregate, accounted".
SUBJECT_TAIL = frozenset("worldwide together collectively individually each alone in the aggregate who which that".split())
NAME_FORMS = frozenset("plc llc inc ltd corp gmbh ag nv bv".split()) | LEGAL_ONLY
# One figure for several firms is theirs together, but a bare disclosure threshold holds for each: "revenues from A and B
# constituted more than 10% of revenues" says each passed it.
TOGETHER = re.compile(r"\b(?:together|collectively|combined|in the aggregate|aggregate)\b", re.IGNORECASE)
DISCLOSURE_THRESHOLD = "10"


def _name_word(word: str) -> bool:
    """A word that can be part of a firm's name. A capitalised word that never starts one, such as "Customers" of a sentence
    the splitter left joined ("... Company, Ltd. Customers accounting for"), is not."""
    word = word.strip(",")
    if not word or word.lower().rstrip(".,'") in NOT_A_NAME:
        return False
    return word[0].isupper() or word[0] == "&" or (word[0].isdigit() and any(ch.isalpha() for ch in word)) or word.lower() in NAME_FORMS


def _verb_subject(text: str, verb_start: int) -> tuple[int, list[list[str]]] | None:
    """Where the subject of the verb at verb_start begins, and its owners: each a firm, or a firm and the end customer its
    sales go to. Names are joined by commas, "and" and "and from"; a lower-case word other than those ends the subject."""
    clause_start = text.rfind(";", 0, verb_start) + 1
    chains = [(m.start(), m.end(), bool(m.group("own"))) for m in SUPPLY_CHAIN.finditer(text, clause_start, verb_start)]
    # Asides are passed over wherever they stand: "Orly Mobile ("Orly") and HTX comprised 26%" has two firms.
    asides = [(m.start(), m.end()) for m in ASIDE.finditer(text, clause_start, verb_start)]
    tokens = sorted([(s, e, None) for s, e, _ in chains] +
                    [(m.start(), m.end(), m.group()) for m in TOKEN.finditer(text, clause_start, verb_start)
                     if not any(s <= m.start() < e for s, e, _ in chains) and not any(s <= m.start() < e for s, e in asides)])
    i = len(tokens) - 1
    while i >= 0 and tokens[i][2] is not None and (tokens[i][2].strip(",").lower() in SUBJECT_TAIL or tokens[i][2] in ("\u2014", "\u2013")):
        i -= 1
    end, start = (tokens[i][1] if i >= 0 else verb_start), None
    while i >= 0:
        word = tokens[i][2]
        earlier = tokens[i - 1][2] if i else ""
        if word is None or _name_word(word):
            start = tokens[i][0]
        elif word.lower() in ("and", "&") and earlier and _name_word(earlier):
            start = tokens[i][0]
        elif word.lower() in ("from", "to") and (earlier or "").lower() == "and":
            start = tokens[i][0]
        elif word.lower() == "of" and earlier and _name_word(earlier) and start is not None:
            start = tokens[i][0]
        else:
            break
        i -= 1
    if start is None:
        return None
    owners: list[list[str]] = []
    inside = [(s, e, own) for s, e, own in chains if start <= s < end]
    bounds = [(start, False), *[(e, own) for _, e, own in inside]]
    for (piece_start, attached), piece_end in zip(bounds, [*[s for s, _, _ in inside], end]):
        names = _merge_suffixes(_names(ALIAS.sub("", ASIDE.sub("", text[piece_start:piece_end]))))
        if attached and names and owners:
            owners[-1].append(names.pop(0))
        owners += [[n] for n in names]
    return (start, owners) if owners else None


def _subject_of(text: str, name: str, hit_start: int, hit_end: int) -> tuple[int, int, list[list[str]]] | None:
    """The subject the firm belongs to, of the first share verb after it in its clause that a figure follows: where it starts,
    where its verb starts, and its owners. None when the firm is not in that subject, as Tarn Optics is not in "A, B and Tarn
    Optics, with A and B accounting for 40% and 22%"."""
    clause_end = text.find(";", hit_end)
    clause_end = len(text) if clause_end < 0 else clause_end
    for verb in SUBJECT_VERB.finditer(text, hit_end, clause_end):
        if FIGURE.search(text, verb.end(), min(clause_end, verb.end() + 60)) is None:
            continue
        subject = _verb_subject(text, verb.start())
        if subject is None:
            return None
        start, owners = subject
        if start < hit_end and hit_start < verb.start() and any(_same_name(name, n) for unit in owners for n in unit):
            return start, verb.start(), owners
        return None
    return None


def _exposure(text: str, role: str, name: str, hit: tuple[int, int, list[str]], hits: list[tuple[int, int, list[str]]]) -> tuple[str, Strength]:
    """The strongest weight the sentence gives the named firm, and how strong it is for comparing sentences: a share figure
    after the name, else "major" for qualitative importance, else "named". A figure counts only after a share word ("accounted
    for", "were") or before "of … revenue", and only up to the next list of names that leaves this firm out. Figures listed
    against names go one to each ("A and B accounted for 13% and 11%, respectively"); figures listed against years give the
    latest year's; of several figures, the latest period's, then the largest, then revenue before receivables, wins. A figure
    the firm shares with others is none of its own: its exposure is blank, as for the firms of a group (ANNOTATION.md, Groups)."""
    hit_start, hit_end, _ = hit
    hits = [h for h in hits if h[2]]
    # The rest of the same list ("Applied, Lam and ASM International, were individually greater than 10%"), and the names
    # inside it, do not end it; nor do the other names of the verb's subject ("Samsung and from Hon Hai ... each comprised").
    list_end = hit_end
    for s, e, _ in sorted(hits):
        if s >= list_end and LIST_JOIN.fullmatch(text, list_end, s):
            list_end = max(list_end, e)
    subject = _subject_of(text, name, hit_start, hit_end)
    if subject:
        list_end = max(list_end, subject[1])
    region_end = min((s for s, _, names in hits if s >= list_end and not any(_same_name(name, n) for n in names)), default=len(text))
    # A one-name capture inside a list ("Weikeng Industrial Co. Ltd" of "Avnet Inc. and Weikeng ...") is not the list.
    lists_of_names = [(s, e, [[n] for n in names]) for s, e, names in hits
                      if not any(len(o[2]) > len(names) and o[0] < e and s < o[1] for o in hits)]
    if subject:
        lists_of_names.append(subject)
    lists = _figure_lists(text, hit_end, region_end)
    # "Five customers, including Hewlett-Packard, accounted for 58%": the figure is the group's.
    shared = bool(lists) and bool(GROUP_INCLUDING.search(text, max(0, hit_start - 80), hit_start))
    if shared:
        lists = []
    shared_years: list[int] = []
    best: tuple[str, Strength] | None = None
    for i, figures in enumerate(lists):
        before = text[lists[i - 1]["end"] if i else hit_end:figures["start"]]
        after = text[figures["end"]:lists[i + 1]["start"] if i + 1 < len(lists) else region_end]
        # A later list after a share verb of its own has a new subject ("and our top five customers collectively accounted
        # for 46%"), unless the firm is named again before it.
        if i and SHARE_BEFORE.search(before) and not any(lists[i - 1]["end"] <= s < figures["start"] and any(_same_name(name, n) for n in names)
                                                         for s, _, names in hits):
            break
        # A name may end in "of", as "Kingston of 10%", so the copula is looked for from the name's start.
        if not (SHARE_BEFORE.search(before[-60:]) or COPULA.search(text, max(lists[i - 1]["end"] if i else hit_start, figures["start"] - 25),
                                                                   figures["start"]) or SHARE_AFTER.search(after)) or OWNER_AFTER.search(after):
            continue
        # The base is the first named after the figures, or else the last before them ("sales to Kingston of 10% for 2014"), or
        # else the first after the next firm's figure, which shares it ("A and B, who represented 26 percent and 15 percent,
        # respectively, and C, who represented 22 percent of our receivables"); a figure of something else, such as "16% of our
        # common shares", is not a share of business.
        base = min(((m.start(), label) for label, pattern in BASES for m in [pattern.search(text, figures["end"], region_end)] if m),
                   default=(0, ""))[1]
        if not base and not OF_SOMETHING.match(after):
            base = max(((m.start(), label) for label, pattern in BASES for m in pattern.finditer(text, 0, figures["start"])), default=(0, ""))[1] \
                or min(((m.start(), label) for label, pattern in BASES for m in [pattern.search(text, region_end)] if m), default=(0, ""))[1]
        if not base:
            continue
        qualifier = next((label for label, pattern in QUALIFIERS if pattern.search(text, max(0, figures["start"] - 25), figures["start"])),
                         "at least" if OR_MORE.match(after) else "")
        # The owners a list of figures is spread over: the nearest list before it that holds this firm, the verb's whole
        # subject winning over a part of it.
        owners_start, _, owners = max(((s, e, units) for s, e, units in lists_of_names
                                       if e <= figures["start"] and any(_same_name(name, n) for unit in units for n in unit)),
                                      default=(hit_start, hit_end, [[n] for n in hit[2]]), key=lambda h: (h[1], len(h[2])))
        index = next((k for k, unit in enumerate(owners) if any(_same_name(name, n) for n in unit)), 0)
        values = figures["values"]
        # A figure's years stay inside its clause: in "...Apple Inc. constituted more than 10%; and in fiscal 2011, revenues
        # from HTC ...", 2011 is HTC's year, not Apple's.
        clause_start = text.rfind(";", 0, figures["start"]) + 1
        years = [int(y) for y in YEAR.findall(after.split(";")[0])] or \
            [int(y) for y in YEAR.findall(text, max(lists[i - 1]["end"] if i else 0, clause_start), figures["start"])]
        # "comprised 43% and 38% of revenues in fiscal 2013 and 2012, respectively": the figures go to the years, not the firms.
        by_year = len(values) > 1 and len(years) == len(values) and bool(YEAR.search(after.split(";")[0]))
        # The threshold holds for each firm only when they are the verb's subject, not "A, B, C and D, three of which accounted".
        from_subject = subject is not None and owners is subject[2]
        for_each = EACH.search(text) or (from_subject and qualifier in ("more than", "at least") and values == [DISCLOSURE_THRESHOLD]
                                         and not TOGETHER.search(text, max(clause_start, owners_start - 40), figures["start"]))
        if len(owners) > 1 and len(values) == len(owners) and not by_year:
            value = values[index]
        elif len(owners) > 1 and (len(values) > 1 or not for_each):
            # One figure, or one a year, for several firms is theirs together; figures that cannot be dealt out are left unread.
            if len(values) == 1 or by_year:
                shared = True
                shared_years += years
            continue
        elif len(values) > 1 and len(years) == len(values):
            value = values[years.index(max(years))]
        else:
            value = values[0]
        label = " ".join(part for part in (qualifier, f"{value}%", base) if part)
        strength = (2.0, float(max(years, default=0)), float(value.split("-")[-1]), float(base == "revenue"))
        if best is None or _stronger(strength, best[1]):
            best = (label, strength)
    if best:
        return best
    threshold = THRESHOLD_BEFORE.search(text, max(0, hit_start - 200), hit_start)
    if threshold and role == "customer":
        value = "10" if threshold.group(2).lower() == "ten" else threshold.group(2)
        qualifier = "at least" if threshold.group(3) or (threshold.group(1) or "").lower() == "at least" else "more than" if threshold.group(1) else ""
        base = min(((m.start(), label) for label, pattern in BASES for m in [pattern.search(threshold.group(0))] if m), default=(0, "revenue"))[1]
        return " ".join(part for part in (qualifier, f"{value}%", base) if part), (2.0, 0.0, float(value), float(base == "revenue"))
    if role in MAJOR and MAJOR[role].search(text):
        return "major", (1.0,)
    # A shared figure's period still dates the link: one shared only for fiscal 2011 is past.
    return ("", (0.0, float(max(shared_years, default=0)))) if shared else ("named", (0.0,))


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
    if intro is None:
        return []
    base_of = "receivables" if re.search(r"receivable", intro, re.IGNORECASE) and not re.search(r"revenue|sales", intro, re.IGNORECASE) \
        else "revenue"
    # A table with its firms under year columns ("2019 2018 2017", then a row of names per rank) is read by its cells.
    if any(TRANSPOSED.match(row.strip()) for row in rows):
        return _transposed_customers(rows, intro, issuer, base_of)
    base = base_of
    own = issuer.lower().split()[0] if issuer else ""
    texts = [row.strip() for row in rows]
    cells = {text: CELL.findall(FOOTNOTE_MARK.sub(" ", text[match.end(1):])) for text in texts if (match := ROW_NAME.match(text)) and match.group(1).strip()}
    columns = Counter(len(c) for c in cells.values() if c).most_common(1)
    columns = columns[0][0] if columns else 0
    below = next((m.group(1) for text in [intro, *texts] if (m := LESS_THAN.search(text))), None)
    found: dict[str, Candidate] = {}
    for text in texts:
        match = ROW_NAME.match(text)
        if not text or ANONYMOUS_ROW.search(text) or not match:
            continue
        for name in _merge_suffixes(_names(match.group(1))):
            if (own and name.lower().split()[0] == own) or name.lower() in found:
                continue
            found[name.lower()] = Candidate(name, "customer", "current", _cell_exposure(cells.get(text, []), columns, intro, base, below), text)
    return list(found.values())


# A firm's name ending in its legal form, the boundary between cells that the table reader joins with spaces.
LEGAL_ENDING = re.compile(r"[A-Z][\w&.'-]*(?:\s+(?!(?:Company\s+)?(?:Limited|Ltd\.|Inc\.|Corporation|Corp\.?|Bhd\.)(?:\s|$))"
                          r"[\w&.,'-]+){0,8}?\s+(?:Company\s+Limited|Co\.,\s+Ltd\.|Limited|Ltd\.|Inc\.|Corporation|Corp\.?|Bhd\.)"
                          r"(?=\s|$)")
TABLE_THRESHOLD = re.compile(r"\b((?:more than|greater than|over|at least)\s+)?(\d{1,3})\s?%", re.IGNORECASE)


def _row_cells(text: str, columns: int) -> list[str] | None:
    """The names in one row of a transposed table: split at legal forms when every name has one, or one name repeated once
    per column ("Apple Apple Apple"). None when the row cannot be split with confidence ("Acme Beta" may be one firm or two)."""
    found = LEGAL_ENDING.findall(text)
    if found and " ".join(found) == " ".join(text.split()):
        return found
    words = text.split()
    for count in range(columns, 1, -1):
        size, rest = divmod(len(words), count)
        if size and not rest and all(words[i * size:(i + 1) * size] == words[:size] for i in range(count)):
            return [" ".join(words[:size])] * count
    return None


def _transposed_customers(rows: list[str], intro: str, issuer: str, base: str) -> list[Candidate]:
    """Customers of a table whose columns are years and whose cells are firms. A firm leading a row is current, assuming, as
    the tables seen do, that a row's empty cells are its last ones, so its first cell is the newest year; a firm never leading
    a row was a major customer only in earlier years, so past. Exposure is the threshold the introduction states. A table with
    a row that cannot be split gives nothing."""
    texts = [row.strip() for row in rows]
    header = next((i for i, text in enumerate(texts) if TRANSPOSED.match(text) and re.search(r"(?:19|20)\d\d", text)), None)
    if header is None:
        return []
    columns = len(re.findall(r"(?:19|20)\d\d", texts[header]))
    threshold = TABLE_THRESHOLD.search(intro)
    exposure = f"{(threshold.group(1) or '').lower()}{threshold.group(2)}% {base}" if threshold else "named"
    own = issuer.lower().split()[0] if issuer else ""
    found: dict[str, Candidate] = {}
    leading: set[str] = set()
    for text in texts[header + 1:]:
        # Footnotes ("* Less than 10%", "(1) Includes ...") and figures are not rows of firms.
        if not text or not text[0].isalpha() or "%" in text or ANONYMOUS_ROW.search(text) or CELL.fullmatch(text):
            continue
        cells = _row_cells(SHORT_FORM.sub("", text), columns)
        # One row read wrongly would misname a firm, so a table with any unreadable row gives nothing and goes to the model.
        if cells is None:
            return []
        names = [name for name in cells if not NOT_A_NAME.intersection(name.lower().split()[:1])]
        if names:
            leading.add(names[0].lower())
        for name in names:
            if (own and name.lower().split()[0] == own) or name.lower() in found:
                continue
            found[name.lower()] = Candidate(name, "customer", "past", exposure, text)
    return [replace(c, status="current") if c.counterparty.lower() in leading else c for c in found.values()]


def _cell_exposure(cells: list[str], columns: int, intro: str, base: str, below: str | None) -> str:
    """The most recent column's figure. A row with more cells than the table has columns starts with a footnote mark ("Toshiba
    ** * * 11 %"); a "*" in a column is the footnote's "less than 10%"; dollar amounts in a table of significant customers mean
    "major"; bare numbers are percentages in a table of percentages ("Apple 14.0 13.3 14.6")."""
    cells = list(cells)
    while len(cells) > columns and cells and cells[0].startswith("*"):
        cells.pop(0)
    if not cells:
        return "named"
    first = cells[0]
    if first.startswith("$"):
        return "major"
    if first.startswith("*"):
        return f"less than {below}% {base}" if below else "named"
    number = re.match(r"\d[\d,]*(?:\.\d+)?", first)
    if number and ("%" in first or PERCENT_TABLE.search(intro)) and "," not in number.group(0) and float(number.group(0)) <= 100:
        return f"{number.group(0)}% {base}"
    return "named"


# "Avnet's revenue accounted for 43%" gives a weight to a customer named elsewhere in the passage; alone it could be a
# segment's revenue, so it never names a customer by itself.
POSSESSIVE_SHARE = re.compile(rf"({NAME})\s?['\u2019]s\s+(?:(?:net|total|worldwide)\s+)?(?:revenues?|sales)\s+{SHARE_VERB}")
ROLE_PATTERNS = (("customer", (*CUSTOMER_PATTERNS, POSSESSIVE_SHARE)), ("supplier", SUPPLIER_PATTERNS), ("competitor", COMPETITOR_PATTERNS),
                 ("partner", PARTNER_PATTERNS))


def _matches(pattern: re.Pattern[str], text: str) -> Iterator[re.Match[str]]:
    """The pattern's matches, but a share match that starts inside a "from" phrase ("revenue from Data Center accounted")
    is skipped and the search resumes one character after its start, so a firm after it in the same list is still tried:
    in "revenues from Samsung Electronics and HTC comprised 26%", HTC. A share match with no list is a run of names that
    no share follows, skipped whole."""
    position = 0
    while (match := pattern.search(text, position)) is not None:
        if pattern is SHARE_SUBJECT and match.group(1) is None:
            position = match.end()
            continue
        if pattern is SHARE_SUBJECT and FROM_PHRASE.search(text[:match.start(1)]):
            position = match.start(1) + 1
            continue
        yield match
        position = max(match.end(), match.start() + 1)


def _agreement_status(sentence: str) -> str:
    return "terminated" if TERMINATED.search(sentence) else "proposed"


def _taken_by_another(text: str, match: re.Match[str], own: str) -> bool:
    """Whether a supply match's taker is a firm other than the issuer, whose name starts with own (SUPPLY_WITHOUT_TAKER): a
    passive agent ("wafers purchased by us from Inotera"), else a possessive just before the match, else the nearest subject
    up to the match's verb in its clause. A capitalised word that is not a name ("Sales", "Total") is passed over."""
    def another(name: str) -> bool:
        names = _names(name)
        return bool(names) and not any(own and n.lower().split()[0] == own for n in names)
    if agent := PASSIVE_AGENT.search(text, match.start(), match.end()):
        return agent.group(1) is not None and another(agent.group(1))
    if (owner := NAMED_POSSESSIVE.search(text, 0, match.start())) and _names(owner.group(1)):
        return another(owner.group(1))
    clause_start = text.rfind(";", 0, match.start()) + 1
    verb_end = match.start() if PARTICIPLE_FROM.match(text, match.start()) else WORD.match(text, match.start()).end()
    actors = [(m.start(), False) for m in ISSUER_ACTOR.finditer(text, clause_start, verb_end)]
    actors += [(m.start(), another(m.group(1))) for m in NAMED_SUBJECT.finditer(text, clause_start, verb_end)
               if _names(m.group(1)) and (m.group("verb") in TAKING_VERBS or text[clause_start:m.start()].rstrip().endswith(","))]
    return max(actors, default=(0, False))[1]


def extract(text: str, issuer: str = "", fiscal_year: int | None = None) -> list[Candidate]:
    """Every candidate in the passage, one per (counterparty, role): customers, suppliers, competitors and partners. Each
    quotes the first sentence that names it, or a later one that gives it a stronger exposure, a current one before a past
    one. With the filing's fiscal year, a share given only for an earlier year is past. The issuer's own name is never a
    counterparty."""
    own = issuer.lower().split()[0] if issuer else ""

    def is_issuer(name: str) -> bool:
        return bool(own) and name.lower().split()[0] == own
    found: list[tuple[Candidate, Strength, bool]] = []
    for sentence in (part.strip() for part in SENTENCE_END.split(text)):
        if not sentence:
            continue
        for variant in dict.fromkeys((sentence, ASIDE.sub("", sentence))):
            hits: list[tuple[str, Any, int, int, list[str]]] = []
            for role, patterns in ROLE_PATTERNS:
                if role == "supplier" and NOT_SUPPLY.search(sentence):
                    continue
                if role in ("customer", "supplier") and ABOUT_A_PERSON.search(sentence):
                    continue
                for pattern in patterns:
                    if pattern is PURCHASED_FROM and SECURITIES.search(sentence):
                        continue
                    for match in _matches(pattern, variant):
                        party = match.groupdict().get("party")
                        if party is not None and party not in ("us", "the Company") and not is_issuer(party):
                            continue
                        if pattern in SUPPLY_WITHOUT_TAKER and _taken_by_another(variant, match, own):
                            continue
                        group = "name" if "name" in pattern.groupindex else 1
                        # Any list can run past a sentence break that SENTENCE_END keeps after "Corp.": "... WIN Semiconductor Corp. We".
                        capture = UNSPLIT_SENTENCE.split(match.group(group))[0]
                        names = [n for n in _merge_suffixes(_names(capture)) if not is_issuer(n)]
                        # A buyer or seller never starts with a legal form: "Ltd. James J" is the tail of a run-on line.
                        if role in ("customer", "supplier"):
                            names = [n for n in names if not LEADING_SUFFIX.match(n)]
                        if role in ("competitor", "partner"):
                            names = [LEADING_SUFFIX.sub("", n) for n in names]
                            names = [n for n in names if not GENERIC_PLURAL.fullmatch(n) and sum(ch.isalpha() for ch in n) >= 2]
                        hits.append((role, pattern, match.start(group), match.end(group), names))
            spans = [(s, e, names) for _, _, s, e, names in hits]
            for role, pattern, start, end, names in hits:
                for name in names:
                    if role in ("customer", "supplier"):
                        exposure, strength = _exposure(variant, role, name, (start, end, names), spans)
                    else:
                        exposure, strength = "named", (0.0,)
                    status = _agreement_status(sentence) if pattern in (AGREEMENT, ACQUISITION) else _status(sentence)
                    status = _period_status(status, role, strength, fiscal_year)
                    found.append((Candidate(name, role, status, exposure, sentence), strength, pattern is POSSESSIVE_SHARE))
    # One per name and role before merging names: the first sentence, unless a later one gives a stronger exposure.
    named = [c for c, _, weight_only in found if not weight_only]
    first: dict[tuple[str, str], tuple[Candidate, Strength]] = {}
    for c, strength, weight_only in found:
        if weight_only and not any(n.role == c.role and _same_name(n.counterparty, c.counterparty) for n in named):
            continue
        key = (c.counterparty.lower(), c.role)
        if key not in first or _better((c, strength), first[key]):
            first[key] = (c, strength)
    return _without_tails(list(first.values()))
