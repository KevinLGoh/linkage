"""The one module that imports edgartools, at a pinned version, and only on text the caller already holds.

Every function takes text, never a ticker, a CIK or a URL, so edgartools is never asked to fetch: the bytes come from
`sources/sec`, which keeps the single SEC rate budget and the sec.gov-only rule. What comes back is filing-scoped: nothing
here reads edgartools' company records, which give today's names and tickers. Each result names the edgartools version it
came from, since anything stored from it must record that."""

from __future__ import annotations

import importlib
import os
import re
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any, Mapping

from ..core.errors import LinkgraphError
from ..sources.sec import cache as _cache

SOURCE = "edgartools"
PINNED_VERSION = "6.4.0"
# The dependencies of edgartools that its section and fact readers import, each pinned in requirements-structured.txt at
# the version the section join was measured under. A later install could otherwise bring another lxml unnoticed.
PINNED_DEPENDENCIES = ("httpx2", "lxml", "pandas", "pyarrow", "rich")
_REPEATED, _ATOMIC = "^(?:", "^(?>"
OPENING_CHARACTERS = 48     # letters and digits of a section's opening text kept for the join
# Where edgartools writes, and the directory each gets under the project's cache when the variable is unset. Unset,
# both go under the home directory.
_DIRECTORIES = {"EDGAR_LOCAL_DATA_DIR": "data", "EDGAR_CACHE_DIR": "cache"}


class NotInstalled(LinkgraphError):
    """edgartools cannot be imported. Unlike the other refusals here, a caller may report this as a branch that is absent."""


def _writable_directories() -> None:
    """edgartools 6.4.0 finds a contents page's sections through an anchor cache on disk. Where it cannot write that cache
    it raises nothing: it reports the sections it finds by pattern instead, fewer of them and with no anchors. So the
    directories are checked here, and an unwritable one is an error."""
    for variable, name in _DIRECTORIES.items():
        directory = os.environ.setdefault(variable, str(_cache.CACHE_DIR / "edgartools" / name))
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError as exc:
            raise LinkgraphError(f"{variable}: {directory} cannot be created ({exc})") from exc
        if not os.access(directory, os.W_OK | os.X_OK):
            raise LinkgraphError(f"{variable}: {directory} is not writable, and edgartools would then return fewer sections with no error")


def own_directories() -> None:
    """Give this worker process its own edgartools directories. edgartools writes an anchor cache as it reads, and several
    processes writing one cache has not been checked, so none share one."""
    for variable, name in _DIRECTORIES.items():
        base = os.environ.get(variable) or str(_cache.CACHE_DIR / "edgartools" / name)
        os.environ[variable] = str(Path(base) / f"worker-{os.getpid()}")


def _library() -> Any:
    """edgartools, refused at any version but the pinned one, because its output feeds stored results.

    Raises:
        NotInstalled: it is not installed.
        LinkgraphError: another version is, or it has nowhere to write.
    """
    _writable_directories()
    try:
        library = importlib.import_module("edgar")
    except ImportError as exc:
        raise NotInstalled(f"edgartools is not installed. The structured branch needs edgartools=={PINNED_VERSION}: "
                           "pip install -r linkgraph/requirements-structured.txt") from exc
    found = getattr(library, "__version__", None)
    if found != PINNED_VERSION:
        raise LinkgraphError(f"edgartools {found} is installed, but the pipeline is pinned to {PINNED_VERSION}. A new release "
                             "can change its output, so the pin moves only with a rerun of the comparisons that chose it.")
    return library


def _bound_backtracking() -> None:
    """Replace one pattern of edgartools 6.4.0 with the same pattern made atomic.

    Its section extractor tests each short line against a pattern for page numbers, in which a run of digits can be split
    into numbers in many ways. On a line of long numbers that ends in anything else it tries every split: a table row of
    six seven-digit numbers does not finish, and nothing in the process can interrupt it. Atomic, a failed match is not
    tried again with the digits split another way.

    Raises:
        LinkgraphError: the pattern is not the one this was written for.
    """
    extractor = importlib.import_module("edgar.documents.extractors.toc_section_extractor").SECSectionExtractor
    found = extractor._CRUMB_LINE_RE
    if found.pattern.startswith(_ATOMIC):
        return
    if not (found.pattern.startswith(_REPEATED) and found.pattern.endswith(")+$")):
        raise LinkgraphError(f"edgartools {PINNED_VERSION}'s _CRUMB_LINE_RE is not the pattern the adapter bounds, so it is left "
                             "alone and may never return on some filings")
    extractor._CRUMB_LINE_RE = re.compile(_ATOMIC + found.pattern[len(_REPEATED):], found.flags)


