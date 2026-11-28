"""Text-fragment links (`#:~:text=`) that open a filing on sec.gov at a claim's quote.

The generator follows Chromium's (`TextFragmentSelectorGenerator`): an exact selector for a quote within one block of up to
300 characters, else a range of a start and an end phrase grown from 3 words to at most 10, then up to 10 words of
context before or after when the phrases alone are found elsewhere first. Every candidate is passed to `resolve`, a finder
with a browser's matching rules (case-insensitive, whole words, runs of white space as one space, no phrase across a block
boundary, the first match in document order), and is kept only if it lands exactly on the quote's place.

That place is the first occurrence of the quote's words in the document, block boundaries allowed between them: the
stored passage ids belong to an earlier id scheme and cannot be mapped to positions, so a quote repeated word for word in
one filing points at its first copy. The document's text is a regular-expression reading of the saved HTML, so a browser
can still disagree on a page whose markup the reading gets wrong. A quote with no verified selector gets one from its
first words and is marked unchecked."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from urllib.parse import quote as percent

BLOCKS = ("address", "article", "aside", "blockquote", "br", "caption", "dd", "div", "dl", "dt", "figcaption", "figure",
          "footer", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol", "p", "pre", "section",
          "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul")
HIDDEN = re.compile(r"<(script|style|head|title|ix:header)\b.*?</\1\s*>", re.I | re.S)
COMMENT = re.compile(r"<!--.*?-->", re.S)
BLOCK_TAG = re.compile(r"</?(?:%s)\b[^>]*>" % "|".join(BLOCKS), re.I)
TAG = re.compile(r"<[^>]*>")
SOURCE_SPACE = re.compile(r"\s+")
SPACE = re.compile(r"[^\S\n]+")
BREAKS = re.compile(r"\s*\n[\s\n]*")
# Chromium's defaults at the revision studied; they are its implementation choices, not the specification's.
MAX_EXACT = 300
RANGE_WORDS = (3, 10)
CONTEXT_WORDS = (3, 10)
FALLBACK_WORDS = 6


def document_text(markup: str) -> str:
    """The visible text of an HTML document, white space collapsed to single spaces and each block on its own line."""
    # The source's own line breaks are only white space; a block boundary comes from markup alone.
    text = COMMENT.sub(" ", HIDDEN.sub(" ", SOURCE_SPACE.sub(" ", markup)))
    text = TAG.sub("", BLOCK_TAG.sub("\n", text))
    text = SPACE.sub(" ", html.unescape(text))
    return BREAKS.sub("\n", text).strip()


@dataclass(frozen=True)
class Selector:
    start: str
    end: str | None = None
    prefix: str | None = None
    suffix: str | None = None

    def directive(self) -> str:
        parts = ([encode(self.prefix) + "-"] if self.prefix else []) + [encode(self.start)] \
            + ([encode(self.end)] if self.end else []) + (["-" + encode(self.suffix)] if self.suffix else [])
        return "text=" + ",".join(parts)


@dataclass(frozen=True)
class Placed:
    """A quote's selector, and whether it was checked to resolve to the quote's place in the saved document."""
    selector: Selector
    located: bool


def _word(char: str) -> bool:
    return char.isalnum() or char == "_"


def _bounded(lowered: str, begin: int, finish: int) -> bool:
    return (begin == 0 or not _word(lowered[begin - 1])) and (finish == len(lowered) or not _word(lowered[finish]))


def _occurrences(phrase: str, lowered: str, start: int = 0):
    """Every place a phrase occurs as whole words from `start`, in order. A phrase holds no line break, so each is within
    one block, as a browser finds it."""
    needle = phrase.lower()
    at = lowered.find(needle, start)
    while at != -1:
        if _bounded(lowered, at, at + len(needle)):
            yield at
        at = lowered.find(needle, at + 1)


def _block_start(text: str, at: int) -> int:
    return text.rfind("\n", 0, at) + 1


def _block_end(text: str, at: int) -> int:
    end = text.find("\n", at)
    return len(text) if end == -1 else end


def _back(lowered: str, at: int) -> int:
    while at > 0 and lowered[at - 1] in " \n":
        at -= 1
    return at


def _ahead(lowered: str, at: int) -> int:
    while at < len(lowered) and lowered[at] in " \n":
        at += 1
    return at


def _prefix_fits(prefix: str | None, lowered: str, at: int) -> bool:
    """The prefix ends where the start begins, white space and block boundaries apart. The specification moves to the
    next non-white-space position through the page's nodes without stopping at a block, so context may come from the block
    before; the prefix itself, like every phrase, lies within one block."""
    if not prefix:
        return True
    end = _back(lowered, at)
    wanted = prefix.lower()
    return lowered[end - len(wanted):end] == wanted and _bounded(lowered, end - len(wanted), end)


def resolve(selector: Selector, lowered: str) -> tuple[int, int] | None:
    """Where a browser would highlight the selector in the lowered document text: the first start whose prefix fits, then
    the first end after it whose suffix fits."""
    for at in _occurrences(selector.start, lowered):
        if not _prefix_fits(selector.prefix, lowered, at):
            continue
        finish = at + len(selector.start)
        if selector.end:
            for end_at in _occurrences(selector.end, lowered, finish):
                end_finish = end_at + len(selector.end)
                if _suffix_fits(selector.suffix, lowered, end_finish):
                    return at, end_finish
            continue
        if _suffix_fits(selector.suffix, lowered, finish):
            return at, finish
    return None


def _suffix_fits(suffix: str | None, lowered: str, at: int) -> bool:
    """The suffix begins where the match ends, white space and block boundaries apart, as `_prefix_fits`."""
    if not suffix:
        return True
    start = _ahead(lowered, at)
    wanted = suffix.lower()
    return lowered[start:start + len(wanted)] == wanted and _bounded(lowered, start, start + len(wanted))


def locate(quote: str, lowered: str) -> tuple[int, int] | None:
    """The first span of the quote's words in the lowered text, block boundaries allowed between them, or None. The
    pattern opens with the first word as a literal, so the search skips ahead by string search."""
    words = quote.lower().split()
    if not words:
        return None
    pattern = re.compile(r"[ \n]+".join(re.escape(word) for word in words))
    for found in pattern.finditer(lowered):
        if _bounded(lowered, *found.span()):
            return found.span()
    return None


def _candidates(text: str, begin: int, finish: int):
    """Selectors for the span, simplest first: exact, then ranges grown a word at a time, then each with context."""
    blocks = text[begin:finish].split("\n")
    first, last = blocks[0].split(), blocks[-1].split()
    # Context comes from the quote's own block, or from the block before or after when the quote fills its edge of it.
    before = text[_block_start(text, begin):begin].split() or text[_block_start(text, _back(text, begin)):_back(text, begin)].split()
    after = text[finish:_block_end(text, finish)].split() or text[_ahead(text, finish):_block_end(text, _ahead(text, finish))].split()
    single = len(blocks) == 1
    bases = []
    if single and finish - begin <= MAX_EXACT:
        bases.append(Selector(text[begin:finish]))
    if not single or len(first) >= 2:
        low, high = RANGE_WORDS
        for size in range(low, high + 1):
            start_words = first[:size]
            end_size = size if not single else min(size, len(first) - len(start_words))
            if end_size < 1:
                break
            bases.append(Selector(" ".join(start_words), " ".join(last[-end_size:])))
            if len(start_words) == len(first) and end_size == len(last):
                break
        # A range may need its start and end grown apart: a start already unique with an end still found too early.
        for end_size in range(RANGE_WORDS[0], RANGE_WORDS[1] + 1):
            for start_size in range(1, RANGE_WORDS[1] + 1):
                start_words = first[:start_size]
                if single and start_size + end_size > len(first):
                    break
                bases.append(Selector(" ".join(start_words), " ".join(last[-end_size:])))
    seen = set()
    for base in bases:
        if base not in seen:
            seen.add(base)
            yield base
    # Context qualifies the exact selector and the widest range, the two that already say most about the quote.
    widest = [base for base in bases if base.end][-1:] if bases else []
    qualified = [base for base in bases if not base.end][:1] + widest
    for size in range(CONTEXT_WORDS[0], CONTEXT_WORDS[1] + 1):
        prefix = " ".join(before[-size:]) or None
        suffix = " ".join(after[:size]) or None
        for base in qualified:
            for selector in (Selector(base.start, base.end, prefix, None), Selector(base.start, base.end, None, suffix),
                             Selector(base.start, base.end, prefix, suffix)):
                if (selector.prefix or selector.suffix) and selector not in seen:
                    seen.add(selector)
                    yield selector


def place(quote: str, text: str, lowered: str | None = None) -> Placed:
    """The selector for a quote in a document's text (`document_text`), checked against `resolve`. Pass `text.lower()` as
    `lowered` when one text serves many quotes."""
    lowered = text.lower() if lowered is None else lowered
    span = locate(quote, lowered) if len(lowered) == len(text) else None
    if span is not None:
        for selector in _candidates(text, *span):
            if resolve(selector, lowered) == span:
                return Placed(selector, True)
    return Placed(Selector(" ".join(quote.split()[:FALLBACK_WORDS])), False)


def encode(phrase: str) -> str:
    """Percent-encoded for a text directive, where `-`, `,` and `&` are syntax and must be escaped too."""
    return percent(phrase, safe="").replace("-", "%2D")


def link(url: str, selector: Selector) -> str:
    base = url.split("#", 1)[0]
    return f"{base}#:~:{selector.directive()}"
