"""Draw the unlabelled Gate 1 evaluation sheets (PLAN.md, Success measures and Annotation). It draws; it labels nothing.

    python3 -m linkgraph.annotation.eval_sheets recall --out DIR [--documents 6] [--item-sections]
    python3 -m linkgraph.annotation.eval_sheets relations --out DIR [--size 750] [--exclude-sheet DIR/relations_recall.csv]
    python3 -m linkgraph.annotation.eval_sheets resolution --out DIR [--size N]
    python3 -m linkgraph.annotation.eval_sheets score-resolution SHEET

Every owner column is left empty. A file that exists is never overwritten, and nothing is written outside --out. Drawing
prints counts only, so nobody reads a passage before it is labelled. The default seeds were fixed before any draw.

Eligible filings. Every pinned filing in semis_all_manifest.json, less:
- every registrant in fetch_semis.ANCHORS (26 registrants, 345 filings), always. The rules were tuned on their sheets
  and on unlabelled rule output from all their filings (FEASIBILITY.md, Phase 1: the 326- and 345-filing corpus passes),
  so a row from them is not unbiased for the current rules. --exclude-registrants adds more;
- every filing with a row on the labelled sheets (relations_dev, relations_holdout, relations_fresh) or on a sheet given
  with --exclude-sheet, by slot and by accession.
A passage whose text is on one of those sheets is left out too, compared after squeezing whitespace and lower-casing,
and again with digits removed, so the same passage with another year or share is still excluded. The fresh holdout kept
out whole businesses; that is not possible here, since 26 of the 27 prototype registrants have a row on it.

Relationship sheet (relations_<name>.csv, default 750 rows). Rows are passages with exactly relations_sheet.COLUMNS, from
the pools relations_sheet.stratum, ex21_row and table_rows define, deduplicated by squeezed text (a repeated passage is
drawn at most once, in one of its filings chosen at random). Allocation:
1. Frames: the size is split over the frames in the proportions both holdouts used (relations_sheet.HOLDOUT_FRAME_SIZES),
   by largest remainder. A frame whose pool is smaller takes its whole pool and the rest goes to the other frames in the
   same proportions.
2. Registrants, within a frame: in proportion to their pools, by largest remainder, but no registrant takes more than
   REGISTRANT_SHARE of the frame's rows (rounded up, and at least an equal share), its excess going to the others in
   proportion. Only when the others cannot fill the frame does a capped registrant take more.
3. Year bands (filing year, BAND_YEARS wide from 2009), within a registrant's quota: in proportion to their pools.
4. Within each frame, registrant and year band: a simple random sample.
Rows are then shuffled and numbered. Each row's weight (its cell's pool over the rows drawn from it) is in
relations_<name>_pools.json beside its registrant, sector (the anchor's role), year band and form. score_relations weights
by frame alone, which is exact within a frame where no registrant cap bound and approximate where one did.

Recall sheet (relations_<name>.csv, default name "recall", default 6 documents). Whole 10-Ks for the owner to annotate
without any extraction in view. Documents: the bands are given equal numbers by largest remainder, and in each band a
filing is chosen at random from registrants not yet chosen (any registrant once none is left). Every passage of the
primary document is listed in document order, with no keyword filter and no length cap, and every table: a table the
rules read as a customer table exactly as relations_sheet.table_rows gives it, any other with an empty introduction, so the
rules predict nothing from it, as in the corpus pass. So a table row that opens with a sentence is one the rules took
for a customer table: the one trace of a rule on the sheet, kept so the frozen predictions match the corpus pass. The
EX-21 is one `ex21` row. Every section is listed by default
because the corpus pass reads every passage, and the sectioner files some filings' financial statements under Item 15 or
the signatures (2 of the 6 documents in the dry run); --item-sections keeps Items 1, 1A, 7 and 8 only, and the documents
file counts each filing's passages by section either way. This sheet is large to label: in the dry run of 28 November
2026 the 6 documents gave 4,451 rows, about 740 a document. Draw it before the relationship sheet and
pass it to that with --exclude-sheet, so no filing is on both.

Resolution sheet (resolution_<name>.csv). resolve_semis.COLUMNS, one row per counterparty name in semis_all_links.json
that is not on labels/resolution_dev.csv (by its words key or by the resolver's matching key), resolved by the current
resolver with past registrants. By default every such name; with --size, a sample in proportion to the year band of the
name's first filing, so the sheet stays self-weighting. resolve_semis --score reads only labels/resolution_dev.csv, so
`score-resolution SHEET` runs that same scoring on another sheet. The resolver treats a candidate whose SEC history is not
saved as in use on every date, and `resolve_semis --fetch` saves histories only for the names in semis_links.json, so the
draw stops while any candidate lacks one, unless --allow-missing-histories; the freeze then lists them.

The freeze, written beside each sheet before anyone labels it: the rules' predictions on its rows
(predictions_rules_<name>.json, by score_relations --save) and the arms' code tags (relations_<name>_arm_tags.json, as
labels/relations_fresh_arm_tags.json); for the recall sheet also the corpus pass's links for its filings and the hash of
semis_all_links.json; for the resolution sheet the resolver's answers and the hashes of its code and of the SEC name files
it read (resolution_<name>_freeze.json)."""

