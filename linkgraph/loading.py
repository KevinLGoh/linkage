"""Load one filing's narrative for the tools: fetch its primary document and any EX-13, then read them through the pipeline.
Other exhibits, such as EX-21 and EX-10 of a 10-K or EX-99 of an 8-K, are loaded only on request, each read on its own, so they
never change what `load` returns.

Documents come only from the filing's own index, never from a caller's URL or path. An exhibit that cannot be listed or read
is left out and named in a note, because the primary document alone is still worth reading. Results are kept in a small
in-process cache, since reading a large filing takes seconds and a reader asks for many passages. Filing text is the
issuer's: it is returned as data, and nothing here acts on it."""

from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from . import pipeline, validate
from .core.errors import LinkgraphError
from .core.refs import Document, FilingId, SourceRef
from .parsing.document import NarrativeBlock, NarrativeDocument
from .parsing.invariants import order_problems, overlap_problems
from .parsing.passages import RULESET
from .parsing.text_index import TEXT_INDEX, build_text_index
from .sources.sec import filings as _index
from .sources.sec import transport as _transport
from .sources.sec.documents import (HEADERS_NOTE, _ANY_EXHIBIT, _EXHIBIT_TYPE, _HTML_NAME, _READ_NAME, _TEXT_NAME, _type_pattern,
                                    all_exhibit_names, exhibit_13_names, has_document_table, header_page_names)
from .structured.section_join import CURRENT_REPORTS

CACHE_SIZE = 4
EXHIBIT_TYPES = ("EX-21", "EX-10")
EXHIBIT_LIMIT = 20
EXHIBIT_CACHE_SIZE = 64
LISTING_CACHE_SIZE = 64
_cache: "OrderedDict[tuple[str, str, str], FilingNarrative]" = OrderedDict()
_exhibit_cache: "OrderedDict[tuple[str, str, str, str], Exhibit]" = OrderedDict()
_listing_cache: "OrderedDict[tuple[str, str], _Listing]" = OrderedDict()
_lock = threading.Lock()


@dataclass(frozen=True)
class LoadedDocument:
    source: SourceRef           # records the bytes received, including SEC's delivery script
    read: pipeline.Read

    @property
    def content_sha256(self) -> str:
        return self.read.index.content_sha256

    @property
    def plain_text(self) -> bool:
        return self.read.index.index == TEXT_INDEX


@dataclass(frozen=True)
class FilingNarrative:
    result: NarrativeDocument
    documents: tuple[LoadedDocument, ...]
    notes: tuple[str, ...]      # about loading; the pipeline's own notes are on `result`
    by_id: Mapping[str, NarrativeBlock]

    def read_of(self, name: str) -> pipeline.Read:
        return next(document.read for document in self.documents if document.source.name == name)


@dataclass(frozen=True)
class Exhibit:
    """One exhibit read on its own, so `narrative.result` has status `no_sections`: every passage, no items. Its passages
    are under one section, keyed by the exhibit number, such as exhibit_21, and titled with the listed type."""
    type: str       # as the index lists it, such as EX-10.1
    name: str
    narrative: FilingNarrative


@dataclass(frozen=True)
class FilingExhibits:
    exhibits: tuple[Exhibit, ...]       # in the order of the types asked, then index page order
    notes: tuple[str, ...]              # about listing and fetching; each exhibit's own notes are on its narrative


def _loaded(raw: bytes, url: str, name: str, role: str, filing: FilingId, form: str, *, sections: bool) -> LoadedDocument:
    document = Document.of(url, name, raw, filing)
    source = SourceRef(document.ref.id, name, role, document.size, filing)
    if _TEXT_NAME.fullmatch(name):
        # Chosen by name, as the index lists it: old EDGAR table markup in a plain-text file would pass for HTML.
        return LoadedDocument(source, pipeline.Read(build_text_index(raw, name), None, None, ()))
    return LoadedDocument(source, pipeline.read_document(raw, name, form, sections=sections))


def _exhibits(accession: str, base: str, filing: FilingId, form: str, notes: list[str]) -> list[LoadedDocument]:
    try:
        raw = _transport.http_get(f"{base}/{accession}-index.htm")
    except LinkgraphError as exc:
        notes.append(f"the filing index could not be read, so exhibits were not searched: {exc}")
        return []
    if has_document_table(raw):
        names = exhibit_13_names(raw)
    else:
        try:
            headers = _transport.http_get(f"{base}/{accession}-index-headers.html")
        except LinkgraphError as exc:
            notes.append(f"the filing index lists no documents, and its header page could not be read, so exhibits were not searched: {exc}")
            return []
        notes.append(HEADERS_NOTE)
        ex13 = _type_pattern(("EX-13",))
        names = [name for listed_type, name in header_page_names(headers) if ex13.match(listed_type) and _HTML_NAME.fullmatch(name)]
    documents = []
    for name in names:
        try:
            # An EX-13 has no items of its own, so no section is placed in it: its passages are under exhibit_other.
            documents.append(_loaded(_transport.http_get(f"{base}/{name}"), f"{base}/{name}", name, "exhibit", filing, form, sections=False))
        except LinkgraphError as exc:
            notes.append(f"exhibit {name} could not be read: {exc}")
    return documents


