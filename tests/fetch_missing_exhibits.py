"""Save the exhibits that sample 8-Ks list but the samples do not hold, so every link lookup can be checked offline.

    python -m tests.fetch_missing_exhibits [--per-filing 12]

For every 8-K and 8-K/A record in every manifest.json under linkgraph/annotation/filings/samples/: each HTML or plain-text
exhibit its saved index page lists (or, if that page has no document table, its saved header page lists), up to
--per-filing per filing, that is not saved yet. XBRL data files (EX-100, EX-101) are skipped. Updates each manifest in
place. Needs SEC_USER_AGENT, in the shell or in .env. Prints counts only."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from linkgraph.annotation.fetch_corpus import parse_index_page
from linkgraph.core.errors import LinkgraphError
from linkgraph.sources.sec.documents import header_page_names
from linkgraph.sources.sec import transport
from linkgraph.sources.sec.delivery import content_sha256
from linkgraph.sources.sec.filings import filing_base_url

SAMPLES = Path(__file__).resolve().parents[1] / "linkgraph" / "annotation" / "filings" / "samples"
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.(html?|txt)", re.IGNORECASE)
_DATA = re.compile(r"EX-10[01]\b", re.IGNORECASE)


def listed(root: Path, filing: dict) -> list[tuple[str, str]]:
    index = root / filing["index"]
    rows = [(d["type"], d["name"]) for d in parse_index_page(index.read_bytes())]
    if rows:
        return rows
    headers = index.with_name(index.name.replace("-index.htm", "-index-headers.html"))
    return list(header_page_names(headers.read_bytes())) if headers.exists() else []


def fill(manifest_path: Path, per_filing: int) -> tuple[int, int, list[str]]:
    root = manifest_path.parent
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    saved_count = filings_count = 0
    errors = []
    for key, filings in manifest.items():
        if not isinstance(filings, list):
            continue
        for filing in filings:
            if not str(filing.get("form", "")).upper().startswith("8-K") or not filing.get("index"):
                continue
            have = {d["name"] for d in filing["documents"]}
            wanted = [(t, n) for t, n in listed(root, filing)
                      if t.upper().startswith("EX-") and not _DATA.match(t) and _NAME.fullmatch(n) and n not in have]
            if not wanted:
                continue
            filings_count += 1
            base = filing_base_url(filing["cik"], filing["accession"])
            for doc_type, name in wanted[:per_filing]:
                try:
                    raw = transport.http_get(f"{base}/{name}")
                except LinkgraphError as exc:
                    errors.append(f"{filing['ticker']} {filing['accession']} {name}: {exc}")
                    continue
                path = (root / filing["index"]).parent / name
                path.write_bytes(raw)
                filing["documents"].append({"name": name, "type": doc_type, "url": f"{base}/{name}",
                                            "path": path.relative_to(root).as_posix(), "content_sha256": content_sha256(raw)})
                saved_count += 1
    manifest_path.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return filings_count, saved_count, errors


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--per-filing", type=int, default=12)
    args = parser.parse_args()
    total_filings = total_saved = 0
    errors: list[str] = []
    for path in sorted(SAMPLES.rglob("manifest.json")):
        filings, saved, failed = fill(path, args.per_filing)
        total_filings += filings
        total_saved += saved
        errors += failed
        print(f"{path.parent.relative_to(SAMPLES.parent)}: {saved} exhibits saved for {filings} filings")
    print(f"total: {total_saved} exhibits for {total_filings} filings, errors: {len(errors)}")
    for error in errors:
        print(f"  {error}")


if __name__ == "__main__":
    main()
