"""Draw the relationship labelling sheet for the semiconductor corpus (ANNOTATION.md).

    python3 -m linkgraph.annotation.relations_sheet          # writes labels/relations_dev.csv; refuses to overwrite labels
    python3 -m linkgraph.annotation.relations_sheet --add-rules-frame    # appends the rules_v2 frame and the pool sizes
    python3 -m linkgraph.annotation.relations_sheet --add-tables-frame   # appends the tables frame and recounts the pools
    python3 -m linkgraph.annotation.relations_sheet --draw-holdout       # the holdout sheet, once the rules are frozen
    python3 -m linkgraph.annotation.relations_sheet --draw-fresh-holdout # a fresh one from the prototype registrants
    python3 -m linkgraph.annotation.relations_sheet --draw-corpus NAME   # labels/relations_corpus_NAME.csv (corpora.py)

The holdout businesses are drawn from the business list and HOLDOUT_SEED alone, before any passage is read, and no row comes
from them. Offline: it reads only the bytes pinned in semis_manifest.json."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import re
import sys
from pathlib import Path
from typing import Any, Iterable

from ..core.files import read_sheet
from .. import pipeline
from ..extract import rules
from ..extract.tables import customer_tables
from .check_truth import squeeze
from . import corpora
from .fetch_semis import ALL_MANIFEST_NAME, MANIFEST_NAME
from .measure_semis import CUSTOMER, PERCENT, REVENUE, _named

HOLDOUT_SEED = 20261127
SAMPLE_SEED = 20261128
HOLDOUT_BUSINESSES = 5
HELD_OUT = Path("labels") / "held_out_businesses.json"
SHEET = Path("labels") / "relations_dev.csv"
POOLS = Path("labels") / "relations_dev_pools.json"
# Drawn after the first five frames, from passages where only the extractor in extract/rules.py finds a candidate.
RULES_FRAME, RULES_FRAME_SIZE, RULES_SEED = "rules_v2", 20, 20261129
# The holdout sheet: the same frames from the five held-out businesses, drawn once the rules were frozen. Its filings are
# fewer, so its frames are smaller.
HOLDOUT_SHEET = Path("labels") / "relations_holdout.csv"
HOLDOUT_SAMPLE_SEED = 20261201
# The fresh holdout: the prototype registrants, which no rule has seen, from the all-years manifest. The first holdout was
# used once its score had shaped the rules.
FRESH_SHEET = Path("labels") / "relations_fresh.csv"
FRESH_SAMPLE_SEED = 20261202
CORPUS_SAMPLE_SEED = 20261206
HOLDOUT_FRAME_SIZES = {"rule_named": 25, "rule_unnamed": 15, "hard": 20, "random": 30, "ex21": 5, "rules_v2": 10, "tables": 8}
# Customer tables, whose passages carry no text: the introducing sentence and the rows, joined by ROW_SEPARATOR.
TABLES_FRAME, TABLES_FRAME_SIZE, TABLES_SEED = "tables", 10, 20261130
ROW_SEPARATOR = " || "
COLUMNS = ("row_id", "frame", "slot", "filing_date", "issuer", "document", "section", "heading", "narrative_id", "text",
           "relationships", "notes")
FRAME_SIZES = {"rule_named": 40, "rule_unnamed": 25, "hard": 30, "random": 40, "ex21": 10}
PER_FILING = 2                   # rows a frame may take from one filing, so no single filing dominates
MAX_TEXT = 3000
RANDOM_SECTIONS = {"item_1", "item_1a", "item_7", "item_8"}
# Registrants of one business, kept on the same side of the holdout split, as successions.py derives them from SEC's records.
# Read from its output, not through the module, so the extraction arms' code tags do not follow its imports.
BUSINESS = json.loads((Path(__file__).resolve().parent / "successions.json").read_text(encoding="utf-8"))["business"]
HARD = (
    re.compile(r"\bterminat|\bno longer\b|\bceased\b|\bpreviously\b|\bformerly\b|\bexpired?\b", re.IGNORECASE),
    re.compile(r"\bpropos|definitive agreement|letter of intent|memorandum of understanding|pending (?:acquisition|merger)",
               re.IGNORECASE),
    re.compile(r"no (?:single |other )?customer accounted|did not have any customer|not (?:a|our) (?:customer|supplier)",
               re.IGNORECASE),
    re.compile(r"\bfoundr(?:y|ies)\b|\bsole[- ]source|\bsingle[- ]source|\bsubcontract|\bwe rely on\b|\bdepend on\b",
               re.IGNORECASE),
)


def business(anchor: str) -> str:
    return BUSINESS.get(anchor, anchor)


def _held_out() -> dict[str, Any]:
    return json.loads((Path(__file__).resolve().parent / HELD_OUT).read_text(encoding="utf-8"))


def draw_holdout_businesses(businesses: Iterable[str], seed: int = HOLDOUT_SEED) -> set[str]:
    return set(random.Random(seed).sample(sorted(set(businesses)), HOLDOUT_BUSINESSES))


def holdout_businesses() -> set[str]:
    """The five businesses drawn for the holdout on 27 November 2026, as pinned in HELD_OUT. The pin, not a fresh draw, so
    a change to the anchor list or the business groups can never move a business across the split of the labelled sheets."""
    return set(_held_out()["holdout"])


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def filing_passages(root: Path, entry: dict[str, Any]) -> list[dict[str, Any]]:
    primary = entry["documents"][0]
    raw = (root / primary["path"]).read_bytes()
    narrative = pipeline.read_filing([pipeline.read_document(raw, primary["name"], "10-K")], "10-K").narrative
    return [{"slot": entry["slot"], "filing_date": entry["filing_date"], "issuer": entry["company"],
             "document": p.document, "section": p.section_key or "", "heading": " > ".join(p.heading_path),
             "narrative_id": p.narrative_id, "text": _flat(p.text)}
            for p in narrative.blocks if p.kind != "heading" and 0 < len(p.text) <= MAX_TEXT]


def ex21_row(root: Path, entry: dict[str, Any]) -> dict[str, Any] | None:
    if len(entry["documents"]) < 2:
        return None
    exhibit = entry["documents"][1]
    raw = (root / exhibit["path"]).read_bytes()
    read = pipeline.read_document(raw, exhibit["name"], "10-K", hints=(None, None), sections=False)
    lines = [_flat(b.text) for b in read.index.blocks if b.kind != "page_artifact" and b.text.strip()]
    return {"slot": entry["slot"], "filing_date": entry["filing_date"], "issuer": entry["company"],
            "document": exhibit["name"], "section": exhibit["type"], "heading": "", "narrative_id": "",
            "text": " / ".join(lines)}


def concentration(text: str) -> bool:
    return bool(PERCENT.search(text) and CUSTOMER.search(text) and REVENUE.search(text))


def frame_of(row: dict[str, Any]) -> str | None:
    """The first frame a passage belongs to; random is decided separately."""
    if concentration(row["text"]):
        return "rule_named" if _named(row["text"]) else "rule_unnamed"
    if any(p.search(row["text"]) for p in HARD):
        return "hard"
    return None


def _take(pool: Iterable[dict[str, Any]], size: int, rng: random.Random, seen: set[str]) -> list[dict[str, Any]]:
    """Up to `size` rows, at most PER_FILING per filing, skipping text already taken (boilerplate repeats across years)."""
    pool = list(pool)
    rng.shuffle(pool)
    taken: list[dict[str, Any]] = []
    per_filing: dict[str, int] = {}
    for row in pool:
        key = squeeze(row["text"]).lower()
        if key in seen or per_filing.get(row["slot"], 0) >= PER_FILING:
            continue
        seen.add(key)
        per_filing[row["slot"]] = per_filing.get(row["slot"], 0) + 1
        taken.append(row)
        if len(taken) == size:
            break
    return taken


def draw(root: Path) -> list[dict[str, Any]]:
    manifest = json.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))
    held = holdout_businesses()
    entries = [e for _, e in sorted(manifest["slots"].items()) if e.get("status") == "ok" and business(e["anchor"]) not in held]
    pools: dict[str, list[dict[str, Any]]] = {name: [] for name in FRAME_SIZES}
    for entry in entries:
        for row in filing_passages(root, entry):
            frame = frame_of(row)
            if frame:
                pools[frame].append(row)
            elif row["section"] in RANDOM_SECTIONS and len(row["text"]) >= 80:
                pools["random"].append(row)
        exhibit = ex21_row(root, entry)
        if exhibit:
            pools["ex21"].append(exhibit)
    rng = random.Random(SAMPLE_SEED)
    seen: set[str] = set()
    rows = []
    for frame, size in FRAME_SIZES.items():
        rows += [{**row, "frame": frame} for row in _take(pools[frame], size, rng, seen)]
    rng.shuffle(rows)
    return [{**row, "row_id": f"r{i:03d}", "relationships": "", "notes": ""} for i, row in enumerate(rows, 1)]


def stratum(row: dict[str, Any]) -> str | None:
    """The pool a passage joins when a sheet is drawn: the first frame's filters, else whether the current rules find a
    candidate, else the random remainder of Items 1, 1A, 7 and 8. None for a passage no frame could draw. Scoring weights a
    drawn row by its frame instead, as this changes with the rules."""
    if row.get("frame") == TABLES_FRAME:
        return TABLES_FRAME
    frame = frame_of(row)
    if frame:
        return frame
    # Customer and supplier candidates only: the strata were drawn before the rules read rivals and partners.
    if any(c.role in ("customer", "supplier") for c in rules.extract(row["text"], row["issuer"])):
        return RULES_FRAME
    return "random" if row["section"] in RANDOM_SECTIONS and len(row["text"]) >= 80 else None


def rules_sha256() -> str:
    return hashlib.sha256(Path(rules.__file__).read_bytes()).hexdigest()


def table_rows(root: Path, entry: dict[str, Any]) -> list[dict[str, Any]]:
    """The filing's customer tables as sheet rows: the sentence that introduces each, then its rows."""
    primary = entry["documents"][0]
    raw = (root / primary["path"]).read_bytes()
    read = pipeline.read_document(raw, primary["name"], "10-K")
    narrative = pipeline.read_filing([read], "10-K").narrative
    return [{"slot": entry["slot"], "filing_date": entry["filing_date"], "issuer": entry["company"], "document": t.passage.document,
             "section": t.passage.section_key or "", "heading": " > ".join(t.passage.heading_path), "narrative_id": t.passage.narrative_id,
             "text": ROW_SEPARATOR.join([rules.table_intro(t.context) or "", *t.rows])}
            for t in customer_tables(narrative, read)]


