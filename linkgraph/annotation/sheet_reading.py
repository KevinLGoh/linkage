"""How the current parser reads the rows of a sheet the old parser drew, written beside the sheet before it is labelled.

    python -m linkgraph.annotation.sheet_reading SHEET --older-map FILE [--jobs N] [--out DIR]      # writes the two files
    python -m linkgraph.annotation.sheet_reading SHEET --older-map FILE --counts-only [--sample 20] [--no-tables]
    python -m linkgraph.annotation.sheet_reading SHEET --score [--out DIR]                          # once rows are labelled

A sheet drawn before 28 November 2026 holds `narrative_v3` passage ids, and each row's text as the old parser cut it. The
rules predict from a row's text alone (score_relations), so a row the current parser reads with the same text already has
its frozen prediction. This finds the rows it reads otherwise, and freezes what the rules predict from them.

For each filing on the sheet, each row's id is taken to source_index_v1 through the older map (a passage_map_*.json
written before the old parser was removed), and from there to the current index by place. The current passage's text is
then compared with the row's. A table row is built again as eval_sheets.recall_rows builds one, which asks edgartools; an
Exhibit 21 row as relations_sheet.ex21_row does. The sheet and its freeze are read and never written.

It writes two new files, beside the sheet or in --out, and refuses to write over either:
- relations_<name>_reading_<index>.json: for each row its current passage id, how it was joined, whether its text is the
  same, and the current text of a row whose text changed; with the hashes of the sheet, the map and the rules. For a sheet
  of whole documents, one with a relations_<name>_documents.json, also `pipeline_links`: the links corpus_links draws from
  each filing now. There a link's `narrative_id` is the id of the sheet row its passage is on, or empty for a passage with
  no row, and `current_narrative_id` is the passage's own id, so score_recall --reading places each link on the sheet.
- predictions_rules_<name>_<index>.json: the rules' predictions on each row as it is read now, in the form
  `score_relations --predictions` takes. A row with no current passage has none.

A label describes the text the owner read, which is the old parser's. So a row whose text changed is listed and counted
apart, and --score gives the rules' score on every row and on the rows read the same: whether a changed row's label
still holds for its new text is for the owner to say. Drawing prints counts only, so nobody reads a passage before it is
labelled."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..benchmarks.parsing import passage_map
from ..benchmarks.parsing.link_report import _key
from ..benchmarks.parsing.workers import run
from ..parsing import build_index
from ..parsing.document import narrative
from ..parsing.model import INDEX, INDEX_V1
from ..parsing.passages import RULESET
from ..structured.edgartools import PINNED_VERSION
from . import corpus_links, eval_sheets, score_relations
from .check_relations import ROOT, parse, pinned_slots, read_sheet
from .relations_sheet import TABLES_FRAME, _flat, ex21_row, rules_sha256

EX21_FRAME = "ex21"
SAME, CHANGED, GONE, NOT_READ = "same", "changed", "no_current_text", "not_read"
LINK_IDS = ("narrative_id is the id of the sheet row the link's passage is on, or empty for a passage with no row; "
            "current_narrative_id is the passage's own id")


def reading_paths(sheet: Path, out: Path | None = None) -> tuple[Path, Path]:
    """The reading file and the predictions file of a sheet for the current index, beside it or in `out`."""
    name, directory = sheet.stem.removeprefix("relations_"), out or sheet.parent
    return directory / f"relations_{name}_reading_{INDEX}.json", directory / f"predictions_rules_{name}_{INDEX}.json"


def documents_path(sheet: Path) -> Path:
    return sheet.with_name(f"{sheet.stem}_documents.json")


def slot_reading(root: Path, entry: Mapping[str, Any], rows: Sequence[Mapping[str, str]], older: Mapping[str, Any],
                 with_tables: bool = True, with_links: bool = False) -> dict[str, Any]:
    """Each of one filing's rows as the current parser reads it, and with `with_links` the links it draws from the filing.
    `older` is the filing's entry in the older map."""
    primary = entry["documents"][0]
    raw = (root / primary["path"]).read_bytes()
    old_index, new_index = build_index(raw, primary["name"], index=INDEX_V1), build_index(raw, primary["name"])
    # A map made from other bytes joins nothing: every id of this filing is then left without a current passage.
    same_bytes = older.get("content_sha256") in (None, new_index.content_sha256)
    to_v1 = older.get("map", {}) if same_bytes else {}
    to_current = passage_map.join(old_index, new_index)["map"]
    text_now = {block.narrative_id: _flat(block.text) for block in narrative([new_index], form="10-K").blocks if block.kind != "table"}
    tables_now: dict[str, str] | None = None
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        old_id = row["narrative_id"]
        if not old_id:
            exhibit = ex21_row(root, dict(entry)) if row["frame"] == EX21_FRAME else None
            record, text = {"joined": "exhibit"}, exhibit["text"] if exhibit else None
        else:
            v1 = to_v1.get(old_id)
            current = to_current.get(v1) if v1 else None
            record = {"narrative_id": old_id, "current_id": current,
                      "joined": "no_older_id" if v1 is None else "no_current_passage" if current is None else "by_place"}
            if current is None:
                text = None
            elif row["frame"] != TABLES_FRAME:
                text = text_now.get(current)
            elif not with_tables:
                out[row["row_id"]] = {**record, "text": NOT_READ}
                continue
            else:
                if tables_now is None:
                    tables_now = {r["narrative_id"]: r["text"] for r in eval_sheets.recall_rows(root, entry)[0] if r["frame"] == TABLES_FRAME}
                text = tables_now.get(current)
        if text is None:
            out[row["row_id"]] = {**record, "text": GONE}
        elif text == row["text"]:
            out[row["row_id"]] = {**record, "text": SAME}
        else:
            out[row["row_id"]] = {**record, "text": CHANGED, "current_text": text}
    result = {"document": primary["name"], "content_sha256": new_index.content_sha256, "older_map_of_these_bytes": same_bytes, "rows": out}
    if with_links:
        on_row: dict[str, str] = {}
        for record in out.values():
            if record.get("current_id"):
                on_row.setdefault(record["current_id"], record["narrative_id"])
        result["links"] = [{**link, "narrative_id": on_row.get(link["narrative_id"], ""), "current_narrative_id": link["narrative_id"]}
                           for link in corpus_links.filing_links(root, dict(entry))["links"]]
    return result


