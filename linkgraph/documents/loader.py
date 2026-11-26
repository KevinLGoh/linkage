"""Load one filing's narrative for the tools: fetch its primary document and any EX-13, then run the frozen pipelines. Other
exhibits, such as EX-21 and EX-10 of a 10-K or EX-99 of an 8-K, are loaded only on request, each read on its own, so they never
change what `load` returns. `item_links` links an 8-K's items to the exhibits they name, reading the 8-K as `load` does.

Documents come only from the filing's own index, never from a caller's URL or path. An exhibit that cannot be listed or read
leaves the pointer unresolved and says so, because the primary document alone is still worth reading. Results are kept in a
small in-process cache, since parsing a large filing takes seconds and a reader asks for many passages. Filing text is the
issuer's: it is returned as data, and nothing here acts on it."""

from __future__ import annotations

import calendar
import html
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from ..core.errors import LinkgraphError
from ..sources.sec import filings as _index
from ..sources.sec import transport as _transport
from ..core.refs import Document, FilingId
from .passages import RULESET, NarrativeBlock, NarrativeDocument, extract_narrative
from .passages.sections import CURRENT_REPORTS
from .blocks import UnstructuredDocument, extract
from .blocks.invariants import order_problems, overlap_problems
from .blocks.text import TEXT_RULESET, extract_text

CACHE_SIZE = 4
EXHIBIT_TYPES = ("EX-21", "EX-10")
EXHIBIT_LIMIT = 20
EXHIBIT_CACHE_SIZE = 64
LISTING_CACHE_SIZE = 64
_EXHIBIT_TYPE = re.compile(r"EX-\d+", re.IGNORECASE)
_ANY_EXHIBIT = re.compile(r"EX-\d+(\.|$)", re.IGNORECASE)
_HTML_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.html?", re.IGNORECASE)
_TEXT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.txt", re.IGNORECASE)
_READ_NAME = re.compile(rf"{_HTML_NAME.pattern}|{_TEXT_NAME.pattern}", re.IGNORECASE)
_FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.[A-Za-z0-9]+")
_cache: "OrderedDict[tuple[str, str, str], FilingNarrative]" = OrderedDict()
_exhibit_cache: "OrderedDict[tuple[str, str, str, str], Exhibit]" = OrderedDict()
_listing_cache: "OrderedDict[tuple[str, str], _Listing]" = OrderedDict()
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
    """(type, name) of each HTML or plain-text document an index page lists under one of `types` or a numbered part of one, in
    page order: EX-10 takes EX-10 and EX-10.1 but not EX-101. Names that are not plain file names are ignored."""
    return _names(raw, _type_pattern(types), _READ_NAME)


def _names(raw: bytes, pattern: re.Pattern[str], names: re.Pattern[str] = _HTML_NAME) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    header: list[str] | None = None
    for row in _index.index_page_rows(raw):
        lowered = [cell.lower() for cell in row]
        if "document" in lowered and "type" in lowered:
            header = lowered
        elif header is not None and len(row) == len(header):
            name = (row[header.index("document")].split() or [""])[0]
            listed_type = row[header.index("type")]
            if pattern.match(listed_type) and names.fullmatch(name):
                found.append((listed_type, name))
    return found


def exhibit_13_names(raw: bytes) -> list[str]:
    """HTML EX-13 documents listed on an index page, in page order. Names that are not plain file names are ignored. A plain-text
    EX-13 is left out, so `load` reads only what it always has."""
    return [name for _, name in _names(raw, _type_pattern(("EX-13",)))]


def _exhibits(cik: str, accession: str, base: str, filing: FilingId, notes: list[str]) -> list[UnstructuredDocument]:
    try:
        raw = _transport.http_get(f"{base}/{accession}-index.htm")
    except LinkgraphError as exc:
        notes.append(f"the filing index could not be read, so exhibits were not searched: {exc}")
        return []
    if _has_document_table(raw):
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
            documents.append(extract(Document.of(f"{base}/{name}", name, _transport.http_get(f"{base}/{name}"), filing), role="exhibit"))
        except LinkgraphError as exc:
            notes.append(f"exhibit {name} could not be read: {exc}")
    return documents


EXPECTED_SECTIONS = {"10-K": ("item_1", "item_7", "item_8"), "10-Q": ("part_i_item_1", "part_i_item_2")}
EMPTY_SECTION_CHARACTERS = 500
LONG_SIGNATURES_CHARACTERS = 20_000


def _document_notes(documents: Sequence[UnstructuredDocument]) -> list[str]:
    notes = [f"{d.source.name}: SEC's usual delivery script was not recognised, so nothing was removed; if its bytes vary "
             "between fetches, its passage identifiers will too" for d in documents if not d.delivery_script_removed
             and d.ruleset != TEXT_RULESET]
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
    """One exhibit's passages from its bytes, as `load_exhibits` builds them. A document named .txt is read by the plain-text
    rules, any other by the HTML rules, and one that is not HTML raises LinkgraphError."""
    extracted = _extract_exhibit(document)
    result = extract_narrative([extracted], form=exhibit_type, lead_section=(exhibit_section_key(exhibit_type), exhibit_type))
    return FilingNarrative(result, (extracted,), tuple(_document_notes((extracted,))), {p.narrative_id: p for p in result.blocks})


def _extract_exhibit(document: Document) -> UnstructuredDocument:
    """Chosen by name, as the index lists it: old EDGAR table markup in a plain-text file would pass for HTML."""
    if _TEXT_NAME.fullmatch(document.ref.name):
        return extract_text(document, role="exhibit")
    return extract(document, role="exhibit")


