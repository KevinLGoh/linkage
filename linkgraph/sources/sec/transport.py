"""SEC transport.

Security posture, because this package is driven by an LLM: only https://*.sec.gov may be fetched, and agents never
supply raw URLs. The transport reads the cache through its module object (`_cache.<name>`), never a captured
from-import, so the cache's configuration and helpers stay single patch seams (design section 4, edit 2)."""

from __future__ import annotations

import email.utils
import gzip
import http.client
import json
import math
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import timezone
from typing import Any, Callable

from ...core.errors import LinkgraphError, SecurityError, SecWaitError
from . import cache as _cache

# The shape of the function every SEC request goes through: (url, *, read_cache, write_cache, retries) -> (body, from_cache).
Fetch = Callable[..., "tuple[bytes, bool]"]

try:
    import fcntl  # POSIX only
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

# ---------------------------------------------------------------- config

SEC_HOSTS = {"sec.gov", "www.sec.gov", "data.sec.gov"}

# SEC's ceiling is 10 req/s aggregated across every process using your IP.
# Default 5 leaves headroom for parallel agents. Raise only if you are the
# sole client.
SEC_MAX_RPS = 10.0  # SEC's published ceiling, aggregated across your whole IP
MAX_RPS = min(float(os.environ.get("SEC_MAX_RPS", "5")), SEC_MAX_RPS)
MIN_INTERVAL = 1.0 / MAX_RPS if MAX_RPS > 0 else 1.0 / SEC_MAX_RPS

# HTTP1 (v2.31): a valid server Retry-After is waited in full up to this
# ceiling; above it the request fails instead of retrying early.
RETRY_AFTER_MAX = 300.0
# The frozen cap on the locally computed backoff component (unchanged).
LOCAL_BACKOFF_CAP = 60.0


# ---------------------------------------------------------------- URL allowlist

def assert_sec_url(url: str) -> str:
    """
    Reject anything that is not plain HTTPS to an sec.gov host.

    This is the SSRF boundary. Without it, a prompt-injected agent could aim
    the fetcher at localhost, cloud metadata endpoints, or an attacker's host.
    """
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https":
        raise SecurityError(f"Only https is allowed, got {parts.scheme!r}")
    if parts.username or parts.password:
        raise SecurityError("Credentials in URL are not allowed")
    host = (parts.hostname or "").lower()
    if host not in SEC_HOSTS and not host.endswith(".sec.gov"):
        raise SecurityError(f"Host {host!r} is not an sec.gov host")
    if parts.port not in (None, 443):
        raise SecurityError(f"Port {parts.port} is not allowed")
    return url


# ---------------------------------------------------------------- how long a caller will wait

class _Patience:
    """What is left of the time one piece of work will spend waiting for SEC."""

    def __init__(self, seconds: float) -> None:
        self.left = max(0.0, float(seconds))


class _Waiting(threading.local):
    """The limit on waiting that the thread now running is under, or None. A thread's own, so that one request's limit
    is never another's: a server answers each request on a thread of its own, start to finish."""
    limit: _Patience | None = None

    def get(self) -> _Patience | None:
        return self.limit


_patience = _Waiting()


class patience:
    """`with patience(seconds):` Within the block, requests to SEC wait no more than `seconds` in all for SEC to take them.

    A request waits in two places: for its turn under the rate limit, and between tries when SEC refuses or cannot be
    reached. Left alone it waits as long as it is told to, which is right for a command someone is running and waiting
    on: SEC's Retry-After is kept in full up to RETRY_AFTER_MAX, four times over. It is wrong for a server. Each
    request there holds a thread while it waits, so when SEC stopped answering, every thread the server had was soon
    asleep for minutes, and it answered nothing at all, its own health check included.

    With a limit, a wait that would pass what is left of it is not begun: the request ends at once with SecWaitError,
    which says how long SEC asked for. The time a request takes to be answered is not waiting and is not counted. A
    block inside another has the smaller of the two limits. Nothing changes for a caller that sets none. The limit is
    for the thread that sets it.
    """

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds

    def __enter__(self) -> None:
        self.outer = _patience.limit
        _patience.limit = _Patience(self.seconds if self.outer is None else min(self.seconds, self.outer.left))

    def __exit__(self, *raised: Any) -> None:
        inner, _patience.limit = _patience.limit, self.outer
        if self.outer is not None and inner is not None:
            self.outer.left = min(self.outer.left, inner.left)      # what was waited inside was waited


def _wait(seconds: float, url: str, why: str) -> None:
    """Wait before the next try, or refuse if the caller's patience is less than the wait."""
    limit = _patience.get()
    if limit is not None:
        if seconds > limit.left:
            raise SecWaitError(
                f"SEC is not answering now ({why}), and the next try of {url} is due in {math.ceil(seconds)}s, which is longer than "
                f"this request waits. Try again in about {math.ceil(seconds)} seconds.", math.ceil(seconds))
        limit.left -= seconds
    time.sleep(seconds)


# ---------------------------------------------------------------- HTTP

_thread_lock = threading.Lock()