EXPECTED_SECTIONS = {"10-K": ("item_1", "item_7", "item_8"), "10-Q": ("part_i_item_1", "part_i_item_2")}
EMPTY_SECTION_CHARACTERS = 500
LONG_SIGNATURES_CHARACTERS = 20_000


def _document_notes(documents: Sequence[LoadedDocument]) -> list[str]:
    html = [d for d in documents if not d.plain_text]
    notes = [f"{d.source.name}: SEC's usual delivery script was not recognised, so nothing was removed; if its bytes vary "
             "between fetches, its passage identifiers will too" for d in html if not d.read.index.delivery_script_removed]
    # Damaged table markup can put blocks out of source order. It is reported wherever it appears: the text and its
    # offsets are still right, but passage order may not follow the document.
    notes += [f"{d.source.name}: some passages are out of source order, probably from damaged table markup, so do not rely on their order"
              for d in html if order_problems(d.read.index) or overlap_problems(d.read.index)]
    # What the validator found of edgartools' reading of each document: tables it has not, a contents page it did not use.
    notes += [f"{d.source.name}: {finding.detail}" for d in html
              for finding in validate.validate(d.read, d.read.sections.form if d.read.sections is not None else "").findings
              if finding.check == "reader"]
    return notes


def section_gaps(result: NarrativeDocument) -> list[str]:
    """Say when the section map looks wrong, since it is edgartools' reading of the filing and can miss. The text is all there,
    under other sections, so a reader should search the whole filing. This reads the result and changes nothing in it."""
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
    if result.form in CURRENT_REPORTS and not any(s.item for s in result.sections):
        gaps.append("no 8-K item was placed, so every passage is under front_matter or signatures. Search the whole filing for the "
                    "items it reports")
    if result.form not in CURRENT_REPORTS and characters.get("signatures", 0) > LONG_SIGNATURES_CHARACTERS:
        gaps.append("the signatures section is unusually long, so it probably holds other content, such as financial statements placed after the "
                    "signatures. Search the whole filing, and treat a section map of Item 8 as unreliable here")
    return gaps


def _narrative(documents: Sequence[LoadedDocument], form: str, lead_section: tuple[str, str] | None = None) -> FilingNarrative:
    result = pipeline.read_filing([d.read for d in documents], form, lead_section=lead_section).narrative
    return FilingNarrative(result, tuple(documents), tuple(_document_notes(documents)), {p.narrative_id: p for p in result.blocks})


def load(filing: Mapping[str, Any]) -> FilingNarrative:
    """`filing` is a record from filings.index, which identifies the primary document. Its EX-13s are found on the filing's index
    page, or, if that page has no document table, as when SEC builds it with JavaScript, on the filing's header page, with a note."""
    cik, accession = filing["cik"], filing["accession"]
    key = (cik, accession, RULESET)
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    primary_name = filing.get("primary_document")
    if not primary_name:
        # Seen on filings from before 2001, which are one plain-text submission. Only HTML is read as a filing, so the text is not fetched.
        raise LinkgraphError(f"Filing {accession} has no primary document in SEC's index, which is usual for a plain-text filing from before "
                             f"2001. {RULESET} reads HTML only, so this filing's text cannot be read or cited. Do not retry: its index "
                             "record (form, dates, accession) is the only evidence available, so say that in the answer.")
    base = _index.filing_base_url(cik, accession)
    identity = FilingId(cik, accession)
    form = filing["form"]
    primary = _loaded(_transport.http_get(f"{base}/{primary_name}"), f"{base}/{primary_name}", primary_name, "primary_html", identity,
                      form, sections=True)
    if primary.plain_text:
        raise LinkgraphError(f"Filing {accession}'s primary document {primary_name} is plain text. {RULESET} reads HTML only as a filing, "
                             "so its text cannot be read or cited.")
    notes: list[str] = []
    documents = (primary, *_exhibits(accession, base, identity, form, notes))
    built = _narrative(documents, form)
    loaded = FilingNarrative(built.result, built.documents, (*notes, *built.notes, *section_gaps(built.result)), built.by_id)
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


def exhibit_narrative(raw: bytes, url: str, name: str, exhibit_type: str, filing: FilingId) -> FilingNarrative:
    """One exhibit's passages from its bytes, as `load_exhibits` builds them. A document named .txt is indexed line by line, any
    other is read as HTML, and one that is not HTML raises LinkgraphError."""
    loaded = _loaded(raw, url, name, "exhibit", filing, exhibit_type, sections=False)
    return _narrative((loaded,), exhibit_type, (exhibit_section_key(exhibit_type), exhibit_type))


def _unread_note(name: str) -> str:
    kind = name.rsplit(".", 1)[-1].upper()
    return f"exhibit {name} is a {kind} document, which is not read: only HTML and plain-text exhibits are"


