"""Draw and score a resolution sheet of names not judged before (PLAN.md, Success measures and Annotation).

    python3 -m linkgraph.annotation.eval_sheets resolution --out DIR [--size N]
    python3 -m linkgraph.annotation.eval_sheets score-resolution SHEET

Every owner column is left empty. A file that exists is never overwritten, and nothing is written outside --out. The default
seed was fixed before any draw.

Resolution sheet (resolution_<name>.csv). resolve_semis.COLUMNS, one row per counterparty name in semis_all_links.json
that is not on labels/resolution_dev.csv (by its words key or by the resolver's matching key), resolved by the current
resolver with past registrants. By default every such name; with --size, a sample in proportion to the year band of the
name's first filing, so the sheet stays self-weighting. resolve_semis --score reads only labels/resolution_dev.csv, so
`score-resolution SHEET` runs that same scoring on another sheet. The resolver treats a candidate whose SEC history is not
saved as in use on every date, and `resolve_semis --fetch` saves histories only for the names in semis_links.json, so the
draw stops while any candidate lacks one, unless --allow-missing-histories; the freeze then lists them.

The freeze, written beside the sheet before anyone labels it (resolution_<name>_freeze.json), holds the resolver's answers and
the hashes of its code and of the SEC name files it read."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..core.files import file_sha256
from ..extract import arm_tags
from ..reference.names import words
from . import resolve_semis
from .check_relations import ROOT, read_sheet

RESOLUTION_SEED = 20261212
FIRST_YEAR, BAND_YEARS = 2009, 3
LABELLED_RESOLUTION = "resolution_dev.csv"
LINKS = "semis_all_links.json"
# What the resolver reads, found from its imports: a hand list had to be kept in step with them.
RESOLVER_SOURCES = arm_tags.closure(("annotation/resolve_semis.py", "store/master.py"))


def year_band(filing_date: str) -> str:
    start = FIRST_YEAR + (int(filing_date[:4]) - FIRST_YEAR) // BAND_YEARS * BAND_YEARS
    return f"{start}-{start + BAND_YEARS - 1}"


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


def all_mentions(links: Mapping[str, Any]) -> dict[tuple[str, ...], dict[str, Any]]:
    """resolve_semis.mentions over the all-years links, every filing included."""
    out: dict[tuple[str, ...], dict[str, Any]] = {}
    for _, filing in sorted(links.items()):
        for link in filing["links"]:
            key = words(link["counterparty"])
            if link["role"] == "subsidiary" or not key:
                continue
            entry = out.setdefault(key, {"variants": Counter(), "roles": set(), "first_filing": link["filing_date"]})
            entry["variants"][link["counterparty"]] += 1
            entry["roles"].add(link["role"])
            entry["first_filing"] = min(entry["first_filing"], link["filing_date"])
    return out


def judged_keys(rows: Iterable[Mapping[str, str]]) -> set[tuple[str, ...]]:
    """The words keys and the resolver's matching keys of mentions already on a resolution sheet."""
    out: set[tuple[str, ...]] = set()
    for row in rows:
        key = words(row["mention"])
        out |= {key, resolve_semis._matchable(key)}
    return out


def draw_mentions(found: Mapping[tuple[str, ...], dict[str, Any]], judged: set[tuple[str, ...]], size: int = 0,
                  seed: int = RESOLUTION_SEED) -> dict[tuple[str, ...], dict[str, Any]]:
    """Every mention not judged before, or with `size`, a sample in proportion to the year band of its first filing."""
    new = {k: v for k, v in found.items() if k not in judged and resolve_semis._matchable(k) not in judged}
    if not size or size >= len(new):
        return dict(sorted(new.items()))
    rng = random.Random(seed)
    by_band: dict[str, list[tuple[str, ...]]] = defaultdict(list)
    for key in sorted(new):
        by_band[year_band(new[key]["first_filing"])].append(key)
    pools = {b: len(keys) for b, keys in by_band.items()}
    chosen = [k for band, n in sorted(allocate(size, pools, pools).items()) for k in rng.sample(by_band[band], n)]
    return {k: new[k] for k in sorted(chosen)}


