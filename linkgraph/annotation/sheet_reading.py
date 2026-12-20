"""Score the retired rules on a sheet as a later parser read its rows, from the files saved before the sheet was labelled.

    python -m linkgraph.annotation.sheet_reading SHEET [--out DIR]      # once rows are labelled

Two files lie beside the sheet, or in --out. relations_<name>_reading_<index>.json says for each row whether the later parser
read the same text, and predictions_rules_<name>_<index>.json holds what the rules predicted from it. A label describes the
text the owner read, which is the older parser's, so the score is given on every row and on the rows read the same: whether
a changed row's label still holds for its new text is for the owner to say."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..extract.candidate import Candidate
from ..parsing.model import INDEX
from . import score_relations
from .check_relations import parse, read_sheet

SAME = "same"


def reading_paths(sheet: Path, out: Path | None = None) -> tuple[Path, Path]:
    """The reading file and the predictions file of a sheet for the current index, beside it or in `out`."""
    name, directory = sheet.stem.removeprefix("relations_"), out or sheet.parent
    return directory / f"relations_{name}_reading_{INDEX}.json", directory / f"predictions_rules_{name}_{INDEX}.json"


def scores(rows: Sequence[dict[str, str]], record: Mapping[str, Any], saved: Mapping[str, list], frozen: Mapping[str, list] | None,
           pool_sizes: Mapping[str, int] | None = None) -> dict[str, dict[str, Any]]:
    """score_relations' scores of the rules as the current parser reads the rows, on every row and on the rows read the
    same, and of the frozen predictions on those same rows for comparison."""
    reading = record["rows"]
    same = [row for row in rows if reading[row["row_id"]]["text"] == SAME]

    def of(some: list[dict[str, str]], predicted: Mapping[str, list]) -> dict[str, Any]:
        weights = score_relations.stratum_weights(some, dict(pool_sizes)) if pool_sizes else None
        return score_relations.score(some, lambda row: [Candidate(**c) for c in predicted.get(row["row_id"], [])], weights)

    out = {f"{record['index']}, every row ({len(rows)})": of(list(rows), saved),
           f"{record['index']}, rows read the same ({len(same)})": of(same, saved)}
    if frozen is not None:
        out[f"frozen, every row ({len(rows)})"] = of(list(rows), frozen)
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sheet", type=Path)
    parser.add_argument("--out", type=Path, help="where the two files are; default: beside the sheet")
    args = parser.parse_args(argv)
    sheet = args.sheet
    reading_path, predictions_path = reading_paths(sheet, args.out)
    if not (reading_path.exists() and predictions_path.exists()):
        print(f"Refused: {reading_path} and {predictions_path} are not both there.")
        return 1
    rows = read_sheet(sheet)
    labelled = [row for row in rows if parse(row.get("relationships", "")) is not None]
    if not labelled:
        print(f"None of the {len(rows)} rows is labelled yet.")
        return 1
    record = json.loads(reading_path.read_text(encoding="utf-8"))
    saved = json.loads(predictions_path.read_text(encoding="utf-8"))
    frozen_path = sheet.with_name(f"predictions_rules_{sheet.stem.removeprefix('relations_')}.json")
    frozen = json.loads(frozen_path.read_text(encoding="utf-8"))["predictions"] if frozen_path.exists() else None
    pools_path = sheet.with_name(sheet.stem + "_pools.json")
    pools = json.loads(pools_path.read_text(encoding="utf-8"))["pool_sizes"] if pools_path.exists() else None
    changed = Counter(record["rows"][row["row_id"]]["text"] for row in labelled)
    print(f"{len(labelled)} of {len(rows)} rows labelled; of them read {dict(sorted(changed.items()))} by {record['index']}.")
    for name, found in scores(labelled, record, saved["predictions"], frozen, pools).items():
        print(f"\n{name}")
        for key, values in found.items():
            print(f"  {key:24} precision {values['precision']:22} recall {values['recall']:22} status {values['status']:20} "
                  f"exposure {values['exposure']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
