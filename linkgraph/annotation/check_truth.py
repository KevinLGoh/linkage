"""Integrity check for benchmark ground truth (design section 10).

Checks that labels are usable, not that a parser is right: each truth file binds to pinned development bytes, and every
anchor's text really occurs in its document. Text is compared after stripping tags with a regular expression and
removing all whitespace, so no parser under benchmark decides what a label means. Holdout truth is refused.

    python3 -m linkgraph.annotation.check_truth"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path
from typing import Any

from ..sources.sec.delivery import content_sha256

ANCHOR_KINDS = {"heading", "paragraph", "list_item", "footnote", "fine_print", "table_note", "page_artifact", "order",
                "absent", "repeated"}
_TAG = re.compile(r"<[^>]*>")
_SPACE = re.compile(r"[\s ​﻿]+")


def squeeze(text: str) -> str:
    """Text with all whitespace removed, so anchors compare across source line wrapping."""
    return _SPACE.sub("", text)


def document_text(raw: bytes) -> str:
    return squeeze(html.unescape(_TAG.sub("", raw.decode("utf-8", "replace"))))


def repeated_pattern(anchor: dict[str, Any]) -> re.Pattern[str]:
    """A `repeated` label as a pattern over squeezed text. With `"digits": "any"` each run of digits matches any run, for
    lines that carry a page number or a year."""
    text = re.escape(squeeze(anchor["text"]))
    return re.compile(re.sub(r"[0-9]+", "[0-9]+", text) if anchor.get("digits") == "any" else text)


def _repeated_problems(anchor: dict[str, Any], text: str) -> list[str]:
    """`occurrences` is how many times the line stands alone in the filing, and `content` is how many of those are the
    filing's own text. The rest are running headers or footers. Both are counted by reading, so only their bounds are
    checked here: the text must occur in the source at least `occurrences` times."""
    label = str(anchor.get("text", ""))[:50]
    occurrences, content = anchor.get("occurrences"), anchor.get("content")
    if not label or anchor.get("digits", "exact") not in ("exact", "any"):
        return [f"repeated label needs text, and digits of 'exact' or 'any': {label!r}"]
    if type(occurrences) is not int or type(content) is not int or occurrences < 2 or not 0 <= content <= occurrences:
        return [f"repeated label needs occurrences >= 2 and 0 <= content <= occurrences: {label!r}"]
    in_source = len(repeated_pattern(anchor).findall(text))
    return [] if in_source >= occurrences else [f"repeated text occurs {in_source} times, labelled {occurrences}: {label!r}"]


def _anchor_problems(anchor: dict[str, Any], text: str) -> list[str]:
    kind = anchor.get("kind")
    if kind not in ANCHOR_KINDS:
        return [f"unknown anchor kind {kind!r}"]
    if kind == "repeated":
        return _repeated_problems(anchor, text)
    if kind == "order":
        before, after = text.find(squeeze(anchor["before"])), text.find(squeeze(anchor["after"]))
        if before < 0 or after < 0:
            return [f"order text not found: {anchor['before'][:50]!r} or {anchor['after'][:50]!r}"]
        return [] if before < after else [f"order is reversed: {anchor['before'][:50]!r}"]
    if kind == "absent":
        # An exclusion is only meaningful if the text exists in the source to be excluded.
        return [] if squeeze(anchor["text"]) in text else [f"absent text not in source: {anchor['text'][:50]!r}"]
    if "text" in anchor:
        return [] if squeeze(anchor["text"]) in text else [f"text not found: {anchor['text'][:50]!r}"]
    start = text.find(squeeze(anchor["starts_with"]))
    if start < 0:
        return [f"start not found: {anchor['starts_with'][:50]!r}"]
    if text.find(squeeze(anchor["ends_with"]), start) < 0:
        return [f"end not found after start: {anchor['ends_with'][:50]!r}"]
    return []


def check_file(root: Path, path: Path, slots: dict[str, Any]) -> list[str]:
    truth = json.loads(path.read_text(encoding="utf-8"))
    entries = [e for e in slots.values() if e.get("accession") == truth.get("accession")]
    if not entries:
        return ["accession is not in the manifest"]
    if any(e["split"] != "development" for e in entries):
        return ["truth for a holdout filing is refused"]
    pinned = {d["name"]: d for e in entries for d in e["documents"]}
    problems: list[str] = []
    texts: dict[str, str] = {}
    for name, digest in truth["documents"].items():
        document = pinned.get(name)
        if document is None or document["sha256"] != digest:
            problems.append(f"{name}: not the pinned document")
            continue
        raw = (root / document["path"]).read_bytes()
        if content_sha256(raw) != document.get("content_sha256", digest):
            problems.append(f"{name}: local bytes differ from the pin")
            continue
        texts[name] = document_text(raw)
    for anchor in truth.get("anchors", []):
        if anchor.get("document") not in truth["documents"]:
            problems.append(f"anchor names an unlisted document: {anchor.get('document')!r}")
        elif anchor["document"] in texts:
            problems += [f"{anchor['document']}: {p}" for p in _anchor_problems(anchor, texts[anchor["document"]])]
    for boundary in truth.get("section_boundaries", []):
        text = texts.get(boundary.get("document"))
        if text is None:
            problems.append(f"{boundary.get('item')}: boundary names an unusable document")
        elif squeeze(boundary["first_block_starts_with"]) not in text:
            problems.append(f"{boundary['item']}: boundary text not found")
    return problems


def check(root: Path) -> int:
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    paths = sorted((root / "truth").glob("*.json"))
    bad = 0
    for path in paths:
        problems = check_file(root, path, manifest["slots"])
        truth = json.loads(path.read_text(encoding="utf-8"))
        print(f"{'ok' if not problems else 'FAILED':7} {path.name}: {len(truth.get('anchors', []))} anchors, "
              f"{len(truth.get('section_boundaries', []))} boundaries")
        for problem in problems:
            print(f"        {problem}")
        bad += bool(problems)
    print(f"{len(paths)} truth file(s), {bad} with problems.")
    return 1 if bad or not paths else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    return check(parser.parse_args(argv).root)


if __name__ == "__main__":
    sys.exit(main())