from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import html
import io
import json
import math
import random
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ..core import refs
from ..documents import blocks, passages
from ..extract import arm_tags
from ..sources.sec import delivery
from ..tables import reader
from . import resolve_semis, score_relations
from .check_relations import ROOT, pinned_slots, read_sheet
from .check_truth import squeeze
from .fetch_semis import ALL_MANIFEST_NAME, ANCHORS
from .relations_sheet import (COLUMNS, HOLDOUT_FRAME_SIZES, RANDOM_SECTIONS, ROW_SEPARATOR, TABLES_FRAME, _flat, _write, business,
                              ex21_row, filing_passages, rules_sha256, stratum, table_rows)
from .score_relations import words

RELATIONS_SEED = 20261210
RECALL_SEED = 20261211
RESOLUTION_SEED = 20261212
DEFAULT_SIZE = 750
SIZE_RANGE = (500, 1000)
DEFAULT_DOCUMENTS = 6
REGISTRANT_SHARE = 0.10
FIRST_YEAR, BAND_YEARS = 2009, 3
RECALL_FRAME = "recall"
LABELLED_SHEETS = ("relations_dev.csv", "relations_holdout.csv", "relations_fresh.csv")
LABELLED_RESOLUTION = "resolution_dev.csv"
LINKS = "semis_all_links.json"
TUNED_REGISTRANTS = frozenset(business(a.key) for a in ANCHORS)
RESOLVER_SOURCES = ("annotation/resolve_semis.py", "annotation/score_relations.py", "store/master.py")
_TAG = re.compile(r"<[^>]+>")


def year_band(filing_date: str) -> str:
    start = FIRST_YEAR + (int(filing_date[:4]) - FIRST_YEAR) // BAND_YEARS * BAND_YEARS
    return f"{start}-{start + BAND_YEARS - 1}"


def text_key(text: str) -> str:
    return squeeze(text).lower()


def digitless(key: str) -> str:
    return re.sub(r"\d", "", key)


def allocate(n: int, weights: Mapping[str, float], caps: Mapping[str, int]) -> dict[str, int]:
    """n split over the keys in proportion to their weights, none above its cap, by largest remainder (ties by key). The
    excess of a capped key goes to the others in proportion. Never more than the caps allow in all."""
    keys = sorted(k for k in weights if weights[k] > 0 and caps.get(k, 0) > 0)
    n = min(n, sum(caps[k] for k in keys))
    fixed: dict[str, int] = {}
    while True:
        free = [k for k in keys if k not in fixed]
        remaining, total = n - sum(fixed.values()), sum(weights[k] for k in free)
        over = [k for k in free if remaining * weights[k] / total >= caps[k]] if total else []
        if not over:
            break
        fixed.update({k: caps[k] for k in over})
    exact = {k: remaining * weights[k] / total for k in free} if free and total else {}
    out = {**fixed, **{k: math.floor(v) for k, v in exact.items()}}
    for k in sorted(exact, key=lambda k: (-(exact[k] - math.floor(exact[k])), k))[:n - sum(out.values())]:
        out[k] += 1
    return {k: out.get(k, 0) for k in keys}


