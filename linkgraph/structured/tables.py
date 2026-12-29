"""Join edgartools' tables to the tables of the source index, and say which rows of each it reads as headers.

The index holds every table with its cells as the filing sets them. edgartools adds what the index does not decide: which
rows head the columns, a caption, a type. Its own cell text is its rendering, with hidden text shown and dashes rewritten,
so it only serves to find the same table and row in the index. Every word a consumer reads comes from the index.

Tables are paired in order between tables whose text is the only one of its kind on both sides. A lookup by text alone
would pair every repeated table wrongly once either reader dropped one. A table that cannot be paired is unresolved, and
its rows are still the index's, with no header named.

section 9 of PARSER_PLAN.md says what is reported from this join.
"""

from __future__ import annotations

import hashlib
import json
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ..parsing.model import SourceIndex, SourceTable
from .edgartools import TableHint, TableHints, alnum

MAPPER = "table_join_v1"        # a change to the matching below is a new mapper, since it changes rows for the same inputs

# How a table was paired. The last three leave the pairing unconfirmed by text or absent.
TEXT_UNIQUE = "text_unique"                 # the same text, found once on each side
TEXT_IN_ORDER = "text_in_order"             # the same text, between two such tables, in the same place
HIDDEN_TEXT = "hidden_text"                 # edgartools shows text the filing hides; the index's text runs through its text in order
JOINED = "joined_in_edgartools"             # edgartools reads this table and the ones beside it as one table
SPLIT = "split_in_edgartools"               # edgartools reads this table as several
SAME_CHARACTERS = "same_characters"         # the same characters in another order: it names a row partway down a header, and gives headers first
ORDER_ONLY = "order_only"                   # the same place between two paired tables, and other text
UNRESOLVED = "unresolved"                   # no table of edgartools' is paired with it
NO_TEXT = "no_text"                         # the table shows no text, so there is nothing to pair
CONFIRMED = frozenset({TEXT_UNIQUE, TEXT_IN_ORDER, HIDDEN_TEXT, JOINED, SPLIT, SAME_CHARACTERS})
# Under this many letters and digits, running through another text in order proves little.
MINIMUM_HIDDEN_MATCH = 12
SHORT_TABLE = 20                # letters and digits; a report counts unpaired tables shorter than this apart, as page furniture

HEADER, BODY, FOOTER, EMPTY, UNMATCHED = "header", "body", "footer", "empty", "unmatched"


def _runs_through(inner: str, outer: str) -> bool:
    """Whether `inner` is in `outer` as a subsequence: its characters in order, with others between."""
    remaining = iter(outer)
    return all(character in remaining for character in inner)


@dataclass(frozen=True)
class TableStructure:
    """One table of the index, and what edgartools says of it."""
    table: int                          # the table's order in the index
    hints: tuple[int, ...]              # the order of each of edgartools' tables paired with it: one, or several where it splits the table
    method: str
    row_roles: tuple[str, ...]          # one for each row of the index's table: header, body, footer, empty or unmatched
    caption: str | None
    table_type: str | None
    characters: int                     # letters and digits the index's table shows; a page number in a table has two or three

    def to_mapping(self) -> dict[str, Any]:
        return {"table": self.table, "hints": list(self.hints), "method": self.method, "row_roles": list(self.row_roles),
                "caption": self.caption, "table_type": self.table_type, "characters": self.characters}


@dataclass(frozen=True)
class TableJoin:
    mapper: str
    source: str
    source_version: str
    source_dependencies: Mapping[str, str | None]
    document: str
    content_sha256: str
    index: str
    tables: tuple[TableStructure, ...]      # one for each table of the index, in its order
    hints_unpaired: tuple[int, ...]         # edgartools' tables with text that no table of the index was paired with
    warnings: tuple[Mapping[str, Any], ...]
    digest: str

    def to_mapping(self) -> dict[str, Any]:
        return {**_content(self.mapper, self.source, self.source_version, self.source_dependencies, self.document,
                           self.content_sha256, self.index, self.tables, self.hints_unpaired, self.warnings),
                "digest": self.digest}


