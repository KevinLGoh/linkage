"""Heading hierarchy within a section, from styling alone. A style first seen below the current heading nests under it; a
style already on the stack closes everything beneath it. No level is assumed from a font size or a heading's wording."""

from __future__ import annotations

from typing import Any, Mapping


def style_of(text: str, signals: Mapping[str, Any]) -> tuple:
    letters = [c for c in text if c.isalpha()]
    return (signals.get("font_size", ""), bool(signals.get("bold")), bool(signals.get("italic")),
            bool(signals.get("underline")), bool(letters) and all(c.isupper() for c in letters))


class HeadingStack:
    def __init__(self, root: str) -> None:
        self.root = root
        self.stack: list[tuple[tuple, str]] = []

    def enter(self, text: str, style: tuple) -> None:
        for depth, (seen, _) in enumerate(self.stack):
            if seen == style:
                del self.stack[depth:]
                break
        self.stack.append((style, text))

    def path(self) -> tuple[str, ...]:
        return (self.root, *(text for _, text in self.stack))