def capped_allocation(n: int, pools: Mapping[str, int], share: float = REGISTRANT_SHARE) -> dict[str, int]:
    """Step 2 of the module's allocation: proportional to the pools, each key at most `share` of n, unless the others
    cannot fill n."""
    present = {k: v for k, v in pools.items() if v > 0}
    if not present:
        return {}
    cap = max(math.ceil(n * share), math.ceil(n / len(present)))
    out = allocate(n, present, {k: min(v, cap) for k, v in present.items()})
    short = min(n, sum(present.values())) - sum(out.values())
    if short > 0:
        room = {k: present[k] - out.get(k, 0) for k in present}
        for k, extra in allocate(short, room, room).items():
            out[k] = out.get(k, 0) + extra
    return out


@dataclass
class Exclusions:
    registrants: set[str] = field(default_factory=set)
    slots: set[str] = field(default_factory=set)
    accessions: set[str] = field(default_factory=set)
    texts: set[str] = field(default_factory=set)
    digitless_texts: set[str] = field(default_factory=set)
    sheets: list[str] = field(default_factory=list)
    sheet_registrants: set[str] = field(default_factory=set)

    def filing(self, entry: Mapping[str, Any]) -> bool:
        return (business(entry["anchor"]) in self.registrants or entry["slot"] in self.slots
                or entry.get("accession") in self.accessions)

    def passage(self, text: str) -> bool:
        key = text_key(text)
        return key in self.texts or digitless(key) in self.digitless_texts


def read_exclusions(sheets: Iterable[Path], slots: Mapping[str, Mapping[str, Any]],
                    registrants: Iterable[str] = ()) -> Exclusions:
    """What the labelled sheets, and any other sheet given, rule out. `slots` is every pinned filing by slot.

    Raises:
        SystemExit: a sheet does not exist, so a misspelt path cannot let its filings through.
    """
    out = Exclusions(registrants=set(TUNED_REGISTRANTS) | set(registrants))
    for path in sheets:
        if not path.exists():
            raise SystemExit(f"{path} does not exist; it lists filings that must be excluded")
        out.sheets.append(str(path))
        for row in read_sheet(path):
            out.slots.add(row["slot"])
            entry = slots.get(row["slot"])
            if entry:
                out.accessions.add(entry["accession"])
                out.sheet_registrants.add(business(entry["anchor"]))
            key = text_key(row["text"])
            out.texts.add(key)
            out.digitless_texts.add(digitless(key))
    return out


def eligible_entries(manifest: Mapping[str, Any], exclusions: Exclusions) -> list[dict[str, Any]]:
    return [e for _, e in sorted(manifest["slots"].items()) if e.get("status") == "ok" and not exclusions.filing(e)]


def _meta(entry: Mapping[str, Any]) -> dict[str, str]:
    return {"registrant": business(entry["anchor"]), "anchor_role": entry.get("role", ""), "form": entry.get("form", ""),
            "year_band": year_band(entry["filing_date"])}


