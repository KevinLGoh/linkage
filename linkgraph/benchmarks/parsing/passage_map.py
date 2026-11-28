"""Map passage ids of source_index_v1 to those of the current index, for the filings of a corpus manifest.

The two indexes read one text stream, so a passage is the same passage where its offsets are: a v1 passage maps to the
current passage with the same start and end, and failing that to the one current passage that holds all of it. A
passage with neither, as a line of SEC's envelope has, is listed. Given a map from older ids to v1's, as the files
`passage_map_*.json` hold from `narrative_v3`, the two are joined, so the result maps the older ids to the current ones.

It reads about 20 filings spread over the manifest unless told to read all.

    python -m linkgraph.benchmarks.parsing.passage_map --manifest linkgraph/annotation/semis_all_manifest.json \\
        --from-map passage_map_semis_all.json --sample 0 --out passage_map_semis_all_v2.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

from ...parsing.index import build_index
from ...parsing.model import INDEX, INDEX_V1
from ...parsing.passages import RULESET, group, passage_id
from .workers import run


def _passages(index: Any) -> list[tuple[str, int, int]]:
    pieces, _ = group(index.blocks)
    return [(passage_id(RULESET, [block.block_id for block in piece]), piece[0].start, piece[-1].end) for piece in pieces]


def map_document(raw: bytes, name: str) -> dict[str, Any]:
    """v1 passage id to current passage id for one document, how each was joined, and the v1 passages left unjoined."""
    return join(build_index(raw, name, index=INDEX_V1), build_index(raw, name))


def join(old_index: Any, new_index: Any) -> dict[str, Any]:
    """The same for two indexes of one document already built."""
    name = new_index.name
    old, new = _passages(old_index), _passages(new_index)
    at = {(start, end): identifier for identifier, start, end in new}
    joined: dict[str, str] = {}
    methods: Counter[str] = Counter()
    unjoined: list[str] = []
    for identifier, start, end in old:
        if (start, end) in at:
            joined[identifier] = at[(start, end)]
            methods["same_offsets"] += 1
            continue
        holding = [other for other, other_start, other_end in new if other_start <= start and end <= other_end]
        if len(holding) == 1:
            joined[identifier] = holding[0]
            methods["held_in_one_passage"] += 1
        else:
            unjoined.append(identifier)
    return {"document": name, "old_passages": len(old), "new_passages": len(new), "methods": dict(methods), "map": joined, "unjoined": unjoined}


def _map_task(task: str) -> dict[str, Any]:
    slot, path, name = json.loads(task)
    return {"path": task, "outcome": "mapped", "slot": slot, **map_document(Path(path).read_bytes(), name)}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Map the passage ids of source_index_v1 to the current ones for a manifest's primary documents.")
    parser.add_argument("--manifest", required=True, type=Path, help="a manifest of linkgraph/annotation, whose paths are relative to it")
    parser.add_argument("--from-map", type=Path, help="a map from older ids to v1's, by slot, to join on in front")
    parser.add_argument("--out", required=True, type=Path, help="a new file; nothing is overwritten")
    parser.add_argument("--sample", type=int, default=20, help="how many filings to read, spread evenly over the manifest; 0 for all (default: %(default)s)")
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1), help="worker processes; the map is the same whatever the number")
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error(f"{args.out} exists; name a new file")
    tasks = []
    for slot, entry in sorted(json.loads(args.manifest.read_text())["slots"].items()):
        primary = next((d for d in entry.get("documents", ()) if d.get("type") == entry.get("form")), None)
        if primary is not None and (args.manifest.parent / primary["path"]).exists():
            tasks.append(json.dumps([slot, str(args.manifest.parent / primary["path"]), primary["name"]]))
    if args.sample and len(tasks) > args.sample:
        tasks = [tasks[int(i * len(tasks) / args.sample)] for i in range(args.sample)]
    results = run(tasks, max(1, args.jobs), _map_task, 600)
    done = [r for r in results if r["outcome"] == "mapped"]
    before = json.loads(args.from_map.read_text())["slots"] if args.from_map else None
    slots: dict[str, Any] = {}
    older = Counter()
    for r in done:
        entry = {key: r[key] for key in ("document", "old_passages", "new_passages", "methods", "unjoined")}
        if before is None:
            entry["map"] = r["map"]
        else:
            # An older id goes to its v1 passage, and from there to the current one. One with no way through is listed.
            first = before.get(r["slot"], {}).get("map", {})
            entry["map"] = {old: r["map"][v1] for old, v1 in first.items() if v1 in r["map"]}
            entry["older_ids_with_no_current_passage"] = sorted(old for old, v1 in first.items() if v1 not in r["map"])
            older["mapped"] += len(entry["map"])
            older["with_no_current_passage"] += len(entry["older_ids_with_no_current_passage"])
        slots[r["slot"]] = entry
    methods: Counter[str] = Counter()
    for r in done:
        methods.update(r["methods"])
    summary = {"from_index": INDEX_V1, "to_index": INDEX, "ruleset": RULESET, "filings_read": len(results),
               "filings_in_manifest_sampled": bool(args.sample), "failed": len(results) - len(done),
               "v1_passages": sum(r["old_passages"] for r in done), "joined": dict(sorted(methods.items())),
               "unjoined": sum(len(r["unjoined"]) for r in done), **({"older_ids": dict(older)} if before is not None else {})}
    args.out.write_text(json.dumps({"summary": summary, "slots": slots}, indent=1))
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
