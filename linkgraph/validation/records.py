"""Canonical JSON, digests and write-once files, shared by the selection criteria, the manifest and the ledger."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..core.errors import LinkgraphError


def canonical(value: Any) -> bytes:
    """One byte string per value: sorted keys, no spaces, ASCII, and no NaN, which JSON cannot hold."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha256(path: str | Path) -> str:
    return sha256(Path(path).read_bytes())


def digest_of(value: Any) -> str:
    return sha256(canonical(value))


def write_new(path: str | Path, text: str) -> None:
    """Write a file that must not exist yet.

    Raises:
        LinkgraphError: the file exists. Nothing is written then.
    """
    try:
        with Path(path).open("x", encoding="utf-8") as handle:
            handle.write(text)
    except FileExistsError:
        raise LinkgraphError(f"{path} exists; a new record is a new file, never an overwrite") from None


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def stamp(moment: datetime, timespec: str = "microseconds") -> str:
    """ISO 8601 in UTC, to the microsecond unless `timespec` says otherwise.

    Raises:
        LinkgraphError: the time carries no time zone.
    """
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise LinkgraphError("a recorded time must carry a time zone")
    return moment.astimezone(timezone.utc).isoformat(timespec=timespec)


def parse_stamp(text: str) -> datetime:
    return datetime.fromisoformat(text)
