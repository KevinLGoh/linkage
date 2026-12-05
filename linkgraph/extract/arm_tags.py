"""A tag for the code each extraction arm's predictions depend on, put in its run file's name.

A run's predictions change when any source file they depend on changes: the hybrid's routing patterns in hybrid.py as much
as the rules. With the tag in the name, a run after such a change writes a new file beside the old one, so the run made on
a holdout before any of it was labelled is never overwritten; a rerun on unchanged code writes the same file, which is how
an interrupted run is completed. Any edit to a file the arm imports makes a new tag, comments included.

The files are not listed by hand: they are each arm's entry modules and every module of the package those import at module
level, followed to the end (`closure`). A list kept by hand had already missed `extract/rules.py`, which `llm_arm` imports."""

from __future__ import annotations

import ast
import hashlib
import re
from pathlib import Path
from typing import Iterable

PACKAGE = Path(__file__).resolve().parent.parent
# Each arm's entry modules, relative to the package. A module an arm only imports inside a function is named here when
# the arm runs it: `verify --rules` scores through score_relations.
ENTRIES = {
    "llm": ("extract/llm_arm.py",),
    "hybrid": ("extract/hybrid.py",),
    "verify": ("extract/verify.py",),
    "verify_rules": ("extract/verify.py", "annotation/score_relations.py"),
    "verify_corpus": ("extract/verify.py", "annotation/verify_corpus.py"),
    "name_entities": ("annotation/name_entities.py",),
}
TAG = re.compile(r"code-[0-9a-f]{12}")


def _module_file(root: Path, parts: list[str]) -> str | None:
    """The package-relative file of a dotted module inside the package, as a module or as a package's __init__."""
    if not parts:
        return "__init__.py" if (root / "__init__.py").is_file() else None
    for candidate in (Path(*parts).with_suffix(".py"), Path(*parts, "__init__.py")):
        if (root / candidate).is_file():
            return candidate.as_posix()
    return None


def _imported(root: Path, name: str) -> set[str]:
    """The package files that `name` imports in its module body."""
    here = Path(name).parent.parts
    found: set[str] = set()
    for node in ast.parse((root / name).read_text(encoding="utf-8")).body:
        if isinstance(node, ast.ImportFrom):
            named = node.module.split(".") if node.module else []
            if node.level:
                if node.level > len(here) + 1:
                    continue
                module = [*here[:len(here) - node.level + 1], *named]
            elif named[:1] == [root.name]:
                module = named[1:]
            else:
                continue
            target = _module_file(root, module)
            if target:
                found.add(target)
            for alias in node.names:
                submodule = _module_file(root, [*module, alias.name])
                if submodule:
                    found.add(submodule)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == root.name:
                    target = _module_file(root, parts[1:])
                    if target:
                        found.add(target)
    return found


def closure(entries: Iterable[str], root: Path = PACKAGE) -> tuple[str, ...]:
    """The entry files and every package file they import at module level, directly or through another, sorted."""
    seen: set[str] = set()
    todo = list(entries)
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        todo.extend(_imported(root, name) - seen)
    return tuple(sorted(seen))


def sources(arm: str, root: Path = PACKAGE) -> tuple[str, ...]:
    return closure(ENTRIES[arm], root)


def tag(arm: str, root: Path = PACKAGE) -> str:
    """"code-" and 12 hex digits of the SHA-256 over the arm's source files, by path and content."""
    digest = hashlib.sha256()
    for name in sources(arm, root):
        digest.update(name.encode() + b"\0" + (root / name).read_bytes() + b"\0")
    return "code-" + digest.hexdigest()[:12]


SOURCES = {arm: sources(arm) for arm in ENTRIES}


def current() -> dict[str, str]:
    return {arm: tag(arm) for arm in ENTRIES}


def tags_in(name: str) -> set[str]:
    """The code tags in a run file's name; empty for a name from before tags."""
    return set(TAG.findall(name))
