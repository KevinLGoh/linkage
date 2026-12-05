"""Score every extraction arm side by side on each labelled sheet, one Markdown table per sheet.

    python3 -m linkgraph.annotation.compare_arms [--out report.md]

The sheets are the development sheet, both holdouts, the Gate 1 sheets eval_sheets draws (relations_eval,
relations_recall) and each corpus sheet relations_sheet --draw-corpus draws, each reported once its file is in labels/. The arms are the live rules, the saved rules predictions (on
the development sheet, and the frozen ones on each sheet drawn after the rules were frozen), and every predictions file under
labels/runs/<sheet stem>/: model runs (llm_*, hybrid_*) and semantic-check outputs (*.verified.json), each named with the
code tag it ran under (extract/arm_tags.py), so runs under older code are kept and marked. The headline figures
are score_relations.supply_scores: named customers and suppliers only. A file that cannot be read gets a row saying why,
since other runs may be writing their files while this one reads them."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..extract import arm_tags, rules
from .check_relations import ROOT, parse, read_sheet
from .relations_sheet import rules_sha256
from .score_relations import Predictor, rules_predictor, stratum_weights, subsidiary_errors, supply_scores

LABELS = ROOT / "labels"
# The Gate 1 sheets eval_sheets draws (relations_<name>.csv, default names "eval" and "recall"), each frozen as the fresh
# holdout was. Like every sheet here, one is reported only once its file is in labels/.
EVAL_SHEETS = ("relations_eval", "relations_recall")
SHEETS = ("relations_dev", "relations_holdout", "relations_fresh", *EVAL_SHEETS)
HOLDOUT = "relations_holdout"
RECALL = "relations_recall"
SAVED_RULES = {"relations_dev": (("rules, frozen", "predictions_rules_frozen.json"), ("rules, baseline", "predictions_rules_baseline.json"),
                                 ("rules, with tables", "predictions_rules_tables.json")),
               "relations_fresh": (("rules, frozen", "predictions_rules_fresh.json"),),
               **{stem: (("rules, frozen", f"predictions_rules_{stem.removeprefix('relations_')}.json"),) for stem in EVAL_SHEETS}}
# The rules' predictions on a sheet drawn after the rules were frozen, saved before any of it was labelled. However often the
# sheet is scored, and however the rules change afterwards, these stay the one unbiased rules score on it.
FROZEN = {"relations_fresh": "predictions_rules_fresh.json",
          **{stem: f"predictions_rules_{stem.removeprefix('relations_')}.json" for stem in EVAL_SHEETS}}
# The model arms' code tags (extract/arm_tags.py) recorded on such a sheet before any of it was labelled: runs under these
# tags are its unbiased model scores, and runs under later code are kept beside them, marked.
FROZEN_TAGS = {stem: f"{stem}_arm_tags.json" for stem in ("relations_fresh", *EVAL_SHEETS)}
# Arms run on such a sheet only after other arms had been scored on it, chosen because of those scores: their scores
# there are provisional, whatever their code tags, until a new draw confirms them.
POST_HOC = {stem: f"{stem}_post_hoc.json" for stem in ("relations_fresh", *EVAL_SHEETS)}
FIELDS = ("counterparty", "role", "status", "exposure", "quote")
COLUMNS = ("Arm", "Rows", "Precision", "Recall", "Precision, weighted", "Recall, weighted", "Status", "Exposure", "All roles recall",
           "All roles, weighted")


@dataclass
class Arm:
    name: str
    predict: Predictor | None
    covered: set[str] | None = None       # row ids a saved file answers; None for an arm that reads every row
    error: str = ""

    @property
    def is_rules(self) -> bool:
        return self.name.startswith("rules")


def load_predictions(path: Path) -> tuple[Predictor, set[str]]:
    """A saved run, bare or under "predictions", keeping only the five label fields so extra keys do no harm.
    Raises ValueError for a file that is not such a run."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"unreadable: {error}") from None
    if isinstance(saved, dict) and isinstance(saved.get("predictions"), dict):
        saved = saved["predictions"]
    if not isinstance(saved, dict) or not all(isinstance(found, list) for found in saved.values()):
        raise ValueError("not a {row_id: [prediction, ...]} mapping")
    found = {row_id: [rules.Candidate(**{f: str(c.get(f) or "") for f in FIELDS}) for c in items if isinstance(c, dict)]
             for row_id, items in saved.items()}
    return (lambda row: found.get(row["row_id"], [])), set(found)


