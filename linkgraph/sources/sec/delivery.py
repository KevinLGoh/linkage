"""What SEC's servers add to a document in delivery, and the identity of the document without it.

Each response carries one script element with a random path, just before the closing tags. It is not part of the filing, and it
changes on every fetch, so the SHA-256 of the received bytes identifies a response, not a filing. `content_sha256` identifies the
filing. The match is deliberately strict: exactly one such element, followed only by closing tags and whitespace. Anything else
leaves the bytes untouched, so a change in what SEC serves can never remove content, and the caller is told nothing was removed."""

from __future__ import annotations

import hashlib
import re

_APPENDED = re.compile(rb'<script type="text/javascript"\s+src="/[A-Za-z0-9_/+=.-]+"\s*>\s*</script>', re.IGNORECASE)
_ONLY_CLOSING = re.compile(rb"(?:\s|</(?:body|html|text|document)\s*>)*\Z", re.IGNORECASE)


def without_delivery_script(raw: bytes) -> tuple[bytes, bool]:
    """The content bytes, and whether a delivery script was removed. Offsets before the script are unchanged."""
    matches = list(_APPENDED.finditer(raw))
    if len(matches) != 1 or not _ONLY_CLOSING.match(raw, matches[0].end()):
        return raw, False
    return raw[:matches[0].start()] + raw[matches[0].end():], True


def content_sha256(raw: bytes) -> str:
    return hashlib.sha256(without_delivery_script(raw)[0]).hexdigest()
