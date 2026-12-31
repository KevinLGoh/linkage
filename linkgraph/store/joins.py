"""Name nodes the filings, or GLEIF's parent links, show to be one firm, beyond one LEI (`load.lei_nodes`) and the filers'
own switch between two names (`renames`). Every rule reads evidence and none holds a list of names. Two names GLEIF gives
different LEIs stay apart, except a group and the company that carries its name."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable, Collection, Iterable, Mapping

from ..annotation.short_forms import before_aside
from ..reference.names import first_word, one_slip, words
from .renames import Mention, different

Key = tuple[str, ...]
_ASIDE = re.compile(r"\(([^()]+)\)")
# A shorter word is one letter away from too many other words.
MIN_SLIP_WORD = 6
MIN_CUT_WORD = 4
# Filers go on using a name the firm gave up, but one given up long before the first filing here is by then another firm's:
# "Mitel" was Zarlink until 2001.
NAME_LINGERS = timedelta(days=3 * 365)


@dataclass
class Firm:
    """What the filings show of one node."""
    keys: set[Key] = field(default_factory=set)
    # Each spelling, with the filings that use it.
    spelled: dict[Key, set[tuple[str, date]]] = field(default_factory=lambda: defaultdict(set))
    filers: dict[str, set[date]] = field(default_factory=lambda: defaultdict(set))

    @property
    def first(self) -> date:
        return min(day for days in self.filers.values() for day in days)


@dataclass(frozen=True)
class Join:
    a: str
    b: str
    # The name node the firm goes by now, where the evidence says so.
    current: str | None = None


def _begins(short: Key, long: Key) -> bool:
    return len(short) < len(long) and long[:len(short)] == short


def _respelt(a: Key, b: Key) -> bool:
    """Whether two names differ in one word, by one slip of the pen in a long one, "BucklingBean" and "BucklingBeam", or by
    cutting it short, "Hitachi High-Tech" and "Hitachi High-Technologies", or in an "&"."""
    if a != b and [word for word in a if word != "&"] == [word for word in b if word != "&"]:
        return True
    apart = [sorted(pair, key=len) for pair in zip(a, b) if pair[0] != pair[1]]
    if len(a) != len(b) or len(apart) != 1:
        return False
    (short, long), = apart
    return len(short) >= MIN_SLIP_WORD and one_slip(short, long) or _cut_word(a, b) or _cut_word(b, a)


def _cut_word(a: Key, b: Key) -> bool:
    """Whether a name is another with one word after the first cut short."""
    apart = [(x, y) for x, y in zip(a, b) if x != y]
    return len(a) == len(b) and a[0] == b[0] and len(apart) == 1 and len(apart[0][0]) >= MIN_CUT_WORD and apart[0][1].startswith(apart[0][0])


def _first_cut_short(a: Key, b: Key) -> bool:
    """Whether a name of three or more words is another with only its first word cut short."""
    return len(a) == len(b) > 2 and a[1:] == b[1:] and a != b and len(a[0]) >= MIN_SLIP_WORD and b[0].startswith(a[0])


def _part_of(a: Key, b: Key) -> bool:
    """Whether one name begins or ends the other: "Grace Semiconductor" and "HuaHong Grace Semiconductor"."""
    short, long = sorted((a, b), key=len)
    return len(short) < len(long) and short in (long[:len(short)], long[-len(short):])


def _cut_short(short: Firm, long: Firm) -> bool:
    """Whether a filer wrote the short name until one filing and the long one from the next, and no filing holds both."""
    shared = short.filers.keys() & long.filers.keys()
    return bool(shared) and all(max(short.filers[f]) < min(long.filers[f]) for f in shared)


def _only_short(firm: Firm, short: Key) -> bool:
    """Whether at least half the filings write only the short name, so the longer one is the reader's more than theirs."""
    filings = set().union(*firm.spelled.values())
    longer = set().union(*(uses for key, uses in firm.spelled.items() if key != short), set())
    return bool(filings) and 2 * len(filings - longer) >= len(filings)