def select_entries(manifest: dict[str, Any], held_out: bool = False, businesses: set[str] | None = None) -> list[dict[str, Any]]:
    """The pinned filings a sheet draws from: the development businesses', the holdout businesses' with `held_out`, or,
    given `businesses`, exactly theirs."""
    held, fresh = holdout_businesses(), fresh_businesses()
    out = []
    for _, entry in sorted(manifest["slots"].items()):
        name = business(entry["anchor"])
        if businesses is not None:
            chosen = name in businesses
        else:
            # The prototype registrants are kept for the fresh holdout, so neither earlier sheet may draw from them.
            chosen = name not in fresh and (name in held) == held_out
        if entry.get("status") == "ok" and chosen:
            out.append(entry)
    return out


def strata(root: Path, held_out: bool = False, manifest_name: str = MANIFEST_NAME,
           businesses: set[str] | None = None) -> dict[str, list[dict[str, Any]]]:
    """Every row each frame could draw, from the filings `select_entries` chooses."""
    manifest = json.loads((root / manifest_name).read_text(encoding="utf-8"))
    pools: dict[str, list[dict[str, Any]]] = {}
    for entry in select_entries(manifest, held_out, businesses):
        for row in filing_passages(root, entry):
            name = stratum(row)
            if name:
                pools.setdefault(name, []).append(row)
        exhibit = ex21_row(root, entry)
        if exhibit:
            pools.setdefault("ex21", []).append(exhibit)
        pools.setdefault(TABLES_FRAME, []).extend(table_rows(root, entry))
    return pools


