"""LSE Data prices and SEC share counts into daily bars, on made-up answers only: nothing here reaches the network, and no
row of the provider's data is copied in, as its licence forbids."""

import csv
import io
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import numpy as np

from linkgraph.core.errors import LinkgraphError, SecurityError
from linkgraph.research import lse_bars, lse_prices, shares
from linkgraph.research.sources import BenchmarkReturns, CsvBarsSource
from linkgraph.sources import lse, pinned

# Winter (UTC-5) and summer (UTC-4) days: 09:30 New York is 14:30 and 13:30 UTC.
CANDLES = """time,open,high,low,close,volume,trades
2026-01-05 14:00:00,9.0,9.9,8.0,9.5,100,1
2026-01-05 14:30:00,10.0,10.5,9.8,10.2,1000,1
2026-01-05 20:30:00,10.2,11.0,10.1,10.8,2000,1
2026-01-05 21:00:00,10.8,12.0,10.8,11.5,50,1
2026-01-06 14:30:00,5.4,5.6,5.3,5.5,4000,1
2026-07-06 13:30:00,6.0,6.1,5.9,6.05,700,1
2026-07-06 13:00:00,1.0,1.0,1.0,1.0,1,1
"""
FACTORS = {"splits": [{"date": "2026-01-06", "price_factor": 0.5, "volume_factor": 2, "type": "split"}],
           "dividends": {"status": "ok", "unit": "USD", "truncated": False,
                         "rows": [{"ex_date": "2026-01-06", "amount": 0.1}]}}
PROFILES = """symbol,cik,exchange,is_etf,is_fund
AAA,0000000001,NASDAQ,0,0
AAA.TO,0000000001,TSX,0,0
BBB,0000000002,NYSE,0,0
BBC,0000000002,NYSE,0,0
FND,0000000003,NASDAQ,0,1
"""
# Made-up catalogue entries, named as the exchanges name share types.
CATALOGUE = {"AAA": [{"pair_id": 7, "symbol": "AAA", "name": "A Corp - Common Stock"}],
             "AAAP": [{"pair_id": 70, "symbol": "AAAP", "name": "A Corp - 7.5% Mandatory Convertible Preferred Stock"}],
             "BBB": [{"pair_id": 8, "symbol": "BBB", "name": "B Inc. - Class A Common Stock"}],
             "BBC": [{"pair_id": 9, "symbol": "BBC", "name": "B Inc. - Class C Capital Stock Common Stock"}]}


def catalogue(route, params):
    return {"pairs": CATALOGUE.get(params["symbol"], [])}


