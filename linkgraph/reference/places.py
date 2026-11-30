"""Place names from Unicode CLDR in English: every country and territory with its short and variant forms ("South Korea",
"UK", "Czechia" and "Czech Republic"), and the US states, the District of Columbia and the US territories.

    python -m linkgraph.reference.places [--out DIR] [--repin]

The two files are taken from the unicode-org cldr-json repository and pinned by digest (`sources.pinned`); the pipeline
reads them and nothing else. `extract/subsidiaries` splits these names off the end of an EX-21 line. The file paths and
their JSON layout are as understood when this was written, unverified until the first fetch, which `save` refuses if
they do not fit.
"""

from __future__ import annotations

import argparse
import functools
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable, Sequence

from ..core.errors import LinkgraphError
from ..sources import pinned, public
from . import DATA

RELEASE = "https://raw.githubusercontent.com/unicode-org/cldr-json/main/cldr-json/"
TERRITORIES_PATH = "cldr-localenames-full/main/en/territories.json"
SUBDIVISIONS_PATH = "cldr-localenames-full/main/en/subdivisions.json"
TERRITORIES_FILE = "cldr_en_territories.json"
SUBDIVISIONS_FILE = "cldr_en_subdivisions.json"
FOLDER = DATA
FETCH_COMMAND = "python -m linkgraph.reference.places"
# Two capital letters, alone or with an alternate; the numeric keys are regions ("Europe", "Asia", "world"), which end
# many a subsidiary's name.
TERRITORY_KEY = re.compile(r"^[A-Z]{2}(?:-alt-(?:short|variant))?$")
US_SUBDIVISION_KEY = re.compile(r"^us[a-z]{2}$")


def _names_under(document: Any, keys: Sequence[str], source: str) -> dict[str, str]:
    node = document
    try:
        for key in keys:
            node = node[key]
    except (KeyError, TypeError) as exc:
        raise LinkgraphError(f"{source} has no {'.'.join(keys)} ({exc!r}): its layout is not the one this reader expects") from exc
    if not isinstance(node, dict) or not all(isinstance(v, str) for v in node.values()):
        raise LinkgraphError(f"{source}: {'.'.join(keys)} is not a mapping of codes to names")
    return node


def territory_names(raw: bytes) -> list[str]:
    """Every country and territory name with its alternates, from `TERRITORIES_PATH`.

    Raises:
        LinkgraphError: the file is not laid out as CLDR's English territory names.
    """
    names = _names_under(json.loads(raw), ("main", "en", "localeDisplayNames", "territories"), TERRITORIES_PATH)
    return sorted({name for key, name in names.items() if TERRITORY_KEY.match(key)})


def us_state_names(raw: bytes) -> list[str]:
    """The US subdivisions' names, from `SUBDIVISIONS_PATH`.

    Raises:
        LinkgraphError: the file is not laid out as CLDR's English subdivision names.
    """
    names = _names_under(json.loads(raw), ("main", "en", "localeDisplayNames", "subdivisions", "subdivision"), SUBDIVISIONS_PATH)
    return sorted({name for key, name in names.items() if US_SUBDIVISION_KEY.match(key)})


# The fewest names a correct read can give: CLDR has about 250 territories, and the US has 50 states.
_READERS: dict[str, tuple[str, Callable[[bytes], list[str]], int]] = {
    TERRITORIES_FILE: (TERRITORIES_PATH, territory_names, 200),
    SUBDIVISIONS_FILE: (SUBDIVISIONS_PATH, us_state_names, 50),
}


def save(folder: Path, *, repin: bool = False, get: Callable[[str], bytes] = public.fetch) -> dict[str, dict[str, Any]]:
    """Fetch both files and pin them in `folder`, after checking that each reads as enough names, so a misread file is never
    pinned.

    Raises:
        LinkgraphError: a file is not as its reader expects, or is pinned with other bytes and `repin` is not set.
    """
    fetched = {}
    for name, (path, reader, fewest) in _READERS.items():
        raw = get(RELEASE + path)
        found = reader(raw)
        if len(found) < fewest:
            raise LinkgraphError(f"{path} gave {len(found)} names, fewer than the {fewest} it must hold: it was misread")
        fetched[name] = raw
    return {name: pinned.record(folder, name, raw, RELEASE + _READERS[name][0], repin=repin) for name, raw in fetched.items()}


@functools.cache
def _names(folder: Path) -> tuple[str, ...]:
    found: set[str] = set()
    for name, (_, reader, _fewest) in _READERS.items():
        path = folder / name
        if not path.exists():
            raise LinkgraphError(f"{path} is missing: place names are read from it. Fetch it with `{FETCH_COMMAND}`")
        found.update(reader(pinned.read(path)))
    return tuple(sorted(found))


def names(folder: Path = FOLDER) -> tuple[str, ...]:
    """Every country, territory and US state name, read once.

    Raises:
        LinkgraphError: a file is missing, unpinned, or no longer matches its pin.
    """
    return _names(folder)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=FOLDER, help="the directory the files and manifest.json go in")
    parser.add_argument("--repin", action="store_true", help="take revised files in place of the pinned ones")
    args = parser.parse_args(argv)
    try:
        written = save(args.out, repin=args.repin)
    except LinkgraphError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for name, entry in written.items():
        print(f"{name}  {entry['bytes']:,} bytes  sha256 {entry['sha256'][:16]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
