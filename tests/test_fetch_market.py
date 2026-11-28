"""The fetchers of free supporting data, with every request answered by hand: nothing here reaches the network."""

import io
import json
import tempfile
import unittest
import urllib.error
import zipfile
from datetime import date
from pathlib import Path
from unittest import mock

from linkgraph.core.errors import LinkgraphError, SecurityError
from linkgraph.research import fetch_market
from linkgraph.research.sources import read_french
from linkgraph.sources import public

FACTORS = """This file was created using the 202610 CRSP database.

,Mkt-RF,SMB,HML,RF
20260102,    0.50,   -0.10,    0.20,   0.02
20260105,   -0.30,    0.05,   -0.15,   0.02

Copyright 2026 Kenneth R. French
"""
INDUSTRIES = """49 industry portfolios

  Average Value Weighted Returns -- Daily
,Agric,Chips
20260102,    0.10,    1.20
20260105,   -0.20,   -0.80

  Average Equal Weighted Returns -- Daily
,Agric,Chips
20260102,    0.30,    1.00
20260105,   -0.10,   -0.60
"""


def zipped(name: str, text: str) -> bytes:
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w") as archive:
        archive.writestr(name, text)
    return held.getvalue()


class Directory(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name) / "market"
        pause = mock.patch.object(public.time, "sleep")
        pause.start()
        self.addCleanup(pause.stop)


class French(Directory):
    def test_both_files_are_unpacked_pinned_and_read_by_the_existing_reader(self):
        answers = {fetch_market.FRENCH + "F-F_Research_Data_Factors_daily_CSV.zip": zipped("F-F_Research_Data_Factors_daily.CSV", FACTORS),
                   fetch_market.FRENCH + "49_Industry_Portfolios_daily_CSV.zip": zipped("49_Industry_Portfolios_Daily.CSV", INDUSTRIES)}
        with mock.patch.object(public, "fetch", side_effect=lambda url, **_: answers[url]):
            written = fetch_market.fetch_french(self.out)
        manifest = json.loads((self.out / "manifest.json").read_text())
        self.assertEqual(sorted(manifest), ["french_49_industries_daily.csv", "french_factors_daily.csv"])
        self.assertEqual(manifest["french_factors_daily.csv"]["sha256"], written["french_factors_daily.csv"]["sha256"])
        returns = read_french(self.out / "french_factors_daily.csv", self.out / "french_49_industries_daily.csv")
        self.assertEqual((returns.dates, returns.industries), ((date(2026, 1, 2), date(2026, 1, 5)), ("Agric", "Chips")))
        self.assertAlmostEqual(returns.market[0], 0.0052)
        self.assertAlmostEqual(returns.industry[1, 1], -0.008)

    def test_an_answer_that_is_no_archive_or_holds_two_files_is_refused(self):
        with self.assertRaisesRegex(LinkgraphError, "not a zip archive: it is 18 bytes and starts b'<html>moved</html>'"):
            fetch_market.unzip_one(b"<html>moved</html>", "x.zip")
        held = io.BytesIO()
        with zipfile.ZipFile(held, "w") as archive:
            archive.writestr("a.csv", "1")
            archive.writestr("b.csv", "2")
        with self.assertRaisesRegex(LinkgraphError, "2 files"):
            fetch_market.unzip_one(held.getvalue(), "x.zip")


class Fred(Directory):
    def test_a_series_is_pinned_and_read_without_its_missing_days(self):
        with mock.patch.object(public, "fetch", return_value=b"observation_date,DTB3\n2026-01-01,.\n2026-01-02,4.21\n2026-01-05,\n2026-01-06,4.19\n"):
            fetch_market.fetch_fred(self.out)
        self.assertEqual(fetch_market.read_fred(self.out / "fred_dtb3.csv"), {date(2026, 1, 2): 4.21, date(2026, 1, 6): 4.19})

    def test_the_older_header_is_read_too(self):
        self.out.mkdir()
        (self.out / "old.csv").write_text("DATE,DTB3\n2020-01-02,1.5\n")
        self.assertEqual(fetch_market.read_fred(self.out / "old.csv"), {date(2020, 1, 2): 1.5})

    def test_a_page_in_place_of_the_series_is_an_error(self):
        with mock.patch.object(public, "fetch", return_value=b"<html><body>Not found</body></html>"), self.assertRaisesRegex(LinkgraphError, "fred"):
            fetch_market.fetch_fred(self.out)
        with self.assertRaisesRegex(LinkgraphError, "series id"):
            fetch_market.fetch_fred(self.out, "DTB3&x=1")


class Figi(Directory):
    def test_tickers_are_asked_ten_at_a_time_without_a_key_and_each_keeps_its_answer(self):
        asked = []

        def answer(url, *, body, headers):
            asked.append((len(body), headers))
            return json.dumps([{"data": [{"figi": f"BBG{job['idValue']}", "ticker": job["idValue"]}]} if job["idValue"] != "ZZZZ"
                               else {"warning": "No identifier found."} for job in body]).encode()

        tickers = [f"T{i}" for i in range(11)] + ["ZZZZ"]
        with mock.patch.dict(fetch_market.os.environ, {}, clear=False), mock.patch.object(public, "fetch", side_effect=answer):
            fetch_market.os.environ.pop(fetch_market.OPENFIGI_KEY, None)
            found = fetch_market.figi_of(tickers)
        self.assertEqual(asked, [(10, None), (2, None)])
        self.assertEqual((found["T3"][0]["figi"], found["ZZZZ"]), ("BBGT3", []))

    def test_an_error_for_a_ticker_or_a_short_answer_is_an_error(self):
        with mock.patch.object(public, "fetch", return_value=json.dumps([{"error": "Invalid idType"}]).encode()), \
                self.assertRaisesRegex(LinkgraphError, "Invalid idType"):
            fetch_market.figi_of(["NVDA"])
        with mock.patch.object(public, "fetch", return_value=b"[]"), self.assertRaisesRegex(LinkgraphError, "one entry for each"):
            fetch_market.figi_of(["NVDA"])


class Client(unittest.TestCase):
    def test_only_the_three_hosts_over_https_are_fetched(self):
        for url in ("https://example.com/x", "http://fred.stlouisfed.org/x", "https://user@api.openfigi.com/x", "https://www.sec.gov/x"):
            with self.assertRaises(SecurityError):
                public.fetch(url)

    def test_a_refusal_for_too_many_requests_is_tried_again_and_another_error_is_not(self):
        busy = urllib.error.HTTPError("https://api.openfigi.com/v3/mapping", 429, "Too Many Requests", None, None)
        gone = urllib.error.HTTPError("https://api.openfigi.com/v3/mapping", 404, "Not Found", None, None)
        with mock.patch.object(public.time, "sleep"), mock.patch.object(public, "_open", side_effect=[busy, b"ok"]) as opened:
            self.assertEqual(public.fetch("https://api.openfigi.com/v3/mapping", body=[]), b"ok")
            self.assertEqual(opened.call_count, 2)
            self.assertEqual(opened.call_args[0][0].get_header("User-agent"), public.USER_AGENT)
            self.assertEqual(opened.call_args[0][0].get_header("Accept"), "*/*")
        with mock.patch.object(public.time, "sleep"), mock.patch.object(public, "_open", side_effect=gone), self.assertRaisesRegex(LinkgraphError, "404"):
            public.fetch("https://api.openfigi.com/v3/mapping", body=[])


if __name__ == "__main__":
    unittest.main()
