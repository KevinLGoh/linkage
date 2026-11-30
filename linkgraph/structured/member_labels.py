"""The labels a filing's label linkbase (its EX-101.LAB document) gives its elements, read by edgartools from bytes the
caller holds: "Apple Inc. [Member]" for crus:AppleIncMember.

edgartools is reached through the adapter's `_library`, so its version pin holds here as it does there.
"""

from __future__ import annotations

import importlib
import re
from typing import Mapping

from . import edgartools

MEMBER_SUFFIX = re.compile(r"\s*\[Member\]\s*$")


def standard_labels(linkbase: bytes) -> dict[str, str]:
    """Each element's standard English label, under the element id its locator points to, such as crus_AppleIncMember."""
    edgartools._library()
    parser = importlib.import_module("edgar.xbrl.parsers.labels")
    standard = importlib.import_module("edgar.xbrl.core").STANDARD_LABEL
    catalog: dict = {}
    parser.LabelsParser(catalog).parse_labels_content(linkbase.decode("utf-8-sig", errors="replace"))
    return {element: entry.labels[standard] for element, entry in catalog.items() if entry.labels.get(standard)}


def member_label(member: str, labels: Mapping[str, str]) -> str | None:
    """The standard label of a prefixed member name, less its " [Member]", or None where the linkbase has none for it.

    A schema conventionally gives an element the id prefix_LocalName. Where it does not, the one id that is the local name
    or ends in _LocalName is taken; with none, or several, the member has no label here."""
    prefix, _, local = member.rpartition(":")
    label = labels.get(f"{prefix}_{local}")
    if label is None:
        found = [text for element, text in labels.items() if element == local or element.endswith(f"_{local}")]
        label = found[0] if len(found) == 1 else None
    return MEMBER_SUFFIX.sub("", label).strip() or None if label else None
