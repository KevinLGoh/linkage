"""Lines to kinds: marker lines joined to their text, page furniture marked, printed lines rejoined, and each line typed.

Carried over unchanged from unstructured_v3, like `lines`."""

from __future__ import annotations

import re
from collections import Counter

from .lines import (_BULLET_LINE, _CONTINUED, _DATE_LINE, _FOOTNOTE_LINE, _GLOSSARY_LINE, _HEADER_MAX, _ITEM_HEADING,
                    _MARKER_ONLY, _NOTE_HEADING, _PAGE_NUMBER, _SENTENCE_END, Excluded, Line, _Break, _Collector, _Run, _Style, without)
from .tree import Element


def _mark_artifacts(items: list) -> None:
    lines = [x for x in items if isinstance(x, Line)]
    shape = Counter(re.sub(r"\d+", "#", x.text) for x in lines if len(x.text) <= _HEADER_MAX)
    boundary = [isinstance(x, _Break) or (isinstance(x, Line) and bool(_PAGE_NUMBER.match(x.text))) for x in items]
    for i, item in enumerate(items):
        if not isinstance(item, Line) or item.table_note:
            continue
        if _PAGE_NUMBER.match(item.text):
            item.artifact = True
        elif len(item.text) > _HEADER_MAX:
            continue
        elif _CONTINUED.search(item.text) and shape[re.sub(r"\d+", "#", item.text)] >= 2:
            item.artifact = True        # "(continued)" says it repeats, wherever the page boundary falls
        elif shape[re.sub(r"\d+", "#", item.text)] >= 4 and any(boundary[max(0, i - 3):i + 4]):
            item.artifact = True


def _merge_markers(items: list) -> list:
    out: list = []
    pending: Line | None = None
    for item in items:
        if pending is not None and isinstance(item, Line):
            item = Line(f"{pending.text} {item.text}", pending.start, item.end, item.bold, item.italic, item.underline,
                        item.heading_tag, item.pre, item.size, centred=item.centred, caption=item.caption,
                        layout=item.layout or pending.layout, element=pending.element)
            pending = None
        elif pending is not None:
            out.append(pending)
            pending = None
        if isinstance(item, Line) and _MARKER_ONLY.match(item.text):
            pending = item
        else:
            out.append(item)
    if pending is not None:
        out.append(pending)
    return out


def _merge_printed_lines(items: list) -> list:
    """Rebuild paragraphs where a document has one element per printed line, such as TSMC's 20-F. A line that fills the
    measure continues into the next line with the same style; a short line ends its paragraph."""
    lines = [x for x in items if isinstance(x, Line)]
    if not lines or sum(x.pre for x in lines) / len(lines) < 0.5:
        return items
    lengths = sorted(len(x.text) for x in lines)
    measure = lengths[int(len(lengths) * 0.9)]
    out: list = []
    last_printed = 0        # length of the previous printed line, not of the paragraph built so far
    for item in items:
        previous = out[-1] if out else None
        # Narrow columns never reach the measure, so a sentence still open and a lower-case start also continue a line.
        continues = (isinstance(item, Line) and isinstance(previous, Line)
                     and (last_printed >= 0.75 * measure
                          or (previous.text[-1] not in _SENTENCE_END and item.text[0].islower())))
        if (continues and not item.artifact and not previous.artifact and previous.size == item.size
                and previous.bold == item.bold and not _BULLET_LINE.match(item.text)):
            previous.text = f"{previous.text} {item.text}"
            previous.end = None if previous.end is None or item.end is None else item.end
            previous.printed_lines += 1
        else:
            out.append(item)
        last_printed = len(item.text) if isinstance(item, Line) else 0
    return out


def _points(size: str) -> float | None:
    match = re.fullmatch(r"([0-9.]+)(pt|px)", size)
    if not match:
        return None
    return float(match.group(1)) * (0.75 if match.group(2) == "px" else 1)


def _body_size(items: list) -> float | None:
    """The size most of the document's text is set in."""
    weights: Counter = Counter()
    for item in items:
        if isinstance(item, Line):
            points = _points(item.size)
            if points is not None:
                weights[points] += len(item.text)
    return weights.most_common(1)[0][0] if weights else None


def _classify(line: Line, body_size: float | None = None) -> str:
    text = line.text
    if line.artifact:
        return "page_artifact"
    if line.caption:
        return "caption"
    if _BULLET_LINE.match(text):
        return "list_item"
    if _FOOTNOTE_LINE.match(text) or line.table_note:
        return "footnote"
    letters = [c for c in text if c.isalpha()]
    # A signature date, a bare year, a parenthetical label or a glossary entry is not a heading, however it is styled.
    if (_DATE_LINE.match(text) or not letters or (text[0] == "(" and text[-1] == ")") or _GLOSSARY_LINE.match(text)):
        return "text"
    if line.italic and not line.bold and not line.underline and len(text) > 150:
        return "paragraph"      # a whole passage set in italics
    if line.heading_tag:
        return "heading"
    if len(text) <= 200 and not without("item_note_headings") and (_ITEM_HEADING.match(text) or _NOTE_HEADING.match(text)):
        return "heading"
    if len(text) <= 300 and (line.bold or line.italic or line.underline):
        return "heading"
    if len(text) <= 150 and all(c.isupper() for c in letters):
        return "heading"
    # Title case alone is weak evidence, and in a layout table it is usually a name or a job title, unless it is also
    # set larger than the body text.
    points = _points(line.size)
    larger = points is not None and body_size is not None and points > body_size
    if len(text) <= 80 and text[-1] not in ".;:," and (not line.layout or larger):
        words = [w for w in text.split() if w[0].isalpha() and len(w) > 3]
        if words and sum(w[0].isupper() for w in words) / len(words) >= 0.6:
            return "heading"
    if len(text) > 80 or text[-1] in ".:;?!":
        return "paragraph"
    return "text"


def _signals(line: Line) -> dict:
    signals: dict = {}
    for name in ("bold", "italic", "underline", "centred"):
        if getattr(line, name):
            signals[name] = True
    if line.heading_tag:
        signals["heading_tag"] = True
    if line.layout:
        signals["layout_table"] = True
    if line.size:
        signals["font_size"] = line.size
    if line.table_note:
        signals["table_note"] = True
    if line.printed_lines > 1:
        signals["printed_lines"] = line.printed_lines
    return signals


def read(root: Element) -> tuple[list, list[Excluded]]:
    """The document's lines, data tables and page breaks in source order, and the text left out of them."""
    collector = _Collector()
    items: list = []
    run = _Run()
    collector.walk(root, _Style(), run, items)
    collector._flush(run, items)
    items = _merge_markers(items)
    _mark_artifacts(items)
    return _merge_printed_lines(items), collector.excluded


def kind_of(line: Line, body_size: float | None) -> str:
    return _classify(line, body_size)


def body_size(items: list) -> float | None:
    return _body_size(items)


def signals_of(line: Line) -> dict:
    return _signals(line)
