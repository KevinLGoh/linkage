"""Check a relationship labelling sheet (ANNOTATION.md): syntax, allowed values, and that each quote is in its filing.

    python3 -m linkgraph.annotation.check_relations [SHEET]                 # default labels/relations_dev.csv
    python3 -m linkgraph.annotation.check_relations SHEET --compare OTHER   # where two annotators disagree

It checks that labels are usable, not that they are right. A quote is compared after stripping tags and whitespace, as
check_truth does, so no parser under benchmark decides whether it is in the filing."""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .check_truth import document_text, squeeze
from .fetch_semis import ALL_MANIFEST_NAME, MANIFEST_NAME

ROOT = Path(__file__).resolve().parent
DEFAULT_SHEET = ROOT / "labels" / "relations_dev.csv"
ROLES = {"customer", "supplier", "subsidiary", "parent", "competitor", "partner"}
STATUSES = {"current", "past", "terminated", "proposed", "negated", "unclear"}
ENTRY_SEPARATOR = ";;"


@dataclass(frozen=True)
class Relation:
    counterparty: str
    role: str
    status: str
    exposure: str
    quote: str

    def key(self) -> tuple[str, str]:
        return (self.counterparty.lower(), self.role)


# A sentence that runs across a page break has the page number and "Table of Contents" inside it in the filing, which the
# parser removes from the passage. A quote not found in the filing as it is, is looked for again without them.
PAGE_FURNITURE = re.compile(r"\d{1,4}TableofContents|TableofContents")


def without_furniture(squeezed: str) -> str:
    return PAGE_FURNITURE.sub("", squeezed)


def parse(cell: str) -> list[Relation] | None:
    """The relations in a `relationships` cell; [] for `none`, None for a row not yet labelled. Raises ValueError."""
    cell = cell.strip()
    if not cell:
        return None
    if cell.lower() == "none":
        return []
    out = []
    for entry in cell.split(ENTRY_SEPARATOR):
        fields = [f.strip() for f in entry.split("|")]
        if len(fields) != 5:
            raise ValueError(f"needs 5 fields separated by '|', got {len(fields)}: {entry.strip()[:60]!r}")
        counterparty, role, status, exposure, quote = fields
        if not counterparty:
            raise ValueError("counterparty is empty")
        if role not in ROLES:
            raise ValueError(f"role {role!r} is not one of {sorted(ROLES)}")
        if status not in STATUSES:
            raise ValueError(f"status {status!r} is not one of {sorted(STATUSES)}")
        if not quote:
            raise ValueError("quote is empty")
        out.append(Relation(counterparty, role, status, exposure, quote))
    return out


def read_sheet(path: Path) -> list[dict[str, str]]:
    # utf-8-sig: a sheet saved by Excel starts with a byte-order mark.
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def pinned_slots(root: Path) -> dict[str, dict]:
    """Every pinned filing by slot, from the sampled manifest and, once fetched, the all-years one, which the fresh holdout
    draws from. A filing in both has the same slot and pins in each."""
    slots: dict[str, dict] = {}
    for name in (ALL_MANIFEST_NAME, MANIFEST_NAME):
        path = root / name
        if path.exists():
            slots.update(json.loads(path.read_text(encoding="utf-8"))["slots"])
    return slots


def _document_texts(root: Path) -> Callable[[str, str], str]:
    """A reader of each pinned document's squeezed text, by slot and name, reading each file once."""
    manifest = pinned_slots(root)
    texts: dict[tuple[str, str], str] = {}

    def text(slot: str, name: str) -> str:
        if (slot, name) not in texts:
            document = next(d for d in manifest[slot]["documents"] if d["name"] == name)
            texts[(slot, name)] = document_text((root / document["path"]).read_bytes())
        return texts[(slot, name)]
    return text


def problems(rows: list[dict[str, str]], root: Path = ROOT) -> tuple[list[str], int]:
    """Problems found, and how many rows are labelled."""
    text_of = _document_texts(root)
    found, labelled = [], 0
    for row in rows:
        try:
            relations = parse(row.get("relationships", ""))
        except ValueError as exc:
            found.append(f"{row['row_id']}: {exc}")
            continue
        if relations is None:
            continue
        labelled += 1
        passage = squeeze(row["text"])
        for relation in relations:
            if row["frame"] == "ex21":
                if relation.role != "subsidiary" or not relation.quote.isdigit():
                    found.append(f"{row['row_id']}: a subsidiary-list row takes 'subsidiaries | subsidiary | current | | <count>'")
                continue
            quote = squeeze(relation.quote)
            if quote not in passage:
                found.append(f"{row['row_id']}: quote is not in the passage: {relation.quote[:60]!r}")
            elif quote not in text_of(row["slot"], row["document"]) and quote not in without_furniture(text_of(row["slot"], row["document"])):
                found.append(f"{row['row_id']}: quote is not in the pinned filing: {relation.quote[:60]!r}")
    return found, labelled


def compare(mine: list[dict[str, str]], other: list[dict[str, str]]) -> list[str]:
    """Rows both annotators labelled where the (counterparty, role) pairs or their statuses differ."""
    theirs = {r["row_id"]: r for r in other}
    out = []
    for row in mine:
        if row["row_id"] not in theirs:
            continue
        try:
            a, b = parse(row["relationships"]), parse(theirs[row["row_id"]]["relationships"])
        except ValueError:
            continue
        if a is None or b is None:
            continue
        left, right = {r.key(): r.status for r in a}, {r.key(): r.status for r in b}
        if left != right:
            out.append(f"{row['row_id']}: {sorted(left.items())} vs {sorted(right.items())}")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sheet", type=Path, nargs="?", default=DEFAULT_SHEET)
    parser.add_argument("--compare", type=Path, help="a second annotator's sheet with the same rows")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    rows = read_sheet(args.sheet)
    if args.compare:
        disagreements = compare(rows, read_sheet(args.compare))
        print("\n".join(disagreements) or "No disagreements.")
        print(f"{len(disagreements)} row(s) disagree.")
        return 0
    found, labelled = problems(rows, args.root)
    print("\n".join(found))
    print(f"{labelled} of {len(rows)} rows labelled, {len(found)} problem(s).")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