def arms(labels: Path, stem: str) -> list[Arm]:
    out = [Arm("rules, live", rules_predictor)]
    named = [(name, labels / file) for name, file in SAVED_RULES.get(stem, ())]
    runs = labels / "runs" / stem
    named += [(path.name.removesuffix(".json"), path) for path in sorted(runs.glob("*.json"))] if runs.is_dir() else []
    for name, path in named:
        if not path.exists():
            continue
        try:
            out.append(Arm(name, *load_predictions(path)))
        except ValueError as error:
            out.append(Arm(name, None, error=str(error)))
    return out


def _share(hit: float, total: float, counts: bool) -> str:
    if not total:
        return "n/a"
    return f"{hit / total:.0%} ({hit:g}/{total:g})" if counts else f"{hit / total:.0%}"


def arm_cells(arm: Arm, rows: list[dict[str, str]], weights: dict[str, float] | None) -> list[str]:
    passages = [r["row_id"] for r in rows if r["frame"] != "ex21" and parse(r.get("relationships", "")) is not None]
    if arm.predict is None:
        return [arm.name, arm.error] + [""] * (len(COLUMNS) - 2)
    covered = len(passages) if arm.covered is None else len(arm.covered & set(passages))
    scores = supply_scores(rows, arm.predict, weights)
    u, w = scores["unweighted"], scores.get("weighted")

    def weighted(hit: str, total: str) -> str:
        return _share(w[hit], w[total], counts=False) if w else "n/a"
    return [arm.name, f"{covered}/{len(passages)}",
            _share(u["true_positive"], u["predicted"], True), _share(u["found"], u["gold"], True),
            weighted("true_positive", "predicted"), weighted("found", "gold"),
            _share(u["status_right"], u["true_positive"], True), _share(u["exposure_right"], u["exposure_labelled"], True),
            _share(u["all_found"], u["all_gold"], True), weighted("all_found", "all_gold")]


def ex21_summary(errors: list[dict[str, Any]]) -> str:
    if not errors:
        return "EX-21: no labelled subsidiary lists."

    def spread(key: str, field: str) -> str:
        known = [e[key] for e in errors if e[key] is not None]
        exact = sum(e[field] == e["labelled"] for e in errors)
        return f"within {max(known):.0%}, exact on {exact}" if known else "n/a"
    return (f"EX-21, {len(errors)} labelled list(s): line count {spread('relative_error', 'counted')}; "
            f"subsidiaries read {spread('listed_error', 'listed')}.")