def resolve_with_current_code(found: Mapping[tuple[str, ...], dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The sheet rows as resolve_semis writes them, with past registrants, and what the answers depend on."""
    past = resolve_semis.past_registrants(resolve_semis._pool())
    names = resolve_semis._candidate_names(past)
    rows = resolve_semis.resolve(dict(found), names, past, resolve_semis._listed())
    history = resolve_semis.NAMES / "submissions"
    by_key = {words(r["mention"]): r["mention"] for r in rows}
    missing = {by_key[k]: sorted(c for c in names.get(resolve_semis._matchable(k), ()) if not (history / f"CIK{c}.json").exists())
               for k in found}
    digest = hashlib.sha256()
    for path in sorted(history.glob("CIK*.json")):
        digest.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    inputs = {name: file_sha256(resolve_semis.NAMES / name) for name in ("cik-lookup-data.txt", "company_tickers.json")}
    return rows, {"inputs_sha256": {**inputs, "submissions": digest.hexdigest()},
                  "candidates_without_history": {m: c for m, c in sorted(missing.items()) if c}}


def resolver_hashes(package: Path = arm_tags.PACKAGE) -> dict[str, str]:
    return {name: file_sha256(package / name) for name in RESOLVER_SOURCES}


def _json(data: Any) -> str:
    return json.dumps(data, indent=1, ensure_ascii=False) + "\n"


def _refuse_existing(paths: Iterable[Path]) -> None:
    existing = [str(p) for p in paths if p.exists()]
    if existing:
        raise SystemExit(f"{', '.join(existing)} exist(s) and may hold labels or a freeze; choose another --out or --name")


def write_resolution(out: Path, name: str, rows: list[dict[str, Any]], record: dict[str, Any], recorded: str) -> list[Path]:
    sheet, freeze = out / f"resolution_{name}.csv", out / f"resolution_{name}_freeze.json"
    _refuse_existing((sheet, freeze))
    out.mkdir(parents=True, exist_ok=True)
    with sheet.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=resolve_semis.COLUMNS)
        writer.writeheader()
        writer.writerows({c: row.get(c, "") for c in resolve_semis.COLUMNS} for row in rows)
    predictions = {r["mention"]: {k: r[k] for k in ("cik", "registrant", "basis", "candidates")} for r in rows}
    freeze.write_text(_json({"recorded": recorded,
                             "note": f"The resolver's answers on {sheet.name} when it was drawn, before any verdict, with the hashes of "
                                     "its code and the SEC name files it read. Written once.",
                             "resolver_sha256": resolver_hashes(), **record, "predictions": predictions}), encoding="utf-8")
    return [sheet, freeze]


def score_resolution(sheet: Path, with_past: bool = True) -> int:
    """resolve_semis --score on another sheet: its score() reads the module's SHEET, set here for the call only."""
    saved = resolve_semis.SHEET
    resolve_semis.SHEET = sheet
    try:
        return resolve_semis.score(with_past)
    finally:
        resolve_semis.SHEET = saved


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    drawer = commands.add_parser("resolution")
    drawer.add_argument("--out", type=Path, required=True, help="directory for the sheet and its freeze")
    drawer.add_argument("--root", type=Path, default=ROOT, help="the annotation directory the links are in")
    drawer.add_argument("--labels", type=Path, default=ROOT / "labels", help="where the labelled sheet is read from")
    drawer.add_argument("--seed", type=int)
    drawer.add_argument("--name", default="eval")
    drawer.add_argument("--size", type=int, default=0, help="mentions to sample; 0 takes every new mention")
    drawer.add_argument("--allow-missing-histories", action="store_true",
                        help="draw even when a candidate's SEC history is not saved (listed in the freeze)")
    scorer = commands.add_parser("score-resolution")
    scorer.add_argument("sheet", type=Path)
    scorer.add_argument("--no-past-registrants", action="store_false", dest="past_registrants")
    args = parser.parse_args(argv)
    if args.command == "score-resolution":
        return score_resolution(args.sheet, args.past_registrants)
    if args.size < 0:
        parser.error("--size must be 0 (every new mention) or more")
    _refuse_existing((args.out / f"resolution_{args.name}.csv", args.out / f"resolution_{args.name}_freeze.json"))
    labelled = args.labels / LABELLED_RESOLUTION
    if not labelled.exists():
        raise SystemExit(f"{labelled} does not exist; its mentions must be excluded")
    links_path = args.root / LINKS
    found = all_mentions(json.loads(links_path.read_text(encoding="utf-8")))
    chosen = draw_mentions(found, judged_keys(read_sheet(labelled)), args.size, RESOLUTION_SEED if args.seed is None else args.seed)
    rows, record = resolve_with_current_code(chosen)
    unsaved = record["candidates_without_history"]
    if unsaved and not args.allow_missing_histories:
        raise SystemExit(f"{len(unsaved)} mention(s) have a candidate whose SEC history is not saved, so their answers would not "
                         "test the dated-name rules; save those histories first, or pass --allow-missing-histories. Nothing written.")
    record = {"links_sha256": file_sha256(links_path), "mentions_in_links": len(found), **record}
    written = write_resolution(args.out, args.name, rows, record, date.today().isoformat())
    print(f"{len(rows)} of {len(found)} mentions to {written[0]}: {dict(Counter(r['basis'] for r in rows))}; "
          f"{len(record['candidates_without_history'])} with a candidate whose SEC history is not saved")
    return 0


if __name__ == "__main__":
    sys.exit(main())
