"""Check one truth file against its pinned bytes, whatever its split.

    python3 -m linkgraph.annotation.check_labels path/to/<accession>.json

`check_truth` refuses holdout filings so that development work cannot read them. This is for the person writing holdout
labels, who must be able to see that each label's text really is in the filing. Like `check_truth` it uses no parser under
benchmark: text is compared after stripping tags and whitespace. It imports nothing from `documents/blocks/` or `documents/passages/`."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from ..sources.sec.delivery import content_sha256
from .check_truth import _anchor_problems, document_text, repeated_pattern, squeeze

ROOT = Path(__file__).resolve().parent
FIELDS = ("accession", "slot", "documents", "anchors", "section_boundaries")


def problems(truth: dict[str, Any], root: Path = ROOT) -> list[str]:
    missing = [name for name in FIELDS if name not in truth]
    if missing:
        return [f"missing fields: {missing}"]
    slots = json.loads((root / "manifest.json").read_text(encoding="utf-8"))["slots"]
    slot = slots.get(truth["slot"])
    if slot is None or slot.get("accession") != truth["accession"]:
        return ["slot and accession are not a pinned filing"]
    pinned = {d["name"]: d for d in slot["documents"]}
    found: list[str] = []
    texts: dict[str, str] = {}
    for name, digest in truth["documents"].items():
        document = pinned.get(name)
        if document is None or document["sha256"] != digest:
            found.append(f"{name}: not the pinned document")
            continue
        raw = (root / document["path"]).read_bytes()
        if content_sha256(raw) != document.get("content_sha256", digest):
            found.append(f"{name}: local bytes differ from the pin")
            continue
        texts[name] = document_text(raw)
    for anchor in truth["anchors"]:
        text = texts.get(anchor.get("document"))
        label = str(anchor.get("text") or anchor.get("starts_with") or anchor.get("before") or "")[:50]
        if text is None:
            found.append(f"anchor names an unusable document: {anchor.get('document')!r}")
            continue
        found += [f"{anchor['document']}: {p}" for p in _anchor_problems(anchor, text)]
        # Where a label is matched by its first occurrence, a second occurrence makes the label ambiguous.
        if anchor.get("kind") == "order":
            for side in ("before", "after"):
                if text.count(squeeze(anchor[side])) != 1:
                    found.append(f"{anchor['document']}: order text must occur exactly once: {anchor[side][:50]!r}")
        if anchor.get("kind") == "repeated" and not _anchor_problems(anchor, text):
            in_source = len(repeated_pattern(anchor).findall(text))
            if in_source < anchor["occurrences"]:
                found.append(f"{anchor['document']}: fewer copies in the source than labelled: {label!r}")
    for boundary in truth["section_boundaries"]:
        text = texts.get(boundary.get("document"))
        if text is None:
            found.append(f"{boundary.get('item')}: boundary names an unusable document")
        elif squeeze(boundary["first_block_starts_with"]) not in text:
            found.append(f"{boundary['item']}: boundary text not found")
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("truth", type=Path)
    args = parser.parse_args(argv)
    truth = json.loads(args.truth.read_text(encoding="utf-8"))
    found = problems(truth)
    kinds = Counter(a.get("kind") for a in truth.get("anchors", []))
    print(f"{'ok' if not found else 'FAILED'}  {args.truth.name}: {dict(sorted(kinds.items()))} boundaries {len(truth.get('section_boundaries', []))}")
    for problem in found:
        print(f"    {problem}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