def sheet_report(labels: Path, stem: str, root: Path = ROOT) -> str:
    sheet = labels / f"{stem}.csv"
    if not sheet.exists():
        return f"## {stem}\n\nNo sheet at {sheet}.\n"
    rows = read_sheet(sheet)
    labelled = [r for r in rows if parse(r.get("relationships", "")) is not None]
    if not labelled:
        return f"## {stem}\n\nNone of the {len(rows)} rows is labelled yet.\n"
    lines = [f"## {stem}", "", f"{len(labelled)} of {len(rows)} rows labelled."]
    weights = None
    pools_path = labels / f"{stem}_pools.json"
    if pools_path.exists():
        pools = json.loads(pools_path.read_text(encoding="utf-8"))
        weights = stratum_weights(rows, pools["pool_sizes"])
    else:
        lines.append(f"No {pools_path.name}, so there are no weighted figures.")
    sheet_arms = arms(labels, stem)
    if stem == RECALL:
        lines.append("This sheet lists whole documents, scored here row by row; score_recall gives its recall filing by filing "
                     "against the corpus pass's links.")
    if stem == HOLDOUT:
        lines.append("The rules have been scored on this sheet once already, so a rules row here is no longer unbiased; model arms "
                     "have never seen it and still are (hybrid runs embed the rules, so only while the rules are unchanged since).")
    changed = False
    if stem in FROZEN:
        frozen = labels / FROZEN[stem]
        if not frozen.exists():
            lines.append(f"No {frozen.name}: the rules were not frozen on this sheet, so no rules row is known to be unbiased.")
        else:
            changed = json.loads(frozen.read_text(encoding="utf-8")).get("rules_sha256") != rules_sha256()
            lines.append("extract/rules.py changed since the rules were frozen on this sheet: only \"rules, frozen\" is an unbiased "
                         "rules score here, and hybrid runs embed the live rules." if changed else
                         "The live rules are the ones frozen on this sheet, so both rules rows are its unbiased score.")
    reference, mark = set(arm_tags.current().values()), " (older code)"
    if stem in FROZEN_TAGS:
        recorded = labels / FROZEN_TAGS[stem]
        if recorded.exists():
            reference = set(json.loads(recorded.read_text(encoding="utf-8"))["tags"].values())
            mark = " (code changed since the freeze)"
            lines.append("A model run marked \"code changed since the freeze\" ran under code changed after this sheet was frozen; "
                         "the unmarked runs are its unbiased model scores.")
        else:
            lines.append(f"No {recorded.name}: no model run is known to be unbiased on this sheet.")
    post_hoc: set[str] = set()
    if stem in POST_HOC and (labels / POST_HOC[stem]).exists():
        post_hoc = set(json.loads((labels / POST_HOC[stem]).read_text(encoding="utf-8"))["arms"])
        lines.append("A run marked \"chosen after scoring\" was picked after other arms had been scored on this sheet, so its "
                     "score is provisional until a new draw confirms it.")
    lines += ["", "| " + " | ".join(COLUMNS) + " |", "|" + "---|" * len(COLUMNS)]
    for arm in sheet_arms:
        cells = arm_cells(arm, rows, weights)
        if stem == HOLDOUT and arm.is_rules:
            cells[0] += " (scored before)"
        if changed and arm.name == "rules, live":
            cells[0] += " (changed since the freeze)"
        if not arm_tags.tags_in(arm.name) <= reference:
            cells[0] += mark
        if arm.name in post_hoc:
            cells[0] += " (chosen after scoring)"
        lines.append("| " + " | ".join(cells) + " |")
    lines.append("")
    if any(r["frame"] == "ex21" for r in labelled):
        lines.append(ex21_summary(subsidiary_errors(rows, root)))
    else:
        lines.append(ex21_summary([]))
    return "\n".join(lines) + "\n"


def corpus_sheets(labels: Path = LABELS) -> tuple[str, ...]:
    return tuple(sorted(path.stem for path in labels.glob("relations_corpus_*.csv")))


def report(labels: Path = LABELS, root: Path = ROOT, stems: tuple[str, ...] | None = None) -> str:
    head = ["# Extraction arms", "",
            f"Live rules: extract/rules.py sha256 {rules_sha256()[:12]}. Precision and recall cover named customers and suppliers; "
            "status and exposure are judged on matched links; all roles recall adds partners, competitors, parents and subsidiaries "
            "named in prose, which only the model arms and the newest rules for rivals and partners target. Unweighted cells give counts; weighted ones weight each row by its stratum's "
            "pool. Rows is the labelled passage rows an arm answered.", ""]
    # The fresh holdout appears once it has been drawn.
    stems = (*SHEETS, *corpus_sheets(labels)) if stems is None else stems
    present = [stem for stem in stems if (labels / f"{stem}.csv").exists()]
    return "\n".join(head) + "\n" + "\n".join(sheet_report(labels, stem, root) for stem in present)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, help="also write the report to this Markdown file")
    args = parser.parse_args(argv)
    text = report()
    print(text, end="")
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
