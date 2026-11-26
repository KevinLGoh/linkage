"""Refetch saved sample index pages that hold no document table, bypassing the cache, and save the EX-99s they list.

    python -m tests.repair_samples

Reads every manifest.json under linkgraph/annotation/filings/samples/ and updates it in place. Needs SEC_USER_AGENT, in
the shell or in .env. Prints what it repaired."""

from __future__ import annotations

import json
import re
from pathlib import Path

from linkgraph.annotation.fetch_corpus import parse_index_page
from linkgraph.core.errors import LinkgraphError
from linkgraph.sources.sec import transport
from linkgraph.sources.sec.delivery import content_sha256
from linkgraph.sources.sec.filings import filing_base_url

SAMPLES = Path(__file__).resolve().parents[1] / "linkgraph" / "annotation" / "filings" / "samples"
_HTML = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.html?", re.IGNORECASE)


def repair(manifest_path: Path) -> list[str]:
    root = manifest_path.parent
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    done = []
    for key, filings in manifest.items():
        if not isinstance(filings, list):
            continue
        for filing in filings:
            index = filing.get("index")
            if not index or parse_index_page((root / index).read_bytes()):
                continue
            base = filing_base_url(filing["cik"], filing["accession"])
            try:
                raw = transport.http_get(f"{base}/{Path(index).name}", use_cache=False)
            except LinkgraphError as exc:
                done.append(f"{key} {filing['ticker']} {filing['accession']}: could not refetch the index page: {exc}")
                continue
            (root / index).write_bytes(raw)
            listed = parse_index_page(raw)
            saved = {d["name"] for d in filing["documents"]}
            added = 0
            if key.startswith("8-K"):
                for d in listed:
                    if d["type"].upper().startswith("EX-99") and _HTML.fullmatch(d["name"]) and d["name"] not in saved:
                        url = f"{base}/{d['name']}"
                        body = transport.http_get(url)
                        path = (root / index).parent / d["name"]
                        path.write_bytes(body)
                        filing["documents"].append({"name": d["name"], "type": d["type"], "url": url,
                                                    "path": path.relative_to(root).as_posix(),
                                                    "content_sha256": content_sha256(body)})
                        added += 1
            done.append(f"{key} {filing['ticker']} {filing['accession']}: index page now lists {len(listed)} documents, "
                        f"{added} exhibits added")
    manifest_path.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return done


def main() -> None:
    repaired = [line for path in sorted(SAMPLES.rglob("manifest.json")) for line in repair(path)]
    print("\n".join(repaired) if repaired else "every saved index page has a document table")


if __name__ == "__main__":
    main()