def _write(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows({column: row.get(column, "") for column in COLUMNS} for row in rows)


def _write_pools(root: Path, pools: dict[str, list[dict[str, Any]]]) -> dict[str, int]:
    sizes = {name: len(pool) for name, pool in sorted(pools.items())}
    (root / POOLS).write_text(json.dumps({"rules_sha256": rules_sha256(), "pool_sizes": sizes}, indent=1) + "\n", encoding="utf-8")
    return sizes


def fresh_businesses() -> set[str]:
    """The prototype businesses that made the fresh holdout, as pinned in HELD_OUT."""
    return set(_held_out()["fresh"])


def corpus_sheet(name: str) -> Path:
    return Path("labels") / f"relations_{corpora.corpus(name).stem}.csv"


def draw_corpus(root: Path, name: str) -> int:
    """A sheet drawn like the fresh holdout from every business of another industry's corpus, which no rule or prompt was
    tuned on. Nothing records the code tags at the draw, so a score stays unbiased only while no one tunes the code after
    reading the sheet."""
    chosen = corpora.corpus(name)
    if not (root / chosen.manifest).exists():
        raise SystemExit(f"{chosen.manifest} does not exist yet: run the runbook's sec stage with --corpus {name} first")
    slots = json.loads((root / chosen.manifest).read_text(encoding="utf-8"))["slots"].values()
    businesses = {business(e["anchor"]) for e in slots if e.get("status") == "ok"}
    return draw_holdout(root, corpus_sheet(name), chosen.manifest, businesses, CORPUS_SAMPLE_SEED, "c")


def draw_holdout(root: Path, sheet: Path = HOLDOUT_SHEET, manifest_name: str = MANIFEST_NAME, businesses: set[str] | None = None,
                 seed: int = HOLDOUT_SAMPLE_SEED, prefix: str = "h") -> int:
    """Write a holdout sheet, by default the first one, from the holdout businesses. It prints counts only, so drawing it
    does not show its passages."""
    path = root / sheet
    if path.exists():
        raise SystemExit(f"{path} exists and may hold labels; move it away to draw again")
    if businesses is not None:
        if not (root / manifest_name).exists():
            raise SystemExit(f"{manifest_name} does not exist yet: run fetch_semis --all-years --set prototype first")
        manifest = json.loads((root / manifest_name).read_text(encoding="utf-8"))
        if not select_entries(manifest, businesses=businesses):
            raise SystemExit(f"{manifest_name} has no pinned filing of these businesses yet; fetch them first")
    pools = strata(root, held_out=True, manifest_name=manifest_name, businesses=businesses)
    rng = random.Random(seed)
    seen: set[str] = set()
    rows = [{**row, "frame": frame} for frame, size in HOLDOUT_FRAME_SIZES.items() for row in _take(pools.get(frame, []), size, rng, seen)]
    rng.shuffle(rows)
    _write(path, [{**row, "row_id": f"{prefix}{i:03d}", "relationships": "", "notes": ""} for i, row in enumerate(rows, 1)])
    sizes = {name: len(pool) for name, pool in sorted(pools.items())}
    (root / sheet.with_name(sheet.stem + "_pools.json")).write_text(json.dumps({"rules_sha256": rules_sha256(), "pool_sizes": sizes}, indent=1) + "\n",
                                      encoding="utf-8")
    counts = {frame: sum(1 for r in rows if r["frame"] == frame) for frame in HOLDOUT_FRAME_SIZES}
    print(f"{len(rows)} rows to {path}: {counts}. Pool sizes: {sizes}")
    return 0


def add_tables_frame(root: Path) -> int:
    path = root / SHEET
    rows = read_sheet(path)
    if any(r["frame"] == TABLES_FRAME for r in rows):
        raise SystemExit(f"{path} already has the {TABLES_FRAME} frame")
    pools = strata(root)
    added = _take(pools[TABLES_FRAME], TABLES_FRAME_SIZE, random.Random(TABLES_SEED), {squeeze(r["text"]).lower() for r in rows})
    rows += [{**row, "frame": TABLES_FRAME, "row_id": f"r{i:03d}", "relationships": "", "notes": ""}
             for i, row in enumerate(added, len(rows) + 1)]
    _write(path, rows)
    print(f"Added {len(added)} {TABLES_FRAME} rows. Pool sizes: {_write_pools(root, pools)}")
    return 0


def add_rules_frame(root: Path) -> int:
    path = root / SHEET
    rows = read_sheet(path)
    if any(r["frame"] == RULES_FRAME for r in rows):
        raise SystemExit(f"{path} already has the {RULES_FRAME} frame")
    pools = strata(root)
    seen = {squeeze(r["text"]).lower() for r in rows}
    added = _take(pools.get(RULES_FRAME, []), RULES_FRAME_SIZE, random.Random(RULES_SEED), seen)
    start = len(rows) + 1
    rows += [{**{c: row.get(c, "") for c in COLUMNS}, "frame": RULES_FRAME, "row_id": f"r{i:03d}", "relationships": "", "notes": ""}
             for i, row in enumerate(added, start)]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows({column: row[column] for column in COLUMNS} for row in rows)
    sizes = {name: len(pool) for name, pool in sorted(pools.items())}
    (root / POOLS).write_text(json.dumps({"rules_sha256": rules_sha256(), "pool_sizes": sizes}, indent=1) + "\n", encoding="utf-8")
    print(f"Added {len(added)} {RULES_FRAME} rows. Pool sizes: {sizes}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--add-rules-frame", action="store_true", help="append the rules_v2 frame and write the pool sizes")
    parser.add_argument("--add-tables-frame", action="store_true", help="append the tables frame and recount the pool sizes")
    parser.add_argument("--draw-holdout", action="store_true", help="write the holdout sheet; prints counts only")
    parser.add_argument("--draw-fresh-holdout", action="store_true",
                        help="write the fresh holdout from the prototype registrants in --manifest; prints counts only")
    parser.add_argument("--manifest", default=ALL_MANIFEST_NAME, help="manifest for --draw-fresh-holdout (default: %(default)s)")
    parser.add_argument("--draw-corpus", metavar="NAME", help="write a sheet from every business of that corpus; prints counts only")
    args = parser.parse_args(argv)
    if args.draw_corpus:
        try:
            corpora.corpus(args.draw_corpus)
        except ValueError as exc:
            parser.error(str(exc))
        return draw_corpus(args.root, args.draw_corpus)
    if args.draw_holdout:
        return draw_holdout(args.root)
    if args.draw_fresh_holdout:
        return draw_holdout(args.root, FRESH_SHEET, args.manifest, fresh_businesses(), FRESH_SAMPLE_SEED, "f")
    if args.add_rules_frame:
        return add_rules_frame(args.root)
    if args.add_tables_frame:
        return add_tables_frame(args.root)
    path = args.root / SHEET
    if path.exists():
        raise SystemExit(f"{path} exists and may hold labels; move it away to draw again")
    rows = draw(args.root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows({column: row[column] for column in COLUMNS} for row in rows)
    counts = {frame: sum(1 for r in rows if r["frame"] == frame) for frame in FRAME_SIZES}
    print(f"{len(rows)} rows to {path}: {counts}. Holdout businesses: {sorted(holdout_businesses())}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
