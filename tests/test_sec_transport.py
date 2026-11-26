"""Characterisation tests for the SEC transport and its cache. The network is stubbed: no test opens a connection."""

from __future__ import annotations

import email.message
import email.utils
import gzip
import hashlib
import http.client
import io
import json
import os
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from linkgraph.core.errors import CacheIntegrityError, LinkgraphError, SecurityError
from linkgraph.sources.sec import cache as _cache
from linkgraph.sources.sec import transport

URL = "https://www.sec.gov/files/company_tickers.json"
AGENT = "Test Agent test@example.com"


class FakeClock:
    """Stands in for the `time` module inside transport: sleeping is recorded and moves the clock on."""

    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class Response:
    def __init__(self, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.body = body
        self.headers = email.message.Message()
        for name, value in (headers or {}).items():
            self.headers[name] = value

    def read(self) -> bytes:
        return self.body

    def __enter__(self) -> Response:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def http_error(code: int, retry_after: str | None = None) -> urllib.error.HTTPError:
    headers = email.message.Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError(URL, code, "error", headers, io.BytesIO(b""))


class TransportTestCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cache_dir = Path(folder.name)
        self.clock = FakeClock()
        self.opener = mock.Mock()
        self.opener.open.side_effect = AssertionError("no reply was scripted")
        refused = OSError("network access is disabled in these tests")
        for patcher in (
            mock.patch.object(_cache, "CACHE_DIR", self.cache_dir),
            mock.patch.object(_cache, "CACHE_TTL", 3600),
            mock.patch.object(_cache, "_pruned_at", float("-inf")),
            mock.patch.object(transport, "MIN_INTERVAL", 0.2),
            mock.patch.object(transport, "time", self.clock),
            mock.patch.object(transport, "_opener", self.opener),
            mock.patch.object(transport, "_kept", None),
            mock.patch.dict(os.environ, {"SEC_USER_AGENT": AGENT}),
            mock.patch("socket.socket.connect", side_effect=refused),
            mock.patch("socket.create_connection", side_effect=refused),
            mock.patch("socket.getaddrinfo", side_effect=refused),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def serve(self, *replies: object) -> None:
        self.opener.open.side_effect = list(replies)

    def next_case(self) -> None:
        """Start a subtest after the throttle interval has passed, with no sleeps recorded."""
        self.clock.now += 1.0
        self.clock.sleeps.clear()

    @property
    def fetches(self) -> int:
        return self.opener.open.call_count


class AllowlistTest(TransportTestCase):
    def test_rejects_urls_outside_https_sec_gov(self) -> None:
        for url in ("http://www.sec.gov/x", "ftp://www.sec.gov/x", "https://user:pw@www.sec.gov/x",
                    "https://user@www.sec.gov/x", "https://example.com/x", "https://sec.gov.example.com/x",
                    "https://notsec.gov/x", "https://169.254.169.254/latest", "https://www.sec.gov:8443/x",
                    "https://www.sec.gov:80/x"):
            with self.subTest(url=url), self.assertRaises(SecurityError):
                transport.assert_sec_url(url)

    def test_accepts_sec_gov_hosts(self) -> None:
        for url in ("https://www.sec.gov/files/company_tickers.json", "https://data.sec.gov/submissions/CIK0000320193.json",
                    "https://sec.gov/x", "https://efts.sec.gov/x", "https://WWW.SEC.GOV/x", "https://www.sec.gov:443/x"):
            with self.subTest(url=url):
                self.assertEqual(transport.assert_sec_url(url), url)

    def test_http_get_checks_the_url_before_anything_else(self) -> None:
        del os.environ["SEC_USER_AGENT"]
        with self.assertRaises(SecurityError):
            transport.http_get("https://example.com/x")
        self.assertEqual(self.fetches, 0)

    def test_redirects_are_checked(self) -> None:
        handler = transport._SecOnlyRedirectHandler()
        req = urllib.request.Request(URL)
        with self.assertRaises(SecurityError):
            handler.redirect_request(req, None, 302, "Found", {}, "https://example.com/x")
        followed = handler.redirect_request(req, None, 302, "Found", {}, "https://data.sec.gov/y")
        self.assertEqual(followed.full_url, "https://data.sec.gov/y")


class UserAgentTest(TransportTestCase):
    def test_missing_user_agent(self) -> None:
        del os.environ["SEC_USER_AGENT"]
        with self.assertRaises(LinkgraphError) as caught:
            transport.http_get(URL)
        self.assertNotIsInstance(caught.exception, SecurityError)
        self.assertIn("SEC_USER_AGENT", str(caught.exception))
        self.assertEqual(self.fetches, 0)

    def test_user_agent_without_email(self) -> None:
        for value in ("", "Test Agent"):
            os.environ["SEC_USER_AGENT"] = value
            with self.subTest(value=value), self.assertRaises(LinkgraphError):
                transport.http_get(URL)
        self.assertEqual(self.fetches, 0)

    def test_checked_even_when_the_cache_is_warm(self) -> None:
        self.serve(Response(b"body"))
        transport.http_get(URL)
        del os.environ["SEC_USER_AGENT"]
        with self.assertRaises(LinkgraphError):
            transport.http_get(URL)

    def test_request_headers(self) -> None:
        self.serve(Response(b"body"))
        transport.http_get(URL)
        req = self.opener.open.call_args.args[0]
        self.assertEqual(req.full_url, URL)
        self.assertEqual(req.get_header("User-agent"), AGENT)
        self.assertEqual(req.get_header("Accept-encoding"), "gzip")
        self.assertEqual(self.opener.open.call_args.kwargs, {"timeout": 60})

    def test_gzip_body_is_decoded(self) -> None:
        self.serve(Response(gzip.compress(b"plain"), {"Content-Encoding": "gzip"}))
        self.assertEqual(transport.http_get(URL), b"plain")


class ThrottleTest(TransportTestCase):
    def stamp(self) -> Path:
        return self.cache_dir / "rate_limit.lock"

    def test_first_call_does_not_wait_and_records_the_time(self) -> None:
        transport._throttle()
        self.assertEqual(self.clock.sleeps, [])
        self.assertEqual(float(self.stamp().read_text()), self.clock.now)
        self.assertFalse(transport._thread_lock.locked())

    def test_calls_are_spaced_by_min_interval(self) -> None:
        transport._throttle()
        self.clock.now += 0.05
        transport._throttle()
        self.assertEqual(len(self.clock.sleeps), 1)
        self.assertAlmostEqual(self.clock.sleeps[0], 0.15)
        transport._throttle()
        self.assertEqual(len(self.clock.sleeps), 2)
        self.assertAlmostEqual(self.clock.sleeps[1], 0.2)
        self.clock.now += 0.5
        transport._throttle()
        self.assertEqual(len(self.clock.sleeps), 2)
        self.assertFalse(transport._thread_lock.locked())

    def test_honours_a_stamp_left_by_another_process(self) -> None:
        self.stamp().write_text(str(self.clock.now - 0.15))
        transport._throttle()
        self.assertEqual(len(self.clock.sleeps), 1)
        self.assertAlmostEqual(self.clock.sleeps[0], 0.05)

    def test_no_interval_means_no_throttle(self) -> None:
        with mock.patch.object(transport, "MIN_INTERVAL", 0.0):
            transport._throttle()
        self.assertEqual(self.clock.sleeps, [])
        self.assertFalse(self.stamp().exists())

    def test_back_to_back_fetches_are_paced(self) -> None:
        self.serve(Response(b"a"), Response(b"b"))
        transport.http_get(URL, use_cache=False)
        transport.http_get(URL, use_cache=False)
        self.assertEqual(len(self.clock.sleeps), 1)
        self.assertAlmostEqual(self.clock.sleeps[0], 0.2)


class RetryTest(TransportTestCase):
    def test_retryable_statuses_back_off_then_succeed(self) -> None:
        for code in (403, 429, 500, 503):
            with self.subTest(code=code):
                self.next_case()
                self.serve(http_error(code), http_error(code), Response(b"ok"))
                self.assertEqual(transport.http_get(URL, use_cache=False), b"ok")
                self.assertEqual(self.clock.sleeps, [1.5, 3.0])

    def test_gives_up_after_the_last_attempt_has_waited(self) -> None:
        self.serve(*[http_error(500) for _ in range(4)])
        with self.assertRaises(LinkgraphError) as caught:
            transport.http_get(URL)
        self.assertIn(f"Failed after 4 attempts: {URL}", str(caught.exception))
        self.assertEqual(self.clock.sleeps, [1.5, 3.0, 6.0, 12.0])
        self.assertEqual(self.fetches, 4)
        self.assertFalse((self.cache_dir / "http").exists())

    def test_retries_argument(self) -> None:
        self.serve(http_error(429), http_error(429))
        with self.assertRaisesRegex(LinkgraphError, "Failed after 2 attempts"):
            transport.http_get(URL, retries=2)
        self.assertEqual(self.clock.sleeps, [1.5, 3.0])

    def test_retry_after_seconds_when_longer_than_the_backoff(self) -> None:
        self.serve(http_error(503, "10"), http_error(503, "1"), Response(b"ok"))
        transport.http_get(URL)
        self.assertEqual(self.clock.sleeps, [10.0, 3.0])

    def test_retry_after_http_date(self) -> None:
        self.serve(http_error(429, email.utils.formatdate(self.clock.now + 20, usegmt=True)), Response(b"ok"))
        transport.http_get(URL)
        self.assertEqual(self.clock.sleeps, [20.0])

    def test_unparseable_retry_after_falls_back_to_the_backoff(self) -> None:
        self.serve(http_error(429, "soon"), http_error(429, "nan"), Response(b"ok"))
        transport.http_get(URL)
        self.assertEqual(self.clock.sleeps, [1.5, 3.0])

    def test_retry_after_above_the_maximum_fails_at_once(self) -> None:
        self.serve(http_error(429, "301"), Response(b"ok"))
        with self.assertRaisesRegex(LinkgraphError, "exceeds the configured maximum of 300s") as caught:
            transport.http_get(URL)
        self.assertIsInstance(caught.exception.__cause__, urllib.error.HTTPError)
        self.assertEqual(self.clock.sleeps, [])
        self.assertEqual(self.fetches, 1)

    def test_retry_after_at_the_maximum_is_waited(self) -> None:
        self.serve(http_error(429, "300"), Response(b"ok"))
        transport.http_get(URL)
        self.assertEqual(self.clock.sleeps, [300.0])

    def test_local_backoff_is_capped(self) -> None:
        delay = transport._retry_after_delay(attempt=10, retry_after=None, now=0.0, url=URL, status=500)
        self.assertEqual(delay, 60.0)

    def test_not_found_and_other_client_errors_are_not_retried(self) -> None:
        for code, message in ((404, f"Not found: {URL}"), (400, f"HTTP 400 for {URL}"), (401, f"HTTP 401 for {URL}")):
            with self.subTest(code=code):
                self.next_case()
                self.opener.open.reset_mock()
                self.serve(http_error(code), Response(b"ok"))
                with self.assertRaises(LinkgraphError) as caught:
                    transport.http_get(URL)
                self.assertEqual(str(caught.exception), message)
                self.assertEqual(self.fetches, 1)
                self.assertEqual(self.clock.sleeps, [])

    def test_connection_failures_are_retried(self) -> None:
        for failure in (urllib.error.URLError("down"), TimeoutError("slow"), ConnectionResetError("reset"),
                        http.client.IncompleteRead(b"part", 10)):
            with self.subTest(failure=type(failure).__name__):
                self.next_case()
                self.serve(failure, Response(b"ok"))
                self.assertEqual(transport.http_get(URL, use_cache=False), b"ok")
                self.assertEqual(self.clock.sleeps, [1.5])

    def test_connection_failure_on_every_attempt(self) -> None:
        self.serve(*[urllib.error.URLError("down") for _ in range(3)])
        with self.assertRaisesRegex(LinkgraphError, r"Failed after 3 attempts: .* \(<urlopen error down>\)"):
            transport.http_get(URL, retries=3)
        self.assertEqual(self.clock.sleeps, [1.5, 3.0, 6.0])


class CacheTest(TransportTestCase):
    def body_path(self, url: str = URL) -> Path:
        return _cache._cache_path(url)

    def test_write_then_read(self) -> None:
        self.serve(Response(b"first"), Response(b"second"))
        self.assertEqual(transport.http_get(URL), b"first")
        self.assertEqual(transport.http_get(URL), b"first")
        self.assertEqual(self.fetches, 1)
        body = self.body_path()
        self.assertEqual(body, self.cache_dir / "http" / (hashlib.sha1(URL.encode()).hexdigest() + ".bin"))
        self.assertEqual(body.read_bytes(), b"first")
        self.assertEqual(body.with_suffix(".sha256").read_bytes(),
                         f"sha256 {hashlib.sha256(b'first').hexdigest()} 5\n".encode())

    def test_without_cache_nothing_is_read_or_written(self) -> None:
        self.serve(Response(b"first"), Response(b"second"), Response(b"third"))
        transport.http_get(URL)
        self.assertEqual(transport.http_get(URL, use_cache=False), b"second")
        self.assertEqual(self.body_path().read_bytes(), b"first")
        self.assertEqual(transport.http_get(URL), b"first")
        self.assertEqual(self.fetches, 2)

    def test_entry_older_than_the_ttl_is_refetched(self) -> None:
        self.serve(Response(b"first"), Response(b"second"))
        transport.http_get(URL)
        recent = time.time() - 3600 + 60
        os.utime(self.body_path(), (recent, recent))
        self.assertEqual(transport.http_get(URL), b"first")
        expired = time.time() - 3600 - 1
        os.utime(self.body_path(), (expired, expired))
        self.assertEqual(transport.http_get(URL), b"second")
        self.assertEqual(self.body_path().read_bytes(), b"second")
        self.assertEqual(self.fetches, 2)

    def test_tampered_entry_is_never_served(self) -> None:
        spoilers = {
            "changed body": lambda body: body.write_bytes(b"forged"),
            "emptied body": lambda body: body.write_bytes(b""),
            "missing record": lambda body: body.with_suffix(".sha256").unlink(),
            "malformed record": lambda body: body.with_suffix(".sha256").write_bytes(b"sha256 nonsense\n"),
        }
        for name, spoil in spoilers.items():
            with self.subTest(name):
                _cache._commit_cache(self.body_path(), b"genuine")
                spoil(self.body_path())
                self.serve(Response(b"refetched"))
                with self.assertRaises(CacheIntegrityError):
                    _cache._read_verified_cache(self.body_path())
                self.assertEqual(transport.http_get(URL), b"refetched")
                self.assertEqual(_cache._read_verified_cache(self.body_path()), b"refetched")

    def test_linked_entry_is_never_served(self) -> None:
        elsewhere = self.cache_dir / "elsewhere.bin"
        elsewhere.write_bytes(b"linked")
        body = self.body_path()
        _cache._commit_cache(body, b"linked")
        body.unlink()
        body.symlink_to(elsewhere)
        self.serve(Response(b"fetched"))
        self.assertEqual(transport.http_get(URL), b"fetched")


class HttpGetJsonTest(TransportTestCase):
    def test_parses_the_body(self) -> None:
        self.serve(Response(b'{"a": [1, 2]}'))
        self.assertEqual(transport.http_get_json(URL), {"a": [1, 2]})

    def test_keep_parsed_returns_the_same_object_while_the_bytes_are_unchanged(self) -> None:
        self.serve(Response(b'{"a": 1}'), Response(b'{"a": 2}'))
        first = transport.http_get_json(URL, keep_parsed=True)
        self.assertIs(transport.http_get_json(URL, keep_parsed=True), first)
        self.assertIsNot(transport.http_get_json(URL), first)
        self.assertEqual(transport.http_get_json(URL, use_cache=False, keep_parsed=True), {"a": 2})
        self.assertEqual(self.fetches, 2)

    def test_undecodable_cached_entry_is_discarded_and_refetched_once(self) -> None:
        _cache._commit_cache(_cache._cache_path(URL), b"not json")
        self.serve(Response(b'{"a": 1}'))
        self.assertEqual(transport.http_get_json(URL), {"a": 1})
        self.assertEqual(self.fetches, 1)
        self.assertEqual(_cache._read_verified_cache(_cache._cache_path(URL)), b'{"a": 1}')

    def test_undecodable_refetch_fails(self) -> None:
        _cache._commit_cache(_cache._cache_path(URL), b"not json")
        self.serve(Response(b"still not json"))
        with self.assertRaisesRegex(LinkgraphError, "not valid JSON after refetch"):
            transport.http_get_json(URL)

    def test_undecodable_fetched_body_raises_the_decode_error(self) -> None:
        self.serve(Response(b"not json"))
        with self.assertRaises(json.JSONDecodeError):
            transport.http_get_json(URL)
        self.assertEqual(self.fetches, 1)

    def test_use_cache_false_skips_a_warm_cache(self) -> None:
        self.serve(Response(b'{"a": 1}'), Response(b'{"a": 2}'))
        transport.http_get_json(URL)
        self.assertEqual(transport.http_get_json(URL, use_cache=False), {"a": 2})


if __name__ == "__main__":
    unittest.main()
