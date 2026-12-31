"""Renames read from how the filers themselves changed names, for firms GLEIF lists no former name of.

GLEIF's record of SK hynix does not list Hynix Semiconductor, so `load.lei_nodes` leaves the two apart. Filers show it: each
named the first until one year and the second from the next, some calling both just "Hynix".
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Collection, Iterable, Mapping

MIN_FILERS = 2                          # one filer's switch can be its own correction
# Filers take up a new name one by one, each in its next annual report.
CHANGEOVER = timedelta(days=366)


@dataclass(frozen=True)
class Mention:
    """One filing naming a firm: the node its business name makes, the filer, the words it wrote and the filing's date."""
    node: str
    filer: str
    spelling: tuple[str, ...]
    filed: date
    written: str = ""                   # as the filing writes it, parentheses kept
    named: str = ""                     # the name node before any join, where `node` is a joined one


def renames(mentions: Iterable[Mention], leis: Mapping[str, Collection[str]]) -> dict[str, str]:
    """The node of a firm's new name by that of its old one. A pair is a rename when:
    - at least `MIN_FILERS` filers name the first and then only the second, and none goes the other way;
    - one of them writes the same words for both, so it means one firm;
    - the old name falls out of use within `CHANGEOVER` of the new one's first use, so a firm that lives on beside its
      spin-off is not renamed to it;
    - GLEIF does not give them different LEIs (`leis`, by node).
    A name with two such successors or predecessors is left alone."""
    used: dict[str, dict[str, list[date]]] = defaultdict(lambda: defaultdict(list))
    written: dict[tuple[str, tuple[str, ...]], dict[str, list[date]]] = defaultdict(lambda: defaultdict(list))
    for mention in mentions:
        used[mention.node][mention.filer].append(mention.filed)
        written[mention.filer, mention.spelling][mention.node].append(mention.filed)
    pairs = {(old, new) for nodes in written.values() for old in nodes for new in nodes
             if old != new and max(nodes[old]) < min(nodes[new])}
    found = sorted(pair for pair in pairs if _is_rename(*(used[node] for node in pair))
                   and not different(*(leis.get(node, ()) for node in pair)))
    successors, predecessors = defaultdict(set), defaultdict(set)
    for old, new in found:
        successors[old].add(new)
        predecessors[new].add(old)
    return {old: new for old, new in found if len(successors[old]) == len(predecessors[new]) == 1}


def _is_rename(old: Mapping[str, list[date]], new: Mapping[str, list[date]]) -> bool:
    both = old.keys() & new.keys()
    switched = sum(max(old[filer]) < min(new[filer]) for filer in both)
    reverted = any(max(new[filer]) < min(old[filer]) for filer in both)
    old_dates, new_dates = ([day for days in name.values() for day in days] for name in (old, new))
    return (switched >= MIN_FILERS and not reverted and min(old_dates) < min(new_dates) and max(old_dates) < max(new_dates)
            and abs(max(old_dates) - min(new_dates)) <= CHANGEOVER)


def different(old: Collection[str], new: Collection[str]) -> bool:
    return bool(old) and bool(new) and not set(old) & set(new)