def firms(mentions: Iterable[Mention]) -> dict[str, Firm]:
    out: dict[str, Firm] = defaultdict(Firm)
    for mention in mentions:
        firm = out[mention.node]
        firm.keys.add(tuple((mention.named or mention.node).removeprefix("name:").split("-")))
        firm.spelled[words(before_aside(mention.written))].add((mention.filer, mention.filed))
        firm.filers[mention.filer].add(mention.filed)
    return dict(out)


def joins(mentions: Collection[Mention], leis: Mapping[str, Collection[str]], parents: Mapping[str, Collection[str]],
          shared: Collection[str] = frozenset(), registrants: Mapping[Key, Mapping[str, str]] | None = None) -> list[Join]:
    """The pairs of nodes that are one firm. `leis` gives each node's LEIs, `parents` the LEIs of each LEI's parents, and
    `shared` the first words that begin several listed firms' names, which show nothing by themselves. Two nodes join when:
    - GLEIF gives one the other as its parent and its name begins the parent's: Kioxia and Kioxia Holdings. A subsidiary
      with a longer name, "Sony Interactive Entertainment", is a firm of its own;
    - one name begins or ends the other, and filings also write the first, of several words, for the other's node;
    - a filing writes one and ends a parenthesis after it with the other, which it was read as: "Toshiba Memory Corporation
      (presently known as Kioxia Corporation)";
    - a filer gives a short form in parentheses after one name and also names the other by it, "AustrianMicrosystem AG (AMS)";
    - a filer writes both, spelt apart in one word (`_respelt`);
    - SEC's records give both names, and no other registrant's, to one registrant (`registrants`, by
      name, each with the last day it held the name): Apple Computer;
    - only the first word of one is cut short, and GLEIF knows the other alone (`_first_cut_short`);
    - a filer goes from a one-word name GLEIF does not know to a longer one it does, "Quantenna Inc.";
    - a filer goes on calling its firm by one word, "Richardson", that both longer names begin with;
    - filings mostly write just one word, "vivo", that was read as two longer names it begins."""
    found = firms(mentions)
    by_key: dict[Key, set[str]] = defaultdict(set)
    by_first: dict[str, set[str]] = defaultdict(set)
    by_filer: dict[str, set[str]] = defaultdict(set)
    by_lei: dict[str, set[str]] = defaultdict(set)
    by_spelling: dict[Key, set[str]] = defaultdict(set)
    by_letters: dict[str, set[str]] = defaultdict(set)
    for node, firm in found.items():
        for key in firm.keys:
            by_key[key].add(node)
            by_first[key[0]].add(node)
        for filer in firm.filers:
            by_filer[filer].add(node)
        for lei in leis.get(node, ()):
            by_lei[lei].add(node)
        for key in firm.spelled:
            by_spelling[key].add(node)
            by_letters["".join(key)].add(node)
    out: list[Join] = []

    def join(a: str, b: str, current: str | None = None) -> None:
        if a != b and not different(leis.get(a, ()), leis.get(b, ())):
            out.append(Join(a, b, current))

    for node in sorted(found):
        for lei in sorted(leis.get(node, ())):
            for parent in sorted(set().union(*(by_lei.get(p, set()) for p in parents.get(lei, ())), set()) - {node}):
                if any(_begins(mine, theirs) for mine in found[node].keys for theirs in found[parent].keys):
                    out.append(Join(node, parent))
    for key, nodes in by_key.items():
        for node in sorted(nodes) if len(key) > 1 else ():
            for other in sorted(by_letters["".join(key)] - nodes):
                if any(_part_of(key, own) for own in found[other].keys):
                    join(node, other)
    for mention in mentions:
        mine = by_filer[mention.filer]
        key = words(before_aside(mention.written))
        # A name of several words is the same firm's whoever writes it.
        before = by_key.get(key, set()) & mine or (by_key.get(key, set()) if len(key) > 1 else set())
        named = tuple((mention.named or mention.node).removeprefix("name:").split("-"))
        # Read by the name in the parenthesis and not the one before it, so the two are one firm however it is worded.
        if key != named and any(words(aside)[-len(named):] == named for aside in _ASIDE.findall(mention.written)):
            for node in before:
                join(node, mention.node)
        for aside in _ASIDE.findall(mention.written):
            for other in by_key.get(words(aside), set()) & mine:
                join(mention.node, other)
    by_registrant: dict[str, set[str]] = defaultdict(set)
    files_as: dict[str, tuple[str, str]] = {}
    for key, nodes in by_key.items():
        held = (registrants or {}).get(key, {})
        for cik, until in held.items() if len(held) == 1 else ():
            # The latest name that filings use, as a firm can since have taken one none of them does.
            files_as[cik] = max(files_as.get(cik, ("", "")), (until, "name:" + "-".join(key)))
            by_registrant[cik] |= {node for node in nodes if (found[node].first - NAME_LINGERS).isoformat() <= until}
    for cik, nodes in by_registrant.items():
        for other in sorted(nodes)[1:]:
            join(min(nodes), other, files_as[cik][1])
    for filer, nodes in by_filer.items():
        for a in sorted(nodes):
            for b in sorted(nodes):
                if a < b and any(_respelt(x, y) for x in found[a].keys for y in found[b].keys):
                    old, new = sorted((a, b), key=lambda node: max(found[node].filers[filer]))
                    # A filer that leaves one full word for a shorter one follows the firm's own change, unlike a slip.
                    changed = any(_cut_word(x, y) for x in found[new].keys for y in found[old].keys) \
                        and max(found[old].filers[filer]) < min(found[new].filers[filer])
                    join(a, b, new if changed else None)
    # "Silicon Precision Industries" is Siliconware's: no register knows the shorter, and every other word is the same.
    for a in sorted(found):
        for b in sorted(found) if not leis.get(a) else ():
            if leis.get(b) and any(_first_cut_short(x, y) for x in found[a].keys for y in found[b].keys):
                join(a, b)
    for key, nodes in by_key.items():
        if len(key) > 1 or first_word(key[0]) in shared:
            continue
        for short in sorted(nodes):
            for long in sorted(by_first[key[0]] - nodes):
                if leis.get(long) and not leis.get(short) and _cut_short(found[short], found[long]):
                    join(short, long)
    called: dict[tuple[str, Key], dict[str, list[date]]] = defaultdict(lambda: defaultdict(list))
    for node, firm in found.items():
        for key, uses in firm.spelled.items():
            for filer, day in uses if len(key) == 1 and first_word(key[0]) not in shared else ():
                if any(_begins(key, own) for own in firm.keys):
                    called[filer, key][node].append(day)
    for (filer, _), nodes in sorted(called.items()):
        for a in sorted(nodes):
            for b in sorted(nodes):
                if a != b and max(found[a].filers[filer]) < min(found[b].filers[filer]):
                    join(a, b)
    for key, nodes in by_spelling.items():
        if len(key) != 1 or by_key.get(key):
            continue
        read = sorted(node for node in nodes if any(_begins(key, own) for own in found[node].keys) and _only_short(found[node], key))
        for other in read[1:]:
            join(read[0], other)
    return sorted(set(out), key=lambda j: (j.a, j.b, j.current or ""))


def merged(pairs: Iterable[Join], first: Callable[[str], date]) -> tuple[dict[str, str], dict[str, str]]:
    """The node each joined node becomes, and the current name of each such node where the evidence gives one. A `lei:` node
    keeps its id, and otherwise the name used first gives it, so an id shows no name the firm took later."""
    group: dict[str, set[str]] = {}
    current: dict[str, str] = {}
    pairs = list(pairs)
    for pair in pairs:
        together = group.get(pair.a, {pair.a}) | group.get(pair.b, {pair.b})
        for node in together:
            group[node] = together
    kept = {node: min(members, key=lambda n: (not n.startswith("lei:"), first(n), n)) for node, members in group.items()}
    for pair in pairs:
        if pair.current:
            current[kept[pair.a]] = pair.current
    return kept, current
