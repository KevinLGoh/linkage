"""A stand-in for edgartools in tests: hand-made section hints read from a synthetic filing's own "Item N." headings.

The pipeline asks edgartools for a document's sections and tables. Tests of what is built on the pipeline must run
without the library, so they put `asked` in the place of `linkgraph.pipeline._asked`."""

import re

from linkgraph.parsing import build_index
from linkgraph.structured.edgartools import SectionHint, SectionHints

_ITEM = re.compile(r"Item\s+(\d{1,2}[A-C]?)\.(\d\d)?", re.IGNORECASE)


def alnum(text: str) -> str:
    return "".join(c for c in text if c.isalnum())


def item_hints(raw: bytes, form: str) -> SectionHints:
    """A hint for each block that opens with "Item N.", named as edgartools names an item and placed by its opening text."""
    blocks = build_index(raw, "document.htm").blocks
    hints = []
    for at, block in enumerate(blocks):
        found = _ITEM.match(block.text)
        if found:
            name = f"item_{found.group(1).lower()}{found.group(2) or ''}"
            hints.append(SectionHint(name, "pattern", None, alnum("".join(b.text for b in blocks[at:at + 3]))[:48]))
    return SectionHints("edgartools", "6.4.0", form, tuple(hints), ())


def asked(raw: bytes, form: str, sections: bool = True, cache: bool = False):
    """What `pipeline._asked` returns, with the sections of `item_hints` and no table hints."""
    return (item_hints(raw, form) if sections else None, None), ()