def _unread_note(name: str) -> str:
    kind = name.rsplit(".", 1)[-1].upper()
    return f"exhibit {name} is a {kind} document, which is not read: only HTML and plain-text exhibits are"


def _exhibit_types(types: Sequence[str]) -> tuple[str, ...]:
    if isinstance(types, str) or not types or not all(isinstance(t, str) and _EXHIBIT_TYPE.fullmatch(t) for t in types):
        raise LinkgraphError(f"types: {types!r} is not a list of exhibit types such as {list(EXHIBIT_TYPES)}")
    return tuple(dict.fromkeys(t.upper() for t in types))


# SEC's header page for a filing: its SGML header, with each document's <TYPE> and <FILENAME>, shown as text, so the tags may be
# written as entities. Only the HTML tags that page is made of are dropped before reading, so SGML tags written raw survive.
_HEADER_PAGE_TAGS = re.compile(r"</?(?:html|head|title|body|pre|a|b|i|p|br|hr|div|span|font)\b[^>]*>", re.IGNORECASE)
_HEADER_DOCUMENT = re.compile(r"<DOCUMENT>(.*?)(?=<DOCUMENT>|\Z)", re.IGNORECASE | re.DOTALL)
_HEADER_FIELD = {field: re.compile(rf"<{field}>[ \t]*([^\s<]+)", re.IGNORECASE) for field in ("TYPE", "FILENAME")}
HEADERS_NOTE = ("the filing's index page lists no documents, as when SEC builds its table with JavaScript, so its exhibits were "
                "listed from the filing's header page instead")


def header_page_names(raw: bytes) -> list[tuple[str, str]]:
    """(type, name) of each exhibit with a plain file name on a filing's -index-headers.html page, in page order."""
    text = html.unescape(_HEADER_PAGE_TAGS.sub("", raw.decode("utf-8", "replace")))
    found = []
    for document in _HEADER_DOCUMENT.finditer(text):
        fields = {field: pattern.search(document.group(1)) for field, pattern in _HEADER_FIELD.items()}
        if fields["TYPE"] and fields["FILENAME"]:
            listed_type, name = fields["TYPE"].group(1), fields["FILENAME"].group(1)
            if _ANY_EXHIBIT.match(listed_type) and _FILE_NAME.fullmatch(name):
                found.append((listed_type, name))
    return found


def _has_document_table(raw: bytes) -> bool:
    return any("document" in lowered and "type" in lowered for lowered in ([cell.lower() for cell in row] for row in _index.index_page_rows(raw)))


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
    if _has_document_table(raw):
        listing = _Listing(tuple(_names(raw, _ANY_EXHIBIT, _FILE_NAME)), ())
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