def version() -> str:
    return _library().__version__


def dependency_versions() -> tuple[tuple[str, str | None], ...]:
    """The installed version of each of PINNED_DEPENDENCIES, None for one not installed, as a result records them."""
    def installed(name: str) -> str | None:
        try:
            return metadata.version(name)
        except metadata.PackageNotFoundError:
            return None
    return tuple((name, installed(name)) for name in PINNED_DEPENDENCIES)


def _alnum(text: str) -> str:
    return "".join(c for c in text if c.isalnum())


@dataclass(frozen=True)
class SectionHint:
    """One section as edgartools names it. Advisory: it locates nothing until `sections.join` maps it to a local block."""
    name: str                   # edgartools' own name, such as part_ii_item_7 or item_502
    detection_method: str       # how edgartools found it, such as toc or pattern
    anchor_id: str | None       # the id or name its contents page links to, if that is how it was found
    opening: str                # letters and digits of the section's opening text

    def to_mapping(self) -> dict[str, Any]:
        return {"name": self.name, "detection_method": self.detection_method, "anchor_id": self.anchor_id, "opening": self.opening}


@dataclass(frozen=True)
class SectionHints:
    source: str
    version: str
    form: str
    hints: tuple[SectionHint, ...]
    dependencies: tuple[tuple[str, str | None], ...] = ()      # dependency_versions() where edgartools read the hints


def _anchor(section: Any, name: str) -> str | None:
    # A private attribute of edgartools' Section. The pin is what makes reading it safe, and its absence is an error
    # rather than "no anchor", so a change of shape cannot pass as a filing without a contents page.
    if not hasattr(section, "_section_extractor"):
        raise LinkgraphError(f"edgartools {PINNED_VERSION} sections are expected to carry _section_extractor; this one does not, "
                             "so anchors cannot be read")
    extractor = section._section_extractor
    if extractor is None:
        return None
    info = extractor.get_section_info(name) or {}
    anchor = info.get("anchor_id")
    return str(anchor) if anchor else None


def _opening(section: Any) -> str:
    try:
        return _alnum(section.text() or "")[:OPENING_CHARACTERS]
    except Exception:       # edgartools raises several of its own types here; a section with no readable text has no opening
        return ""


def _section_hints(parsed: Any, library: Any, form: str) -> SectionHints:
    hints = tuple(SectionHint(str(name), str(section.detection_method), _anchor(section, name), _opening(section))
                  for name, section in parsed.sections.items())
    return SectionHints(SOURCE, library.__version__, form, hints, dependency_versions())


def section_hints(html: str, form: str) -> SectionHints:
    """The sections edgartools finds in one document's decoded text, in its order. `html` is a copy for edgartools alone:
    the local parser reads the original bytes, and no position in edgartools' tree is kept."""
    library = _library()
    _bound_backtracking()
    documents = importlib.import_module("edgar.documents")
    return _section_hints(documents.HTMLParser(documents.ParserConfig(form=form)).parse(html), library, form)


@dataclass(frozen=True)
class TableHint:
    """One table as edgartools reads it. Advisory: its cell text is edgartools' rendering, kept only so that `tables.join`
    can find the same table and rows in the source index. Nothing here is quoted or stored as the filing's words."""
    order: int                                  # among the tables edgartools returns, in its order
    header_rows: tuple[tuple[str, ...], ...]    # the rows it reads as column headers, each as its cells' text
    body_rows: tuple[tuple[str, ...], ...]
    footer_rows: tuple[tuple[str, ...], ...]
    caption: str | None
    table_type: str                             # edgartools' own name, such as FINANCIAL or GENERAL


@dataclass(frozen=True)
class TableHints:
    source: str
    version: str
    tables: tuple[TableHint, ...]
    dependencies: tuple[tuple[str, str | None], ...] = ()


def _cells(cells: Any) -> tuple[str, ...]:
    return tuple(str(cell.text() or "") for cell in cells)


def _table_hints(parsed: Any, library: Any) -> TableHints:
    hints = tuple(TableHint(order, tuple(_cells(row) for row in table.headers), tuple(_cells(row.cells) for row in table.rows),
                            tuple(_cells(row.cells) for row in table.footer), _text(table.caption), table.table_type.name)
                  for order, table in enumerate(parsed.tables or ()))
    return TableHints(SOURCE, library.__version__, hints, dependency_versions())


