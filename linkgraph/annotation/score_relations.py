"""Score an extractor against the labelled relationship sheet (ANNOTATION.md), by frame and role.

    python3 -m linkgraph.annotation.score_relations [SHEET]                       # the rules arm
    python3 -m linkgraph.annotation.score_relations [SHEET] --predictions FILE    # a saved run, such as the LLM arm's

Only labelled rows count. Figures by sheet frame are unweighted; the pooled "weighted" row weights each row by the
size of the population stratum it was drawn from (labels/relations_dev_pools.json), and covers the passages the frames can
draw, which leave out the remainder outside Items 1, 1A, 7 and 8. A prediction matches a label when the roles agree and the names agree after normalising case,
punctuation and legal suffixes, one name being the other or its first words ("SK" matches "SK hynix Inc."). Unnamed
labels have no name to match, so they count toward neither precision nor recall. Subsidiary-list rows are scored as the
error of the counted entities."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable

from ..core import refs
from ..documents import blocks
from ..extract import rules
from ..extract.subsidiaries import subsidiaries
from .check_relations import DEFAULT_SHEET, ROOT, parse, pinned_slots, read_sheet
from .measure_semis import subsidiary_rows
from .relations_sheet import ROW_SEPARATOR, TABLES_FRAME, rules_sha256

LEGAL = {"inc", "ltd", "llc", "corp", "corporation", "co", "company", "limited", "plc", "ag", "gmbh", "sa", "nv", "the"}
Predictor = Callable[[dict[str, str]], Iterable[Any]]


def words(name: str) -> tuple[str, ...]:
    return tuple(w for w in re.sub(r"[^a-z0-9& ]", " ", name.lower()).split() if w not in LEGAL)


def _singular(name: str) -> tuple[str, ...]:
    return tuple(w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words(name))


def same_firm(a: str, b: str) -> bool:
    """One name is the other, or its first words, ignoring a trailing plural "s": a filing that writes both "Applied
    Material" and "Applied Materials" means one firm."""
    x, y = _singular(a), _singular(b)
    if not x or not y:
        return False
    short, long = sorted((x, y), key=len)
    return long[:len(short)] == short


def predictions_json(rules_hash: str, saved: dict[str, list[dict[str, str]]]) -> str:
    """One row per line, so a saved run reads and diffs row by row."""
    rows = ",\n".join(f"  {json.dumps(row_id)}: {json.dumps(found, ensure_ascii=False)}" for row_id, found in saved.items())
    return f'{{\n "rules_sha256": {json.dumps(rules_hash)},\n "predictions": {{\n{rows}\n }}\n}}\n'


_FISCAL_YEARS: dict[str, int | None] = {}


def slot_fiscal_year(slot: str) -> int | None:
    """The fiscal year of a pinned filing, from its period of report; None for a slot no manifest pins (a test's "x_2024")."""
    if not _FISCAL_YEARS:
        _FISCAL_YEARS.update({name: rules.fiscal_year_of(entry.get("report_date")) for name, entry in pinned_slots(ROOT).items()})
        _FISCAL_YEARS.setdefault("", None)
    return _FISCAL_YEARS.get(slot)


def rules_predictor(row: dict[str, str]) -> list[rules.Candidate]:
    if row["frame"] == TABLES_FRAME:
        intro, *table = row["text"].split(ROW_SEPARATOR)
        return rules.extract_table(table, intro, row["issuer"])
    return rules.extract(row["text"], row["issuer"], slot_fiscal_year(row.get("slot", "")))


def saved_predictor(path: Path) -> Predictor:
    """Predictions saved as {row_id: [{counterparty, role, status, exposure, quote}, ...]}, alone or under "predictions"."""
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved = saved.get("predictions", saved)
    return lambda row: [rules.Candidate(**c) for c in saved.get(row["row_id"], [])]


def _ratio(hit: float, total: float) -> str:
    return f"{hit:.1f}/{total:.1f} ({hit / total:.0%})" if total else "n/a"


def exposure_key(text: str) -> str:
    """'25% revenue', '25 % of net revenue' and '25.0%' compare equal; the base defaults to revenue, as most passages give it."""
    match = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
    if not match:
        return text.strip().lower()
    return f"{float(match.group(1)):g}% {'receivables' if 'receiv' in text.lower() else 'revenue'}"


