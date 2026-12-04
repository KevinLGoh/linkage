"""Read optional logo assets and company details from saved SEC records."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import ParseResult, urlparse
from xml.etree import ElementTree


_IMAGE_TYPES = {".png": "image/png", ".webp": "image/webp", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".svg": "image/svg+xml"}
_COVER_FACTS = {"entityaddresscityortown", "entityaddressstateorprovince", "entityaddresscountry", "tradingsymbol", "securityexchangename"}


def load_logos(path: Path, companies: Mapping[str, set[str]], filings: Mapping[str, Mapping[str, Any]]
               ) -> tuple[dict[str, dict[str, str]], list[str]]:
    """Keep verified filing-to-press sources, bundling only assets that match the reviewed bytes."""
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, ["Company logo catalogue could not be read. Using initials."]
    if not isinstance(entries, dict):
        return {}, ["Company logo catalogue must map company IDs to source records. Using initials."]
    root = path.resolve().parent
    filings_by_url = {filing.get("url"): filing for filing in filings.values() if filing.get("url")}
    logos, warnings = {}, []
    for key in sorted(companies.keys() & entries.keys()):
        entry = entries[key]
        try:
            source = _logo_source(entry, companies[key], filings_by_url)
        except (OSError, ValueError):
            warnings.append(f"Company logo for {key}: could not verify the filing and official site.")
            continue
        try:
            source["image"] = _logo_image(root, entry.get("asset"), entry.get("sha256"))
        except (OSError, ValueError):
            warnings.append(f"Company logo for {key}: using initials until the reviewed image is available.")
        logos[key] = source
    return logos, warnings


_SOURCE_FIELDS = ("filing", "filing_website", "official_site", "brand_page", "logo_url", "company_domain")
_COMPANY_FORMS = ("10-K", "10-Q", "8-K", "20-F", "40-F", "6-K")


def _site(value: str, https: bool = True) -> ParseResult:
    url = urlparse(value)
    if (url.scheme not in (("https",) if https else ("http", "https")) or not url.hostname
            or url.username is not None or url.password is not None or url.port is not None):
        raise ValueError("Invalid website URL.")
    return url


def _logo_source(entry: Any, ciks: set[str], filings: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
    if not isinstance(entry, dict) or not all(isinstance(entry.get(field), str) and entry[field] for field in _SOURCE_FIELDS):
        raise ValueError("Incomplete logo source.")
    filing = _site(entry["filing"])
    cik = re.match(r"/Archives/edgar/data/(\d{1,10})/", filing.path, re.IGNORECASE)
    if filing.hostname != "www.sec.gov" or not cik or cik[1].zfill(10) not in ciks:
        raise ValueError("Filing is not from this company.")
    record = filings.get(entry["filing"]) or {}
    primary = next((file for file in record.get("files", []) if file.get("url") == entry["filing"] and file.get("path")
                    and str(file.get("type", "")).startswith(_COMPANY_FORMS)), None)
    if not primary:
        raise ValueError("Company filing is not in the saved manifest.")
    named = _site(entry["filing_website"], https=False)
    official = _site(entry["official_site"])
    press = _site(entry["brand_page"])
    _site(entry["logo_url"])
    domain = entry["company_domain"].lower()
    if not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", domain) or not all(
            site.hostname == domain or site.hostname.endswith(f".{domain}") for site in (named, official, press)):
        raise ValueError("The filing, destination and brand page must use the reviewed company domain.")
    address = named.netloc + named.path.rstrip("/")
    if named.query:
        address += f"?{named.query}"
    pattern = re.compile(rf"(?<![\w.@/:-])(?:https?://)?{re.escape(address)}(?![\w@-]|\.[\w-])", re.IGNORECASE)
    if not _filing_names_website(Path(primary["path"]), pattern):
        raise ValueError("The saved filing does not name this website.")
    return {field: entry[field] for field in _SOURCE_FIELDS}


class _WebsiteMention(HTMLParser):
    def __init__(self, pattern: re.Pattern[str]) -> None:
        super().__init__()
        self.pattern = pattern
        self.found = False
        self.hidden = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "ix:hidden", "ix:header"}:
            self.hidden.add(tag)
        if not self.hidden and tag == "a":
            self.handle_data(dict(attrs).get("href") or "")

    def handle_endtag(self, tag: str) -> None:
        self.hidden.discard(tag)

    def handle_data(self, data: str) -> None:
        if not self.hidden and self.pattern.search(data):
            self.found = True


def _filing_names_website(path: Path, pattern: re.Pattern[str]) -> bool:
    parser = _WebsiteMention(pattern)
    with path.open(encoding="utf-8", errors="replace") as stream:
        while chunk := stream.read(65_536):
            parser.feed(chunk)
            if parser.found:
                return True
        parser.close()
    return parser.found


def _logo_image(root: Path, name: Any, digest: Any) -> str:
    if not isinstance(name, str) or not isinstance(digest, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
        raise ValueError("Missing reviewed logo asset or SHA-256 digest.")
    relative = Path(name)
    asset = (root / relative).resolve()
    media = _IMAGE_TYPES.get(asset.suffix.lower())
    if relative.is_absolute() or not asset.is_relative_to(root) or media is None:
        raise ValueError("Unsupported company logo path.")
    with asset.open("rb") as stream:
        content = stream.read(256_001)
    if not content or len(content) > 256_000 or hashlib.sha256(content).hexdigest() != digest.lower():
        raise ValueError("Company logo does not match the reviewed image.")
    if not _image_matches_type(content, media):
        raise ValueError("Company logo contents do not match the file type.")
    return f"data:{media};base64,{base64.b64encode(content).decode('ascii')}"


def _image_matches_type(content: bytes, media: str) -> bool:
    if media == "image/png":
        return content.startswith(b"\x89PNG\r\n\x1a\n")
    if media == "image/jpeg":
        return content.startswith(b"\xff\xd8\xff")
    if media == "image/webp":
        return content[:4] == b"RIFF" and content[8:12] == b"WEBP"
    if b"<!DOCTYPE" in content or b"<!ENTITY" in content:
        return False
    try:
        return ElementTree.fromstring(content).tag == "{http://www.w3.org/2000/svg}svg"
    except (ElementTree.ParseError, ValueError):
        return False


def sec_reference(record: Mapping[str, Any]) -> dict[str, Any]:
    """Keep the saved business-office city and the exchange paired with each reported ticker."""
    address = (record.get("addresses") or {}).get("business") or {}
    city = (address.get("city") or "").strip()
    region = (address.get("stateOrCountryDescription") or address.get("stateOrCountry") or "").strip()
    return {key: value for key, value in {
        "office": ", ".join(part for part in (city, region) if part) if city else "",
        "listings": _pairs(record.get("tickers") or [], record.get("exchanges") or []),
        "industry": record.get("sicDescription"),
    }.items() if value}


def _pairs(tickers: list[str], exchanges: list[str]) -> list[tuple[str, str]]:
    if len(tickers) != len(exchanges):
        return []
    return list(dict.fromkeys((ticker.strip(), exchange.strip()) for ticker, exchange in zip(tickers, exchanges)
                              if isinstance(ticker, str) and ticker.strip() and isinstance(exchange, str) and exchange.strip()))


class _Cover(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.facts: dict[str, dict[str, list[str]]] = {}
        self.fact: tuple[str, str, list[str]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "ix:nonnumeric":
            return
        fields = dict(attrs)
        prefix, _, name = (fields.get("name") or "").lower().partition(":")
        if prefix == "dei" and name in _COVER_FACTS:
            self.fact = fields.get("contextref") or "", name, []

    def handle_data(self, text: str) -> None:
        if self.fact:
            self.fact[2].append(text)

    def handle_endtag(self, tag: str) -> None:
        if tag == "ix:nonnumeric" and self.fact:
            context, name, parts = self.fact
            self.fact = None
            value = " ".join("".join(parts).split())
            if value:
                self.facts.setdefault(context, {}).setdefault(name, []).append(value)


def filing_profile(filing: Mapping[str, Any]) -> dict[str, Any]:
    """Extract the principal office and listings from a saved annual filing cover when its DEI facts are present."""
    url = urlparse(filing.get("url") or "")
    cik = re.match(r"/Archives/edgar/data/(\d{1,10})/", url.path, re.IGNORECASE)
    if url.scheme != "https" or url.netloc != "www.sec.gov" or not cik:
        return {}
    primary = next((file for file in filing.get("files", []) if file.get("url") == url.geturl() and file.get("path")
                    and str(file.get("type", "")).startswith(("10-K", "20-F", "40-F"))), None)
    if not primary:
        return {}
    cover = _Cover()
    try:
        with Path(primary["path"]).open(encoding="utf-8", errors="replace") as stream:
            cover.feed(stream.read(384_000))
            cover.close()
    except (OSError, ValueError, AssertionError):
        return {}
    offices = set()
    listings = []
    for facts in cover.facts.values():
        city = facts.get("entityaddresscityortown", [])
        if city:
            offices.add(", ".join(dict.fromkeys([city[0], *facts.get("entityaddressstateorprovince", [])[:1],
                                                    *facts.get("entityaddresscountry", [])[:1]])))
        listings.extend(_pairs(facts.get("tradingsymbol", []), facts.get("securityexchangename", [])))
    result: dict[str, Any] = {}
    if len(offices) == 1:
        result["office"] = next(iter(offices))
    if listings:
        result["listings"] = list(dict.fromkeys(listings))
    if result:
        result["cik"] = cik[1].zfill(10)
    return result