def relations_population(root: Path, entries: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Every row a frame could draw from these filings, as relations_sheet.strata finds them, each with its filing's strata."""
    rows = []
    for entry in entries:
        meta = _meta(entry)
        for row in filing_passages(root, entry):
            frame = stratum(row)
            if frame:
                rows.append({**row, **meta, "frame": frame})
        exhibit = ex21_row(root, entry)
        if exhibit:
            rows.append({**exhibit, **meta, "frame": "ex21"})
        rows += [{**row, **meta, "frame": TABLES_FRAME} for row in table_rows(root, entry)]
    return rows


def deduplicated(population: Iterable[dict[str, Any]], exclusions: Exclusions, rng: random.Random) -> list[dict[str, Any]]:
    """One row per distinct text not on an excluded sheet, from one of its filings chosen at random."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in population:
        if not exclusions.passage(row["text"]):
            groups.setdefault(text_key(row["text"]), []).append(row)
    return [group[0] if len(group) == 1 else rng.choice(group) for group in groups.values()]


@dataclass
class Draw:
    rows: list[dict[str, Any]]
    pools: dict[str, Any]


def draw_relations(population: Iterable[dict[str, Any]], exclusions: Exclusions, size: int = DEFAULT_SIZE,
                   seed: int = RELATIONS_SEED, prefix: str = "e") -> Draw:
    """The stratified relationship sheet: rows with empty owner columns, and the pools record that goes beside it."""
    rng = random.Random(seed)
    pool = deduplicated(population, exclusions, rng)
    cells: dict[str, dict[str, dict[str, list[dict[str, Any]]]]] = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for row in pool:
        cells[row["frame"]][row["registrant"]][row["year_band"]].append(row)
    frame_pools = {frame: sum(len(c) for bands in cells[frame].values() for c in bands.values()) for frame in cells}
    frames = allocate(size, HOLDOUT_FRAME_SIZES, frame_pools)
    drawn, allocation = [], {}
    for frame in HOLDOUT_FRAME_SIZES:
        by_registrant = cells.get(frame, {})
        registrant_pools = {r: sum(map(len, bands.values())) for r, bands in by_registrant.items()}
        quotas = capped_allocation(frames.get(frame, 0), registrant_pools)
        detail = {}
        for registrant in sorted(by_registrant):
            bands = by_registrant[registrant]
            band_pools = {b: len(rows) for b, rows in bands.items()}
            band_quotas = allocate(quotas.get(registrant, 0), band_pools, band_pools)
            detail[registrant] = {"pool": registrant_pools[registrant], "drawn": quotas.get(registrant, 0),
                                  "bands": {b: [band_pools[b], band_quotas.get(b, 0)] for b in sorted(bands)}}
            for band in sorted(bands):
                taken = band_quotas.get(band, 0)
                for row in rng.sample(bands[band], taken):
                    drawn.append({**row, "weight": band_pools[band] / taken})
        allocation[frame] = {"pool": frame_pools.get(frame, 0), "drawn": frames.get(frame, 0), "registrants": detail}
    rng.shuffle(drawn)
    width = max(3, len(str(len(drawn))))
    rows = [{**row, "row_id": f"{prefix}{i:0{width}d}", "relationships": "", "notes": ""} for i, row in enumerate(drawn, 1)]
    pools = {"rules_sha256": rules_sha256(), "pool_sizes": dict(sorted(frame_pools.items())), "seed": seed, "size": len(rows),
             "allocation": allocation,
             "rows": {r["row_id"]: {k: r[k] for k in ("registrant", "anchor_role", "year_band", "form", "weight")} for r in rows}}
    return Draw(rows, pools)


def draw_documents(entries: list[dict[str, Any]], count: int = DEFAULT_DOCUMENTS, seed: int = RECALL_SEED) -> list[dict[str, Any]]:
    """Filings for the recall sheet: equal numbers per year band, at random, no registrant twice while another is left."""
    rng = random.Random(seed)
    by_band: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in sorted(entries, key=lambda e: e["slot"]):
        by_band[year_band(entry["filing_date"])].append(entry)
    quotas = allocate(count, dict.fromkeys(by_band, 1.0), {b: len(v) for b, v in by_band.items()})
    chosen: list[dict[str, Any]] = []
    for band in sorted(by_band):
        for _ in range(quotas.get(band, 0)):
            left = [e for e in by_band[band] if e not in chosen]
            used = {business(e["anchor"]) for e in chosen}
            fresh = [e for e in left if business(e["anchor"]) not in used]
            chosen.append(rng.choice(fresh or left))
    return chosen
