"""Fetch the free supporting data the research reads, and pin each file by its hash.

    python -m linkgraph.research.fetch_market french --out DIR        # daily factors and 49 industry portfolios

Each run writes its files into DIR and adds them to DIR/manifest.json with the address, the time and the SHA-256, so a
later run of the research can say exactly which download it read (`sources.pinned`). A revised download is refused unless
--repin is given, and the reader refuses a file whose bytes no longer match the manifest.

Neither file is a price source. The French files give the market and industry returns the target is measured against,
and a risk-free rate.
"""

from __future__ import annotations

import argparse
import io
import sys
import zipfile
from pathlib import Path
from typing import Any, Sequence

from ..core.errors import LinkgraphError
from ..sources import pinned, public

FRENCH = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
FRENCH_FILES = {"french_factors_daily.csv": "F-F_Research_Data_Factors_daily_CSV.zip",
                "french_49_industries_daily.csv": "49_Industry_Portfolios_daily_CSV.zip"}
MAX_UNZIPPED_BYTES = 500_000_000
MANIFEST = pinned.MANIFEST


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


def fetch_french(out: Path, *, repin: bool = False) -> dict[str, Any]:
    """The daily factors and the 49 industry portfolios, as `research.sources.read_french` reads them. A file already
    pinned with other bytes is refused unless `repin` is set: the library revises its history with each data vintage."""
    return {name: pinned.record(out, name, unzip_one(public.fetch(FRENCH + packed), packed), FRENCH + packed, repin=repin)
            for name, packed in FRENCH_FILES.items()}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch the free supporting data the research reads, pinned by hash.")
    parser.add_argument("source", choices=("french",))
    parser.add_argument("--out", required=True, type=Path, help="the directory the files and manifest.json go in")
    parser.add_argument("--repin", action="store_true", help="take a revised file in place of the pinned one")
    args = parser.parse_args(argv)
    try:
        written = fetch_french(args.out, repin=args.repin)
    except LinkgraphError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for name, entry in written.items():
        print(f"{name}  {entry['bytes']:,} bytes  sha256 {entry['sha256'][:16]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
