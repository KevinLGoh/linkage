"""Subsidiaries listed in an EX-21 exhibit, each as a name with its jurisdiction where the line gives one.

A list laid out as a table gives a name cell per row. A list of lines puts name and jurisdiction on one line ("Broadcom
Bermuda LP Bermuda"), so a known jurisdiction is split off its end. Titles, column labels and file names are not entities."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ..sources.sec import delivery
from ..tables import reader

TITLE = re.compile(r"(?:ex-?\s?\d|exhibit\b|(?:list of )?(?:significant )?subsidiaries\b|name\b|jurisdiction\b|state or\b|"
                   r"country\b|[\w.-]+\.(?:html?|txt)$|\d+$|as of\b|the names of\b)", re.IGNORECASE)
STATES = """Alabama Alaska Arizona Arkansas California Colorado Connecticut Delaware Florida Georgia Hawaii Idaho Illinois Indiana
Iowa Kansas Kentucky Louisiana Maine Maryland Massachusetts Michigan Minnesota Mississippi Missouri Montana Nebraska Nevada
Ohio Oklahoma Oregon Pennsylvania Tennessee Texas Utah Vermont Virginia Washington Wisconsin Wyoming""".split()
PLACES = STATES + [
    "New Hampshire", "New Jersey", "New Mexico", "New York", "North Carolina", "North Dakota", "Rhode Island", "South Carolina",
    "South Dakota", "West Virginia", "District of Columbia", "United States", "United States of America", "U.S.A.", "USA", "U.S.",
    "Cayman Islands", "British Virgin Islands", "Bermuda", "Canada", "Mexico", "Brazil", "Argentina", "Chile", "Ireland",
    "United Kingdom", "England", "Scotland", "England and Wales", "Netherlands", "The Netherlands", "Belgium", "Luxembourg",
    "France", "Germany", "Switzerland", "Austria", "Italy", "Spain", "Portugal", "Sweden", "Norway", "Denmark", "Finland",
    "Poland", "Czech Republic", "Hungary", "Romania", "Russia", "Israel", "Turkey", "India", "China", "People's Republic of China",
    "PRC", "Hong Kong", "Taiwan", "Republic of China", "Japan", "Korea", "South Korea", "Republic of Korea", "Singapore",
    "Malaysia", "Thailand", "Philippines", "Vietnam", "Indonesia", "Australia", "New Zealand", "Mauritius", "Cyprus",
    "Barbados", "Labuan", "Scotland", "Ukraine", "Costa Rica",
]
# Longest first, so "United States of America" is split off before "America" could be.
JURISDICTION = re.compile(r"[,(\s]+(" + "|".join(re.escape(p) for p in sorted(PLACES, key=len, reverse=True)) + r")\)?\.?$",
                          re.IGNORECASE)


@dataclass(frozen=True)
class Subsidiary:
    name: str
    jurisdiction: str
    line: str                  # the row or line it came from, for the quote


NUMBERING = re.compile(r"^\(?\d{1,3}[.)]\s+")
FOOTNOTE = re.compile(r"\s*\(\d\)|\s*\*+")
# A footnote mark before a name, as the table reader now shows it: "i Applied Materials 2 LLC", "(a) Atmel Sarl".
LEADING_MARK = re.compile(r"^(?:[ivx]{1,4}|[a-z]|\([a-z0-9]{1,3}\)|\*+|[\u2020\u2021\u00a7])\s+(?=[A-Z0-9])")
# "UCT Thermal Solutions, Inc. (a Delaware corporation)"
ASIDE = re.compile(r"\s*\(an? ([A-Z][\w.' ]+?) (?:company|corporation|limited liability company|partnership|limited company)\)", re.IGNORECASE)


def _split(line: str) -> tuple[str, str]:
    line = FOOTNOTE.sub("", NUMBERING.sub("", LEADING_MARK.sub("", line)))
    aside = ASIDE.search(line)
    if aside:
        return line[:aside.start()].strip(" ,."), aside.group(1)
    match = JURISDICTION.search(line)
    if not match or match.start() == 0:
        return line.strip(" ,."), ""
    name, place = line[:match.start()], match.group(1)
    # "Delaware, U.S.": a state before a comma and a country is part of the jurisdiction.
    if "," in line[match.start():match.start(1)]:
        inner = JURISDICTION.search(name.rstrip(" ,"))
        if inner and inner.start() > 0:
            name, place = name.rstrip(" ,")[:inner.start()], f"{inner.group(1)}, {place}"
    return name.strip(" ,."), place


def subsidiaries(raw: bytes, document: Any, registrant: str = "") -> list[Subsidiary]:
    """Every listed entity, from the exhibit's tables where they hold rows with a name and a second cell, else its lines."""
    content, _ = delivery.without_delivery_script(raw)
    found: list[Subsidiary] = []
    for start, end in reader.table_intervals(content):
        view = reader.read_table(content, start, end, document.encoding)
        for row in (view.rows if view else ()):
            cells = [c.strip() for c in row if c and c.strip()]
            if len(cells) >= 2 and not TITLE.match(cells[0]):
                name, aside = _split(cells[0])
                found.append(Subsidiary(name, aside or cells[-1], reader.row_text(row)))
    lines = [b.text.strip() for b in document.blocks if b.block_type in ("heading", "text", "paragraph")]
    own = registrant.lower().split()[0] if registrant else ""
    from_lines = []
    for line in dict.fromkeys(lines):
        if not 0 < len(line) < 200 or TITLE.match(line):
            continue
        name, place = _split(line)
        # The registrant's own name heads most lists; a line that is only that name is its title, not an entity.
        if not name or (own and line.lower().startswith(own) and not place):
            continue
        from_lines.append(Subsidiary(name, place, line))
    # A list in layout tables shows its rows as lines too; the larger reading is the fuller one.
    return found if len(found) >= len(from_lines) else from_lines
