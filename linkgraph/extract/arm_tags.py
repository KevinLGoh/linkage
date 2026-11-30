"""A tag for the code each extraction arm's predictions depend on, put in its run file's name.

A run's predictions change when any source file they depend on changes: the hybrid's routing patterns in hybrid.py as much
as the rules. With the tag in the name, a run after such a change writes a new file beside the old one, so the run made on
a holdout before any of it was labelled is never overwritten; a rerun on unchanged code writes the same file, which is how
a run stopped by its budget is completed. Any edit to a listed file makes a new tag, comments included."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent
_MODEL = ("extract/llm_arm.py", "annotation/check_truth.py", "annotation/check_relations.py")
_RULES = ("extract/rules.py", "annotation/score_relations.py", "annotation/relations_sheet.py", "annotation/measure_semis.py")
# Each arm's own module and what it imports to build, check or filter its predictions, relative to the package.
SOURCES = {
    "llm": _MODEL,
    "hybrid": ("extract/hybrid.py", *_MODEL, *_RULES),
    "verify": ("extract/verify.py", *_MODEL),
    "verify_rules": ("extract/verify.py", *_MODEL, *_RULES),
    "verify_corpus": ("extract/verify.py", *_MODEL, "annotation/verify_corpus.py"),
}
TAG = re.compile(r"code-[0-9a-f]{12}")


def tag(arm: str, root: Path = PACKAGE) -> str:
    """"code-" and 12 hex digits of the SHA-256 over the arm's source files, by path and content."""
    digest = hashlib.sha256()
    for name in sorted(SOURCES[arm]):
        digest.update(name.encode() + b"\0" + (root / name).read_bytes() + b"\0")
    return "code-" + digest.hexdigest()[:12]


def current() -> dict[str, str]:
    return {arm: tag(arm) for arm in SOURCES}


def tags_in(name: str) -> set[str]:
    """The code tags in a run file's name; empty for a name from before tags."""
    return set(TAG.findall(name))
