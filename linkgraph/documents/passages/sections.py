"""Find a filing's sections from its blocks. Deterministic, and it reads block type and text only.

Item labels are found by shape, contents pages and cross-reference indexes are removed as runs of labels with no prose
between them, and the longest run of labels in canonical order is kept, so a stray mention cannot start a section. A
pointer is recognised by what it is: a short section with no table of its own whose first text names somewhere else. It is
resolved to the caption it quotes, or else to the usual title for that item, if the filing has one. Forms outside FORMS are
reported as unsupported rather than guessed at."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..blocks.models import UnstructuredBlock, UnstructuredDocument
from .models import Section

PARTS_10K = {"I": ("1", "1A", "1B", "1C", "2", "3", "4"), "II": ("5", "6", "7", "7A", "8", "9", "9A", "9B", "9C"),
             "III": ("10", "11", "12", "13", "14"), "IV": ("15", "16")}
PARTS_10Q = {"I": ("1", "2", "3", "4"), "II": ("1", "1A", "2", "3", "4", "5", "5A", "6")}
FORMS = {"10-K": PARTS_10K, "10-K/A": PARTS_10K, "10-K405": PARTS_10K, "10-Q": PARTS_10Q, "10-Q/A": PARTS_10Q}
PART_SCOPED = {"10-Q", "10-Q/A"}

_ITEM = re.compile(r"^(?:part\s+(i{1,3}|iv|[1-4])\s*[,.:—–-]*\s*)?item\s*(\d{1,2}[a-c]?)\b\s*[.:—–-]*\s*(.*)$",
                   re.IGNORECASE | re.DOTALL)
_PART = re.compile(r"^part\s+(i{1,3}|iv|[1-4])\b(?:\s*[.:—–-].*)?$", re.IGNORECASE)
_SIGNATURES = re.compile(r"^signatures?\.?$", re.IGNORECASE)
_CONTINUED = re.compile(r"[–—(-]\s*continued\)?\s*$", re.IGNORECASE)
# Words that name another place. These decide nothing alone: the section must also be short and hold no table.
_NAMES_ELSEWHERE = re.compile(r"\bsee\b|\brefer|\breference\b|\bpages?\s+[a-z]?-?\d|\bnotes?\s+\d|\bitems?\s+\d|\bcaptions?\b|"
                              r"\bsections?\b|annual report|proxy statement|\bexhibit\s+\d|\bindex\b|incorporated|set forth|"
                              r"\b(?:included|contained|presented|appears?)\s+(?:in|on|under)\b", re.IGNORECASE)
# "Item 408 of Regulation S-K" and "Section 16" name a legal rule, not a place in this filing.
_LEGAL_REFERENCE = re.compile(r"\bitems?\s+\d+\S*(?:\s*\(\w+\))*\s+of\s+regulation\s+[\w-]+|\bsections?\s+\d+\S*|\brules?\s+\d+\S*",
                              re.IGNORECASE)
_QUOTED = re.compile(r"[“\"]([^”\"]{12,120})[”\"]")
_PROSE = {"heading", "paragraph", "text", "list_item", "footnote", "caption"}
_TITLE_TYPES = {"heading", "page_artifact", "paragraph"}
_STATEMENT = re.compile(r"^(?:consolidated (?:statements? of|balance sheets?)|statements? of consolidated)", re.IGNORECASE)
_INSIDE_DISCUSSION = {"1A", "7A"}   # often a part of the discussion: resolving them there would cut it short
_ARABIC_PART = {"1": "I", "2": "II", "3": "III", "4": "IV"}
TOC_GAP_CHARACTERS = 40
TOC_RUN = 4
POINTER_MAX_CHARACTERS = 800
POINTER_MAX_BLOCKS = 10       # a pointer may list several places; the character limit does the real work

# The heading a pointer usually names, and what a filing with no usable item labels can still be read by.
# Most specific first: an item tries each pattern across the whole filing before the next.
TITLES = {
    "1": (re.compile(r"^(?:item\s*1\W*)?(?:description of )?business\W*$", re.IGNORECASE),),
    "1A": (re.compile(r"^(?:item\s*1a\W*)?risk factors\b", re.IGNORECASE),),
    "7": (re.compile(r"^(?:item\s*\d\W*)?management.{0,3}s (?:discussion|narrative|analysis)\b", re.IGNORECASE),
          re.compile(r"^(?:financial review|results of operations\b)", re.IGNORECASE),),
    "7A": (re.compile(r"^(?:item\s*7a\W*)?(?:quantitative and qualitative disclosures? about )?market risks?\b", re.IGNORECASE),),
    # Whole titles only: "Consolidated balance sheets analysis" is part of a discussion, not the statements.
    "8": (re.compile(r"^(?:item\s*8\W*)?(?:financial statements and supplementary.*|report of (?:management|independent registered).*|"
                     r"management.{0,3}s (?:annual )?report on internal control.*|consolidated financial statements|"
                     r"consolidated statements? of [\w ,’'-]+|consolidated balance sheets?|statements? of consolidated [\w ,’'-]+)$",
                     re.IGNORECASE),),
}


@dataclass(frozen=True)
class _Label:
    position: int           # index into the document's blocks
    item: str
    part: str | None
    title: str


def canonical_order(form: str) -> list[tuple[str, str]]:
    return [(part, item) for part, items in FORMS[form].items() for item in items]


def section_key(form: str, part: str, item: str) -> str:
    if form in PART_SCOPED:
        return f"part_{part.lower()}_item_{item.lower()}"
    return f"item_{item.lower()}"


def _roman(value: str) -> str:
    return _ARABIC_PART.get(value, value.upper())


def _labels(blocks: tuple[UnstructuredBlock, ...]) -> list[_Label]:
    found: list[_Label] = []
    part: str | None = None
    for position, block in enumerate(blocks):
        if block.block_type not in {"heading", "text", "paragraph"} or len(block.text) > 300:
            continue
        if _PART.match(block.text) and "item" not in block.text.lower().split()[2:3]:
            part = _roman(_PART.match(block.text).group(1))
            continue
        match = _ITEM.match(block.text)
        if match is None or _CONTINUED.search(block.text):
            continue
        title = match.group(3).strip()
        if title and title[0].islower():
            continue            # "Item 7 of this report" is a mention, not a label
        explicit = _roman(match.group(1)) if match.group(1) else None
        found.append(_Label(position, match.group(2).upper(), explicit or part, title))
    return found


def _prose_between(blocks: tuple[UnstructuredBlock, ...], start: int, end: int) -> int:
    return sum(len(b.text) for b in blocks[start + 1:end] if b.block_type in _PROSE)


def _without_contents_pages(labels: list[_Label], blocks: tuple[UnstructuredBlock, ...]) -> list[_Label]:
    """A contents page or cross-reference index is a run of labels with next to no prose between them."""
    kept: list[_Label] = []
    run: list[_Label] = []
    for label in labels:
        if run and _prose_between(blocks, run[-1].position, label.position) >= TOC_GAP_CHARACTERS:
            kept.extend(run if len(run) < TOC_RUN else [])
            run = []
        run.append(label)
    kept.extend(run if len(run) < TOC_RUN else [])
    return kept


def _longest_canonical_chain(labels: list[_Label], form: str) -> list[tuple[_Label, str, str]]:
    """The most labels that appear in canonical order. On a tie the earlier occurrence wins."""
    order = canonical_order(form)
    options: list[tuple[int, _Label, int]] = []
    for at, label in enumerate(labels):
        for rank, (part, item) in enumerate(order):
            if item == label.item and (form not in PART_SCOPED or label.part in (None, part)):
                options.append((at, label, rank))
    best: list[tuple[int, int]] = []    # (length, predecessor)
    for i, (at, _, rank) in enumerate(options):
        length, previous = 1, -1
        for j in range(i):
            if options[j][0] < at and options[j][2] < rank and best[j][0] + 1 > length:
                length, previous = best[j][0] + 1, j
        best.append((length, previous))
    if not best:
        return []
    cursor = max(range(len(best)), key=lambda i: (best[i][0], -i))
    chain = []
    while cursor != -1:
        _, label, rank = options[cursor]
        chain.append((label, order[rank][0], order[rank][1]))
        cursor = best[cursor][1]
    return list(reversed(chain))


def _matches_caption(text: str, caption: str) -> bool:
    """A title and a caption match when one begins the other, because long titles are often broken across lines."""
    left, right = _plain(text), _plain(caption)
    return min(len(left), len(right)) >= 12 and (left.startswith(right) or right.startswith(left))


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower().replace("’", "'")).strip()


def _find_title(pattern: re.Pattern | str, blocks: tuple[UnstructuredBlock, ...], after: int = -1) -> int | None:
    """The first block naming this content that is followed by real prose, which a contents entry is not. Filings often
    set this title only as a running page header, so the first occurrence of a header counts; the section then starts at
    the first readable block after it. `pattern` is a title pattern, or a caption quoted by the pointer."""
    for position, block in enumerate(blocks):
        if position <= after or block.block_type not in _TITLE_TYPES or len(block.text) > 160:
            continue
        if not (_matches_caption(block.text, pattern) if isinstance(pattern, str) else pattern.match(block.text)):
            continue
        if _STATEMENT.match(block.text):
            # Real statements come as a cluster of statement headings over tables. A lone one is part of a discussion.
            if not any(b.block_type == "heading" and _STATEMENT.match(b.text) for b in blocks[position + 1:position + 13]):
                continue
        elif not any(b.block_type in {"paragraph", "text"} and len(b.text) >= 150 for b in blocks[position + 1:position + 9]):
            continue
        while position < len(blocks) - 1 and blocks[position].block_type == "page_artifact":
            position += 1
        return position
    return None


def detect_sections(form: str, documents: tuple[UnstructuredDocument, ...]) -> tuple[list[Section], list[str]]:
    """Sections per document, in document and block order. The first document is the primary one."""
    notes: list[str] = []
    if form not in FORMS or not documents:
        return [], notes
    primary = documents[0]
    name = primary.source.name
    blocks = primary.blocks
    chain = _longest_canonical_chain(_without_contents_pages(_labels(blocks), blocks), form)
    sections: list[Section] = []
    last_label = chain[-1][0].position if chain else -1
    signature = next((i for i, b in enumerate(blocks) if i > last_label and b.block_type in {"heading", "text"}
                      and _SIGNATURES.match(b.text)), None)
    # Nothing after the signatures belongs to the last item, so a pointer there is still judged as short.
    starts = [label.position for label, _, _ in chain] + [len(blocks) if signature is None else signature]
    for index, (label, part, item) in enumerate(chain):
        block = blocks[label.position]
        members = blocks[label.position + 1:starts[index + 1]]
        body = [b for b in members if b.block_type in _PROSE]
        total = sum(len(b.text) for b in body)
        pointer = None
        # A section holding a table has content of its own, even with a sentence that refers elsewhere.
        if total <= POINTER_MAX_CHARACTERS and len(body) <= POINTER_MAX_BLOCKS and not any(b.block_type == "table" for b in members):
            pointer = next((b.text for b in body[:2] if _NAMES_ELSEWHERE.search(_LEGAL_REFERENCE.sub("", b.text))), None)
        sections.append(Section(section_key(form, part, item), part, item, label.title or block.text, name, block.block_id,
                                block.order, "pointer" if pointer else "content", "item_heading", pointer))

    resolved: list[Section] = []
    discussion: Section | None = None
    # The discussion first: where it is decides whether a market-risk or risk-factor title is inside it.
    for section in sorted(sections, key=lambda s: s.item != "7"):
        if section.role != "pointer" or section.item not in TITLES or form in PART_SCOPED:
            continue
        # The caption the pointer quotes comes first: the filing is saying exactly where to look.
        searches = [*_QUOTED.findall(section.pointer_text or ""), *TITLES[section.item]]
        hit = None
        for search in searches:
            for document in (*documents[1:], primary):
                after = next(i for i, b in enumerate(blocks) if b.block_id == section.start_block_id) \
                    if document is primary else -1
                if discussion is not None and discussion.document == document.source.name:
                    after = max(after, discussion.start_order)
                position = _find_title(search, document.blocks, after)
                if position is not None:
                    hit = (document, position)
                    break
            if hit:
                break
        if hit is None:
            if section.item in {"7", "8"}:
                notes.append(f"{section.key}: pointer not resolved in this filing's documents")
            continue
        document, position = hit
        if section.item in _INSIDE_DISCUSSION and discussion is not None and discussion.document == document.source.name:
            notes.append(f"{section.key}: its content is inside the discussion in {document.source.name}")
            continue
        block = document.blocks[position]
        found = Section(section.key, section.part, section.item, block.text, document.source.name, block.block_id,
                        block.order, "content", "pointer_resolved", None)
        resolved.append(found)
        if section.item == "7":
            discussion = found

    fallback: list[Section] = []
    if len(chain) < 3 and form not in PART_SCOPED:
        notes.append("few item labels found; sections were read from titles")
        known = {s.key for s in sections}
        for item in TITLES:
            part = next(p for p, items in FORMS[form].items() if item in items)
            if section_key(form, part, item) in known:
                continue
            hit = next(((d, p) for pattern in TITLES[item] for d in documents
                        for p in [_find_title(pattern, d.blocks)] if p is not None), None)
            if hit is not None:
                block = hit[0].blocks[hit[1]]
                fallback.append(Section(section_key(form, part, item), part, item, block.text, hit[0].source.name,
                                        block.block_id, block.order, "content", "title_fallback", None))

    structural: list[Section] = []
    if signature is not None:
        block = blocks[signature]
        structural.append(Section("signatures", None, None, block.text, name, block.block_id, block.order,
                                  "content", "structural", None))
    rank = {d.source.name: i for i, d in enumerate(documents)}
    everything = sections + resolved + fallback + structural
    everything.sort(key=lambda s: (rank[s.document], s.start_order))
    return everything, notes
