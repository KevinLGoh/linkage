"""Lines that repeat in a filing, read from its raw bytes, as a worklist for `repeated` labels
(docs/foundation/REPEATED_LINES.md).

    python3 -m linkgraph.annotation.repeated_lines path/to/document.htm                  # the worklist
    python3 -m linkgraph.annotation.repeated_lines path/to/document.htm --context        # and what surrounds each copy
    python3 -m linkgraph.annotation.repeated_lines path/to/document.htm --around 1504254 # the lines near a byte offset
    python3 -m linkgraph.annotation.repeated_lines path/to/document.htm --grep "^Item 1" # visible lines matching a pattern
    python3 -m linkgraph.annotation.repeated_lines path/to/document.htm --raw 1504254    # the markup at a byte offset

A `T` beside a line means it sits inside a <table> element. Filings also use tables for layout, so that is a prompt to look
at the markup, not a verdict that the line is a table cell.

This is how labels for the page-furniture rule are chosen without the rule: nothing here imports `documents/blocks/`, and the
output says nothing about page breaks. It prints each repeated line, how often it occurs and where, so a person can read
every copy in the source and decide whether it is the filing's text or a running header or footer.

The worklist order is fixed before any holdout filing is seen: the `top` most frequent lines, then `sample` more drawn
from the rest with a fixed seed."""

from __future__ import annotations

import argparse
import bisect
import html
import random
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

MINIMUM = 4          # the rule looks at lines that occur at least four times
LONGEST = 160        # and are at most 160 characters long
SEED = 20261105
_NON_VISIBLE = re.compile(rb"<(head|script|style|ix:header)\b.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
_LINE_END = re.compile(rb"</(?:p|div|td|th|tr|li|h[1-6]|table|title|center|blockquote)\s*>|<br\s*/?>|<hr\b[^>]*>",
                       re.IGNORECASE)
_TAG = re.compile(r"<[^>]*>")
_SPACE = re.compile(r"[\s ​﻿]+")


def lines(raw: bytes) -> list[tuple[int, str]]:
    """Visible lines with the byte offset each starts at. Hidden elements are blanked, not cut, so offsets stay true."""
    body = _NON_VISIBLE.sub(lambda m: b" " * len(m.group()), raw)
    out: list[tuple[int, str]] = []
    position = 0
    for end in [*(m.span() for m in _LINE_END.finditer(body)), (len(body), len(body))]:
        text = _SPACE.sub(" ", html.unescape(_TAG.sub("", body[position:end[0]].decode("utf-8", "replace")))).strip()
        if text:
            out.append((position, text))
        position = end[1]
    return out


def repeated(raw: bytes, minimum: int = MINIMUM, longest: int = LONGEST) -> list[dict[str, Any]]:
    """Repeated lines, most frequent first. Lines that differ only in their digits are one entry."""
    groups: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for offset, text in lines(raw):
        if len(text) <= longest and any(c.isalpha() for c in text):
            groups[re.sub(r"[0-9]+", "#", text)].append((offset, text))
    found = [{"shape": shape, "count": len(copies), "digits": "any" if len({t for _, t in copies}) > 1 else "exact",
              "text": copies[0][1], "offsets": [o for o, _ in copies]}
             for shape, copies in groups.items() if len(copies) >= minimum]
    return sorted(found, key=lambda entry: (-entry["count"], entry["shape"]))


def worklist(raw: bytes, top: int = 10, sample: int = 10, seed: int = SEED) -> list[dict[str, Any]]:
    """The lines to label, in order: the `top` most frequent, then `sample` of the rest in a seeded order."""
    found = repeated(raw)
    rest = found[top:]
    random.Random(seed).shuffle(rest)
    return found[:top] + rest[:sample]


_TABLE_TAG = re.compile(rb"<(/?)table\b", re.IGNORECASE)


def table_spans(raw: bytes) -> list[tuple[int, int]]:
    """Byte ranges covered by an outermost <table> element."""
    spans: list[tuple[int, int]] = []
    depth = start = 0
    for match in _TABLE_TAG.finditer(raw):
        if not match.group(1):
            if depth == 0:
                start = match.start()
            depth += 1
        elif depth:
            depth -= 1
            if depth == 0:
                spans.append((start, match.end()))
    if depth:
        spans.append((start, len(raw)))
    return spans


def in_table(spans: list[tuple[int, int]], offset: int) -> bool:
    at = bisect.bisect_right(spans, (offset, len(spans) and spans[-1][1] + 1)) - 1
    return at >= 0 and spans[at][0] <= offset < spans[at][1]


def neighbours(raw: bytes, offsets: list[int]) -> list[tuple[int, str, str]]:
    """For each copy, the visible line before it and the one after: enough to read a copy where it stands."""
    found = lines(raw)
    index = {offset: i for i, (offset, _) in enumerate(found)}
    return [(offset, found[index[offset] - 1][1] if index[offset] else "",
             found[index[offset] + 1][1] if index[offset] + 1 < len(found) else "") for offset in offsets]


def around(raw: bytes, offset: int, span: int = 12) -> list[tuple[int, str]]:
    """The visible lines on either side of a byte offset."""
    found = lines(raw)
    at = next((i for i, (start, _) in enumerate(found) if start >= offset), len(found) - 1)
    return found[max(0, at - span):at + span + 1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("document", type=Path)
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--sample", type=int, default=10)
    parser.add_argument("--context", action="store_true", help="show the line before and after every copy")
    parser.add_argument("--around", type=int, metavar="BYTE", help="show the visible lines near a byte offset instead")
    parser.add_argument("--grep", metavar="PATTERN", help="show the visible lines matching a pattern instead")
    parser.add_argument("--raw", type=int, metavar="BYTE", help="show the markup around a byte offset instead")
    parser.add_argument("--width", type=int, default=90, help="characters of each line to show")
    args = parser.parse_args(argv)
    raw = args.document.read_bytes()
    spans = table_spans(raw)

    def mark(offset: int) -> str:
        return "T" if in_table(spans, offset) else " "

    if args.raw is not None:
        print(raw[max(0, args.raw - 600):args.raw + 900].decode("utf-8", "replace"))
        return 0
    if args.around is not None:
        for offset, text in around(raw, args.around):
            print(f"{offset:9d} {mark(offset)} {text[:args.width * 20]}")
        return 0
    if args.grep:
        pattern = re.compile(args.grep)
        for offset, text in lines(raw):
            if pattern.search(text):
                print(f"{offset:9d} {mark(offset)} {text[:args.width * 2]}")
        return 0
    for entry in worklist(raw, args.top, args.sample):
        inside = sum(in_table(spans, offset) for offset in entry["offsets"])
        print(f"{entry['count']:4d}  digits={entry['digits']:5}  in <table>: {inside} of {entry['count']}  {entry['text']}")
        if not args.context:
            print(f"      at bytes {entry['offsets']}")
            continue
        for offset, before, after in neighbours(raw, entry["offsets"]):
            print(f"      {offset:9d} {mark(offset)} {before[-args.width:]!r}  ->  {after[:args.width]!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