def stratum_weights(rows: list[dict[str, str]], pool_sizes: dict[str, int]) -> dict[str, float]:
    """Row id to the number of population passages it stands for: its stratum's pool size over the labelled rows in it."""
    from .relations_sheet import stratum
    strata = {r["row_id"]: stratum(r) for r in rows if r["frame"] != "ex21" and parse(r.get("relationships", "")) is not None}
    sampled = Counter(strata.values())
    return {row_id: pool_sizes.get(name, 0) / sampled[name] if name else 0.0 for row_id, name in strata.items()}


def score(rows: list[dict[str, str]], predict: Predictor, weights: dict[str, float] | None = None) -> dict[str, Any]:
    """Counts by sheet frame and role, unweighted, and, given stratum weights, pooled estimates over the development
    population. Pooled figures without weights would let the small rule frames stand for the whole corpus."""
    counts: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for row in rows:
        gold = parse(row.get("relationships", ""))
        if gold is None or row["frame"] == "ex21":
            continue
        keys = [((row["frame"], role), 1.0) for role in ("customer", "supplier", "subsidiary", "parent", "competitor", "partner")]
        if weights is not None:
            keys += [(("weighted", role), weights.get(row["row_id"], 0.0)) for role in ("all",)]
        named = [g for g in gold if g.counterparty.lower() != "unnamed"]
        predicted = list(predict(row))
        matched: dict[int, Any] = {}
        for p in predicted:
            hit = next((i for i, g in enumerate(named) if i not in matched and g.role == p.role and same_firm(g.counterparty, p.counterparty)), None)
            if hit is not None:
                matched[hit] = p
            for (frame, role), weight in keys:
                if role not in ("all", p.role):
                    continue
                c = counts[(frame, role)]
                c["predicted"] += weight
                if hit is not None:
                    c["true_positive"] += weight
                    c["status_right"] += weight * (named[hit].status == p.status)
                    if named[hit].exposure:
                        c["exposure_labelled"] += weight
                        c["exposure_right"] += weight * (exposure_key(named[hit].exposure) == exposure_key(p.exposure))
        for i, g in enumerate(named):
            for (frame, role), weight in keys:
                if role in ("all", g.role):
                    counts[(frame, role)]["gold"] += weight
                    counts[(frame, role)]["found"] += weight * (i in matched)
    return {f"{frame}/{role}": {"precision": _ratio(c["true_positive"], c["predicted"]), "recall": _ratio(c["found"], c["gold"]),
                                "status": _ratio(c["status_right"], c["true_positive"]),
                                "exposure": _ratio(c["exposure_right"], c["exposure_labelled"])}
            for (frame, role), c in sorted(counts.items()) if c["predicted"] or c["gold"]}


SUPPLY_ROLES = ("customer", "supplier")


def supply_scores(rows: list[dict[str, str]], predict: Predictor,
                  weights: dict[str, float] | None = None) -> dict[str, dict[str, float | None]]:
    """Named customers and suppliers, the links every arm targets, as numbers: under "unweighted" and, given stratum weights,
    "weighted", the counts and the ratios precision, recall, status, exposure and all_roles_recall (None over an empty
    denominator). Matching is score()'s: same role and firm, each label matched at most once, so a second prediction of a
    matched firm is a false positive. Status and exposure are judged on matched links; all_roles_recall also counts the
    partners, competitors, parents and subsidiaries the labels name in prose."""
    scales = {"unweighted": None, **({"weighted": weights} if weights is not None else {})}
    counts = {name: dict.fromkeys(("predicted", "true_positive", "status_right", "exposure_labelled", "exposure_right", "gold",
                                   "found", "all_gold", "all_found"), 0.0) for name in scales}
    for row in rows:
        gold = parse(row.get("relationships", ""))
        if gold is None or row["frame"] == "ex21":
            continue
        named = [g for g in gold if g.counterparty.lower() != "unnamed"]
        pairs: list[tuple[Any, int | None]] = []
        matched: set[int] = set()
        for p in predict(row):
            hit = next((i for i, g in enumerate(named) if i not in matched and g.role == p.role and same_firm(g.counterparty, p.counterparty)), None)
            if hit is not None:
                matched.add(hit)
            pairs.append((p, hit))
        for name, scale in scales.items():
            weight, c = 1.0 if scale is None else scale.get(row["row_id"], 0.0), counts[name]
            for p, hit in pairs:
                if p.role not in SUPPLY_ROLES:
                    continue
                c["predicted"] += weight
                if hit is not None:
                    c["true_positive"] += weight
                    c["status_right"] += weight * (named[hit].status == p.status)
                    if named[hit].exposure:
                        c["exposure_labelled"] += weight
                        c["exposure_right"] += weight * (exposure_key(named[hit].exposure) == exposure_key(p.exposure))
            for i, g in enumerate(named):
                c["all_gold"] += weight
                c["all_found"] += weight * (i in matched)
                if g.role in SUPPLY_ROLES:
                    c["gold"] += weight
                    c["found"] += weight * (i in matched)

    def ratio(hit: float, total: float) -> float | None:
        return hit / total if total else None
    return {name: {**c, "precision": ratio(c["true_positive"], c["predicted"]), "recall": ratio(c["found"], c["gold"]),
                   "status": ratio(c["status_right"], c["true_positive"]), "exposure": ratio(c["exposure_right"], c["exposure_labelled"]),
                   "all_roles_recall": ratio(c["all_found"], c["all_gold"])}
            for name, c in counts.items()}