@lru_cache(maxsize=None)
def _by_slot(sheet: str) -> dict[str, list[dict[str, str]]]:
    rows: dict[str, list[dict[str, str]]] = {}
    for row in read_sheet(Path(sheet)):
        rows.setdefault(row["slot"], []).append(row)
    return rows


@lru_cache(maxsize=None)
def _older(path: str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))["slots"]


@lru_cache(maxsize=None)
def _pinned(root: str) -> dict[str, dict]:
    return pinned_slots(Path(root))


def _slot_task(task: str) -> dict[str, Any]:
    sheet, root, older, slot, with_tables, with_links = json.loads(task)
    reading = slot_reading(Path(root), _pinned(root)[slot], _by_slot(sheet)[slot], _older(older).get(slot, {}), with_tables, with_links)
    return {"path": task, "outcome": "read", "slot": slot, **reading}


def predictions(rows: Sequence[Mapping[str, str]], reading: Mapping[str, Mapping[str, Any]]) -> dict[str, list[dict[str, str]]]:
    """The rules on each row as it is read now, as score_relations saves them: every row but the Exhibit 21 lists. A row
    with no current text gets none, since the current parser gives the rules nothing to read there."""
    saved: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        if row["frame"] == EX21_FRAME:
            continue
        now = reading[row["row_id"]]
        if now["text"] == GONE:
            saved[row["row_id"]] = []
        else:
            saved[row["row_id"]] = [vars(c) for c in score_relations.rules_predictor({**row, "text": now.get("current_text", row["text"])})]
    return saved


def summary(rows: Sequence[Mapping[str, str]], reading: Mapping[str, Mapping[str, Any]],
            now: Mapping[str, list] | None = None, frozen: Mapping[str, list] | None = None) -> dict[str, Any]:
    by_frame: dict[str, Counter[str]] = {}
    for row in rows:
        by_frame.setdefault(row["frame"], Counter())[reading[row["row_id"]]["text"]] += 1
    out: dict[str, Any] = {"rows": len(rows), "filings": len({row["slot"] for row in rows}),
                           "text": dict(sorted(Counter(reading[row["row_id"]]["text"] for row in rows).items())),
                           "joined": dict(sorted(Counter(reading[row["row_id"]]["joined"] for row in rows).items())),
                           "by_frame": {frame: dict(sorted(counts.items())) for frame, counts in sorted(by_frame.items())}}
    if now is not None and frozen is not None:
        differ = sorted(row_id for row_id in now if now[row_id] != frozen.get(row_id))
        out["predictions"] = {"rows": len(now), "links": sum(map(len, now.values())), "frozen_links": sum(map(len, frozen.values())),
                              "rows_predicted_otherwise_than_frozen": differ,
                              "of_them_with_the_same_text": [r for r in differ if reading[r]["text"] == SAME]}
    return out


