"""One document read end to end, and one filing's documents as the narrative that search, extraction and the checks read.

The source index reads the bytes. edgartools reads the same text and gives its sections and tables, which are joined to
the index: sections become the narrative's sections, and each table gets a role for every row. Every word comes from
the index. `hints` lets a caller that already holds edgartools' reading, or a test with a hand-made one, pass it in;
with none, edgartools is asked, and its absence is an error, never a document quietly read without sections.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Iterator, Sequence

from .core.errors import LinkgraphError
from .parsing.document import NarrativeDocument, narrative
from .parsing.index import build_index
from .parsing.model import SourceIndex, SourceTable
from .parsing.tree import document_text
from .sources.sec.delivery import without_delivery_script
from .structured import edgartools, hints_cache, section_join, table_view
from .structured import tables as table_join
from .structured.edgartools import SectionHints, TableHints
from .structured.table_view import TableView

Hints = tuple[SectionHints | None, TableHints | None]


@dataclass(frozen=True)
class Read:
    """One document: its index, and what edgartools says of its sections and tables."""
    index: SourceIndex
    sections: section_join.SectionJoin | None       # None where no sections were asked for or edgartools read none
    tables: table_join.TableJoin | None
    notes: tuple[str, ...]

    def view(self, table: SourceTable, *, find_header: bool = True) -> TableView | None:
        """The table as a reader sees it. With `find_header` False, or where edgartools has no table for it, every row
        is a row."""
        structure = self.tables.tables[table.order] if self.tables is not None else None
        named = structure is not None and structure.method in table_join.CONFIRMED and find_header
        return table_view.view(table, structure.row_roles if named else None, structure.caption if structure else None)

    def view_at(self, start: int, end: int, *, find_header: bool = True) -> TableView | None:
        """The view of the smallest table holding a range of the text stream, as a table passage has."""
        table = table_view.table_at(self.index, start, end)
        return None if table is None else self.view(table, find_header=find_header)

    def views(self, *, find_header: bool = True) -> Iterator[TableView]:
        for table in self.index.tables:
            shown = self.view(table, find_header=find_header)
            if shown is not None:
                yield shown


@dataclass(frozen=True)
class Filing:
    reads: tuple[Read, ...]             # the filing's documents, primary first
    narrative: NarrativeDocument

    def read_of(self, document: str) -> Read:
        return next(read for read in self.reads if read.index.name == document)


def _asked(raw: bytes, form: str, sections: bool = True, cache: bool = False) -> tuple[Hints, tuple[str, ...]]:
    """edgartools' reading of the document: its tables, and its sections where they are wanted. A document it cannot read
    is read without it, with a note; a missing or wrong library is an error. With `cache`, a reading kept on disk for
    the same text, form and versions is used, and a new one is kept."""
    text = document_text(without_delivery_script(raw)[0])
    name = hints_cache.key(text, form, sections) if cache else None
    kept = hints_cache.load(name) if name else None
    if kept is not None:
        return kept, ()
    try:
        hints = edgartools.document_hints(text, form, sections)
        if name:
            hints_cache.save(name, hints)
        return hints, ()
    except LinkgraphError:
        raise
    except Exception as exc:       # edgartools raises several types of its own on a document it cannot parse
        return (None, None), (f"edgartools could not read the document ({type(exc).__name__}: {str(exc)[:160]}), so no section is "
                              "named and no table has a header named",)


def read_document(raw: bytes, name: str, form: str, *, hints: Hints | None = None, sections: bool = True,
                  cache: bool | None = None) -> Read:
    """One HTML document as received from SEC. `sections` False is for an exhibit, which has no items: its tables are
    still joined. `cache` keeps edgartools' reading on disk and uses one kept before; left as None, it is on where
    LINKGRAPH_HINTS_CACHE is set to 1, so a run over a corpus can turn it on without each caller saying so.

    Raises:
        LinkgraphError: the document cannot be indexed, or edgartools is needed and is missing or at another version.
    """
    index = build_index(raw, name)
    if cache is None:
        cache = os.environ.get("LINKGRAPH_HINTS_CACHE") == "1"
    (section_hints, table_hints), notes = (hints, ()) if hints is not None else _asked(raw, form, sections, cache)
    placed = section_join.join(index, section_hints) if sections and section_hints is not None else None
    joined = table_join.join(index, table_hints) if table_hints is not None else None
    if placed is not None and not placed.sections:
        notes = (*notes, f"edgartools names no section of a {form} that could be placed in {name}; every passage is under front_matter")
    return Read(index, placed, joined, tuple(notes))


def read_filing(reads: Sequence[Read], form: str, *, lead_section: tuple[str, str] | None = None) -> Filing:
    """The narrative of one filing from its documents, primary first."""
    placed = [section for read in reads if read.sections is not None for section in read.sections.sections]
    notes = [note for read in reads for note in read.notes]
    return Filing(tuple(reads), narrative([read.index for read in reads], form=form, sections=placed, notes=notes,
                                          lead_section=lead_section))
