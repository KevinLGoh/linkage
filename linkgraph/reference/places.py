"""Place names from Unicode CLDR in English: every country and territory with its short and variant forms ("South Korea",
"UK", "Czechia" and "Czech Republic"), and the US states, the District of Columbia and the US territories.

    python -m linkgraph.reference.places [--out DIR] [--repin]

The two files are taken from the latest release of the unicode-org cldr-json repository and pinned by digest
(`sources.pinned`); the pipeline reads them and nothing else. `extract/subsidiaries` splits these names off the end of an
EX-21 line. Fetching again checks the pinned release, and `--repin` takes the latest; `save` refuses a file whose layout
does not fit.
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

REPOSITORY = "https://raw.githubusercontent.com/unicode-org/cldr-json/"
# Each release is tagged with the version its packages give.
PACKAGE = REPOSITORY + "main/cldr-json/cldr-core/package.json"
TERRITORIES_PATH = "cldr-localenames-full/main/en/territories.json"
SUBDIVISIONS_PATH = "cldr-subdivisions-full/subdivisions/en/en.json"
TERRITORIES_FILE = "cldr_en_territories.json"
SUBDIVISIONS_FILE = "cldr_en_subdivisions.json"
FOLDER = DATA
FETCH_COMMAND = "python -m linkgraph.reference.places"
# Two capital letters, alone or with an alternate; the numeric keys are regions ("Europe", "Asia", "world"), which end
# many a subsidiary's name.
TERRITORY_KEY = re.compile(r"^[A-Z]{2}(?:-alt-(?:short|variant))?$")
REGION_KEY = re.compile(r"^\d{3}$")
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


def region_names(raw: bytes) -> list[str]:
    """Every region wider than a country ("Europe", "North America"), from `TERRITORIES_PATH`.

    Raises:
        LinkgraphError: the file is not laid out as CLDR's English territory names.
    """
    names = _names_under(json.loads(raw), ("main", "en", "localeDisplayNames", "territories"), TERRITORIES_PATH)
    return sorted({name for key, name in names.items() if REGION_KEY.match(key)})


def us_states_by_code(raw: bytes) -> dict[str, str]:
    """The US subdivisions' names by postal code, from `SUBDIVISIONS_PATH`.

    Raises:
        LinkgraphError: the file is not laid out as CLDR's English subdivision names.
    """
    names = _names_under(json.loads(raw), ("subdivisions", "localeDisplayNames", "subdivisions"), SUBDIVISIONS_PATH)
    return {key[2:].upper(): name for key, name in names.items() if US_SUBDIVISION_KEY.match(key)}


def us_state_names(raw: bytes) -> list[str]:
    return sorted(set(us_states_by_code(raw).values()))


# The fewest names a correct read can give: CLDR has about 250 territories, and the US has 50 states.
_READERS: dict[str, tuple[str, Callable[[bytes], list[str]], int]] = {
    TERRITORIES_FILE: (TERRITORIES_PATH, territory_names, 200),
    SUBDIVISIONS_FILE: (SUBDIVISIONS_PATH, us_state_names, 50),
}


def latest(package: bytes) -> str:
    """The address of the release the repository's own package file names.

    Raises:
        LinkgraphError: the file names no version.
    """
    try:
        version = json.loads(package)["version"]
    except (ValueError, KeyError, TypeError) as exc:
        raise LinkgraphError(f"{PACKAGE} names no version ({exc!r}), so the latest release was not found") from exc
    return f"{REPOSITORY}{version}/cldr-json/"


def save(folder: Path, *, repin: bool = False, get: Callable[[str], bytes] = public.fetch) -> dict[str, dict[str, Any]]:
    """Fetch both files and pin them in `folder`: the release already pinned there, or the latest when there is none or
    `repin` is set. They are pinned only after checking that each reads as enough names, so a misread file is never
    pinned.

    Raises:
        LinkgraphError: a file is not as its reader expects, or is pinned with other bytes and `repin` is not set.
    """
    pins = {name: pinned.entry(folder, name) for name in _READERS}
    if repin or not all(pins.values()):
        release = latest(get(PACKAGE))
        urls = {name: release + path for name, (path, _, _) in _READERS.items()}
    else:
        urls = {name: pin["url"] for name, pin in pins.items()}
    fetched = {}
    for name, (path, reader, fewest) in _READERS.items():
        raw = get(urls[name])
        found = reader(raw)
        if len(found) < fewest:
            raise LinkgraphError(f"{path} gave {len(found)} names, fewer than the {fewest} it must hold: it was misread")
        fetched[name] = raw
    return {name: pinned.record(folder, name, raw, urls[name], repin=repin) for name, raw in fetched.items()}


def _saved(folder: Path, name: str) -> bytes:
    path = folder / name
    if not path.exists():
        raise LinkgraphError(f"{path} is missing: place names are read from it. Fetch it with `{FETCH_COMMAND}`")
    return pinned.read(path)


@functools.cache
def _names(folder: Path) -> tuple[str, ...]:
    return tuple(sorted({found for name, (_, reader, _fewest) in _READERS.items() for found in reader(_saved(folder, name))}))


def regions(folder: Path | None = None) -> tuple[str, ...]:
    """Every region wider than a country, read once. Apart from `names`, since a region ends many a subsidiary's name.

    Raises:
        LinkgraphError: the file is missing, unpinned, or no longer matches its pin.
    """
    return _regions(folder or FOLDER)


@functools.cache
def _regions(folder: Path) -> tuple[str, ...]:
    return tuple(region_names(_saved(folder, TERRITORIES_FILE)))


def us_states(folder: Path | None = None) -> dict[str, str]:
    """US state names by postal code, read once.

    Raises:
        LinkgraphError: the file is missing, unpinned, or no longer matches its pin.
    """
    return _us_states(folder or FOLDER)


@functools.cache
def _us_states(folder: Path) -> dict[str, str]:
    return us_states_by_code(_saved(folder, SUBDIVISIONS_FILE))


def names(folder: Path | None = None) -> tuple[str, ...]:
    """Every country, territory and US state name, read once.

    Raises:
        LinkgraphError: a file is missing, unpinned, or no longer matches its pin.
    """
    return _names(folder or FOLDER)


def united_states(folder: Path | None = None) -> tuple[str, ...]:
    """The country's own names: "United States" and "US".

    Raises:
        LinkgraphError: the file is missing, unpinned, or no longer matches its pin.
    """
    return _united_states(folder or FOLDER)


@functools.cache
def _united_states(folder: Path) -> tuple[str, ...]:
    names = _names_under(json.loads(_saved(folder, TERRITORIES_FILE)), ("main", "en", "localeDisplayNames", "territories"), TERRITORIES_PATH)
    return tuple(sorted({name for key, name in names.items() if key.split("-")[0] == "US"}))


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
