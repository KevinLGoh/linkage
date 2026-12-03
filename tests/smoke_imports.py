"""Import every module under linkgraph/ and exit non-zero if any import fails.

    python -m tests.smoke_imports [--package-root DIR]

search/dense.py needs optional packages; it is reported as skipped only when the import fails on a module outside
linkgraph. Sockets are refused while importing, so an import cannot reach the network."""

from __future__ import annotations

import argparse
import importlib
import socket
import sys
import traceback
from pathlib import Path

OPTIONAL = {"linkgraph.search.dense"}


def _refuse_network() -> None:
    def refused(*_: object, **__: object) -> None:
        raise OSError("network access is disabled while modules are imported")

    socket.socket.connect = refused             # type: ignore[method-assign]
    socket.create_connection = refused          # type: ignore[assignment]
    socket.getaddrinfo = refused                # type: ignore[assignment]


def _in_package(path: Path, package_dir: Path) -> bool:
    """Every folder from the file up to the package holds an __init__.py. Folders without one hold data and local scripts
    (annotation/graph/, research/data/), which are not part of the package."""
    folder = path.parent
    while folder != package_dir.parent:
        if not (folder / "__init__.py").is_file():
            return False
        folder = folder.parent
    return True


def module_names(package_dir: Path) -> list[str]:
    names = []
    for path in sorted(package_dir.rglob("*.py")):
        if "__pycache__" in path.parts or not _in_package(path, package_dir):
            continue
        parts = path.relative_to(package_dir.parent).with_suffix("").parts
        names.append(".".join(parts[:-1] if parts[-1] == "__init__" else parts))
    return names


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--package-root", default=str(Path(__file__).resolve().parent.parent),
                        help="directory that holds linkgraph/ (default: this checkout)")
    args = parser.parse_args(argv)
    root = Path(args.package_root).resolve()
    sys.path.insert(0, str(root))
    _refuse_network()
    imported, skipped, failed = [], [], []
    for name in module_names(root / "linkgraph"):
        try:
            importlib.import_module(name)
            imported.append(name)
        except ImportError as exc:
            if name in OPTIONAL and exc.name and not exc.name.startswith("linkgraph"):
                skipped.append(f"{name} (optional dependency {exc.name} is not installed)")
            else:
                failed.append((name, traceback.format_exc()))
        except Exception:
            failed.append((name, traceback.format_exc()))
    for name, trace in failed:
        print(f"FAILED {name}\n{trace}", file=sys.stderr)
    for note in skipped:
        print(f"skipped {note}")
    print(f"{len(imported)} imported, {len(skipped)} skipped, {len(failed)} failed, from {root / 'linkgraph'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