class Folder(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.folder = Path(held.name)


class Sessions(unittest.TestCase):
    def test_keeps_the_regular_session_across_the_clock_change(self):
        bars = lse_bars.sessions(CANDLES)
        self.assertEqual(sorted(bars), [date(2026, 1, 5), date(2026, 1, 6), date(2026, 7, 6)])
        self.assertEqual(bars[date(2026, 1, 5)], {"open": 10.0, "close": 10.8, "high": 11.0, "low": 9.8, "volume": 3000})
        self.assertEqual(bars[date(2026, 7, 6)]["open"], 6.0)


class Daily(unittest.TestCase):
    def test_daily_candles_are_read_by_their_session_date(self):
        text = "time,open,high,low,close,volume,trades,date\n2026-01-05 09:00:00,9.0,11.0,8.5,10.5,5000,40,2026-01-05\n"
        self.assertEqual(lse_bars.daily(text),
                         {date(2026, 1, 5): {"open": 9.0, "high": 11.0, "low": 8.5, "close": 10.5, "volume": 5000.0}})

    def test_the_first_thirty_minute_files_keep_their_names(self):
        self.assertEqual(lse_prices.candles_name(7, "30m", date(2026, 1, 1), date(2026, 7, 31)),
                         "candles_7_2026-01-01_2026-07-31.csv")
        self.assertEqual(lse_prices.candles_name(7, "1d", date(2026, 1, 1), date(2026, 7, 31)),
                         "candles_7_1d_2026-01-01_2026-07-31.csv")


class Contradicted(unittest.TestCase):
    def test_a_split_must_move_the_open_by_its_ratio(self):
        self.assertFalse(lse_bars.contradicted(2.0, 5.1, 10.0))         # two for one, as published
        self.assertFalse(lse_bars.contradicted(1.6, 7.5, 10.0))         # a spin-off given as a value factor
        self.assertTrue(lse_bars.contradicted(0.5, 8.0, 10.0))          # a reverse split the price did not follow


class CorporateActions(unittest.TestCase):
    def test_splits_and_dividends_by_day(self):
        splits, paid = lse_bars.corporate_actions(FACTORS, date(2026, 1, 1))
        self.assertEqual(splits, {date(2026, 1, 6): 2.0})
        self.assertEqual(paid, {date(2026, 1, 6): 0.1})

    def test_none_paid(self):
        self.assertEqual(lse_bars.corporate_actions({"dividends": {"status": "none"}}, date(2026, 1, 1)), ({}, {}))

    def test_dividends_that_cannot_be_read_whole_are_refused(self):
        for held in ({"status": "unlinked"}, {"status": "ok", "unit": "GBX", "rows": []},
                     {"status": "ok", "unit": "USD", "truncated": True, "rows": [{"ex_date": "2020-01-02", "amount": 1}]}):
            with self.subTest(held=held), self.assertRaises(LinkgraphError):
                lse_bars.corporate_actions({"dividends": held}, date(2016, 12, 1))


class Shares(unittest.TestCase):
    def test_cover_facts_by_filing_day(self):
        facts = {"facts": {"dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
            {"end": "2026-02-01", "filed": "2026-02-20", "form": "10-K", "val": 200},
            {"end": "2025-10-01", "filed": "2025-10-30", "form": "10-Q", "val": 100},
            {"end": "2025-10-01", "filed": "2025-10-30", "form": "10-Q", "val": 100}]}}}}}
        self.assertEqual([r["val"] for r in shares.cover_facts(facts)], [100, 200])
        self.assertEqual(shares.cover_facts({"facts": {}}), [])

    def test_a_count_is_read_the_day_after_it_is_filed(self):
        counts = shares.SharesOutstanding([{"end": "2025-10-01", "filed": "2025-10-30", "val": 100},
                                           {"end": "2026-02-01", "filed": "2026-02-20", "val": 200}])
        self.assertIsNone(counts.on(date(2025, 10, 30)))
        self.assertEqual(counts.on(date(2025, 10, 31)), 100)
        self.assertEqual(counts.on(date(2026, 2, 20)), 100)
        self.assertEqual(counts.on(date(2026, 2, 21)), 200)


class Client(unittest.TestCase):
    def test_no_key_no_request(self):
        with mock.patch.dict("os.environ", {}, clear=True), self.assertRaises(LinkgraphError):
            lse.key()

    def test_a_redirect_is_refused(self):
        request = mock.Mock(full_url=lse.BASE + "usage")
        with self.assertRaises(SecurityError):
            lse._NoRedirect().redirect_request(request, None, 302, "Found", {}, "https://elsewhere.example/")

    def test_an_export_must_match_its_checksum(self):
        with mock.patch.object(lse, "get", return_value=(b"abc", {"x-checksum-sha256": "0" * 64})):
            with self.assertRaises(LinkgraphError):
                lse.export("export", {})

    def test_a_long_wait_stops_the_run(self):
        error = urllib.error.HTTPError(lse.BASE, 429, "Too Many", {"Retry-After": "40000"}, io.BytesIO(b"rows-exhausted"))
        opener = mock.Mock()
        opener.open.side_effect = error
        with mock.patch.dict("os.environ", {"LSE_KEY": "k"}), mock.patch("urllib.request.build_opener", return_value=opener):
            with self.assertRaisesRegex(LinkgraphError, "rows-exhausted"):
                lse.get("export", {})


    def test_no_proxy_is_used_even_when_one_is_configured(self):
        error = urllib.error.HTTPError(lse.BASE, 404, "Not Found", {}, io.BytesIO(b"gone"))
        opener = mock.Mock()
        opener.open.side_effect = error
        with mock.patch.dict("os.environ", {"LSE_KEY": "k", "https_proxy": "http://proxy.example:8080"}), \
                mock.patch("urllib.request.build_opener", return_value=opener) as build:
            with self.assertRaises(LinkgraphError):
                lse.get("export", {})
        proxies = [h for h in build.call_args.args if isinstance(h, urllib.request.ProxyHandler)]
        self.assertEqual([h.proxies for h in proxies], [{}])