def _listing(filing: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    return _listing_of(filing).exhibits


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


# An 8-K item names its exhibits in its text, "furnished as Exhibit 99.1", or in a row of the exhibit list under Item 9.01 (Item 7
# before August 2004), "99.1 Press release dated ...". A number is read only where one of these says it is an exhibit's.
# `item_links` adds the exhibit index after the signatures and a few narrower rules.
_NUMBER = r"\d{1,3}(?:\.\d{1,3})?(?!\.?\d)"
_MENTION = re.compile(rf"\bexhibits?\s+(?:nos?\.?\s*)?({_NUMBER}(?:\s*(?:,\s*(?:and\s+|&\s*)?|and\s+|&\s*|through\s+){_NUMBER})*)", re.IGNORECASE)
_LIST_ROW = re.compile(rf"\s*(?:exhibit\s+(?:no\.?\s*)?|ex-)?({_NUMBER})(?:\s|$)", re.IGNORECASE)     # "EX-3.1 Bylaws" too
# 2.02 or 9.01 opens an item's own caption, not an exhibit row, unless the index page writes an exhibit's type so, as EX-1.01 or
# EX-4.01: a filer that numbers its exhibits 1.01 and 4.01 lists them that way.
_ITEM_NUMBER = re.compile(r"[1-9]\.0\d")
# "Exhibit 4.1 to the Registration Statement" or "to Pfizer's Current Report" is another filing's exhibit; "to this report" is not.
# So is "Exhibit 4(i) to ExxonMobil Holdings Corporation's Form 8-K", with a lettered part and a name of several capitalised words.
_ELSEWHERE = re.compile(r"(?:\s*\((?:[ivx]{1,4}|[a-z])\))?\s*(?:to|of|in)\s+(?:the|our|its|their|[a-z][\w&.-]*['’]s"
                        r"|(?-i:(?:[A-Z][\w&.,-]*\s+){1,5}[A-Z][\w&.-]*)['’]s)\b", re.IGNORECASE)
# With no owner, "Exhibit 99.1 to Form 8-K" is this filing's, as in "filed herewith as Exhibit 99.1 to Form 8-K". It is another's
# when the form is another than 8-K, "to Form 10-Q", or is "a" Form 8-K, or is dated or filed, "to Form 8-K dated May 1, 2003",
# or when the words just before say the exhibit was filed before: "previously filed as" or "incorporated by reference to".
_OWNERLESS_FORM = re.compile(r"(?:\s*\((?:[ivx]{1,4}|[a-z])\))?\s*(?:to|of|in)\s+(an?\s+)?(?:(?:current|annual|quarterly)\s+report\s+on\s+"
                             r"|registration\s+statement\s+on\s+)?form\s+([a-z0-9]+-[a-z0-9]+(?:/a)?)\b", re.IGNORECASE)
_THIS_FORM = re.compile(r"8-k(?:/a)?", re.IGNORECASE)
_DATED = re.compile(r",?\s*(?:dated\b|(?:filed|furnished|submitted)\b(?!\s+here)|(?:of|on)\s+(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|"
                    r"oct|nov|dec)[a-z]*\.?\s+)?\d)", re.IGNORECASE)
_FILED_BEFORE = re.compile(r"\b(?:previously|heretofore|earlier)\s+(?:been\s+)?(?:filed|furnished|included|attached|submitted)\b[^.;]*$"
                           r"|\bincorporated\s+(?:herein\s+)?by\s+reference\s+(?:to|from)\s+$", re.IGNORECASE)


def _another_filings(text: str, start: int, end: int) -> bool:
    """Whether the mention of an exhibit at text[start:end] names another filing's exhibit, by what follows it or, where it is
    followed by an ownerless Form 8-K, by what comes just before."""
    if _ELSEWHERE.match(text, end):
        return True
    form = _OWNERLESS_FORM.match(text, end)
    if form is None:
        return False
    return bool(form.group(1)) or not _THIS_FORM.fullmatch(form.group(2)) or bool(_DATED.match(text, form.end())) \
        or bool(_FILED_BEFORE.search(text[:start]))


def exhibit_number(exhibit_type: str) -> tuple[int, str | None]:
    """(99, "1") for EX-99.1 or EX-99.01, (99, None) for EX-99. A part that is not a number, as in EX-101.LAB, is kept as written."""
    match = re.fullmatch(r"EX-0*(\d+)(?:\.(.+))?", exhibit_type.strip(), re.IGNORECASE)
    if match is None:
        raise LinkgraphError(f"{exhibit_type!r} is not an exhibit type such as EX-99.1")
    part = match.group(2)
    return int(match.group(1)), None if part is None else str(int(part)) if part.isdigit() else part.upper()


def _shown(number: Number) -> str:
    return str(number[0]) if number[1] is None else f"{number[0]}.{number[1]}"


def _item_like(number: str, written: frozenset[str]) -> bool:
    return bool(_ITEM_NUMBER.fullmatch(number)) and number not in written


def _cited_numbers(text: str, written: frozenset[str] = frozenset()) -> list[tuple[tuple[int, str | None], bool]]:
    """The exhibit numbers a passage names, each with whether the word "Exhibit" stands before it."""
    found: list[tuple[tuple[int, str | None], bool]] = []
    for match in _MENTION.finditer(text):
        if _another_filings(text, match.start(), match.end()):
            continue
        numbers = re.findall(rf"(through\s+)?({_NUMBER})", match.group(1), re.IGNORECASE)
        for index, (through, number) in enumerate(numbers):
            cited = exhibit_number(f"EX-{number}")
            last = exhibit_number(f"EX-{numbers[index - 1][1]}") if index else None
            if through and last and last[0] == cited[0] and last[1] and cited[1] and last[1].isdigit() and cited[1].isdigit():
                found += [((cited[0], str(part)), True) for part in range(int(last[1]) + 1, int(cited[1]))]
            found.append((cited, True))
    row = _LIST_ROW.match(text)
    if row and not _item_like(row.group(1), written):
        found.append((exhibit_number(f"EX-{row.group(1)}"), False))
    return found


def _matching(cited: tuple[int, str | None], said_exhibit: bool, listed: Sequence[tuple[tuple[int, str | None], str]]) -> list[str]:
    exact = [name for number, name in listed if number == cited]
    if exact:
        return exact
    # The index often lists an exhibit by its number alone, EX-99, where the 8-K calls it 99.1, or the other way round. Only the
    # one exhibit of that number can be meant, and a bare number in a row, "10 days", is not taken for one with a part.
    same = [(number, name) for number, name in listed if number[0] == cited[0]]
    if len(same) != 1:
        return []
    (base, part), name = same[0]
    if (cited[1] is not None and part is None) or (said_exhibit and cited[1] is None and part is not None and part.isdigit()):
        return [name]
    return []


# How a link was made, strongest first. An item keeps the strongest basis for each exhibit.
BASIS_NUMBER = "number"                 # the item's text or its exhibit list names the exhibit's number
BASIS_EXHIBIT_HEADING = "exhibit_heading"   # a number the index page's types cannot place, matched to the number the exhibit prints
BASIS_DESCRIPTION = "description"       # such a number, described as a press release, matched to the one exhibit that says it is one
BASIS_ELIMINATION = "elimination"       # the one such number left, matched to the one exhibit of its base left, all others matched
BASIS_EXHIBIT_INDEX = "exhibit_index"   # the exhibit index after the signatures names it, tied to the exhibit-list item
BASIS_OTHER_ITEM = "other_item"         # an item that names it says it answers this item too
BASIS_ONLY_EXHIBIT = "only_exhibit"     # the item says "attached as an exhibit" with no number, and the filing lists one exhibit
EXHIBIT_LIST_ITEMS = ("item_9_01", "item_7")       # Financial Statements and Exhibits, and its number before August 2004
DATA_EXHIBITS = (101, 104)              # interactive data files and the cover page file, not documents an item describes
_INDEX_TITLE = re.compile(r"(?:exhibit\s+index|index\s+(?:to|of)\s+exhibits|exhibits?\s+list|list\s+of\s+exhibits)\W*", re.IGNORECASE)
_COLUMN_HEADING = re.compile(r"(?:exhibits?|numbers?|nos?\.?|descriptions?|titles?|of|or|and|[#\s.:])+", re.IGNORECASE)
_TABLE_NUMBER = re.compile(rf"\s*(exhibit\s+(?:no\.?\s*)?|ex-)?({_NUMBER})\s*", re.IGNORECASE)
# "Attached as an exhibit to this report" or "furnished herewith as an exhibit": this report's exhibit, with no number.
_UNNUMBERED = re.compile(r"\b(?:attached|furnished)\s+(?:(?:hereto|herewith)\s+as\s+an\s+exhibit\b|as\s+an\s+exhibit\s+"
                         r"(?:to\s+this\s+(?:current\s+)?report|hereto|herewith)\b)", re.IGNORECASE)
_NOT_NOW = re.compile(r"\b(?:will|would|was|were|been|previously)\s+(?:be\s+)?$", re.IGNORECASE)
# "furnished pursuant to both Item 2.02 and Item 7.01", "under Items 7.01 and 8.01"
_BOTH_ITEMS = re.compile(r"\b(?:pursuant\s+to|under)\s+(?:both\s+)?items?\s+(\d{1,2}(?:\.\d\d)?)\s*,?\s+(?:and|&)\s+(?:item\s+)?"
                         r"(\d{1,2}(?:\.\d\d)?)(?![\d.]\d)", re.IGNORECASE)

Rows = Sequence[Sequence[str]]
Number = tuple[int, str | None]
# An exhibit prints its own number at its top, "EXHIBIT 99.2". SEC's copy of a filing opens with the document's type and file name
# from its header, "EX-99" and "dex991.htm", which are the index page's, so they are passed over. Below them it may show the
# description the filer gave the document, which some write as a type, "EX-99.1"; that form counts only where its number is not
# the listed type's, since it then cannot be SEC's type line. No saved exhibit prints that form in its own text.
_OWN_NUMBER = re.compile(rf"exhibit\s+(?:no\.?\s*)?({_NUMBER})\W*", re.IGNORECASE)
_OWN_TYPE = re.compile(rf"ex-({_NUMBER})\W*", re.IGNORECASE)
HEADING_PASSAGES = 5


def own_exhibit_number(exhibit: Exhibit) -> Number | None:
    """The number an exhibit gives itself, as `exhibit_number` gives it: a passage that is only "Exhibit 99.2" among its first
    HEADING_PASSAGES passages, not counting SEC's lines of its type and file name, or else one that is only "EX-99.2" there, if
    that number is not the listed type's. None if it gives none there."""
    listed = exhibit_number(exhibit.type)
    labelled: Number | None = None
    counted = 0
    for passage in exhibit.narrative.result.blocks:
        text = " ".join(passage.text.split())
        if text.upper() == exhibit.type.upper() or text == exhibit.name:
            continue
        match = _OWN_NUMBER.fullmatch(text)
        if match:
            return exhibit_number(f"EX-{match.group(1)}")
        short = _OWN_TYPE.fullmatch(text)
        if short and labelled is None and exhibit_number(f"EX-{short.group(1)}") != listed:
            labelled = exhibit_number(f"EX-{short.group(1)}")
        counted += 1
        if counted >= HEADING_PASSAGES:
            break
    return labelled


# A row of the 8-K's exhibit list that describes its exhibit as a press or news release, "99.2 News Release disseminated on ...".
# "Earnings release" is left out, since "Earnings Release Financial Supplement" is not one. An exhibit says it is one in a title
# or a top line that is only "Press Release", "News Release" or "For Immediate Release".
_RELEASE = re.compile(r"\b(?:press|news)\s+release\b", re.IGNORECASE)
_RELEASE_MARK = re.compile(r"(?:press|news)\s+release|for\s+immediate\s+release", re.IGNORECASE)
_HTML_TITLE = re.compile(rb"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
# An HTML title is not shown with the text, so a release that says so there alone must also carry a date its 8-K's list gives it,
# "News Release disseminated on October 16, 2003". A release often sets contacts above its dateline, so its first DATE_PASSAGES
# passages are searched: in the saved releases whose list gives a date, 55 of 68 carry it there, 34 in the first five.
DATE_PASSAGES = 10
_DATE = re.compile(r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?"
                   r"|nov(?:ember)?|dec(?:ember)?)\.?\s+(\d{1,2}),?\s+((?:19|20)\d\d)\b", re.IGNORECASE)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
Date = tuple[int, int, int]


def dates_in(text: str) -> frozenset[Date]:
    """(year, month, day) of each date written "October 16, 2003" or "Oct. 16, 2003" in `text`."""
    return frozenset((int(m.group(3)), _MONTHS.index(m.group(1)[:3].lower()) + 1, int(m.group(2))) for m in _DATE.finditer(text))


def _top_texts(exhibit: Exhibit) -> list[str]:
    """Its passages' text, past SEC's lines of its type and file name."""
    top = (" ".join(passage.text.split()) for passage in exhibit.narrative.result.blocks)
    return [text for text in top if text.upper() != exhibit.type.upper() and text != exhibit.name]


def _marks_release(text: str) -> bool:
    return bool(_RELEASE_MARK.fullmatch(" ".join(text.split()).strip(" .:")))


def _title_says_release(exhibit: Exhibit, content: bytes) -> bool:
    title = _HTML_TITLE.search(content)
    return bool(title) and _marks_release(html.unescape(title.group(1).decode(exhibit.narrative.documents[0].encoding, "replace")))


def says_it_is_a_release(exhibit: Exhibit, content: bytes) -> bool:
    """Whether an exhibit's HTML title, or one of its first HEADING_PASSAGES passages past SEC's lines of its type and file name,
    is only "Press Release", "News Release" or "For Immediate Release". `content` is the exhibit's bytes."""
    return _title_says_release(exhibit, content) or any(map(_marks_release, _top_texts(exhibit)[:HEADING_PASSAGES]))


def title_release_dates(exhibit: Exhibit, content: bytes) -> frozenset[Date] | None:
    """For an exhibit that says it is a release in its HTML title alone (`says_it_is_a_release`), the dates its first
    DATE_PASSAGES passages carry, past SEC's lines; None for any other exhibit."""
    top = _top_texts(exhibit)
    if any(map(_marks_release, top[:HEADING_PASSAGES])) or not _title_says_release(exhibit, content):
        return None
    return frozenset().union(*map(dates_in, top[:DATE_PASSAGES]))


def _shown_date(date: Date) -> str:
    return f"{calendar.month_name[date[1]]} {date[2]}, {date[0]}"


@dataclass(frozen=True)
class ItemLinks:
    items: dict[str, tuple[str, ...]]           # each item section, in section order: its exhibits, in listing order
    bases: dict[str, dict[str, str]]            # item section, then exhibit name: how the link was made, a BASIS_ value
    outside_items: dict[str, tuple[str, ...]]   # exhibit name: where the filing names it without tying it to an item,
                                                # "exhibit_index" or "front_matter", in listing order
    notes: tuple[str, ...]


def _list_table_numbers(rows: Rows, written: frozenset[str] = frozenset()) -> list[tuple[tuple[int, str | None], bool]]:
    """The exhibit numbers of a data table laid out as an exhibit list: every row whose first filled cell is not a column heading
    opens with an exhibit number. Any other table names none."""
    found = []
    for row in rows:
        first = next((cell for cell in row if cell), "")
        if not first or _COLUMN_HEADING.fullmatch(first):
            continue
        match = _TABLE_NUMBER.fullmatch(first)
        if match is None or _item_like(match.group(2), written):
            return []
        found.append((exhibit_number(f"EX-{match.group(2)}"), bool(match.group(1))))
    return found


def _descriptions(blocks: Sequence[NarrativeBlock], table_rows: Callable[[NarrativeBlock], Rows | None] | None,
                  written: frozenset[str]) -> dict[Number, list[str]]:
    """What each row of an exhibit list outside the front matter says after its number, "99.2 News Release ...", in text or in
    a data table whose first filled cell is the number."""
    found: dict[Number, list[str]] = {}
    for passage in blocks:
        if passage.section_key == "front_matter":
            continue
        rows: list[str] = []
        if passage.kind != "table":
            rows = [" ".join(passage.text.split())]
        elif table_rows is not None:
            for row in table_rows(passage) or ():
                cells = [cell for cell in row if cell]
                match = _TABLE_NUMBER.fullmatch(cells[0]) if len(cells) > 1 else None
                if match:
                    rows.append(f"{match.group(2)} {' '.join(cells[1:])}")
        for text in rows:
            match = _LIST_ROW.match(text)
            if match and not _item_like(match.group(1), written):
                found.setdefault(exhibit_number(f"EX-{match.group(1)}"), []).append(text[match.end():])
    return found


def _numbers(passage: NarrativeBlock, table_rows: Callable[[NarrativeBlock], Rows | None] | None,
             written: frozenset[str] = frozenset()) -> list[tuple[tuple[int, str | None], bool]]:
    if passage.kind != "table":
        return _cited_numbers(passage.text, written)
    rows = table_rows(passage) if table_rows is not None else None
    return _list_table_numbers(rows, written) if rows else []


def _exhibit_index(blocks: Sequence[NarrativeBlock], table_rows: Callable[[NarrativeBlock], Rows | None] | None,
                   written: frozenset[str] = frozenset()) -> list[tuple[tuple[int, str | None], bool]]:
    """The numbers in each exhibit index after the signatures: the rows under a title such as "Exhibit Index", past any column
    headings, up to the first passage that is not a row. A run of rows, not all that follows, since an exhibit may follow its index."""
    found: list[tuple[tuple[int, str | None], bool]] = []
    after = [p for p in blocks if p.section_key == "signatures"]
    for at, passage in enumerate(after):
        if passage.kind == "table" or not _INDEX_TITLE.fullmatch(passage.text.strip()):
            continue
        for row in after[at + 1:]:
            if row.kind == "page_artifact" or (row.kind != "table" and _COLUMN_HEADING.fullmatch(row.text)):
                continue
            numbers = _numbers(row, table_rows, written)
            if not numbers:
                break
            found += numbers
    return found


def _left_by_elimination(numbered: Sequence[tuple[Number, str]], unplaced: Mapping[Number, Sequence[str | None]],
                         named: set[Number], by_own_number: set[str], by_description: Mapping[str, Number],
                         printed: Mapping[str, Number | None],
                         unread: set[str]) -> tuple[tuple[Number, str], list[tuple[str, Number]]] | None:
    """The one number and exhibit left, and the others of that base with the numbers they are matched to, where the elimination
    rule of `item_links` holds. `unplaced` holds only numbers of a base the index page lists, and `named` every number named."""
    if len(unplaced) != 1:
        return None
    (cited,) = unplaced
    names = list(dict.fromkeys(name for number, name in numbered if number[0] == cited[0]))
    numbers = {number for number in named if number[0] == cited[0]}
    if cited[1] is None or len(names) < 2 or any(number[1] is not None for number, name in numbered if number[0] == cited[0]) \
            or len(numbers) != len(names) or any(number[1] is None for number in numbers):
        return None
    matched = {name: printed[name] for name in names if name in by_own_number}
    matched.update((name, number) for name, number in by_description.items() if name in names)
    rest = [name for name in names if name not in matched]
    if len(rest) != 1 or set(matched.values()) != numbers - {cited} or len(matched) != len(names) - 1:
        return None
    name = rest[0]
    if name not in printed or printed[name] is not None or name in unread:
        return None
    return (cited, name), [(other, matched[other]) for other in names if other in matched]


def item_links(result: NarrativeDocument, listing: Sequence[tuple[str, str]],
               table_rows: Callable[[NarrativeBlock], Rows | None] | None = None,
               own_number: Callable[[str], Number | None] | None = None,
               is_release: Callable[[str], bool] | None = None,
               title_dates: Callable[[str], frozenset[Date] | None] | None = None) -> ItemLinks:
    """Link an 8-K's item sections to the listed exhibits they name. `listing` is (type, name) pairs as `exhibit_names` gives
    them. `table_rows` gives a table passage's rows, so a data table laid out as an exhibit list counts as the list; without it a
    table names nothing. `own_number` gives the number a listed exhibit prints for itself (`own_exhibit_number`), or None, and
    raises LinkgraphError for one it cannot read, which then prints none and is never the one left by elimination. It is asked
    only about the exhibits a number could mean when the index page's types cannot place it, and so is `is_release`, which says
    whether a listed exhibit says at its top that it is a press release (`says_it_is_a_release`), and `title_dates`, which gives
    the dates near the top of one that says so in its HTML title alone, or None (`title_release_dates`). The rules, each
    deterministic, and none links to an item the filing does not have:

    - number: an item's passages name the exhibit's number, "furnished as Exhibit 99.1", or open a row of its list with it,
      "99.1 Press release", in text or in a data table whose rows all open with exhibit numbers. A row opening "1.01", which
      could be an item's caption, counts only if the index page lists an exhibit as EX-1.01.
    - exhibit_heading: as number, or as exhibit_index below, but the index page lists no exhibit of that number, only several of
      its base number, as two bare EX-99s, or one numbered otherwise, as EX-99.1 for the 8-K's "Exhibit 99.2". The exhibit of
      that base number that prints the number itself at its top, "Exhibit 99.2" (`own_exhibit_number`), is linked, if exactly one does; a note says so
      when that number differs from the index page's. No exhibit is linked by its position.
    - description: as exhibit_heading, where no exhibit prints the number: the 8-K's exhibit list describes that number, and no
      other of its base, as a press or news release, "99.2 News Release disseminated on ...", and exactly one exhibit of that
      base says at its top that it is one, is listed with no part, as a bare EX-99, and prints no number. One that says so in its
      HTML title alone must also carry, among its first DATE_PASSAGES passages, a date the list gives that number. A note says
      so. When a number stays unplaced so, a note names the bare exhibits that print none.
    - elimination: as description, for the one number left: the index page lists its base only as bare exhibits, as many as the
      distinct numbers of that base the filing names, all with a part ("99.1" and "99.2" for two bare EX-99s); every other of
      those numbers is matched by exhibit_heading or description, each to its own exhibit; no other number the filing names is
      left unplaced; and the one exhibit left was read and prints no number. A note says so. A match by elimination is never
      used to eliminate another.
    - exhibit_index: an exhibit index after the signatures names it, tied to Item 9.01 (Item 7 before August 2004). A filing
      without that item ties the index to nothing, and `outside_items` says the index names it.
    - other_item: a passage of one item says it is furnished "pursuant to both Item 2.02 and Item 7.01", and both items are in
      the filing: the exhibits that passage names link to the other item too, since the filer says they answer both.
    - only_exhibit: an item that names no listed exhibit says one is "attached as an exhibit to this report" or "furnished
      herewith as an exhibit", with no number. It links only if the filing lists one exhibit, apart from data files (EX-101,
      EX-104), or else one EX-99, and a note says the link rests on that.

    The front matter is not an item, and a mention there, such as an amendment's note on what it changes in "Exhibit 99.1",
    does not say which item the exhibit answers, so it links nothing; `outside_items` records it. Only the word "Exhibit" before
    a number counts there, since a cover page opens lines with street numbers."""
    numbered = [(exhibit_number(exhibit_type), name) for exhibit_type, name in listing]
    listed_as: dict[str, Number] = {}
    for number, name in numbered:
        listed_as.setdefault(name, number)
    written = frozenset(exhibit_type[3:] for exhibit_type, _ in listing if _ITEM_NUMBER.fullmatch(exhibit_type[3:]))
    order = list(dict.fromkeys(name for _, name in listing))
    keys = [s.key for s in result.sections if s.item]
    bases: dict[str, dict[str, str]] = {key: {} for key in keys}
    outside: dict[str, list[str]] = {}
    notes: list[str] = []

    printed: dict[str, Number | None] = {}
    by_own_number: set[str] = set()
    released: dict[str, bool] = {}
    title_dated: dict[str, frozenset[Date] | None] = {}
    by_description: dict[str, Number] = {}
    dated: dict[str, Date] = {}                 # a release marked in its title alone: the date it shares with the list
    undated: dict[str, Number] = {}
    unplaced: dict[Number, list[str | None]] = {}      # where each number no rule placed is named: an item, or as `outside_items`
    named_numbers: set[Number] = set()
    unread: set[str] = set()
    eliminated: dict[Number, str] = {}
    descriptions = _descriptions(result.blocks, table_rows, written) if is_release is not None else {}

    def printed_number(name: str) -> Number | None:
        if name not in printed:
            try:
                printed[name] = own_number(name) if own_number is not None else None
            except LinkgraphError:
                printed[name] = None
                unread.add(name)
        return printed[name]

    def by_release(cited: Number) -> list[str]:
        if is_release is None or cited[1] is None:
            return []
        described = {number for number, texts in descriptions.items()
                     if number[0] == cited[0] and any(_RELEASE.search(text) for text in texts)}
        if described != {cited}:
            return []
        candidates = list(dict.fromkeys(name for number, name in numbered if number[0] == cited[0]))
        for name in candidates:
            if name not in released:
                released[name] = is_release(name)
        marked = [name for name in candidates if released[name]]
        if len(marked) != 1 or listed_as[marked[0]][1] is not None or printed_number(marked[0]) is not None:
            return []
        if marked[0] not in title_dated:
            title_dated[marked[0]] = title_dates(marked[0]) if title_dates is not None else None
        carried = title_dated[marked[0]]
        if carried is not None:
            shared = sorted(carried & frozenset().union(*(dates_in(text) for text in descriptions[cited] if _RELEASE.search(text))))
            if not shared:
                undated[marked[0]] = cited
                return []
            dated[marked[0]] = shared[0]
        by_description[marked[0]] = cited
        return marked

    def by_heading(cited: Number, said_exhibit: bool) -> list[str]:
        if own_number is None or (cited[1] is None and not said_exhibit):
            return []
        candidates = list(dict.fromkeys(name for number, name in numbered if number[0] == cited[0]))
        found = [name for name in candidates if printed_number(name) == cited]
        if len(found) != 1:
            return []
        by_own_number.add(found[0])
        return found

    def resolved(numbers: Sequence[tuple[Number, bool]], where: str | None) -> list[tuple[str, str | None]]:
        """Each exhibit the numbers name, with the basis it was found by if not its listed type: BASIS_EXHIBIT_HEADING,
        BASIS_DESCRIPTION or BASIS_ELIMINATION. `where` is the item that names them, "exhibit_index" or "front_matter"."""
        found: list[tuple[str, str | None]] = []
        for cited, said_exhibit in numbers:
            matched = [(name, None) for name in _matching(cited, said_exhibit, numbered)]
            matched = matched or [(name, BASIS_EXHIBIT_HEADING) for name in by_heading(cited, said_exhibit)]
            if not matched and (cited[1] is not None or said_exhibit) and any(number[0] == cited[0] for number, _ in numbered):
                if cited in eliminated:
                    matched = [(eliminated[cited], BASIS_ELIMINATION)]
                else:
                    matched = [(name, BASIS_DESCRIPTION) for name in by_release(cited)]
                if not matched:
                    unplaced.setdefault(cited, []).append(where)
            if where is not None:
                named_numbers.add(cited)
            found += matched
        return found

    def named(numbers: Sequence[tuple[Number, bool]], where: str | None = None) -> list[str]:
        return [name for name, _ in resolved(numbers, where)]

    unnumbered: dict[str, bool] = {key: False for key in keys}
    for passage in result.blocks:
        if passage.section_key in bases:
            for name, basis in resolved(_numbers(passage, table_rows, written), passage.section_key):
                bases[passage.section_key].setdefault(name, basis or BASIS_NUMBER)
            unnumbered[passage.section_key] |= passage.kind != "table" and any(
                not _NOT_NOW.search(passage.text[:m.start()]) for m in _UNNUMBERED.finditer(passage.text))
        elif passage.section_key == "front_matter" and passage.kind != "table":
            for name in named([(cited, True) for cited, said_exhibit in _cited_numbers(passage.text) if said_exhibit], "front_matter"):
                outside.setdefault(name, []).append("front_matter")

    indexed_by: dict[str, str | None] = {}
    for name, basis in resolved(_exhibit_index(result.blocks, table_rows, written), "exhibit_index"):
        indexed_by.setdefault(name, basis)
    list_item = next((key for key in EXHIBIT_LIST_ITEMS if key in bases), None)

    left = _left_by_elimination(numbered, unplaced, named_numbers, by_own_number, by_description, printed, unread)
    if left is not None:
        (cited, name), _ = left
        eliminated[cited] = name
        for where in dict.fromkeys(unplaced.pop(cited)):
            if where in bases:
                bases[where].setdefault(name, BASIS_ELIMINATION)
            elif where == "exhibit_index":
                indexed_by.setdefault(name, BASIS_ELIMINATION)
            elif where == "front_matter":
                outside.setdefault(name, []).append("front_matter")
    indexed = list(indexed_by)
    for name in indexed:
        if list_item is not None:
            bases[list_item].setdefault(name, indexed_by[name] or BASIS_EXHIBIT_INDEX)
        else:
            outside.setdefault(name, []).append("exhibit_index")

    for passage in result.blocks:
        if passage.section_key not in bases or passage.kind == "table":
            continue
        for match in _BOTH_ITEMS.finditer(passage.text):
            both = [f"item_{number.replace('.', '_')}" for number in match.groups()]
            if passage.section_key in both and all(key in bases for key in both):
                for name in named(_cited_numbers(passage.text)):
                    for key in both:
                        bases[key].setdefault(name, BASIS_OTHER_ITEM)

    documents = [(number, name) for number, name in numbered if number[0] not in DATA_EXHIBITS]
    for kind, candidates in (("exhibit", documents), ("EX-99", [(n, name) for n, name in documents if n[0] == 99])):
        if len({name for _, name in candidates}) == 1:
            only, only_kind = candidates[0][1], kind
            break
    else:
        only = only_kind = None
    for key in keys:
        if unnumbered[key] and only is not None and not any(basis in (BASIS_NUMBER, BASIS_EXHIBIT_HEADING, BASIS_DESCRIPTION,
                                                                      BASIS_ELIMINATION) for basis in bases[key].values()):
            bases[key].setdefault(only, BASIS_ONLY_EXHIBIT)
            if bases[key][only] == BASIS_ONLY_EXHIBIT:
                notes.append(f"{key} says an exhibit is attached without giving its number; it is linked to {only} only because that "
                             f"is the one {only_kind} the filing lists")

    linked = {name for found in bases.values() for name in found}
    for name in order:
        own, listed = printed.get(name), listed_as[name]
        if name in by_own_number and own is not None and (own[0] != listed[0] or listed[1] not in (None, own[1])):
            notes.append(f"{name} prints its own number, Exhibit {_shown(own)}, where the index page lists it as EX-{_shown(listed)}; "
                         "it is matched by the number it prints")
    for name, cited in by_description.items():
        where = f"says in its HTML title that it is one, and is dated {_shown_date(dated[name])}, as the list says" if name in dated \
            else "says at its top that it is one"
        notes.append(f"{name} prints no number of its own; it is matched to Exhibit {_shown(cited)} because the 8-K's exhibit list "
                     f"describes only that EX-{cited[0]} as a press or news release, and {name} alone of the filing's EX-{cited[0]}s "
                     f"{where}")
    if left is not None:
        (cited, name), matched = left
        how = {other: "the number it prints" if other in by_own_number else "its description as a press or news release" for other, _ in matched}
        others = "; ".join(f"{other} to Exhibit {_shown(number)} by {how[other]}" for other, number in matched)
        numbers = sorted([number for _, number in matched] + [cited], key=lambda n: (len(n[1] or ""), n[1] or ""))
        notes.append(f"{name} prints no number of its own; it is matched to Exhibit {_shown(cited)} by elimination: the index page lists "
                     f"{len(numbers)} bare EX-{cited[0]}s, the filing names exactly Exhibits {', '.join(map(_shown, numbers))}, "
                     f"and the others are matched ({others}), so {name} is the one left")
    for name, cited in undated.items():
        notes.append(f"{name} says it is a press or news release in its HTML title alone, and none of its first {DATE_PASSAGES} passages "
                     f"carries a date the 8-K's exhibit list gives Exhibit {_shown(cited)}, so it is not matched to that exhibit")
    for cited in unplaced if own_number is not None else ():
        bare = [name for name in order if listed_as[name] == (cited[0], None) and name not in linked and printed.get(name, 0) is None]
        if cited[1] is not None and bare:
            which = f"{bare[0]} as a bare EX-{cited[0]}, no number of its own was read from it" if len(bare) == 1 else \
                f"{', '.join(bare)} as bare EX-{cited[0]}s, no number of its own was read from any of them"
            notes.append(f"the 8-K names Exhibit {_shown(cited)}, but the index page lists {which}, and nothing else says which "
                         "exhibit that is, so it is matched to none")
    unindexed = [name for name in order if name in indexed and name not in linked]
    if unindexed and list_item is None:
        notes.append(f"the exhibit index after the signatures names {', '.join(unindexed)}, but the filing has no Item 9.01 (Item 7 "
                     "before August 2004) for that list to belong to, so the index ties them to no item")
    front = [name for name in order if "front_matter" in outside.get(name, ()) and name not in linked]
    if front:
        notes.append(f"the front matter names {', '.join(front)}, but not under an item, so it ties them to no item")
    return ItemLinks({key: tuple(name for name in order if name in bases[key]) for key in keys},
                     {key: {name: bases[key][name] for name in order if name in bases[key]} for key in keys},
                     {name: tuple(dict.fromkeys(outside[name])) for name in order if name in outside}, tuple(notes))


def item_exhibits(result: NarrativeDocument, listing: Sequence[tuple[str, str]]) -> dict[str, tuple[str, ...]]:
    """For each item section of an 8-K, in section order, the names of the listed exhibits linked to it by `item_links`, in
    `listing` order, without reading any table."""
    return item_links(result, listing).items


def load_item_links(filing: Mapping[str, Any], table_rows: Callable[[FilingNarrative, NarrativeBlock], Rows | None] | None = None) -> ItemLinks:
    """`item_links` for an 8-K or 8-K/A, from its primary document as `load` reads it and its index page's exhibits. Both are
    cached, and an 8-K's primary document is small, so this costs little beside loading its exhibits. An exhibit is read here
    only to see the number it prints, or whether it says it is a press release, when the index page's types cannot place a number
    the 8-K names; one that cannot be read, or is not HTML or plain text, prints none and says nothing. `table_rows` reads a
    table passage of that document, which this package's document layer cannot do itself."""
    if filing["form"] not in CURRENT_REPORTS:
        raise LinkgraphError(f"form {filing['form']} has no 8-K items to link exhibits to")
    loaded = load(filing)
    rows = None if table_rows is None else (lambda passage: table_rows(loaded, passage))
    listing = _listing(filing)
    types = dict(reversed([(name, exhibit_type) for exhibit_type, name in listing]))

    def printed(name: str) -> Number | None:
        if not _READ_NAME.fullmatch(name):
            raise LinkgraphError(_unread_note(name))
        return own_exhibit_number(_exhibit(filing, types[name], name))

    def release(name: str) -> bool:
        if not _READ_NAME.fullmatch(name):
            return False
        try:
            exhibit = _exhibit(filing, types[name], name)
            return says_it_is_a_release(exhibit, _transport.http_get(exhibit.narrative.documents[0].source.document.url))
        except LinkgraphError:
            return False

    def dates(name: str) -> frozenset[Date] | None:
        try:
            exhibit = _exhibit(filing, types[name], name)
            return title_release_dates(exhibit, _transport.http_get(exhibit.narrative.documents[0].source.document.url))
        except LinkgraphError:
            return frozenset()      # a mark that cannot be checked again does not stand
    return item_links(loaded.result, listing, rows, printed, release, dates)


def load_item_exhibits(filing: Mapping[str, Any]) -> dict[str, tuple[str, ...]]:
    """`load_item_links` without reading tables, as item names only."""
    return load_item_links(filing).items