class _SecOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """
    Re-check the allowlist on every redirect hop.

    urllib follows redirects by default, so validating only the requested URL
    leaves a gap: an sec.gov URL that redirects off-domain would be fetched
    anyway. Agents cannot supply URLs, which makes this low-risk, but the
    documented guarantee is "only sec.gov is fetched" and it should hold.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        assert_sec_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


# No proxy use (CLAUDE.md invariant 6; PX-6). build_opener() would otherwise install the default ProxyHandler, which
# reads the *_proxy environment variables and the operating system's proxy configuration and routes requests (with any
# proxy credentials) through them. An explicit ProxyHandler({}) replaces that default and names no proxy for any scheme.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _SecOnlyRedirectHandler)


def _user_agent() -> str:
    ua = os.environ.get("SEC_USER_AGENT", "")
    if not ua or "@" not in ua:
        raise LinkgraphError(
            "SEC requires a declaring User-Agent containing a contact email.\n"
            'Set it with:  export SEC_USER_AGENT="Your Name your.email@example.com"'
        )
    return ua


def _throttle() -> None:
    """
    Global rate limit shared across processes where `fcntl` is available; the
    fallback below coordinates threads within one process only.

    SEC's limit applies to your IP in aggregate, not per worker, so a
    thread-only lock under-counts as soon as you run more than one agent.
    A file lock held across the sleep serialises every process on the box.
    """
    if MIN_INTERVAL <= 0:
        return
    if fcntl is None:  # pragma: no cover
        with _thread_lock:
            time.sleep(MIN_INTERVAL)
        return

    _cache.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = _cache.CACHE_DIR / "rate_limit.lock"
    # Requests take their turns one at a time, so a request's wait here is as long as the queue in front of it. A
    # caller with a limit on its waiting (patience) leaves the queue when the limit is reached.
    limit = _patience.get()
    queued = time.monotonic()
    if limit is None:
        _thread_lock.acquire()
    elif not _thread_lock.acquire(timeout=limit.left):
        limit.left = 0.0
        raise SecWaitError("Requests to SEC are queued under its rate limit for longer than this request waits. "
                           "Try again in a few seconds.", math.ceil(MIN_INTERVAL * 10))
    try:
        if limit is not None:
            limit.left = max(0.0, limit.left - (time.monotonic() - queued))
        with open(stamp, "a+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                fh.seek(0)
                raw = fh.read().strip()
                last = float(raw) if raw else 0.0
                wait = MIN_INTERVAL - (time.time() - last)
                if wait > 0:
                    time.sleep(wait)
                fh.seek(0)
                fh.truncate()
                fh.write(str(time.time()))
                fh.flush()
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)
    finally:
        _thread_lock.release()



def _parse_retry_after(value: str | None, now: float) -> float | None:
    """
    RFC 9110 section 10.2.3: Retry-After = HTTP-date / delay-seconds.

    Returns a non-negative delay in seconds, or None when the header is
    absent or unparseable (the caller then falls back to the local backoff,
    as before v2.31). `now` is time.time(), so tests can mock one clock.
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        seconds = float(text)
    except ValueError:
        seconds = None
    if seconds is not None:
        if not math.isfinite(seconds):
            return None
        return max(0.0, seconds)
    try:
        at = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if at is None:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return max(0.0, at.timestamp() - now)


def _retry_after_delay(*, attempt: int, retry_after: str | None, now: float,
                       url: str, status: int) -> float:
    """
    Delay before the next attempt. The local backoff is exactly the pre-v2.31
    schedule (1.5 * 2**attempt, capped at 60 s). A valid server-provided
    delay takes precedence when it is longer, is waited in full up to
    RETRY_AFTER_MAX, and above that ceiling the request is refused rather
    than retried early.
    """
    local = min(1.5 * (2 ** attempt), LOCAL_BACKOFF_CAP)
    hint = _parse_retry_after(retry_after, now)
    if hint is None:
        return local
    if hint > RETRY_AFTER_MAX:
        raise LinkgraphError(
            f"Server-requested retry delay of {hint:.0f}s exceeds the configured maximum of "
            f"{RETRY_AFTER_MAX:.0f}s: {url} (HTTP {status}, Retry-After: {retry_after!r})"
        )
    return max(local, hint)


