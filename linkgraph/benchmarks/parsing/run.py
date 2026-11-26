"""Run one U1 candidate over the development corpus (design section 11). Holdout documents are refused.

    python3 -m linkgraph.benchmarks.parsing.run --candidate stdlib --out results/stdlib.json

Each candidate runs in its own process so that peak memory is its own and imports cannot interact. Nothing here reaches
the network, and output names filings and metrics only."""

from __future__ import annotations

import argparse
import json
import platform
import resource
import signal
import sys
import time
from pathlib import Path
from typing import Any

from ...documents.blocks.rules import Block, blocks_from_tree, digest
from .score import score_document, summarise
from .trees import BUILDERS, decode

CORPUS = Path(__file__).resolve().parents[2] / "annotation"
# Splits with a measurement of their own (the repeated-lines benchmark). Loops over "every filing" skip them, so no recorded
# whole-corpus result changed when they were fetched, and a holdout among them is read by its own runner only.
HELD_OUT = frozenset({"holdout_v4"})
DOCUMENT_TIMEOUT_SECONDS = 300


class HoldoutRefused(Exception):
    pass


def development_documents(root: Path = CORPUS) -> list[dict[str, Any]]:
    """Scored documents, from truth files joined to the manifest. Any truth file naming a holdout filing stops the run."""
    slots = json.loads((root / "manifest.json").read_text(encoding="utf-8"))["slots"]
    out = []
    for path in sorted((root / "truth").glob("*.json")):
        truth = json.loads(path.read_text(encoding="utf-8"))
        entries = [e for e in slots.values() if e.get("accession") == truth["accession"]]
        if not entries or any(e["split"] != "development" for e in entries):
            raise HoldoutRefused(f"{path.name} does not name a development filing")
        pinned = {d["name"]: d for e in entries for d in e["documents"]}
        for name in truth["documents"]:
            if "development" not in Path(pinned[name]["path"]).parts:
                raise HoldoutRefused(f"{pinned[name]['path']} is outside the development directory")
            out.append({
                "key": f"{truth['slot']}/{name}",
                "path": root / pinned[name]["path"],
                "pinned": pinned[name],
                "cik": entries[0].get("cik", ""),
                "accession": truth["accession"],
                "anchors": [a for a in truth["anchors"] if a["document"] == name],
                "boundaries": [b for b in truth["section_boundaries"] if b["document"] == name],
            })
    return out


def _edgartools_blocks(raw: bytes) -> list[Block]:
    """Edgartools as shipped: its own parser and classification, flattened in document order. It reports no positions."""
    from edgar.documents import NodeType, parse_html
    text, _ = decode(raw)
    document = parse_html(text)
    kinds = {NodeType.HEADING: "heading", NodeType.PARAGRAPH: "paragraph", NodeType.LIST_ITEM: "list_item"}
    blocks: list[Block] = []

    def text_of(node) -> str:
        return " ".join((node.text() or "").split())

    def visit(node) -> None:
        kind = kinds.get(node.type)
        # Edgartools nests its heading nodes inside paragraph nodes.
        if node.type == NodeType.PARAGRAPH and any(c.type == NodeType.HEADING for c in node.children):
            kind = "heading"
        if kind is not None:
            value = text_of(node)
            if value:
                blocks.append(Block(kind, value))
        elif node.type == NodeType.TABLE:
            blocks.append(Block("table", "", table_text=text_of(node)))
        elif node.type == NodeType.TEXT:
            value = text_of(node)
            if value:
                blocks.append(Block("text", value))
        else:
            for child in node.children:
                visit(child)

    visit(document.root)
    return blocks


def blocks_for(candidate: str, raw: bytes) -> list[Block]:
    if candidate == "edgartools":
        return _edgartools_blocks(raw)
    return blocks_from_tree(BUILDERS[candidate](raw))


def _alarm(signum: int, frame: Any) -> None:
    raise TimeoutError(f"document exceeded {DOCUMENT_TIMEOUT_SECONDS} s")


def run(candidate: str) -> dict[str, Any]:
    signal.signal(signal.SIGALRM, _alarm)
    documents: dict[str, dict] = {}
    digests: dict[str, str] = {}
    timing: dict[str, float] = {}
    errors: dict[str, str] = {}
    for document in development_documents():
        raw = document["path"].read_bytes()
        started = time.perf_counter()
        signal.alarm(DOCUMENT_TIMEOUT_SECONDS)
        try:
            blocks = blocks_for(candidate, raw)
        except Exception as exc:        # a candidate failing on a filing is a benchmark result, not a crash
            errors[document["key"]] = f"{type(exc).__name__}: {str(exc)[:300]}"
            blocks = []
        finally:
            signal.alarm(0)
        timing[document["key"]] = round(time.perf_counter() - started, 3)
        digests[document["key"]] = digest(blocks)
        documents[document["key"]] = score_document(blocks, raw, document["anchors"], document["boundaries"])
        print(f"{candidate:11} {document['key']:44} {timing[document['key']]:7.2f}s "
              f"{documents[document['key']]['counts']['blocks']:6} blocks", flush=True)
    return {
        "candidate": candidate,
        "python": platform.python_version(),
        "summary": summarise(documents),
        "seconds_total": round(sum(timing.values()), 2),
        "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024 if sys.platform == "darwin"
                                                                                  else 1024)),
        "errors": errors,
        "seconds": timing,
        "digests": digests,
        "documents": documents,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--candidate", required=True, choices=[*BUILDERS, "edgartools"])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    result = run(args.candidate)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(result["summary"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
