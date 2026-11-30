"""Fetch the free supporting data the research reads, and pin each file by its hash.

    python -m linkgraph.research.fetch_market french --out DIR        # daily factors and 49 industry portfolios

Each run writes its files into DIR and adds them to DIR/manifest.json with the address, the time and the SHA-256, so a
later run of the research can say exactly which download it read. A file is replaced only by a new download of the same
name, and the manifest then holds the new hash.

Neither file is a price source. The French files give the market and industry returns the target is measured against,
and a risk-free rate.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from ..core.errors import LinkgraphError
from ..sources import public

FRENCH = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
FRENCH_FILES = {"french_factors_daily.csv": "F-F_Research_Data_Factors_daily_CSV.zip",
                "french_49_industries_daily.csv": "49_Industry_Portfolios_daily_CSV.zip"}
MAX_UNZIPPED_BYTES = 500_000_000
MANIFEST = "manifest.json"


def _record(out: Path, name: str, raw: bytes, url: str) -> dict[str, Any]:
    """Write one file and its line of the manifest, the file first and whole, so a failed write leaves the old pair."""
    out.mkdir(parents=True, exist_ok=True)
    partial = out / f".{name}.partial"
    partial.write_bytes(raw)
    os.replace(partial, out / name)
    entry = {"url": url, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
             "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    path = out / MANIFEST
    manifest = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    manifest[name] = entry
    partial = out / f".{MANIFEST}.partial"
    partial.write_text(json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(partial, path)
    return entry


def unzip_one(raw: bytes, source: str) -> bytes:
    """The one file of a zip archive, as the French library packs each CSV.

    Raises:
        LinkgraphError: the bytes are no archive, or it holds no file or several, or one too large to be a CSV of returns.
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        # What came instead is shown, since a site answers a wrong address with a page as readily as with an error.
        raise LinkgraphError(f"{source} is not a zip archive: it is {len(raw):,} bytes and starts {raw[:60]!r}") from exc
    members = [member for member in archive.infolist() if not member.is_dir()]
    if len(members) != 1:
        raise LinkgraphError(f"{source} holds {len(members)} files, and one was expected")
    if members[0].file_size > MAX_UNZIPPED_BYTES:
        raise LinkgraphError(f"{source} unpacks to {members[0].file_size:,} bytes, so it is not read")
    return archive.read(members[0])


def fetch_french(out: Path) -> dict[str, Any]:
    """The daily factors and the 49 industry portfolios, as `research.sources.read_french` reads them."""
    return {name: _record(out, name, unzip_one(public.fetch(FRENCH + packed), packed), FRENCH + packed)
            for name, packed in FRENCH_FILES.items()}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch the free supporting data the research reads, pinned by hash.")
    parser.add_argument("source", choices=("french",))
    parser.add_argument("--out", required=True, type=Path, help="the directory the files and manifest.json go in")
    args = parser.parse_args(argv)
    try:
        written = fetch_french(args.out)
    except LinkgraphError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for name, entry in written.items():
        print(f"{name}  {entry['bytes']:,} bytes  sha256 {entry['sha256'][:16]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