def table_hints(html: str, form: str | None = None) -> TableHints:
    """The tables edgartools finds in one document's decoded text, in its order. `html` is a copy for edgartools alone,
    and should be the text the source index parsed (`parsing.tree.document_text`), so that both readers see one document."""
    library = _library()
    documents = importlib.import_module("edgar.documents")
    return _table_hints(documents.HTMLParser(documents.ParserConfig(form=form)).parse(html), library)


def document_hints(html: str, form: str, sections: bool = True) -> tuple[SectionHints | None, TableHints]:
    """The sections and the tables of one document from a single reading of it. `html` is the text the source index
    parsed, so that an anchor or a table edgartools names is one the index has too. With `sections` False, as for an
    exhibit, which has no items, only the tables are read."""
    library = _library()
    if sections:
        _bound_backtracking()
    documents = importlib.import_module("edgar.documents")
    parsed = documents.HTMLParser(documents.ParserConfig(form=form)).parse(html)
    # Tables first: reading the sections moves nodes of the tree about.
    tables = _table_hints(parsed, library)
    return (_section_hints(parsed, library, form) if sections else None), tables


def _fact(fact: Any) -> dict[str, Any]:
    context = dict(fact.context) if isinstance(fact.context, Mapping) else {}
    return {"element_id": fact.fact_id, "concept": fact.concept, "context_ref": fact.context_ref, "value": fact.value,
            "numeric_value": fact.numeric_value, "unit": fact.unit, "decimals": fact.decimals, "scale": fact.scale,
            "sign": fact.sign, "is_nil": bool(fact.is_nil), "is_numeric": bool(fact.is_numeric),
            "hidden": bool((fact.metadata or {}).get("hidden")), "context": context}


def inline_facts(sources: Mapping[str, str]) -> dict[str, Any]:
    """The Inline XBRL facts edgartools reads from the documents of one filing, by document name, each as a plain mapping.
    The documents are read as one set, so a fact in an exhibit resolves a context that only the primary document defines.

    These are for comparison with `linkgraph/xbrl` only. Until one reader owns fact identity, no fact from here is stored
    or cited."""
    library = _library()
    reader = importlib.import_module("edgar.documents.inline_xbrl_set")
    parsed = reader.parse_inline_xbrl_set(dict(sources))
    return {"source": SOURCE, "version": library.__version__, "dependencies": dict(dependency_versions()),
            "facts": {name: [_fact(fact) for fact in document.xbrl_facts] for name, document in parsed.items()}}


def _text(value: Any) -> str | None:
    return None if value is None else str(value)


def submission(full_text: str) -> dict[str, Any]:
    """What a filing's full-text submission says about itself, read by edgartools: its form, dates and filers as the header
    gives them, and every document in it. `full_text` is the `<accession>.txt` file, fetched by `sources/sec`.

    Checked on a made-up submission only. Two things are assumed until one is read from SEC: that a filer's name here is
    the name when the filing was made, and that `acceptance_datetime`, which the header gives with no zone, is not in the
    UTC of the filing list. Neither may be relied on for point-in-time work before that."""
    library = _library()
    parsed = importlib.import_module("edgar.sgml").FilingSGML.from_text(full_text)
    header = parsed.header
    # A private attribute, read for the documents in filing order. As with a section's extractor, its absence is an error.
    if not hasattr(parsed, "_documents_by_sequence"):
        raise LinkgraphError(f"edgartools {PINNED_VERSION} submissions are expected to carry _documents_by_sequence; this one does not, "
                             "so its documents cannot be listed")
    filers = [{"cik": _text(getattr(filer.company_information, "cik", None)),
               "name": _text(getattr(filer.company_information, "name", None)),
               "former_names": [{"name": _text(former.name), "changed": _text(former.date_of_change)}
                                for former in (filer.former_company_names or [])]}
              for filer in (getattr(header, "filers", None) or [])]
    documents = [{"sequence": _text(document.sequence), "type": _text(document.type), "name": _text(document.filename),
                  "description": _text(document.description) or ""}
                 for listed in parsed._documents_by_sequence.values() for document in listed]
    return {"source": SOURCE, "version": library.__version__, "accession": _text(header.accession_number),
            "form": _text(header.form), "filing_date": _text(header.filing_date),
            "period_of_report": _text(header.period_of_report),
            "acceptance_datetime": _text(header.filing_metadata.get("ACCEPTANCE-DATETIME")),
            "filers": filers, "documents": documents}
