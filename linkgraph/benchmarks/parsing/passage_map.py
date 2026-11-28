"""Map each narrative_v3 passage id of a corpus to the id of the same passage on the new index, while both parsers exist.

Stored links, the Gate 1 sheets and the stores name passages by `narrative_id`. After the old parser goes, this map is what
joins them to the new passages. A passage is read as the corpus scripts read it: from the filing's primary document alone.

Where the two parsers give the same blocks, a passage maps to the new passage made of the same blocks, in the same places.
Elsewhere it maps by its text: to the new passage with the same text, counted from the top where a text repeats, and
failing that to the one new passage that holds its text. A data table has no text, so it maps to the new table of the same
rows, columns and characters, counted from the top likewise. What maps in none of these ways is listed, never guessed.

    python -m linkgraph.benchmarks.parsing.passage_map --manifest linkgraph/annotation/semis_all_manifest.json --out map.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Mapping, Sequence

from ...core.refs import Document
from ...documents.blocks.extractor import extract
from ...documents.passages import RULESET as OLD_RULESET
from ...documents.passages.extractor import extract_narrative
from ...parsing.index import build_index
from ...parsing.passages import RULESET as NEW_RULESET, passages
from ...parsing.tree import _NOT_COUNTED
from .index_equality import run


def _squeezed(text: str) -> str:
    return _NOT_COUNTED.sub("", text)


def map_document(raw: bytes, name: str, form: str) -> dict[str, Any]:
    """The map for one primary document: old id to new id, how each was joined, and the old passages left unjoined."""
    old_document = extract(Document.of(f"https://www.sec.gov/Archives/local/{name}", name, raw), role="primary_html")
    old = extract_narrative([old_document], form=form).blocks
    index = build_index(raw, name)
    new = passages(index)
    joined: dict[str, str] = {}
    methods: Counter[str] = Counter()

    same_blocks = [(b.block_type, b.text) for b in old_document.blocks] == [(b.kind, b.text) for b in index.blocks]
    if same_blocks:
        old_order = {block.block_id: block.order for block in old_document.blocks}
        new_order = {block.block_id: block.order for block in index.blocks}
        by_blocks = {tuple(new_order[i] for i in passage.block_ids): passage.passage_id for passage in new}
        for passage in old:
            found = by_blocks.get(tuple(old_order[i] for i in passage.source_block_ids))
            if found is not None:
                joined[passage.narrative_id] = found
                methods["blocks"] += 1

    # By text, for a document whose blocks differ and for any passage the blocks did not join. A table has no text of
    # its own, so it is told by its shape and the count of its characters.
    old_tables = {block.block_id: block.table for block in old_document.blocks if block.table is not None}
    new_tables = {block.block_id: block.table for block in index.blocks if block.table is not None}

    def key(kind: str, text: str, table: Any) -> str:
        return f"table {table.rows}x{table.columns} {table.text_characters}" if kind == "table" else _squeezed(text)

    waiting: dict[str, list[str]] = defaultdict(list)
    for passage in new:
        waiting[key(passage.kind, passage.text, new_tables.get(passage.block_ids[0]))].append(passage.passage_id)
    taken = set(joined.values())
    unjoined: list[dict[str, str]] = []
    for passage in old:
        if passage.narrative_id in joined:
            continue
        this = key(passage.kind, passage.text, old_tables.get(passage.source_block_ids[0]))
        free = [candidate for candidate in waiting.get(this, ()) if candidate not in taken]
        if free:
            joined[passage.narrative_id] = free[0]
            taken.add(free[0])
            methods["table_shape" if passage.kind == "table" else "text"] += 1
            continue
        holding = [candidate.passage_id for candidate in new if passage.kind != "table" and this and this in _squeezed(candidate.text)]
        if len(holding) == 1:
            joined[passage.narrative_id] = holding[0]
            methods["held_in_one_passage"] += 1
        else:
            unjoined.append({"narrative_id": passage.narrative_id, "kind": passage.kind, "text": passage.text[:120]})
    return {"document": name, "content_sha256": index.content_sha256, "old_passages": len(old), "new_passages": len(new),
            "same_blocks": same_blocks, "methods": dict(sorted(methods.items())), "map": joined, "unjoined": unjoined}


def _map_task(task: str) -> dict[str, Any]:
    slot, path, name, form = json.loads(task)
    return {"path": task, "outcome": "mapped", "slot": slot, **map_document(Path(path).read_bytes(), name, form)}


def summary(results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    done = [r for r in results if r["outcome"] == "mapped"]
    methods: Counter[str] = Counter()
    for r in done:
        methods.update(r["methods"])
    return {"old_ruleset": OLD_RULESET, "new_ruleset": NEW_RULESET, "documents": len(results), "failed": len(results) - len(done),
            "documents_with_the_same_blocks": sum(r["same_blocks"] for r in done),
            "old_passages": sum(r["old_passages"] for r in done), "joined": dict(sorted(methods.items())),
            "unjoined": sum(len(r["unjoined"]) for r in done),
            "new_ids_named_twice": sum(len(r["map"]) - len(set(r["map"].values())) for r in done)}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Map the old passage ids of a corpus manifest's primary documents to the new ones.")
    parser.add_argument("--manifest", required=True, type=Path, help="a manifest of linkgraph/annotation, whose paths are relative to it")
    parser.add_argument("--out", required=True, type=Path, help="a new file; nothing is overwritten")
    parser.add_argument("--form", help="read every filing as this form, as the corpus scripts read every filing as a 10-K; default each slot's own")
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1), help="worker processes; the map is the same whatever the number")
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error(f"{args.out} exists; name a new file")
    tasks = []
    for name, slot in json.loads(args.manifest.read_text())["slots"].items():
        primary = next((d for d in slot.get("documents", ()) if d.get("type") == slot.get("form")), None)
        if primary is not None and (args.manifest.parent / primary["path"]).exists():
            tasks.append(json.dumps([name, str(args.manifest.parent / primary["path"]), primary["name"], args.form or slot["form"]]))
    results = run(tasks, max(1, args.jobs), _map_task)
    report = {"summary": summary(results),
              "failures": {json.loads(r["path"])[0]: r["error"] for r in results if r["outcome"] != "mapped"},
              "slots": {r["slot"]: {k: v for k, v in r.items() if k not in {"path", "outcome", "slot"}} for r in results if r["outcome"] == "mapped"}}
    args.out.write_text(json.dumps(report, indent=1))
    print(json.dumps(report["summary"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
