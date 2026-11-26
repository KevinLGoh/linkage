"""Standard taxonomies and custom-concept classification."""

from __future__ import annotations

import urllib.parse


STANDARD_TAXONOMIES = {
    "us-gaap", "ifrs-full", "ifrs", "dei", "srt", "country", "currency",
    "exch", "stpr", "naics", "sic", "invest", "us-roles", "us-types",
    "utr", "xbrli", "num", "nonnum", "iso4217",
}


STANDARD_NAMESPACE_HOSTS = {
    "xbrl.sec.gov", "fasb.org", "xbrl.fasb.org", "xbrl.ifrs.org",
    "xbrl.org", "www.xbrl.org", "xbrl.us", "www.xbrl.us",
    "w3.org", "www.w3.org", "xbrl.iasb.org",
}


def is_standard_namespace(uri: str) -> bool | None:
    """
    Classify a namespace URI as standard, custom, or unknown.

    None means "cannot tell from the URI", which is the signal to fall back to
    the prefix. Anything else is decided by the publishing host, because that
    is what actually identifies the taxonomy.
    """
    uri = (uri or "").strip()
    if not uri:
        return None
    host = (urllib.parse.urlsplit(uri).hostname or "").lower()
    if not host:
        return None
    return host in STANDARD_NAMESPACE_HOSTS or host.endswith(".xbrl.org")


def is_custom_concept(qname: str, namespace_uri: str = "") -> bool:
    """
    True when a concept comes from a company extension taxonomy.

    The namespace URI decides when it is available. The prefix is a fallback
    for the Inline path when the document declares no namespace we can see,
    and is weaker evidence: prefixes are aliases, not identities.
    """
    standard = is_standard_namespace(namespace_uri)
    if standard is not None:
        return not standard
    prefix = qname.split(":", 1)[0].lower() if ":" in qname else ""
    return bool(prefix) and prefix not in STANDARD_TAXONOMIES