def _exhibit_types(types: Sequence[str]) -> tuple[str, ...]:
    if isinstance(types, str) or not types or not all(isinstance(t, str) and _EXHIBIT_TYPE.fullmatch(t) for t in types):
        raise LinkgraphError(f"types: {types!r} is not a list of exhibit types such as {list(EXHIBIT_TYPES)}")
    return tuple(dict.fromkeys(t.upper() for t in types))


@dataclass(frozen=True)
class _Listing:
    exhibits: tuple[tuple[str, str], ...]
    notes: tuple[str, ...]


def _listing_of(filing: Mapping[str, Any]) -> _Listing:
    """Every exhibit with a plain file name on the filing's index page, in page order, including those not read, such as PDFs, so
    that they can be named. An index page with no document table is read from the filing's header page instead, with a note.
    The pages are read once per filing; a page that could not be read is not kept, so the next call tries again."""
    key = (filing["cik"], filing["accession"])
    with _lock:
        if key in _listing_cache:
            _listing_cache.move_to_end(key)
            return _listing_cache[key]
    base = f"{_index.filing_base_url(filing['cik'], filing['accession'])}/{filing['accession']}"
    raw = _transport.http_get(f"{base}-index.htm")
    if has_document_table(raw):
        listing = _Listing(tuple(all_exhibit_names(raw)), ())
    else:
        try:
            headers = _transport.http_get(f"{base}-index-headers.html")
        except LinkgraphError as exc:
            raise LinkgraphError(f"the index page lists no documents, and the filing's header page could not be read: {exc}") from exc
        listing = _Listing(tuple(header_page_names(headers)), (HEADERS_NOTE,))
    with _lock:
        _listing_cache[key] = listing
        _listing_cache.move_to_end(key)
        while len(_listing_cache) > LISTING_CACHE_SIZE:
            _listing_cache.popitem(last=False)
    return listing


def listing_notes(filing: Mapping[str, Any]) -> tuple[str, ...]:
    """What to say about where the filing's exhibits were listed from; nothing if the index page could not be read."""
    try:
        return _listing_of(filing).notes
    except LinkgraphError:
        return ()


def _listed(filing: Mapping[str, Any], types: tuple[str, ...] | None) -> list[tuple[str, str]]:
    """The exhibits of `types`, or of any type if None, on the filing's index page, each name once."""
    pattern = _ANY_EXHIBIT if types is None else _type_pattern(types)
    first: dict[str, str] = {}
    for exhibit_type, name in _listing_of(filing).exhibits:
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
    exhibit = Exhibit(exhibit_type, name, exhibit_narrative(_transport.http_get(url), url, name, exhibit_type, identity))
    with _lock:
        _exhibit_cache[key] = exhibit
        _exhibit_cache.move_to_end(key)
        while len(_exhibit_cache) > EXHIBIT_CACHE_SIZE:
            _exhibit_cache.popitem(last=False)
    return exhibit


def load_exhibits(filing: Mapping[str, Any], types: Sequence[str] = EXHIBIT_TYPES, limit: int | None = EXHIBIT_LIMIT) -> FilingExhibits:
    """The HTML and plain-text exhibits of `types` that the filing's index lists, such as EX-21.1 for EX-21, in the order of `types`
    and in page order within a type. `limit` caps each type, since a 10-K can list dozens of EX-10s; None loads them all. An exhibit
    that cannot be listed or read, or is of another kind, such as a PDF, is left out with a note."""
    wanted = _exhibit_types(types)
    if limit is not None and (type(limit) is not int or limit < 1):
        raise LinkgraphError(f"limit: {limit!r} is not a whole number of at least 1, or None")
    try:
        listed = _listed(filing, wanted)
    except LinkgraphError as exc:
        return FilingExhibits((), (f"the filing index could not be read, so no exhibits were listed: {exc}",))
    patterns = {t: _type_pattern((t,)) for t in wanted}
    by_type: dict[str, list[tuple[str, str]]] = {t: [] for t in wanted}
    exhibits: list[Exhibit] = []
    notes: list[str] = list(listing_notes(filing))
    for exhibit_type, name in listed:
        if not _READ_NAME.fullmatch(name):
            notes.append(_unread_note(name))
            continue
        by_type[next(t for t, pattern in patterns.items() if pattern.match(exhibit_type))].append((exhibit_type, name))
    counts = {t: len(found) for t, found in by_type.items()}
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
        kind = "an exhibit" if wanted is None else f"an exhibit of type {', '.join(wanted)}"
        raise LinkgraphError(f"exhibit: {name!r} is not {kind} in filing {filing['accession']}. "
                             "List the filing's exhibits to see their names.")
    if not _READ_NAME.fullmatch(name):
        raise LinkgraphError(f"{_unread_note(name)}, so it cannot be read or cited.")
    return _exhibit(filing, found, name)


def clear_cache() -> None:
    with _lock:
        _cache.clear()
        _exhibit_cache.clear()
        _listing_cache.clear()
