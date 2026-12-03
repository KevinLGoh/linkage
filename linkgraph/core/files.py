"""Reading, writing and hashing files on disk."""

from __future__ import annotations

import csv
import os
from pathlib import Path

from .refs import sha256


def write_atomically(path: Path, data: bytes) -> None:
    """Write `data` to `path` whole or not at all, creating its folder if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}.partial")
    partial.write_bytes(data)
    os.replace(partial, path)


def read_sheet(path: Path) -> list[dict[str, str]]:
    """The rows of a CSV sheet with a header row, as dicts."""
    # utf-8-sig: a sheet saved by Excel starts with a byte-order mark.
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def file_sha256(path: str | Path) -> str:
    return sha256(Path(path).read_bytes())
