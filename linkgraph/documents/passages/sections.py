"""Find a filing's sections from its blocks. Deterministic, and it reads block type and text only.

Item labels are found by shape, contents pages and cross-reference indexes are removed as runs of labels with no prose
between them, and the longest run of labels in canonical order is kept, so a stray mention cannot start a section. A
pointer is recognised by what it is: a short section with no table of its own whose first text names somewhere else. It is
resolved to the caption it quotes, or else to the usual title for that item, if the filing has one.

An 8-K has its own rules. Its labels are decimal, like "Item 2.02", and may run into their first paragraph or put the caption in
the next block. It lists only the items it reports, normally in ascending order, so the longest run in canonical order is kept
first. A label with no prose is a list of items and is dropped when its item comes again later, or came earlier in a label
with prose. A label outside that run is then kept too when it is a real one: its item is not already kept, it has a caption
and prose of its own, it is not in a list of labels, and it comes before the signatures. An Item 9.01, or old Item 7, whose only
content is a list of exhibits needs no prose when its caption names exhibits and a table row starting with an exhibit number
follows it directly. Every 8-K item is content, and neither pointers nor the title fallback apply. With no signatures heading
after its items, the signatures start at a short block that opens with Form 8-K's signing sentence, "Pursuant to the
requirements of the Securities Exchange Act of 1934, the registrant has duly caused this report to be signed".

An 8-K filed before 23 August 2004 numbers its items 1 to 12, and nothing in the document gives its filing date. So a document
with any decimal label is read only by the decimal numbering, as before, and one with none is read by the old numbering. A
whole number such as "Item 5" is too common to trust alone, so an old label also needs a caption that names its item. Its key
is like `item_5`, which no decimal item can have. Forms outside FORMS are reported as unsupported rather than guessed at."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..blocks.models import UnstructuredBlock, UnstructuredDocument
from .models import Section

PARTS_10K = {"I": ("1", "1A", "1B", "1C", "2", "3", "4"), "II": ("5", "6", "7", "7A", "8", "9", "9A", "9B", "9C"),
             "III": ("10", "11", "12", "13", "14"), "IV": ("15", "16")}
PARTS_10Q = {"I": ("1", "2", "3", "4"), "II": ("1", "1A", "2", "3", "4", "5", "5A", "6")}
# An 8-K has no parts. Its items as Form 8-K lists them; there is no 6.07 to 6.09.
ITEMS_8K = ("1.01", "1.02", "1.03", "1.04", "1.05", "2.01", "2.02", "2.03", "2.04", "2.05", "2.06", "3.01", "3.02", "3.03",
            "4.01", "4.02", "5.01", "5.02", "5.03", "5.04", "5.05", "5.06", "5.07", "5.08", "6.01", "6.02", "6.03", "6.04",
            "6.05", "6.06", "6.10", "7.01", "8.01", "9.01")
# Form 8-K's items before 23 August 2004, each with words its caption must contain. Before Regulation FD, Item 9 was
# sales of equity securities under Regulation S.
ITEMS_8K_BEFORE_2004 = {
    "1": re.compile(r"control", re.IGNORECASE), "2": re.compile(r"acqui|dispos", re.IGNORECASE),
    "3": re.compile(r"bankrupt|receiver", re.IGNORECASE), "4": re.compile(r"accountant|auditor", re.IGNORECASE),
    "5": re.compile(r"other events|\bfd\b", re.IGNORECASE), "6": re.compile(r"resign|director", re.IGNORECASE),
    "7": re.compile(r"exhibits|financial statements|pro forma", re.IGNORECASE), "8": re.compile(r"fiscal year", re.IGNORECASE),
    "9": re.compile(r"\bfd\b|regulation s(?![\w-])", re.IGNORECASE), "10": re.compile(r"ethics", re.IGNORECASE),
    "11": re.compile(r"suspension|benefits? plan", re.IGNORECASE), "12": re.compile(r"results of operations", re.IGNORECASE)}
FORMS = {"10-K": PARTS_10K, "10-K/A": PARTS_10K, "10-K405": PARTS_10K, "10-Q": PARTS_10Q, "10-Q/A": PARTS_10Q,
         "8-K": {None: ITEMS_8K}, "8-K/A": {None: ITEMS_8K}}
PART_SCOPED = {"10-Q", "10-Q/A"}
CURRENT_REPORTS = {"8-K", "8-K/A"}

_ITEM = re.compile(r"^(?:part\s+(i{1,3}|iv|[1-4])\s*[,.:—–-]*\s*)?item\s*(\d{1,2}[a-c]?)\b\s*[.:—–-]*\s*(.*)$",
                   re.IGNORECASE | re.DOTALL)
_ITEM_8K = re.compile(r"^item\s*(\d\.\d\d)(?!\d)(?:\s*\([a-z]\))?\s*[.:—–-]*\s*(.*)$", re.IGNORECASE | re.DOTALL)
_ITEM_8K_BEFORE_2004 = re.compile(r"^item\s*(\d{1,2})(?!\w|\.\d)(?:\s*\([a-z]\))?\s*[.:—–-]*\s*(.*)$",
                                  re.IGNORECASE | re.DOTALL)
_PART = re.compile(r"^part\s+(i{1,3}|iv|[1-4])\b(?:\s*[.:—–-].*)?$", re.IGNORECASE)
# Typesetting can set the first letter apart, as in "S IGNATURES", even in a block of its own, or space every letter. No other
# split is accepted.
_SIGNATURES = re.compile(r"^(?:s\s?ignatures?|s\si\sg\sn\sa\st\su\sr\se(?:\ss)?)\.?$", re.IGNORECASE)
# Form 8-K's signing sentence, which starts the signatures when no heading is printed. Only a short block that opens with it
# counts, so prose quoting it is not the start.
_SIGNING = re.compile(r"^pursuant\s+to\s+the\s+requirements\s+of\s+(?:section\s+\d[\w() ]{0,15}?\s+(?:of\s+)?)?the\s+securities\s+"
                      r"(?:and\s+)?exchange\s+act\s+of\s+1934,?(?:\s+as\s+amended,?)?\s+[^;]{1,80}?\s(?:has|have)\s+(?:duly\s+)?"
                      r"caused\s+this\s+[^;]{1,80}?\s+to\s+be\s+signed\b", re.IGNORECASE)
SIGNING_MAX_CHARACTERS = 400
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
CAPTION_MAX_CHARACTERS = 160
TOC_GAP_CHARACTERS = 40
TOC_RUN = 4
OUT_OF_ORDER_NOTE = "labelled out of order with no caption or prose of its own, or in a list, so its text stays in the section before it"
# The items whose content is often only a list of exhibits, and a table row that starts with an exhibit number, such as
# "99.1", "104", "101.INS", "Exhibit 99 -" or "EX-3.1:", or is one in a cell of its own.
_EXHIBIT_ITEMS = {"9.01", "7"}
# Plural, as captions are; the header cell of an exhibit table, "Exhibit No.", can be taken for a caption.
_EXHIBIT_CAPTION = re.compile(r"\bexhibits\b", re.IGNORECASE)
_EXHIBIT_ROW = re.compile(r"^(?:ex(?:hibit)?[\s.-]*(?:no\.?\s*)?)?\d{1,3}(?:\.\d{1,3})?(?:\.[a-z]{2,4})?"
                          r"(?:\s*[:.—–-]?\s*[a-z(“\"]|\s+\S|$)", re.IGNORECASE)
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
    if form in CURRENT_REPORTS:
        return f"item_{item.replace('.', '_')}"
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


def _labels_8k(blocks: tuple[UnstructuredBlock, ...], pattern: re.Pattern = _ITEM_8K,
               items: tuple[str, ...] | dict[str, re.Pattern] = ITEMS_8K) -> list[_Label]:
    """8-K labels may run into their first paragraph, so length does not rule one out. A label standing alone takes its
    caption from the next block."""
    found: list[_Label] = []
    for position, block in enumerate(blocks):
        if block.block_type not in {"heading", "text", "paragraph"}:
            continue
        match = pattern.match(block.text)
        if match is None or match.group(1) not in items or _CONTINUED.search(block.text):
            continue
        title = match.group(2).strip()
        if title and title[0].islower():
            continue            # "Item 2.02 of this report" is a mention, not a label
        if len(title) > CAPTION_MAX_CHARACTERS:
            title = re.split(r"(?<=[.:])\s+", title, maxsplit=1)[0]
        following = blocks[position + 1] if position + 1 < len(blocks) else None
        if not title and following is not None and following.block_type in {"heading", "text"} \
                and len(following.text) <= CAPTION_MAX_CHARACTERS and not pattern.match(following.text):
            title = following.text
        found.append(_Label(position, match.group(1), None, title or block.text))
    return found


def _labels_8k_before_2004(blocks: tuple[UnstructuredBlock, ...]) -> list[_Label]:
    return [label for label in _labels_8k(blocks, _ITEM_8K_BEFORE_2004, ITEMS_8K_BEFORE_2004)
            if ITEMS_8K_BEFORE_2004[label.item].search(label.title)]


def _without_empty_repeats(labels: list[_Label], blocks: tuple[UnstructuredBlock, ...]) -> list[_Label]:
    """A label with no prose of its own is a list of items, not where the item starts, when its item comes again later or came
    earlier in a label with prose. So one label of each item stays, and links after the signatures cannot outrun the items."""
    ends = [other.position for other in labels[1:]] + [len(blocks)]
    empty = [_prose_between(blocks, label.position, end) < TOC_GAP_CHARACTERS for label, end in zip(labels, ends)]
    kept = []
    for index, label in enumerate(labels):
        later = any(other.item == label.item for other in labels[index + 1:])
        earlier = any(other.item == label.item and not empty[at] for at, other in enumerate(labels[:index]))
        if not (empty[index] and (later or earlier)):
            kept.append(label)
    return kept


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


def _longest_canonical_chain(labels: list[_Label], form: str,
                             order: list[tuple[str | None, str]] | None = None) -> list[tuple[_Label, str, str]]:
    """The most labels that appear in canonical order, the form's unless `order` is given. On a tie the earlier occurrence
    wins."""
    order = order or canonical_order(form)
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
    if form in CURRENT_REPORTS:
        return _current_report_sections(form, documents[0])
    primary = documents[0]
    name = primary.source.name
    blocks = primary.blocks
    chain = _longest_canonical_chain(_without_contents_pages(_labels(blocks), blocks), form)
    sections: list[Section] = []
    signature = _signatures(blocks, chain[-1][0].position if chain else -1)
    # Nothing after the signatures belongs to the last item, so a pointer there is still judged as short.
    starts = [label.position for label, _, _ in chain] + [len(blocks) if signature is None else signature[0]]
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
        block = blocks[signature[0]]
        structural.append(Section("signatures", None, None, signature[1], name, block.block_id, block.order,
                                  "content", "structural", None))
    rank = {d.source.name: i for i, d in enumerate(documents)}
    everything = sections + resolved + fallback + structural
    everything.sort(key=lambda s: (rank[s.document], s.start_order))
    return everything, notes


def _current_report_sections(form: str, primary: UnstructuredDocument) -> tuple[list[Section], list[str]]:
    """Each item is content: nearly every one is short and names an exhibit, and the exhibits are not this ruleset's to search,
    so a pointer role would say nothing."""
    blocks = primary.blocks
    decimal = any(b.block_type in {"heading", "text", "paragraph"} and _ITEM_8K.match(b.text) for b in blocks)
    if decimal:
        pattern, found, order = _ITEM_8K, _labels_8k(blocks), None
    else:
        pattern, found, order = _ITEM_8K_BEFORE_2004, _labels_8k_before_2004(blocks), [(None, item) for item in ITEMS_8K_BEFORE_2004]
    labels = _without_empty_repeats(found, blocks)
    chain = [label for label, _, _ in _longest_canonical_chain(labels, form, order)]
    signature = _signatures(blocks, chain[-1].position if chain else -1)
    kept, missed = _out_of_order(chain, labels, found, blocks, pattern, len(blocks) if signature is None else signature[0])
    if signature is None:
        # Looked for only after the items are placed, so a sentence quoted inside an item cannot cut one off.
        signature = _signing_sentence(blocks, kept[-1].position if kept else -1)
    sections = []
    for label in kept:
        block = blocks[label.position]
        sections.append(Section(section_key(form, None, label.item), None, label.item, label.title, primary.source.name,
                                block.block_id, block.order, "content", "item_heading", None))
    if signature is not None:
        block = blocks[signature[0]]
        sections.append(Section("signatures", None, None, signature[1], primary.source.name, block.block_id, block.order,
                                "content", "structural", None))
    return sections, [f"{section_key(form, None, item)}: {OUT_OF_ORDER_NOTE}" for item in missed]


def _signatures(blocks: tuple[UnstructuredBlock, ...], after: int) -> tuple[int, str] | None:
    """The first signatures heading after `after`, and its title. A lone first letter and the rest of the word, in two blocks,
    are read as one heading."""
    for position in range(after + 1, len(blocks)):
        block = blocks[position]
        if block.block_type not in {"heading", "text"}:
            continue
        if _SIGNATURES.match(block.text):
            return position, block.text
        following = blocks[position + 1] if position + 1 < len(blocks) else None
        if len(block.text) == 1 and following is not None and following.block_type in {"heading", "text"} \
                and _SIGNATURES.match(block.text + following.text):
            return position, block.text + following.text
    return None


def _signing_sentence(blocks: tuple[UnstructuredBlock, ...], after: int) -> tuple[int, str] | None:
    """The first block after `after` that opens with the signing sentence, and its text."""
    return next(((position, block.text) for position, block in enumerate(blocks) if position > after
                 and block.block_type in _PROSE and len(block.text) <= SIGNING_MAX_CHARACTERS and _SIGNING.match(block.text)), None)


def _out_of_order(chain: list[_Label], labels: list[_Label], found: list[_Label], blocks: tuple[UnstructuredBlock, ...],
                  pattern: re.Pattern, end: int) -> tuple[list[_Label], list[str]]:
    """The chain plus every real label outside it, in block order, and the items labelled out of order that were not placed.
    `found` holds every label, so a list of labels is still seen after its repeats are dropped."""
    kept = list(chain)
    placed = {label.item for label in chain}
    missed: list[str] = []
    for label in labels:
        if label in chain or label.item in placed or label.position >= end:
            continue
        at = found.index(label)
        stop = min(next((other.position for other in found[at + 1:]), end), end)
        listed = at > 0 and _own_text(found[at - 1], blocks, pattern, label.position, False) < TOC_GAP_CHARACTERS
        if label.title != blocks[label.position].text and not listed \
                and (_own_text(label, blocks, pattern, stop, True) >= TOC_GAP_CHARACTERS
                     or _lists_exhibits(label, blocks, pattern, stop)):
            kept.append(label)
            placed.add(label.item)
        elif label.item not in missed:
            missed.append(label.item)
    return sorted(kept, key=lambda label: label.position), [item for item in missed if item not in placed]


def _own_text(label: _Label, blocks: tuple[UnstructuredBlock, ...], pattern: re.Pattern, end: int, prose: bool) -> int:
    """Characters a label has of its own before `end`: what runs on after its caption, then every block, or only prose outside
    table cells, since a list of exhibits is not prose. A caption taken from the next block is not counted."""
    start, run_on = _body(label, blocks, pattern)
    after = sum(len(b.text) for b in blocks[start:end] if not prose or _is_prose(b))
    return after + run_on


def _lists_exhibits(label: _Label, blocks: tuple[UnstructuredBlock, ...], pattern: re.Pattern, end: int) -> bool:
    """An Item 9.01 or old Item 7 whose caption names exhibits and whose label is followed, after less than
    TOC_GAP_CHARACTERS of prose, by a table row that starts with an exhibit number. A data table's rows have no text here,
    so it never counts."""
    if label.item not in _EXHIBIT_ITEMS or not _EXHIBIT_CAPTION.search(label.title):
        return False
    start, prose = _body(label, blocks, pattern)
    for block in blocks[start:end]:
        if prose >= TOC_GAP_CHARACTERS:
            return False
        if block.signals.get("layout_table") and _EXHIBIT_ROW.match(block.text):
            return True
        prose += len(block.text) if _is_prose(block) else 0
    return False


def _body(label: _Label, blocks: tuple[UnstructuredBlock, ...], pattern: re.Pattern) -> tuple[int, int]:
    """Where a label's own blocks start, past a caption taken from the next block, and how many characters run on after its
    caption in the label's own block."""
    block = blocks[label.position]
    rest = pattern.match(block.text).group(2).strip()
    start = label.position + 1 if rest or label.title == block.text else label.position + 2
    return start, len(rest) - len(label.title) if rest else 0


def _is_prose(block: UnstructuredBlock) -> bool:
    return block.block_type in _PROSE and not block.signals.get("layout_table")
