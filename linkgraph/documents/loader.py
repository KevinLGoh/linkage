"""Load one filing's narrative for the tools: fetch its primary document and any EX-13, then run the frozen pipelines. Other
exhibits, such as EX-21 and EX-10 of a 10-K or EX-99 of an 8-K, are loaded only on request, each read on its own, so they never
change what `load` returns.

Documents come only from the filing's own index, never from a caller's URL or path. An exhibit that cannot be listed or read
leaves the pointer unresolved and says so, because the primary document alone is still worth reading. Results are kept in a
small in-process cache, since parsing a large filing takes seconds and a reader asks for many passages. Filing text is the
issuer's: it is returned as data, and nothing here acts on it."""

from __future__ import annotations

import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ..core.errors import LinkgraphError
from ..sources.sec import filings as _index
from ..sources.sec import transport as _transport
from ..core.refs import Document, FilingId
from .passages import RULESET, NarrativeBlock, NarrativeDocument, extract_narrative
from .passages.sections import CURRENT_REPORTS
from .blocks import UnstructuredDocument, extract
from .blocks.invariants import order_problems, overlap_problems

CACHE_SIZE = 4
EXHIBIT_TYPES = ("EX-21", "EX-10")
EXHIBIT_LIMIT = 20
EXHIBIT_CACHE_SIZE = 64
LISTING_CACHE_SIZE = 64
_EXHIBIT_TYPE = re.compile(r"EX-\d+", re.IGNORECASE)
_ANY_EXHIBIT = re.compile(r"EX-\d+(\.|$)", re.IGNORECASE)
_HTML_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.html?", re.IGNORECASE)
_cache: "OrderedDict[tuple[str, str, str], FilingNarrative]" = OrderedDict()
_exhibit_cache: "OrderedDict[tuple[str, str, str, str], Exhibit]" = OrderedDict()
_listing_cache: "OrderedDict[tuple[str, str], tuple[tuple[str, str], ...]]" = OrderedDict()
_lock = threading.Lock()


@dataclass(frozen=True)
class FilingNarrative:
    result: NarrativeDocument
    documents: tuple[UnstructuredDocument, ...]
    notes: tuple[str, ...]      # about loading; the ruleset's own notes are on `result`
    by_id: Mapping[str, NarrativeBlock]


@dataclass(frozen=True)
class Exhibit:
    """One exhibit read as a filing of its own form, so `narrative.result` has status `unsupported_form`: every passage, no items.
    Its passages are under one section, keyed by the exhibit number, such as exhibit_21, and titled with the listed type."""
    type: str       # as the index lists it, such as EX-10.1
    name: str
    narrative: FilingNarrative


@dataclass(frozen=True)
class FilingExhibits:
    exhibits: tuple[Exhibit, ...]       # in the order of the types asked, then index page order
    notes: tuple[str, ...]              # about listing and fetching; each exhibit's own notes are on its narrative


def _type_pattern(types: Sequence[str]) -> re.Pattern[str]:
    return re.compile("(?:" + "|".join(re.escape(t) for t in types) + r")(\.|$)", re.IGNORECASE)


def exhibit_names(raw: bytes, types: Sequence[str]) -> list[tuple[str, str]]:
    """(type, name) of each HTML document an index page lists under one of `types` or a numbered part of one, in page order:
    EX-10 takes EX-10 and EX-10.1 but not EX-101. Names that are not plain file names are ignored."""
    return _names(raw, _type_pattern(types))


def _names(raw: bytes, pattern: re.Pattern[str]) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    header: list[str] | None = None
    for row in _index.index_page_rows(raw):
        lowered = [cell.lower() for cell in row]
        if "document" in lowered and "type" in lowered:
            header = lowered
        elif header is not None and len(row) == len(header):
            name = (row[header.index("document")].split() or [""])[0]
            listed_type = row[header.index("type")]
            if pattern.match(listed_type) and _HTML_NAME.fullmatch(name):
                found.append((listed_type, name))
    return found


def exhibit_13_names(raw: bytes) -> list[str]:
    """HTML EX-13 documents listed on an index page, in page order. Names that are not plain file names are ignored."""
    return [name for _, name in exhibit_names(raw, ("EX-13",))]


def _exhibits(cik: str, accession: str, base: str, filing: FilingId, notes: list[str]) -> list[UnstructuredDocument]:
    try:
        names = exhibit_13_names(_transport.http_get(f"{base}/{accession}-index.htm"))
    except LinkgraphError as exc:
        notes.append(f"the filing index could not be read, so exhibits were not searched: {exc}")
        return []
    documents = []
    for name in names:
        try:
            documents.append(extract(Document.of(f"{base}/{name}", name, _transport.http_get(f"{base}/{name}"), filing), role="exhibit"))
        except LinkgraphError as exc:
            notes.append(f"exhibit {name} could not be read: {exc}")
    return documents


EXPECTED_SECTIONS = {"10-K": ("item_1", "item_7", "item_8"), "10-Q": ("part_i_item_1", "part_i_item_2")}
EMPTY_SECTION_CHARACTERS = 500
LONG_SIGNATURES_CHARACTERS = 20_000