def _content(mapper, source, source_version, source_dependencies, document, content_sha256, index, tables, hints_unpaired,
             warnings) -> dict[str, Any]:
    return {"mapper": mapper, "source": source, "source_version": source_version,
            "source_dependencies": dict(source_dependencies), "document": document, "content_sha256": content_sha256,
            "index": index, "tables": [table.to_mapping() for table in tables], "hints_unpaired": list(hints_unpaired),
            "warnings": [dict(warning) for warning in warnings]}


def _table_text(table: SourceTable) -> str:
    return alnum("".join(cell.text for row in table.rows for cell in row))


def _hint_rows(hint: TableHint) -> list[tuple[str, str]]:
    """edgartools' rows in its order, each as its role and the letters and digits of its text."""
    return [(role, alnum("".join(row))) for role, rows in ((HEADER, hint.header_rows), (BODY, hint.body_rows), (FOOTER, hint.footer_rows))
            for row in rows]


def _hidden_characters(table: SourceTable) -> int:
    return sum(cell.hidden_characters for row in table.rows for cell in row)


def _increasing(pairs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """The longest run of pairs in which both orders rise, so no pairing crosses another."""
    if all(left[1] < right[1] for left, right in zip(pairs, pairs[1:])):
        return pairs
    best: list[list[tuple[int, int]]] = []
    for pair in pairs:
        before = max((run for run in best if run[-1][1] < pair[1]), key=len, default=[])
        best.append([*before, pair])
    return max(best, key=len, default=[])


@dataclass(frozen=True)
class _Pairing:
    hints: tuple[int, ...]      # positions among the hints
    method: str
    rows_before: int = 0        # for a table edgartools joins to those before it: their rows, which come first in its table


def _pair_gap(ours: Sequence[int], theirs: Sequence[int], index_texts: Sequence[str], hint_texts: Sequence[str],
              hides: Sequence[int], rows: Sequence[int], paired: dict[int, _Pairing]) -> None:
    """Pair the tables that lie between two tables already paired, each side in its order."""
    i = j = 0
    while i < len(ours) and j < len(theirs):
        x, h = index_texts[ours[i]], hint_texts[theirs[j]]
        if x == h:
            paired[ours[i]] = _Pairing((theirs[j],), TEXT_IN_ORDER)
            i, j = i + 1, j + 1
            continue
        # edgartools' table is this table and the next ones run together.
        run, joined = 0, ""
        while i + run < len(ours) and h.startswith(joined + index_texts[ours[i + run]]) and joined != h:
            joined += index_texts[ours[i + run]]
            run += 1
        if run > 1 and joined == h:
            before = 0
            for k in range(run):
                paired[ours[i + k]] = _Pairing((theirs[j],), JOINED, before)
                before += rows[ours[i + k]]
            i, j = i + run, j + 1
            continue
        # This table is several of edgartools' tables run together.
        run, joined = 0, ""
        while j + run < len(theirs) and x.startswith(joined + hint_texts[theirs[j + run]]) and joined != x:
            joined += hint_texts[theirs[j + run]]
            run += 1
        if run > 1 and joined == x:
            paired[ours[i]] = _Pairing(tuple(theirs[j:j + run]), SPLIT)
            i, j = i + 1, j + run
            continue
        if len(x) >= MINIMUM_HIDDEN_MATCH and _shows_hidden(x, h, hides[ours[i]]):
            paired[ours[i]] = _Pairing((theirs[j],), HIDDEN_TEXT)
        elif sorted(x) == sorted(h):
            paired[ours[i]] = _Pairing((theirs[j],), SAME_CHARACTERS)
        elif any(hint_texts[k] == x for k in theirs[j + 1:]):
            j += 1          # edgartools has a table here that the index has not; this table's own comes later
            continue
        elif any(index_texts[k] == h for k in ours[i + 1:]):
            i += 1          # the index has a table here that edgartools has not
            continue
        elif len(ours) - i == len(theirs) - j:
            paired[ours[i]] = _Pairing((theirs[j],), ORDER_ONLY)
        else:
            i += 1          # nothing says which of edgartools' tables this is
            continue
        i, j = i + 1, j + 1


def _pair_tables(index_texts: Sequence[str], hint_texts: Sequence[str], hides: Sequence[int], rows: Sequence[int]) -> dict[int, _Pairing]:
    """For each table of the index that is paired, by its position: the hints paired with it, and how. `hides` is the
    count of characters each table of the index hides, and `rows` the count of its rows with text."""
    ours = [i for i, text in enumerate(index_texts) if text]
    theirs = [i for i, text in enumerate(hint_texts) if text]
    count_ours, count_theirs = Counter(index_texts[i] for i in ours), Counter(hint_texts[i] for i in theirs)
    where = {hint_texts[i]: i for i in theirs}
    anchors = _increasing([(i, where[index_texts[i]]) for i in ours
                           if count_ours[index_texts[i]] == 1 and count_theirs.get(index_texts[i]) == 1])
    paired: dict[int, _Pairing] = {i: _Pairing((j,), TEXT_UNIQUE) for i, j in anchors}
    edges = [(-1, -1), *anchors, (len(index_texts), len(hint_texts))]
    for (after_ours, after_theirs), (before_ours, before_theirs) in zip(edges, edges[1:]):
        ours_gap = ours[bisect_right(ours, after_ours):bisect_left(ours, before_ours)]
        theirs_gap = theirs[bisect_right(theirs, after_theirs):bisect_left(theirs, before_theirs)]
        _pair_gap(ours_gap, theirs_gap, index_texts, hint_texts, hides, rows, paired)
    return paired


def _shows_hidden(ours: str, theirs: str, hidden_characters: int) -> bool:
    """Whether edgartools' text is the index's with text the filing hides put back: longer by no more than is hidden
    there, with the index's text running through it in order."""
    return 0 < len(theirs) - len(ours) <= hidden_characters and _runs_through(ours, theirs)


def _row_roles(table: SourceTable, theirs: Sequence[tuple[str, str]], start: int = 0) -> tuple[str, ...]:
    """A role for each row of the index's table, from edgartools' row with the same text.

    edgartools gives its header rows apart from its other rows, and a header row is not always a leading row: it names
    a heading partway down a table a header too. So its rows are not in the table's order, and a row of the index
    takes the first row of edgartools' not yet taken that has its text, looked for from `start` onwards first. Where
    the row hides text, edgartools' row may hold that text as well."""
    order = (*range(start, len(theirs)), *range(min(start, len(theirs))))
    by_text: dict[str, deque[int]] = defaultdict(deque)
    for position in order:
        by_text[theirs[position][1]].append(position)
    taken: set[int] = set()
    roles: list[str] = []
    for row in table.rows:
        text = alnum("".join(cell.text for cell in row))
        hidden = sum(cell.hidden_characters for cell in row)
        if not text and not hidden:
            roles.append(EMPTY)
            continue
        matches = by_text.get(text)
        while matches and matches[0] in taken:
            matches.popleft()
        found = matches.popleft() if matches else None
        if found is None and hidden:
            found = next((k for k in order if k not in taken and _shows_hidden(text, theirs[k][1], hidden)), None)
        if found is None:
            roles.append(UNMATCHED if text else EMPTY)
            continue
        roles.append(theirs[found][0])
        taken.add(found)
    return tuple(roles)


def join(index: SourceIndex, hints: TableHints) -> TableJoin:
    """What edgartools says of each table of `index`. `hints` are its tables for the same document text."""
    index_texts = [_table_text(table) for table in index.tables]
    hint_rows = [[row for row in _hint_rows(hint) if row[1]] for hint in hints.tables]
    hint_texts = ["".join(text for _, text in rows) for rows in hint_rows]
    paired = _pair_tables(index_texts, hint_texts, [_hidden_characters(table) for table in index.tables],
                          [sum(1 for row in table.rows if alnum("".join(cell.text for cell in row))) for table in index.tables])
    structures: list[TableStructure] = []
    warnings: list[dict[str, Any]] = []
    for position, table in enumerate(index.tables):
        if not index_texts[position]:
            structures.append(TableStructure(table.order, (), NO_TEXT, tuple(EMPTY for _ in table.rows), None, None, 0))
            continue
        if position not in paired:
            structures.append(TableStructure(table.order, (), UNRESOLVED, tuple(UNMATCHED for _ in table.rows), None, None,
                                             len(index_texts[position])))
            warnings.append({"code": "table_not_in_edgartools", "table": table.order,
                             "detail": "the index has this table with text, and no table of edgartools' was paired with it"})
            continue
        pairing = paired[position]
        method = pairing.method
        hint = hints.tables[pairing.hints[0]]
        theirs = [row for hint_position in pairing.hints for row in hint_rows[hint_position]]
        # Rows are named only where the text confirms the pairing: a table paired by its place alone may be another table.
        # A row is looked for from where the tables joined before this one end, less a few rows, since edgartools may
        # have dropped some of theirs.
        roles = _row_roles(table, theirs, max(0, pairing.rows_before - 3)) if method in CONFIRMED else tuple(UNMATCHED for _ in table.rows)
        structures.append(TableStructure(table.order, tuple(hints.tables[k].order for k in pairing.hints), method, roles,
                                         hint.caption, hint.table_type, len(index_texts[position])))
        if method == ORDER_ONLY:
            warnings.append({"code": "table_paired_by_place_only", "table": table.order, "hint": hint.order,
                             "detail": "the two readers have other text for the table in this place; no row is named"})
        elif UNMATCHED in roles:
            warnings.append({"code": "table_rows_unmatched", "table": table.order, "hint": hint.order,
                             "rows": [i for i, role in enumerate(roles) if role == UNMATCHED][:20],
                             "detail": "edgartools has no row with the text of these rows of the index"})
    taken = {hint for pairing in paired.values() for hint in pairing.hints}
    unpaired = tuple(hints.tables[j].order for j, text in enumerate(hint_texts) if text and j not in taken)
    for order in unpaired:
        warnings.append({"code": "table_only_in_edgartools", "hint": order,
                         "detail": "edgartools has this table with text, and no table of the index was paired with it; the index "
                                   "leaves out a table the filing hides"})
    fields = (MAPPER, hints.source, hints.version, dict(hints.dependencies), index.name, index.content_sha256, index.index,
              tuple(structures), unpaired, tuple(warnings))
    canonical = json.dumps(_content(*fields), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return TableJoin(*fields, hashlib.sha256(canonical.encode("utf-8")).hexdigest())


def summary(joins: Sequence[TableJoin]) -> dict[str, Any]:
    """Counts over many joins, for a report."""
    tables = [table for joined in joins for table in joined.tables]
    with_text = [table for table in tables if table.method != NO_TEXT]
    named = [table for table in with_text if table.method in CONFIRMED]
    roles = Counter(role for table in named for role in table.row_roles)
    return {"documents": len(joins), "tables": len(tables), "with_text": len(with_text),
            "methods": dict(sorted(Counter(table.method for table in tables).items())),
            "confirmed_by_text": len(named), "rows_of_those": dict(sorted(roles.items())),
            "unresolved_by_size": dict(sorted(Counter("under_20_characters" if table.characters < SHORT_TABLE else "20_or_more_characters"
                                                      for table in with_text if table.method in {UNRESOLVED, ORDER_ONLY}).items())),
            "tables_with_an_unmatched_row": sum(UNMATCHED in table.row_roles for table in named),
            "edgartools_tables_unpaired": sum(len(joined.hints_unpaired) for joined in joins),
            "warnings": dict(sorted(Counter(w["code"] for joined in joins for w in joined.warnings).items()))}
