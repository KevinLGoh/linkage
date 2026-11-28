"""Keep edgartools' reading of a document on disk, so the same document is not read by it twice.

Only the hints are kept: the source index and the joins are worked out again each time, so a change to either needs
nothing cleared. A key names the document's text, the form, whether sections were read, and the versions of edgartools
and its pinned dependencies, so another version reads again. An entry is JSON, written whole or not at all, and a read
that failed is never kept. A cache that cannot be written is no error: the document is simply read again next time.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from ..sources.sec import cache as _cache
from . import edgartools
from .edgartools import SectionHint, SectionHints, TableHint, TableHints

FORMAT = "hints_cache_v1"


def directory() -> Path:
    return _cache.CACHE_DIR / "edgartools" / "hints"


def key(text: str, form: str, sections: bool) -> str:
    identity = {"format": FORMAT, "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "form": form, "sections": sections,
                "edgartools": edgartools.PINNED_VERSION, "dependencies": [list(pair) for pair in edgartools.dependency_versions()]}
    return hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def to_mapping(hints: tuple[SectionHints | None, TableHints | None]) -> dict[str, Any]:
    sections, tables = hints
    return {"format": FORMAT,
            "sections": None if sections is None else {
                "source": sections.source, "version": sections.version, "form": sections.form,
                "dependencies": [list(pair) for pair in sections.dependencies], "hints": [hint.to_mapping() for hint in sections.hints]},
            "tables": None if tables is None else {
                "source": tables.source, "version": tables.version, "dependencies": [list(pair) for pair in tables.dependencies],
                "tables": [{"order": t.order, "header_rows": [list(row) for row in t.header_rows], "body_rows": [list(row) for row in t.body_rows],
                            "footer_rows": [list(row) for row in t.footer_rows], "caption": t.caption, "table_type": t.table_type}
                           for t in tables.tables]}}


def from_mapping(stored: dict[str, Any]) -> tuple[SectionHints | None, TableHints | None]:
    def rows(found: list[list[str]]) -> tuple[tuple[str, ...], ...]:
        return tuple(tuple(row) for row in found)

    sections, tables = stored["sections"], stored["tables"]
    return (None if sections is None else SectionHints(sections["source"], sections["version"], sections["form"],
                                                       tuple(SectionHint(**hint) for hint in sections["hints"]),
                                                       tuple(tuple(pair) for pair in sections["dependencies"])),
            None if tables is None else TableHints(tables["source"], tables["version"],
                                                   tuple(TableHint(t["order"], rows(t["header_rows"]), rows(t["body_rows"]), rows(t["footer_rows"]),
                                                                   t["caption"], t["table_type"]) for t in tables["tables"]),
                                                   tuple(tuple(pair) for pair in tables["dependencies"])))


def load(name: str) -> tuple[SectionHints | None, TableHints | None] | None:
    """The hints kept under a key, or None if there are none or the entry cannot be read."""
    try:
        stored = json.loads((directory() / f"{name}.json").read_text(encoding="utf-8"))
        return from_mapping(stored) if stored.get("format") == FORMAT else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save(name: str, hints: tuple[SectionHints | None, TableHints | None]) -> bool:
    """Keep hints under a key. False if the cache could not be written."""
    try:
        directory().mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=directory(), suffix=".part")
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(to_mapping(hints), file, ensure_ascii=False, separators=(",", ":"))
        os.replace(temporary, directory() / f"{name}.json")      # whole or not at all
        return True
    except OSError:
        return False