def _http_get(url: str, *, read_cache: bool, write_cache: bool, retries: int) -> tuple[bytes, bool]:
    """Body of http_get; returns (raw, from_cache)."""
    assert_sec_url(url)

    # Checked before the cache is consulted, not after. SEC requires a contact
    # in the User-Agent, and a warm cache used to satisfy the request without
    # ever reaching this gate: the first run of a compliance check would pass
    # with SEC_USER_AGENT unset purely because an earlier run had already fetched the
    # ticker file. No request was made, so nothing was non-compliant, but the
    # check recorded a false pass. The gate is now unconditional, so it means
    # the same thing on a cold and a warm cache.
    user_agent = _user_agent()

    cached = _cache._cache_path(url)
    if read_cache:
        hit = _cache._read_fresh_cache(cached)
        if hit is not None:
            return hit, True

    # Only advertise gzip, since that is the only encoding decoded below.
    headers = {"User-Agent": user_agent, "Accept-Encoding": "gzip"}

    last: Exception | None = None
    for attempt in range(retries):
        _throttle()
        try:
            req = urllib.request.Request(url, headers=headers)
            with _opener.open(req, timeout=60) as resp:
                raw = resp.read()
                if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
                    raw = gzip.decompress(raw)
            if write_cache:
                _cache._commit_cache(cached, raw)
            return raw, False
        except urllib.error.HTTPError as exc:
            last = exc
            # The HTTPError owns the error response. Its status and Retry-After header are read here and its body never
            # is, so it is closed on every path out of this handler rather than left to the garbage collector (Python
            # 3.14 reports that as "Implicitly cleaning up <HTTPError ...>"). str(exc) needs no open response.
            try:
                if exc.code == 404:
                    raise LinkgraphError(f"Not found: {url}") from exc
                if exc.code in (403, 429) or exc.code >= 500:
                    header = exc.headers.get("Retry-After") if exc.headers else None
                    try:
                        delay = _retry_after_delay(attempt=attempt, retry_after=header,
                                                   now=time.time(), url=url, status=exc.code)
                        _wait(delay, url, f"HTTP {exc.code}" + (f", Retry-After: {header}" if header else ""))
                    except LinkgraphError as refused:
                        raise refused from exc
                    continue
                raise LinkgraphError(f"HTTP {exc.code} for {url}") from exc
            finally:
                exc.close()
        except (urllib.error.URLError, TimeoutError, OSError,
                http.client.HTTPException) as exc:
            # http.client.HTTPException is NOT an OSError. IncompleteRead is
            # the one that matters: a truncated response on a large body, such
            # as the Company Facts JSON, raised straight through the retry loop
            # and out of the CLI as a traceback rather than an LinkgraphError.
            # Transient, retryable, and previously fatal.
            last = exc
            _wait(1.5 * (2 ** attempt), url, f"it could not be reached: {exc}")

    raise LinkgraphError(f"Failed after {retries} attempts: {url} ({last})")


def wrap_fetch(wrapper: Callable[[Fetch], Fetch]) -> Callable[[], None]:
    """Put `wrapper(fetch)` around every SEC request this process makes from now on. Returns a function that takes it
    off again.

    `fetch` is the one function every request goes through, called as fetch(url, read_cache=..., write_cache=...,
    retries=...) and returning (body, from_cache). The wrapper decides when and how to call it, which is how an
    application gives some URLs a shorter cache lifetime than CACHE_TTL. It cannot widen what is fetched: the
    allowlist, the User-Agent check and the throttle are inside `fetch`. This is the supported way to do it: an
    application should not assign to this module's names itself.
    """
    global _http_get
    before = _http_get
    _http_get = wrapper(before)

    def unwrap() -> None:
        global _http_get
        _http_get = before

    return unwrap


def http_get(url: str, *, use_cache: bool = True, retries: int = 4) -> bytes:
    """GET from SEC with allowlist, throttle, Retry-After handling and cache."""
    return _http_get(url, read_cache=use_cache, write_cache=use_cache, retries=retries)[0]


def _decode_json(raw: bytes) -> Any:
    return json.loads(raw.decode("utf-8", errors="replace"))


# The one parse kept for a caller that asked for it, as (url, raw, parsed).
_kept: tuple[str, bytes, Any] | None = None


def _http_get_json_bytes(url: str, *, use_cache: bool = True, retries: int = 4,
                         keep_parsed: bool = False) -> tuple[bytes, Any]:
    """
    (raw, parsed) from one read, so a caller can hash exactly what was parsed.

    HTTP1 (v2.31): a decode failure attributable to a fresh cached entry
    invalidates that entry and performs exactly one refetch with the cache
    read skipped (the write is kept). A second failure ends as LinkgraphError.
    A decode failure on fetched bytes keeps the pre-v2.31 behaviour.

    With keep_parsed, the body is still read on every call, through the cache or from SEC as without it, but while it
    is byte for byte the body last parsed for `url` that parse is returned again, as the same object, which the caller
    must not change. One parse is kept, so only one URL should ask for it: the ticker file, whose 10,000 rows took 6 ms
    to parse on every lookup.
    """
    global _kept
    raw, from_cache = _http_get(url, read_cache=use_cache, write_cache=use_cache, retries=retries)
    kept = _kept
    if keep_parsed and kept is not None and kept[0] == url and kept[1] == raw:
        return raw, kept[2]
    try:
        parsed = _decode_json(raw)
    except ValueError:
        if not from_cache:
            raise
    else:
        if keep_parsed:
            _kept = (url, raw, parsed)
        return raw, parsed
    _cache._invalidate_cache(url)
    raw, _ = _http_get(url, read_cache=False, write_cache=use_cache, retries=retries)
    try:
        return raw, _decode_json(raw)
    except ValueError as exc:
        raise LinkgraphError(
            f"Response from {url} is not valid JSON after refetch (the cached copy was discarded): {exc}"
        ) from exc


def http_get_json(url: str, **kw: Any) -> Any:
    return _http_get_json_bytes(url, **kw)[1]
