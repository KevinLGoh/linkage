"""What the graph's stale supply links are: links that lapsed, links the rules missed in later years, or issuers that stopped
filing. Offline: reads the graph database and the filings on disk.

    python3 -m linkgraph.annotation.stale_links [--db graph/semis_all.sqlite] [--manifest semis_all_manifest.json]

A pair is one corpus business and one counterparty it names as a customer or supplier; a link stated by both ends is two
pairs. Claims whose source status is `past` are historical evidence, not sightings, matching the graph's confirmation
semantics. Each pair's run of the business's own 10-Ks is read in filing order:
- in the latest 10-K: asserted in the business's last 10-K in the corpus;
- issuer stopped filing: the business filed nothing after the pair's last assertion, and its last 10-K is more than
  `STILL_FILING_WITHIN` before the newest one in the corpus (acquired, merged or delisted);
- named under another spelling: a later 10-K asserts the same counterparty under a spelling that is another name node
  (`same_firm` of the two), which entity resolution would merge. An `lei:` node is compared by the name nodes its
  filings gave (`assertion_names`), since its id holds no name;
- silent: none of these. Silent pairs are split by whether the counterparty's name appears anywhere in the next 10-K's text
  (for an `lei:` node, any spelling its filings gave), which separates a link the rules may have missed (named, so read
  in some other sense or not read) from one the filing is silent on (not named). Named ones are counted again if that
  10-K states the same counterparty as a rival or partner.
A gap is a 10-K between two assertions of a pair that does not assert it; the same name test is applied to each gap year."""

from __future__ import annotations

import argparse
import html
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Callable

from ..reference.names import same_firm, words
from ..store.master import STILL_FILING_WITHIN
from ..store.temporal import has_table
from .relations_sheet import business

ROOT = Path(__file__).resolve().parent
DEFAULT_DB = ROOT / "graph" / "semis_all.sqlite"
DEFAULT_MANIFEST = ROOT / "semis_all_manifest.json"
POSITIVE = ("asserts", "corrects")


def filing_text(path: Path) -> str:
    """The filing's words in lower case, single-spaced and padded, so `f" {name} " in text` finds whole words."""
    raw = path.read_bytes().decode("utf-8", "replace")
    text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)))
    return " " + " ".join(re.sub(r"[^a-z0-9& ]", " ", text.lower()).split()) + " "


def _spoken(node: str) -> str:
    """"name:apple-computer" and "business:analog_devices" as words, so a name node and a business node can be compared."""
    return re.sub(r"[-_]", " ", node.split(":", 1)[1])


def classify(db: sqlite3.Connection, text_of: Callable[[str], str]) -> Counter[str]:
    """Counts of pairs by class, of silent pairs by whether the next 10-K names the counterparty, and of gap years."""
    published = {slot: at[:10] for slot, at in db.execute("SELECT id, published_at FROM documents")}
    newest = date.fromisoformat(max(published.values()))
    filings: dict[str, list[str]] = defaultdict(list)
    for slot in sorted(published, key=lambda s: (published[s], s)):
        filings[business(slot.rsplit("_", 1)[0])].append(slot)
    asserted: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    spellings: dict[tuple[str, str, str], Counter[str]] = defaultdict(Counter)
    # The name nodes each pair's filings gave: the node itself, or for an `lei:` node, the names it joined.
    called: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    dated = has_table(db, "assertion_names")
    query = (f"SELECT r.source, r.target, a.document_id, a.raw_counterparty, a.role, {'n.name' if dated else 'NULL'} "
             "FROM assertions a JOIN relationships r ON r.id = a.relationship_id "
             f"{'LEFT JOIN assertion_names n ON n.assertion_id = a.id ' if dated else ''}"
             "WHERE r.type = 'supplies_to' AND a.kind IN (?, ?) "
             "AND (a.source_status IS NULL OR a.source_status != 'past')")
    for source, target, slot, raw, role, name in db.execute(query, POSITIVE):
        issuer = business(slot.rsplit("_", 1)[0])
        pair = (issuer, target if source == f"business:{issuer}" else source, role)
        asserted[pair].add(slot)
        spellings[pair][raw] += 1
        called[pair].add(name or pair[1])
    # Rivals and partners always run from the issuer stating them.
    prose = {(business(slot.rsplit("_", 1)[0]), target, slot) for target, slot in db.execute(
        "SELECT r.target, a.document_id FROM assertions a JOIN relationships r ON r.id = a.relationship_id "
        "WHERE r.type IN ('competes_with', 'partners_with') AND a.kind IN (?, ?) "
        "AND (a.source_status IS NULL OR a.source_status != 'past')", POSITIVE)}

    def named(pair: tuple[str, str, str], slot: str) -> bool:
        # A joined firm went by several names, and a later filing may use any of them.
        raws = list(spellings[pair]) if pair[1].startswith("lei:") else [spellings[pair].most_common(1)[0][0]]
        text = text_of(slot)
        return any(name and f" {name} " in text for name in (" ".join(words(raw)) for raw in raws))

    counts: Counter[str] = Counter()
    for pair, slots in sorted(asserted.items()):
        issuer, node, role = pair
        run = filings[issuer]
        first, last = min(run.index(s) for s in slots), max(run.index(s) for s in slots)
        later = set(run[last + 1:])
        counts["pairs"] += 1
        counts["pairs in more than one 10-K"] += len(slots) > 1
        gaps = [s for s in run[first:last] if s not in slots]
        counts["pairs with a gap"] += bool(gaps)
        for slot in gaps:
            counts["gap years, counterparty named" if named(pair, slot) else "gap years, counterparty not named"] += 1
        if not later:
            stopped = date.fromisoformat(published[run[-1]]) < newest - STILL_FILING_WITHIN
            counts["issuer stopped filing" if stopped else "in the latest 10-K"] += 1
            continue
        respelled = any(other[0] == issuer and other[2] == role and other[1] != node and asserted[other] & later
                        and any(same_firm(_spoken(a), _spoken(b)) for a in called[pair] for b in called[other])
                        for other in asserted)
        if respelled:
            counts["named under another spelling"] += 1
            continue
        counts["silent"] += 1
        counts["silent, seen in one 10-K only"] += len(slots) == 1
        if named(pair, run[last + 1]):
            counts["silent, named in the next 10-K"] += 1
            counts["silent, named in the next 10-K, there as a rival or partner"] += (issuer, node, run[last + 1]) in prose
        else:
            counts["silent, not named in the next 10-K"] += 1
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    args = parser.parse_args(argv)
    slots = json.loads(args.manifest.read_text(encoding="utf-8"))["slots"]
    cache: dict[str, str] = {}

    def text_of(slot: str) -> str:
        if slot not in cache:
            cache[slot] = filing_text(args.manifest.parent / slots[slot]["documents"][0]["path"])
        return cache[slot]

    counts = classify(sqlite3.connect(args.db), text_of)
    for key in sorted(counts):
        print(f"{key}: {counts[key]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