def _document_notes(documents: Sequence[UnstructuredDocument]) -> list[str]:
    notes = [f"{d.source.name}: SEC's usual delivery script was not recognised, so nothing was removed; if its bytes vary "
             "between fetches, its passage identifiers will too" for d in documents if not d.delivery_script_removed]
    # Damaged table markup can put blocks out of source order. No filing has shown it, and fixing it would need a new ruleset, so it is
    # reported wherever it appears: the text and its spans are still right, but passage order may not follow the document.
    notes += [f"{d.source.name}: some passages are out of source order, probably from damaged table markup, so do not rely on their order"
              for d in documents if order_problems(d) or overlap_problems(d)]
    return notes


def section_gaps(result: NarrativeDocument) -> list[str]:
    """Say when the section map looks wrong, since it is the ruleset's reading of the filing and can miss. The text is all there, under
    other sections, so a reader should search the whole filing. This reads the result and changes nothing in it."""
    characters: dict[str, int] = {}
    for passage in result.blocks:
        if passage.section_role == "content":
            characters[passage.section_key] = characters.get(passage.section_key, 0) + len(passage.text)
    gaps = []
    missing = [key for key in EXPECTED_SECTIONS.get(result.form, ()) if characters.get(key, 0) < EMPTY_SECTION_CHARACTERS]
    if missing:
        gaps.append(f"no content was found for {', '.join(missing)}. It may sit under another section, such as front_matter or exhibit_other, or "
                    "be in a table, so search the whole filing before concluding it is absent")
    # An 8-K reports any items it needs, so none is expected, but it always reports at least one.
    if result.form in CURRENT_REPORTS and result.status == "ok" and not any(s.item for s in result.sections):
        gaps.append("no 8-K item label was found, so every passage is under front_matter or signatures. Search the whole filing for the "
                    "items it reports")
    if result.form not in CURRENT_REPORTS and characters.get("signatures", 0) > LONG_SIGNATURES_CHARACTERS:
        gaps.append("the signatures section is unusually long, so it probably holds other content, such as financial statements placed after the "
                    "signatures. Search the whole filing, and treat a section map of Item 8 as unreliable here")
    return gaps


def load(filing: Mapping[str, Any]) -> FilingNarrative:
    """`filing` is a record from filings.index, which identifies the primary document."""
    cik, accession = filing["cik"], filing["accession"]
    key = (cik, accession, RULESET)
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    primary_name = filing.get("primary_document")
    if not primary_name:
        # Seen on filings from before 2001, which are one plain-text submission. The ruleset reads HTML only, so the text is not fetched.
        raise LinkgraphError(f"Filing {accession} has no primary document in SEC's index, which is usual for a plain-text filing from before "
                         f"2001. {RULESET} reads HTML only, so this filing's text cannot be read or cited. Do not retry: its index "
                         "record (form, dates, accession) is the only evidence available, so say that in the answer.")
    base = _index.filing_base_url(cik, accession)
    identity = FilingId(cik, accession)
    primary = extract(Document.of(f"{base}/{primary_name}", primary_name, _transport.http_get(f"{base}/{primary_name}"), identity),
                      role="primary_html")
    notes: list[str] = []
    documents = (primary, *_exhibits(cik, accession, base, identity, notes))
    notes += _document_notes(documents)
    result = extract_narrative(documents, form=filing["form"])
    notes += section_gaps(result)
    loaded = FilingNarrative(result, documents, tuple(notes), {p.narrative_id: p for p in result.blocks})
    with _lock:
        _cache[key] = loaded
        _cache.move_to_end(key)
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return loaded


def exhibit_section_key(exhibit_type: str) -> str:
    """exhibit_21 for EX-21, EX-21.1 or ex-21.01: the number before any part, so every part of one exhibit shares a key."""
    match = _EXHIBIT_TYPE.match(exhibit_type)
    if match is None:
        raise LinkgraphError(f"{exhibit_type!r} is not an exhibit type such as EX-21.1")
    return f"exhibit_{int(match.group(0)[3:])}"


def exhibit_narrative(document: Document, exhibit_type: str) -> FilingNarrative:
    """One exhibit's passages from its bytes, as `load_exhibits` builds them. A document that is not HTML raises LinkgraphError."""
    extracted = extract(document, role="exhibit")
    result = extract_narrative([extracted], form=exhibit_type, lead_section=(exhibit_section_key(exhibit_type), exhibit_type))
    return FilingNarrative(result, (extracted,), tuple(_document_notes((extracted,))), {p.narrative_id: p for p in result.blocks})


def _exhibit_types(types: Sequence[str]) -> tuple[str, ...]:
    if isinstance(types, str) or not types or not all(isinstance(t, str) and _EXHIBIT_TYPE.fullmatch(t) for t in types):
        raise LinkgraphError(f"types: {types!r} is not a list of exhibit types such as {list(EXHIBIT_TYPES)}")
    return tuple(dict.fromkeys(t.upper() for t in types))


