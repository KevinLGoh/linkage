"""Fetch from the public data hosts the pipeline uses besides SEC: the Kenneth French Data Library for returns and industry
definitions, GLEIF for the ISO 20275 legal forms and its LEI register, and the Unicode CLDR release for place names.

Kept apart from `sources/sec`, which fetches sec.gov and nothing else and owns SEC's rate budget. A URL on any other host
is refused, and a redirect off these hosts is not followed. The client names itself as this project and sends nothing about its
user. Nothing is cached here: a caller saves what it fetched, with its hash, so a run can be repeated from disk.
"""

from __future__ import annotations

import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from ..core.errors import LinkgraphError, SecurityError

HOSTS = frozenset({"mba.tuck.dartmouth.edu", "www.gleif.org", "api.gleif.org", "raw.githubusercontent.com"})
USER_AGENT = "linkgraph-research"
MAX_BYTES = 200_000_000
TIMEOUT_SECONDS = 60
MINIMUM_INTERVAL_SECONDS = 0.5      # between any two requests of this process
_lock = threading.Lock()
_last = 0.0


def assert_public_url(url: str) -> str:
    """The URL, if it is https on one of HOSTS.

    Raises:
        SecurityError: it is not.
    """
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in HOSTS or parts.username or parts.port not in (None, 443):
        raise SecurityError(f"{url!r} is not an https address on one of {sorted(HOSTS)}")
    return url


class _SameHostsRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        assert_public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(request: urllib.request.Request) -> bytes:
    # An explicit ProxyHandler({}) replaces the default one, which would route requests through any configured proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _SameHostsRedirectHandler)
    with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise LinkgraphError(f"{request.full_url} sent more than {MAX_BYTES:,} bytes, so it is not read")
    return raw


def fetch(url: str, *, retries: int = 3) -> bytes:
    """The bytes at `url`. A refusal for too many requests, or a server error, is tried again after a pause, up to
    `retries` times.

    Raises:
        SecurityError: the URL is not on one of HOSTS.
        LinkgraphError: the request failed.
    """
    global _last
    assert_public_url(url)
    # Some hosts leave a request with no Accept header unanswered; this is the header curl sends.
    sent = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    for attempt in range(retries + 1):
        with _lock:
            wait = _last + MINIMUM_INTERVAL_SECONDS - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            _last = time.monotonic()
        try:
            return _open(urllib.request.Request(url, headers=sent))
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == retries:
                raise LinkgraphError(f"{url} answered {exc.code} {exc.reason}") from exc
            time.sleep(min(60.0, 5.0 * 2 ** attempt))
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt == retries:
                raise LinkgraphError(f"{url} could not be fetched ({exc})") from exc
            time.sleep(min(60.0, 5.0 * 2 ** attempt))
    raise LinkgraphError(f"{url} could not be fetched")
