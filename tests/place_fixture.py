"""A small CLDR place list in the shape of the published files, pinned for the whole test run. It keeps the places the tests
name and says nothing about the real list."""

import json
import tempfile
from pathlib import Path

from linkgraph.reference import places
from linkgraph.sources import pinned

TERRITORIES = {"main": {"en": {"localeDisplayNames": {"territories": {
    "003": "North America", "142": "Asia", "150": "Europe", "BM": "Bermuda", "GB": "United Kingdom", "GB-alt-short": "UK",
    "IE": "Ireland", "KY": "Cayman Islands", "SG": "Singapore", "TH": "Thailand", "TW": "Taiwan", "US": "United States",
    "US-alt-short": "US", "VI": "U.S. Virgin Islands"}}}}}
SUBDIVISIONS = {"subdivisions": {"localeDisplayNames": {"subdivisions": {
    "usca": "California", "usde": "Delaware", "usma": "Massachusetts", "usny": "New York"}}}}


def install() -> Path:
    folder = Path(tempfile.mkdtemp())
    for name, document in ((places.TERRITORIES_FILE, TERRITORIES), (places.SUBDIVISIONS_FILE, SUBDIVISIONS)):
        pinned.record(folder, name, json.dumps(document).encode("utf-8"), "https://example.test/" + name)
    places.FOLDER = folder
    return folder
