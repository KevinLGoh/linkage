"""Load one filing's narrative for the tools: fetch its primary document and any EX-13, then run the frozen pipelines.

Documents come only from the filing's own index, never from a caller's URL or path. An exhibit that cannot be listed or read
leaves the pointer unresolved and says so, because the primary document alone is still worth reading. Results are kept in a
small in-process cache, since parsing a large filing takes seconds and a reader asks for many passages. Filing text is the
issuer's: it is returned as data, and nothing here acts on it."""

from __future__ import annotations

import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, Mapping

from ..core.errors import LinkgraphError
from ..sources.sec import filings as _index
from ..sources.sec import transport as _transport
from ..core.refs import Document, FilingId
from .passages import RULESET, NarrativeBlock, NarrativeDocument, extract_narrative
from .blocks import UnstructuredDocument, extract
from .blocks.invariants import order_problems, overlap_problems

CACHE_SIZE = 4
_EXHIBIT_13 = re.compile(r"EX-13(\.|$)", re.IGNORECASE)
_HTML_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.html?", re.IGNORECASE)
_cache: "OrderedDict[tuple[str, str, str], FilingNarrative]" = OrderedDict()
_lock = threading.Lock()


@dataclass(frozen=True)
class FilingNarrative:
    result: NarrativeDocument
    documents: tuple[UnstructuredDocument, ...]
    notes: tuple[str, ...]      # about loading; the ruleset's own notes are on `result`
    by_id: Mapping[str, NarrativeBlock]


class _IndexPage(HTMLParser):
    """The document table of a filing's -index.htm page, as rows of cell text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._depth = 0
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "table" and (self._depth or "tablefile" in (dict(attrs).get("class") or "").lower()):
            self._depth += 1
        elif self._depth and tag == "tr":
            self._row = []
        elif self._row is not None and tag in ("td", "th"):
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self._depth:
            self._depth -= 1
        elif tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def exhibit_13_names(raw: bytes) -> list[str]:
    """HTML EX-13 documents listed on an index page, in page order. Names that are not plain file names are ignored."""
    page = _IndexPage()
    page.feed(raw.decode("utf-8", "replace"))
    page.close()
    names: list[str] = []
    header: list[str] | None = None
    for row in page.rows:
        lowered = [cell.lower() for cell in row]
        if "document" in lowered and "type" in lowered:
            header = lowered
        elif header is not None and len(row) == len(header):
            name = (row[header.index("document")].split() or [""])[0]
            if _EXHIBIT_13.match(row[header.index("type")]) and _HTML_NAME.fullmatch(name):
                names.append(name)
    return names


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
    if characters.get("signatures", 0) > LONG_SIGNATURES_CHARACTERS:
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
    notes += [f"{d.source.name}: SEC's usual delivery script was not recognised, so nothing was removed; if its bytes vary "
              "between fetches, its passage identifiers will too" for d in documents if not d.delivery_script_removed]
    # Damaged table markup can put blocks out of source order. No filing has shown it, and fixing it would need a new ruleset, so it is
    # reported wherever it appears: the text and its spans are still right, but passage order may not follow the document.
    notes += [f"{d.source.name}: some passages are out of source order, probably from damaged table markup, so do not rely on their order"
              for d in documents if order_problems(d) or overlap_problems(d)]
    result = extract_narrative(documents, form=filing["form"])
    notes += section_gaps(result)
    loaded = FilingNarrative(result, documents, tuple(notes), {p.narrative_id: p for p in result.blocks})
    with _lock:
        _cache[key] = loaded
        _cache.move_to_end(key)
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return loaded


def clear_cache() -> None:
    with _lock:
        _cache.clear()