def _listing(filing: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    """Every HTML exhibit on the filing's index page, as `exhibit_names` gives them. The page is read once per filing; a page that
    could not be read is not kept, so the next call tries again."""
    key = (filing["cik"], filing["accession"])
    with _lock:
        if key in _listing_cache:
            _listing_cache.move_to_end(key)
            return _listing_cache[key]
    raw = _transport.http_get(f"{_index.filing_base_url(filing['cik'], filing['accession'])}/{filing['accession']}-index.htm")
    listing = tuple(_names(raw, _ANY_EXHIBIT))
    with _lock:
        _listing_cache[key] = listing
        _listing_cache.move_to_end(key)
        while len(_listing_cache) > LISTING_CACHE_SIZE:
            _listing_cache.popitem(last=False)
    return listing


def _listed(filing: Mapping[str, Any], types: tuple[str, ...] | None) -> list[tuple[str, str]]:
    """The exhibits of `types`, or of any type if None, on the filing's index page, each name once."""
    pattern = _ANY_EXHIBIT if types is None else _type_pattern(types)
    first: dict[str, str] = {}
    for exhibit_type, name in _listing(filing):
        if pattern.match(exhibit_type):
            first.setdefault(name, exhibit_type)
    return [(exhibit_type, name) for name, exhibit_type in first.items()]


def _exhibit(filing: Mapping[str, Any], exhibit_type: str, name: str) -> Exhibit:
    # Keyed by document, not by the types asked for, so every selection and a later read of one exhibit share the parse.
    key = (filing["cik"], filing["accession"], RULESET, name)
    with _lock:
        if key in _exhibit_cache:
            _exhibit_cache.move_to_end(key)
            return _exhibit_cache[key]
    url = f"{_index.filing_base_url(filing['cik'], filing['accession'])}/{name}"
    identity = FilingId(filing["cik"], filing["accession"])
    exhibit = Exhibit(exhibit_type, name, exhibit_narrative(Document.of(url, name, _transport.http_get(url), identity), exhibit_type))
    with _lock:
        _exhibit_cache[key] = exhibit
        _exhibit_cache.move_to_end(key)
        while len(_exhibit_cache) > EXHIBIT_CACHE_SIZE:
            _exhibit_cache.popitem(last=False)
    return exhibit


def load_exhibits(filing: Mapping[str, Any], types: Sequence[str] = EXHIBIT_TYPES, limit: int | None = EXHIBIT_LIMIT) -> FilingExhibits:
    """The HTML exhibits of `types` that the filing's index lists, such as EX-21.1 for EX-21, in the order of `types` and in page
    order within a type. `limit` caps each type, since a 10-K can list dozens of EX-10s; None loads them all. An exhibit that cannot
    be listed or read is left out with a note."""
    wanted = _exhibit_types(types)
    if limit is not None and (type(limit) is not int or limit < 1):
        raise LinkgraphError(f"limit: {limit!r} is not a whole number of at least 1, or None")
    try:
        listed = _listed(filing, wanted)
    except LinkgraphError as exc:
        return FilingExhibits((), (f"the filing index could not be read, so no exhibits were listed: {exc}",))
    patterns = {t: _type_pattern((t,)) for t in wanted}
    by_type: dict[str, list[tuple[str, str]]] = {t: [] for t in wanted}
    for exhibit_type, name in listed:
        by_type[next(t for t, pattern in patterns.items() if pattern.match(exhibit_type))].append((exhibit_type, name))
    counts = {t: len(found) for t, found in by_type.items()}
    exhibits: list[Exhibit] = []
    notes: list[str] = []
    for exhibit_type, name in (pair for found in by_type.values() for pair in found[:limit]):
        try:
            exhibits.append(_exhibit(filing, exhibit_type, name))
        except LinkgraphError as exc:
            notes.append(f"exhibit {name} could not be read: {exc}")
    notes += [f"{count - limit} more {t} exhibits are listed but were not loaded, because the limit is {limit} per type"
              for t, count in counts.items() if limit is not None and count > limit]
    return FilingExhibits(tuple(exhibits), tuple(notes))


def load_exhibit(filing: Mapping[str, Any], name: str, types: Sequence[str] | None = EXHIBIT_TYPES) -> Exhibit:
    """The exhibit named `name`, which the filing's index must list under one of `types`, or under any exhibit type if None."""
    wanted = None if types is None else _exhibit_types(types)
    found = next((exhibit_type for exhibit_type, listed in _listed(filing, wanted) if listed == name), None)
    if found is None:
        kind = "an HTML exhibit" if wanted is None else f"an HTML exhibit of type {', '.join(wanted)}"
        raise LinkgraphError(f"exhibit: {name!r} is not {kind} in filing {filing['accession']}. "
                             "List the filing's exhibits to see their names.")
    return _exhibit(filing, found, name)


def clear_cache() -> None:
    with _lock:
        _cache.clear()
        _exhibit_cache.clear()
        _listing_cache.clear()