def links_summary(now: Mapping[str, list[Mapping[str, Any]]], frozen: Mapping[str, list[Mapping[str, Any]]]) -> dict[str, Any]:
    """The links drawn now against the links frozen with the sheet, filing by filing, as link_report compares them."""
    by_source: dict[str, Counter[str]] = {}
    for slot in now:
        old, new = Counter(_key(link, True) for link in frozen.get(slot, [])), Counter(_key(link, True) for link in now[slot])
        for name, counted in (("same", old & new), ("frozen_only", old - new), ("now_only", new - old)):
            for key, n in counted.items():
                by_source.setdefault(key[0], Counter())[name] += n
    passages = [link for links in now.values() for link in links if link.get("current_narrative_id")]
    return {"links": sum(map(len, now.values())), "frozen_links": sum(len(frozen.get(slot, [])) for slot in now),
            "by_source": {source: dict(sorted(counts.items())) for source, counts in sorted(by_source.items())},
            "links_of_a_passage": len(passages), "of_them_on_a_sheet_row": sum(bool(link["narrative_id"]) for link in passages)}


def scores(rows: Sequence[dict[str, str]], record: Mapping[str, Any], saved: Mapping[str, list], frozen: Mapping[str, list] | None,
           pool_sizes: Mapping[str, int] | None = None) -> dict[str, dict[str, Any]]:
    """score_relations' scores of the rules as the current parser reads the rows, on every row and on the rows read the
    same, and of the frozen predictions on those same rows for comparison."""
    reading = record["rows"]
    same = [row for row in rows if reading[row["row_id"]]["text"] == SAME]

    def of(some: list[dict[str, str]], predicted: Mapping[str, list]) -> dict[str, Any]:
        weights = score_relations.stratum_weights(some, dict(pool_sizes)) if pool_sizes else None
        return score_relations.score(some, lambda row: [score_relations.rules.Candidate(**c) for c in predicted.get(row["row_id"], [])], weights)

    out = {f"{record['index']}, every row ({len(rows)})": of(list(rows), saved),
           f"{record['index']}, rows read the same ({len(same)})": of(same, saved)}
    if frozen is not None:
        out[f"frozen, every row ({len(rows)})"] = of(list(rows), frozen)
    return out


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _score(sheet: Path, out: Path | None) -> int:
    reading_path, predictions_path = reading_paths(sheet, out)
    if not (reading_path.exists() and predictions_path.exists()):
        print(f"Refused: {reading_path} and {predictions_path} are not both written; run without --score first.")
        return 1
    rows = read_sheet(sheet)
    labelled = [row for row in rows if parse(row.get("relationships", "")) is not None]
    if not labelled:
        print(f"None of the {len(rows)} rows is labelled yet.")
        return 1
    record = json.loads(reading_path.read_text(encoding="utf-8"))
    saved = json.loads(predictions_path.read_text(encoding="utf-8"))
    frozen_path = eval_sheets.relations_paths(sheet.parent, sheet.stem.removeprefix("relations_"))[2]
    frozen = json.loads(frozen_path.read_text(encoding="utf-8"))["predictions"] if frozen_path.exists() else None
    pools_path = sheet.with_name(sheet.stem + "_pools.json")
    pools = json.loads(pools_path.read_text(encoding="utf-8"))["pool_sizes"] if pools_path.exists() else None
    changed = Counter(record["rows"][row["row_id"]]["text"] for row in labelled)
    print(f"{len(labelled)} of {len(rows)} rows labelled; of them read {dict(sorted(changed.items()))} by {record['index']}.")
    if saved.get("rules_sha256") != rules_sha256():
        print("Note: extract/rules.py changed since these predictions were saved; they are the saved ones, not today's.")
    for name, found in scores(labelled, record, saved["predictions"], frozen, pools).items():
        print(f"\n{name}")
        for key, values in found.items():
            print(f"  {key:24} precision {values['precision']:22} recall {values['recall']:22} status {values['status']:20} "
                  f"exposure {values['exposure']}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sheet", type=Path)
    parser.add_argument("--older-map", type=Path, help="the map from the sheet's ids to source_index_v1's, by slot")
    parser.add_argument("--root", type=Path, default=ROOT, help="the annotation directory the manifests and filings are in")
    parser.add_argument("--out", type=Path, help="where the two files are written and read; default: beside the sheet")
    parser.add_argument("--score", action="store_true", help="score the saved predictions on the rows labelled since")
    parser.add_argument("--counts-only", action="store_true", help="print the counts and write nothing")
    parser.add_argument("--sample", type=int, default=0, help="with --counts-only: read only this many filings, spread evenly")
    parser.add_argument("--no-tables", action="store_false", dest="tables", help="with --counts-only: leave table rows unread, so edgartools is not asked")
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1), help="worker processes; the result is the same whatever the number")
    parser.add_argument("--seconds", type=float, default=600, help="the time one filing may take")
    args = parser.parse_args(argv)
    if args.score:
        return _score(args.sheet, args.out)
    if args.older_map is None:
        parser.error("--older-map is needed to read the sheet's rows")
    reading_path, predictions_path = reading_paths(args.sheet, args.out)
    if not args.counts_only:
        if args.sample or not args.tables:
            parser.error("--sample and --no-tables leave rows unread, so they need --counts-only")
        eval_sheets._refuse_existing([reading_path, predictions_path])
    rows = read_sheet(args.sheet)
    slots = sorted({row["slot"] for row in rows})
    if args.sample and len(slots) > args.sample:
        slots = [slots[int(i * len(slots) / args.sample)] for i in range(args.sample)]
        rows = [row for row in rows if row["slot"] in set(slots)]
    complete = args.tables and not args.sample
    whole_documents = documents_path(args.sheet).exists() and complete
    tasks = [json.dumps([str(args.sheet), str(args.root), str(args.older_map), slot, args.tables, whole_documents]) for slot in slots]
    results = run(tasks, max(1, args.jobs), _slot_task, args.seconds)
    failed = [{"slot": json.loads(r["path"])[3], "error": r.get("error", r["outcome"])} for r in results if r["outcome"] != "read"]
    if failed:
        print(json.dumps({"failed": failed}, indent=1))
        return 1
    reading = {row_id: record for r in results for row_id, record in r["rows"].items()}
    frozen_path = eval_sheets.relations_paths(args.sheet.parent, args.sheet.stem.removeprefix("relations_"))[2]
    frozen = json.loads(frozen_path.read_text(encoding="utf-8"))["predictions"] if frozen_path.exists() else None
    now = predictions(rows, reading) if complete else None
    counts = summary(rows, reading, now, frozen)
    links = {r["slot"]: r["links"] for r in results} if whole_documents else None
    if links is not None:
        counts["pipeline_links"] = links_summary(links, json.loads(documents_path(args.sheet).read_text(encoding="utf-8")).get("pipeline_links", {}))
    if args.counts_only:
        print(json.dumps(counts, indent=1))
        return 0
    record = {"sheet": args.sheet.name, "sheet_sha256": _sha256(args.sheet), "recorded": date.today().isoformat(),
              "rows_labelled_when_read": sum(parse(row.get("relationships", "")) is not None for row in rows),
              "index": INDEX, "passages": RULESET, "edgartools": PINNED_VERSION, "rules_sha256": rules_sha256(),
              "older_map": {"file": args.older_map.name, "sha256": _sha256(args.older_map)},
              "frozen_predictions": {"file": frozen_path.name, "sha256": _sha256(frozen_path)} if frozen is not None else None,
              "summary": counts,
              "documents": {r["slot"]: {key: r[key] for key in ("document", "content_sha256", "older_map_of_these_bytes")} for r in results},
              "rows": {row["row_id"]: reading[row["row_id"]] for row in rows},
              **({"pipeline_link_ids": LINK_IDS, "pipeline_links": links} if links is not None else {})}
    reading_path.parent.mkdir(parents=True, exist_ok=True)
    reading_path.write_text(eval_sheets._json(record), encoding="utf-8")
    predictions_path.write_text(score_relations.predictions_json(rules_sha256(), now), encoding="utf-8")
    print(json.dumps(counts, indent=1))
    print(f"wrote {reading_path} and {predictions_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
