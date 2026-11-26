"""Safe output: job directories, CSV writing, canonical JSON and the code identity."""

from __future__ import annotations

import csv
import json
import os
import re
from pathlib import Path
from typing import Any, Iterable, Sequence

from .errors import SecurityError
from .refs import sha256


OUTPUT_ROOT = Path(os.environ.get("LINKGRAPH_OUTPUT", "./linkgraph_out")).resolve()


def package_digest() -> dict[str, str]:
    """
    Identity of the code that is running: SHA-256 of each module in this
    package, and one digest over the sorted list of (name, digest) pairs.
    Written into output manifests so a file separated from the package can
    still be tied to the exact source that produced it.

    Every product module is covered, in subpackages too; tests/ is not product
    code. A module is named by its POSIX path relative to the package, which
    for a top-level module is its bare file name.
    """
    root = Path(__file__).resolve().parent.parent   # the linkgraph package
    # Dot-directories belong to tools, such as a worktree under .claude/; they are not the package.
    files = sorted(p for p in root.rglob("*.py")
                   if "tests" not in p.relative_to(root).parts
                   and not any(part.startswith(".") for part in p.relative_to(root).parts))
    per_file = {p.relative_to(root).as_posix(): sha256(p.read_bytes()) for p in files}
    combined = sha256("\n".join(f"{k} {v}" for k, v in per_file.items()).encode())
    return {"package_sha256": combined, "modules": per_file}


_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def safe_name(text: str, max_len: int = 80) -> str:
    """Collapse arbitrary text to a single safe path segment."""
    cleaned = _UNSAFE.sub("_", str(text)).strip("._-")
    cleaned = cleaned[:max_len]
    return cleaned.lower() or "unnamed"


def job_dir(job_name: str, *parts: str) -> Path:
    """
    Resolve an output directory inside OUTPUT_ROOT.

    The agent supplies a job name, never a path. Every segment is sanitised
    and the result is re-checked against the root, so '../../etc' cannot
    escape even if sanitisation is later loosened.

    Both sides of that check are resolved. Comparing a resolved candidate
    against an unresolved root meant that whenever the root itself traversed a
    symlink, every path looked like an escape and legitimate jobs were refused:
    on macOS an output root under /tmp or /var resolves to /private/..., and
    the check would reject its own directory. Failing closed is the right
    direction for a bug of this kind, but it is still a bug.
    """
    root = OUTPUT_ROOT.resolve()
    path = root.joinpath(safe_name(job_name), *[safe_name(p) for p in parts])
    resolved = path.resolve()
    if resolved != root and root not in resolved.parents:
        raise SecurityError(f"Output path escapes {root}")
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


_PLAIN_NUMBER = re.compile(r"^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$")


def _escape(value: Any, excel_safe: bool) -> Any:
    """
    Neutralise spreadsheet formula injection in text cells.

    Issuer-supplied row labels are untrusted text. A label beginning with '='
    executes as a formula in Excel and Sheets.

    A string that is *entirely* a plain number is left alone. Some numeric
    metadata reaches the writer as text rather than as a Decimal, and the
    XBRL decimals attribute is the case that matters: every negative value,
    "-6" and the like, was being written as "'-6". Harmless in a spreadsheet,
    but decimals is part of the validation comparison key, so it turned into
    hundreds of false mismatches for anyone diffing against the instance.

    The security property is unchanged. A payload only escapes escaping if the
    whole string parses as a number, so "-2+3+cmd|' /C calc'!A0" is still
    quoted; "-6" is not. Non-finite spellings such as "-Infinity" do not match
    the pattern and stay escaped.
    """
    if not excel_safe or not isinstance(value, str) or not value:
        return value
    if _PLAIN_NUMBER.match(value):
        return value
    return "'" + value if value[0] in _FORMULA_START else value


def write_rows(
    path: str | Path,
    header: Sequence[str],
    rows: Iterable[Sequence[Any]],
    *,
    excel_safe: bool = True,
) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        # The header is text from the filing as much as any cell is: the labels of a table's columns head its
        # display file. It was written as it came, so a column an issuer names "=HYPERLINK(...)" was a formula.
        w.writerow([_escape(v, excel_safe) for v in header])
        for row in rows:
            w.writerow([_escape(v, excel_safe) for v in row])
    return p


def write_dicts(
    path: str | Path,
    rows: Sequence[dict[str, Any]],
    header: Sequence[str] | None = None,
    *,
    excel_safe: bool = True,
) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    cols = list(header) if header else (list(rows[0].keys()) if rows else [])
    with p.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writerow({col: _escape(col, excel_safe) for col in cols})     # the header, escaped as write_rows escapes its own
        for row in rows:
            w.writerow({k: _escape(v, excel_safe) for k, v in row.items() if k in cols})
    return p


def canonical_json(obj: Any) -> str:
    """The one encoding used for structured values inside CSV cells and the provenance file."""
    return json.dumps(obj, separators=(",", ":"), sort_keys=True, ensure_ascii=True)