def subsidiary_errors(rows: list[dict[str, str]], root: Path = ROOT) -> list[dict[str, Any]]:
    """The rule count of each labelled subsidiary list against the labelled count."""
    manifest = pinned_slots(root)
    out = []
    for row in rows:
        gold = parse(row.get("relationships", ""))
        if row["frame"] != "ex21" or not gold:
            continue
        entry = manifest[row["slot"]]
        exhibit = next(d for d in entry["documents"] if d["name"] == row["document"])
        raw = (root / exhibit["path"]).read_bytes()
        document = blocks.extract(refs.Document.of(exhibit["url"], exhibit["name"], raw, refs.FilingId(entry["cik"], entry["accession"])),
                                  role="exhibit")
        counted, labelled = subsidiary_rows(raw, document)["entities_estimate"], int(gold[0].quote)
        listed = len(subsidiaries(raw, document, entry["company"]))
        out.append({"row_id": row["row_id"], "slot": row["slot"], "labelled": labelled, "counted": counted, "listed": listed,
                    "relative_error": round(abs(counted - labelled) / labelled, 3) if labelled else None,
                    "listed_error": round(abs(listed - labelled) / labelled, 3) if labelled else None})
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sheet", type=Path, nargs="?", default=DEFAULT_SHEET)
    parser.add_argument("--predictions", type=Path, help="saved predictions to score instead of the rules arm")
    parser.add_argument("--save", type=Path, help="save the rules arm's predictions on the sheet, to score this version later")
    args = parser.parse_args(argv)
    rows = read_sheet(args.sheet)
    if args.save:
        # A saved run is a record of one rules version, scored later against labels that did not exist when it was made.
        if args.save.exists():
            print(f"{args.save} exists; saved predictions are written once, so choose another name or move it away")
            return 1
        saved = {r["row_id"]: [vars(c) for c in rules_predictor(r)] for r in rows if r["frame"] != "ex21"}
        args.save.write_text(predictions_json(rules_sha256(), saved), encoding="utf-8")
        print(f"Saved {sum(map(len, saved.values()))} predictions on {len(saved)} rows to {args.save}")
        return 0
    labelled = sum(1 for r in rows if parse(r.get("relationships", "")) is not None)
    if not labelled:
        print(f"None of the {len(rows)} rows is labelled yet.")
        return 1
    predict = saved_predictor(args.predictions) if args.predictions else rules_predictor
    weights = None
    pools_path = args.sheet.with_name(args.sheet.stem + "_pools.json")
    if pools_path.exists():
        pools = json.loads(pools_path.read_text(encoding="utf-8"))
        weights = stratum_weights(rows, pools["pool_sizes"])
        if pools["rules_sha256"] != rules_sha256():
            print("Note: extract/rules.py changed since the pools were counted, so the weighted figures are approximate.")
    frozen = args.sheet.with_name(f"predictions_rules_{args.sheet.stem.removeprefix('relations_')}.json")
    if not args.predictions and frozen.exists() and json.loads(frozen.read_text(encoding="utf-8")).get("rules_sha256") != rules_sha256():
        print(f"Note: extract/rules.py changed since the rules were frozen on this sheet, so this rules score is not unbiased; "
              f"score --predictions {frozen} for the one that is.")
    print(f"{labelled} of {len(rows)} rows labelled.\n")
    for key, values in score(rows, predict, weights).items():
        print(f"{key:24} precision {values['precision']:22} recall {values['recall']:22} status {values['status']:20} "
              f"exposure {values['exposure']}")
    for error in subsidiary_errors(rows):
        print(f"ex21 {error['slot']:24} labelled {error['labelled']:4} line count {error['counted']:4} ({error['relative_error']}) "
              f"subsidiaries read {error['listed']:4} ({error['listed_error']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
