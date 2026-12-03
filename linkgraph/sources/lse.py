"""The London Strategic Edge data API (LSE Data), read with the owner's own key.

Requests go to `BASE` with the key from the `LSE_KEY` environment variable in the `X-API-Key` header, and to no other
host: a redirect is refused rather than followed, so the key is never sent anywhere else. Calls run one at a time, since
the API refuses a second download while one is open. A 429 or 503 is waited out for its Retry-After, and an export is
refused when its bytes do not match the `x-checksum-sha256` the API sends with it.

The licence (https://londonstrategicedge.com/licence, read 1 December 2026) allows personal research, publishing results
but not the data, and storing it for one's own use; any organisation needs a licence. It also says the prices are the
provider's own, not official exchange prices, that its sources are not published, and that history may be rebuilt. So
nothing fetched here may be committed, and every file is pinned (`sources.pinned`) so a rebuild is seen, not absorbed.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Mapping

from ..core.errors import LinkgraphError, SecurityError

BASE = "https://download.londonstrategicedge.com/v3/"
KEY_VARIABLE = "LSE_KEY"
CITATION = "London Strategic Edge, LSE Data, https://londonstrategicedge.com/data"
USER_AGENT = "linkgraph-research"
TIMEOUT_SECONDS = 300
MAX_BYTES = 500_000_000
MAX_WAIT_SECONDS = 3600.0       # a daily row allowance resets at 00:00 UTC; past this the run stops instead of waiting


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        raise SecurityError(f"{req.full_url} redirected to {newurl!r}; the key is sent to {BASE} only")


def key() -> str:
    """The owner's key.

    Raises:
        LinkgraphError: `LSE_KEY` is not set.
    """
    value = os.environ.get(KEY_VARIABLE, "").strip()
    if not value:
        raise LinkgraphError(f"set {KEY_VARIABLE} to your own London Strategic Edge key (made on its Data page)")
    return value


def url(route: str, params: Mapping[str, Any]) -> str:
    return BASE + route + "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})


def _wait(exc: urllib.error.HTTPError) -> float:
    try:
        return float(exc.headers.get("Retry-After", "30"))
    except ValueError:
        return 30.0


def get(route: str, params: Mapping[str, Any], *, retries: int = 5) -> tuple[bytes, Mapping[str, str]]:
    """The body and headers of one call.

    Raises:
        LinkgraphError: the API refused it, or kept refusing past `retries`, or asked for a wait over MAX_WAIT_SECONDS.
    """
    address = url(route, params)
    request = urllib.request.Request(address, headers={"X-API-Key": key(), "User-Agent": USER_AGENT, "Accept": "*/*"})
    for attempt in range(retries + 1):
        try:
            # An explicit ProxyHandler({}) replaces the default one, so the API key never passes through a configured proxy.
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
            with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
                raw = response.read(MAX_BYTES + 1)
                headers = {name.lower(): value for name, value in response.headers.items()}
            break
        except urllib.error.HTTPError as exc:
            body = exc.read(2000).decode("utf-8", "replace")
            wait = _wait(exc)
            if exc.code not in (429, 503) or attempt == retries or wait > MAX_WAIT_SECONDS:
                raise LinkgraphError(f"{route} {dict(params)} answered {exc.code}: {body}") from exc
            time.sleep(wait)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt == retries:
                raise LinkgraphError(f"{route} failed: {exc}") from exc
            time.sleep(min(60.0, 5.0 * 2 ** attempt))
    if len(raw) > MAX_BYTES:
        raise LinkgraphError(f"{route} sent more than {MAX_BYTES:,} bytes, so it is not read")
    return raw, headers


def get_json(route: str, params: Mapping[str, Any]) -> Any:
    return json.loads(get(route, params)[0].decode("utf-8"))


def export(route: str, params: Mapping[str, Any]) -> bytes:
    """A file from an export route, checked against the checksum the API sends with it.

    Raises:
        LinkgraphError: the bytes do not match `x-checksum-sha256`.
    """
    raw, headers = get(route, params)
    sent = headers.get("x-checksum-sha256")
    if sent and hashlib.sha256(raw).hexdigest() != sent.lower():
        raise LinkgraphError(f"{route} {dict(params)}: the file does not match the checksum the API sent")
    return raw