class Listings(unittest.TestCase):
    def test_us_exchanges_only_and_funds_left_out(self):
        found = lse_prices.symbols_by_cik(csv.DictReader(io.StringIO(PROFILES)))
        self.assertEqual(found, {"0000000001": ["AAA"], "0000000002": ["BBB", "BBC"]})

    def test_the_common_stock_is_taken_and_two_classes_abstain(self):
        with mock.patch.object(lse, "get_json", side_effect=catalogue):
            self.assertEqual(lse_prices.listing("0000000001", ["AAA", "AAAP"])["pair_id"], 7)
            self.assertEqual(lse_prices.listing("0000000001", ["AAAP"])["pair_id"], 70)
            self.assertEqual(lse_prices.listing("0000000002", ["BBB", "BBC"])["reason"], "2 common-stock instruments")
            self.assertEqual(lse_prices.listing("0000000004", ["GONE"])["reason"], "not in the catalogue (delisted?)")
            self.assertEqual(lse_prices.listing("0000000005", [])["reason"], "no listing on a US exchange")


class EndToEnd(Folder):
    def answers(self):
        exports = {"reference/export": PROFILES.encode(), "export": CANDLES.encode()}
        return (mock.patch.object(lse, "export", side_effect=lambda route, params: exports[route]),
                mock.patch.object(lse, "get_json", side_effect=catalogue),
                mock.patch.object(lse, "get", return_value=(json.dumps(FACTORS).encode(), {})))

    def fetch(self):
        patches = self.answers()
        with patches[0] as export, patches[1], patches[2]:
            result = lse_prices.fetch(["0000000001", "0000000002"], date(2026, 1, 1), date(2026, 7, 31),
                                      self.folder / "prices", timeframe="30m")
        return result, export

    def test_fetch_pins_then_skips_and_builds_bars_a_panel_reads(self):
        result, export = self.fetch()
        self.assertEqual((result["fetched"], [row["pair_id"] for row in result["listings"]]), (1, [7, None]))
        again, export = self.fetch()
        self.assertEqual((again["fetched"], again["already pinned"]), (0, 1))
        self.assertEqual(export.call_count, 0)

        facts = [{"end": "2025-12-31", "filed": "2026-01-02", "form": "10-K", "val": 1000}]
        pinned.record(self.folder / "shares", shares.shares_name("0000000001"), json.dumps(facts).encode(), "test")
        rows, left_out, unsplit = lse_bars.bars(self.folder / "prices", self.folder / "shares")
        self.assertEqual(unsplit, [])
        self.assertEqual(left_out, [("0000000002", "2 common-stock instruments")])
        bars = self.folder / "bars.csv"
        lse_bars.write(rows, bars)
        days = (date(2026, 1, 5), date(2026, 1, 6), date(2026, 7, 6))
        benchmark = BenchmarkReturns(days, np.zeros(3), np.zeros((3, 1)), ("Chips",))
        panel = CsvBarsSource(bars, {}, benchmark, survivorship_free=False, source=lse_bars.source(self.folder / "prices")
                              ).load(days[0], days[-1])
        # Two-for-one on 6 January with 0.10 paid: 2 * (5.5 + 0.1) / 10.8 - 1.
        self.assertAlmostEqual(panel.total_return[1, 0], 2 * 5.6 / 10.8 - 1)
        self.assertEqual(panel.market_cap[0, 0], 10.8 * 1000)
        self.assertIn(lse.CITATION, panel.source)
        self.assertIn("regular-session", panel.source)

    def test_an_open_end_date_is_refused(self):
        with self.assertRaises(LinkgraphError):
            lse_prices.fetch(["1"], date(2026, 1, 1), date.today() + timedelta(days=1), self.folder)


if __name__ == "__main__":
    unittest.main()
