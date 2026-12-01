"""The marks a filing sets in superscript straight after a word, such as the footnote mark in "Arris<sup>1</sup>", so a
name copied with its mark ("Arris1") can be read without it.

The marks come from the document's own markup: an element HTML calls superscript (`<sup>`, or any element styled
`vertical-align: super`). They are read from the same tree the source index is built from, beside the index rather than
in it, so the index's pinned output and every passage id stay as they are."""

from __future__ import annotations

from typing import Iterator, Mapping

from ..sources.sec.delivery import without_delivery_script
from .tree import Element, build_tree, texts


def _elements(root: Element) -> Iterator[Element]:
    waiting = [root]
    while waiting:
        element = waiting.pop()
        yield element
        waiting.extend(child for child in reversed(element.children) if isinstance(child, Element))


def _superscript(element: Element) -> bool:
    style = "".join(element.attrs.get("style", "").lower().split())
    return element.tag == "sup" or "vertical-align:super" in style


def marked_words(raw: bytes) -> dict[str, str]:
    """Each word that a superscript follows, as read with its mark, mapped to the word alone: {"Arris1": "Arris"}. A mark set
    after a space belongs to no word and is left out."""
    content, _ = without_delivery_script(raw)
    root = build_tree(content)
    # The text stream joins cells and blocks with no space between them, so the word is taken from the one text node
    # that ends where the mark starts, never across an element boundary.
    ending_at = {node.end: node.text for node in texts(root)}
    out: dict[str, str] = {}
    for element in _elements(root):
        if not _superscript(element):
            continue
        nodes = list(texts(element))
        mark = "".join(node.text for node in nodes).strip()
        before = ending_at.get(nodes[0].start, "") if nodes else ""
        word = before.split()[-1] if before.strip() and not before[-1].isspace() else ""
        if mark and word:
            out[word + mark] = word
    return out


def unmarked(name: str, marks: Mapping[str, str]) -> str:
    """The name without a superscript mark the document sets after its last word, or the name as it is."""
    words = name.rstrip().split(" ")
    last = words[-1] if words else ""
    if last in marks:
        return " ".join([*words[:-1], marks[last]])
    return name
