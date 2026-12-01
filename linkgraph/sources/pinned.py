"""Files a publisher maintains, saved once and pinned by SHA-256 in a manifest beside them.

Every list the pipeline takes from outside instead of typing it in (legal forms, place names, industry definitions,
model limits) arrives through `record` and is read through `read`. A file is never replaced by different bytes unless the
caller asks to re-pin it, and is never read if its bytes no longer match the manifest, so a publisher's revision changes a
result only when someone chose to take it.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..core.errors import LinkgraphError

MANIFEST = "manifest.json"


def _manifest(folder: Path) -> dict[str, Any]:
    path = folder / MANIFEST
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _write_atomically(path: Path, data: bytes) -> None:
    partial = path.with_name(f".{path.name}.partial")
    partial.write_bytes(data)
    os.replace(partial, path)


def record(folder: Path, name: str, raw: bytes, url: str, *, repin: bool = False) -> dict[str, Any]:
    """Save one file and its manifest entry, the file first and whole, so a failed write leaves the old pair.

    Raises:
        LinkgraphError: the file is pinned with other bytes and `repin` is not set.
    """
    folder.mkdir(parents=True, exist_ok=True)
    manifest = _manifest(folder)
    digest = hashlib.sha256(raw).hexdigest()
    pinned = manifest.get(name, {}).get("sha256")
    if pinned and pinned != digest and not repin:
        raise LinkgraphError(f"{name} is pinned as {pinned[:16]}, and the download is {digest[:16]}: the publisher has changed "
                             "it. Re-pin it to take the new version, knowing that results read from it may change.")
    _write_atomically(folder / name, raw)
    entry = {"url": url, "sha256": digest, "bytes": len(raw),
             "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if pinned == digest:
        entry["fetched_at"] = manifest[name].get("fetched_at", entry["fetched_at"])
    manifest[name] = entry
    _write_atomically(folder / MANIFEST, json.dumps(manifest, indent=1, sort_keys=True).encode("utf-8"))
    return entry


def entry(folder: Path, name: str) -> dict[str, Any] | None:
    """The manifest entry of a pinned file, or None when it has none."""
    return _manifest(folder).get(name)


def read(path: Path) -> bytes:
    """The bytes of a pinned file.

    Raises:
        LinkgraphError: the manifest beside it has no entry for it, or its bytes no longer match that entry.
    """
    entry = _manifest(path.parent).get(path.name)
    if entry is None:
        raise LinkgraphError(f"{path.name} is not pinned in {path.parent / MANIFEST}; fetch it so that it is")
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != entry["sha256"]:
        raise LinkgraphError(f"{path} is {digest[:16]}, not the pinned {entry['sha256'][:16]}: it was changed after it was fetched")
    return raw
