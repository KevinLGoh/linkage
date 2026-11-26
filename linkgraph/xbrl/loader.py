"""Load one filing's facts for the evidence tools, on the accepted structured route. Kept apart from documents/loader.py, which must
not read xbrl/ or tables/. Results are held in a small in-process cache, since parsing a large filing takes seconds and a citation check
reads the same facts again."""

from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Mapping

from ..checks.source import fact_id
from ..core.errors import LinkgraphError
from ..sources.sec.delivery import content_sha256
from ..core.refs import sha256
from . import facts as ixbrl

CACHE_SIZE = 4
_cache: "OrderedDict[tuple[str, str], FilingFacts]" = OrderedDict()
_lock = threading.Lock()


@dataclass(frozen=True)
class FilingFacts:
    rows: tuple[Mapping[str, Any], ...]
    source: Mapping[str, Any]
    by_id: Mapping[str, Mapping[str, Any]]


def load(filing: Mapping[str, Any], entity: Mapping[str, Any]) -> FilingFacts:
    key = (filing["cik"], filing["accession"])
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    rows, parsed = ixbrl.filing_facts_with_source(filing["cik"], filing["accession"], dict(filing), dict(entity))
    # The accepted return value holds only the raw hash, so the same bytes are read again, from the cache, for the content hash.
    raw = ixbrl.http_get(parsed["url"])
    if sha256(raw) != parsed["sha256"]:
        raise LinkgraphError(f"{parsed['name']} changed while it was being read. Try again.")
    source = {**parsed, "content_sha256": content_sha256(raw)}
    loaded = FilingFacts(tuple(rows), source, {fact_id(source["content_sha256"], row): row for row in rows})
    with _lock:
        _cache[key] = loaded
        _cache.move_to_end(key)
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return loaded


def tagged_outside(filing: Mapping[str, Any], read: frozenset[str]) -> bool:
    """Whether the filing's facts were tagged in a document other than those in `read`, as a registration statement's are in
    its filing fee exhibit. Decided from the filing's folder alone, so a filing whose facts tag its own text costs no parse."""
    names = [c["name"] for c in ixbrl.instance_candidates(ixbrl.filing_directory(filing["cik"], filing["accession"]))]
    if not names or not names[0].lower().endswith("_htm.xml"):
        return False
    return names[0][:-len("_htm.xml")].lower() + ".htm" not in read


def clear_cache() -> None:
    with _lock:
        _cache.clear()
