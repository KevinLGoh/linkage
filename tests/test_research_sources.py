"""Market sources: the daily-bars CSV reader, the French Data Library parser, assumed delisting returns, Corwin-Schultz."""

import math
import tempfile
import unittest
from datetime import date
from pathlib import Path

try:
    import numpy as np
except ImportError:      # the research code needs numpy; the rest of the suite does not
    np = None

from linkgraph.core.errors import LinkgraphError

if np is not None:
    from linkgraph.research.contracts import INDUSTRY_UNKNOWN
    from linkgraph.research.sources import BenchmarkReturns, CsvBarsSource, corwin_schultz, parse_french_daily, read_french

BARS = """security,date,open,high,low,close,volume,shares_outstanding,total_return
AAA,2020-01-02,10.0,10.5,9.8,10.2,1000,100,0.02
AAA,2020-01-03,10.2,10.6,10.0,10.4,1100,100,
AAA,2020-01-06,10.4,10.9,10.3,10.8,900,100,0.038
BBB,2020-01-02,20.0,21.0,19.5,20.5,500,50,0.025
BBB,2020-01-03,20.5,20.6,19.0,19.0,800,50,-0.0732
CCC,2020-01-03,5.0,5.1,4.9,5.0,10,10,
CCC,2020-01-06,5.0,5.2,4.9,5.1,12,10,0.02
"""

INDUSTRIES = """security,industry,valid_from,valid_to
AAA,Chips,,2020-01-03
AAA,Softw,2020-01-04,
BBB,Softw,,
"""

FACTORS = """This file was created by CMPT_ME_BEME_RETS_DAILY using the 202312 CRSP database.
The 1-month TBill return is from Ibbotson and Associates Inc.

,Mkt-RF,SMB,HML,RF
20200102,    0.86,   -0.97,   -0.35,    0.006
20200103,   -0.67,    0.29,    0.00,    0.006
20200106,    0.36,   -0.21,   -0.55,    0.006

Copyright 2023 Kenneth R. French
"""

INDUSTRY_PORTFOLIOS = """This file was created by CMPT_IND_RETS_DAILY using the 202312 CRSP database.
It contains value- and equal-weighted returns for 49 industry portfolios.
Missing data are indicated by -99.99 or -999.

  Average Value Weighted Returns -- Daily
,Agric,Chips,Softw
20200102,   0.50,   1.20,  -99.99
20200103,  -0.30,  -999,    0.40
20200106,   0.10,   0.80,   0.20

  Average Equal Weighted Returns -- Daily
,Agric,Chips,Softw
20200102,   9.00,   9.00,   9.00
20200103,   9.00,   9.00,   9.00
20200106,   9.00,   9.00,   9.00
"""


def written(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def benchmark():
    days = (date(2020, 1, 2), date(2020, 1, 3), date(2020, 1, 6))
    return BenchmarkReturns(days, np.array([0.01, -0.01, 0.0]), np.array([[0.0, 0.02], [0.0, -0.02], [0.0, 0.01]]),
                            ("Chips", "Softw"))


@unittest.skipIf(np is None, "needs numpy")
class Bars(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.industries = written(self.folder, "industries.csv", INDUSTRIES)

    def source(self, bars=BARS, **options):
        options.setdefault("survivorship_free", False)
        return CsvBarsSource(written(self.folder, "bars.csv", bars), self.industries, benchmark(), source="test bars",
                             **options)

    def test_a_small_file_round_trips_into_a_panel(self):
        panel = self.source().load(date(2020, 1, 1), date(2020, 1, 31))
        self.assertEqual(panel.dates, (date(2020, 1, 2), date(2020, 1, 3), date(2020, 1, 6)))
        self.assertEqual(panel.securities, ("AAA", "BBB", "CCC"))
        self.assertFalse(panel.survivorship_free)
        self.assertFalse(panel.synthetic)
        self.assertEqual(panel.close[:, 0].tolist(), [10.2, 10.4, 10.8])
        self.assertTrue(np.isnan(panel.total_return[1, 0]))          # blank stays missing
        self.assertTrue(np.isnan(panel.close[0, 2]))                  # CCC had not started
        self.assertTrue(np.isnan(panel.close[2, 1]))                  # BBB had ended
        self.assertEqual(panel.market_cap[0, 0], 10.2 * 100)
        self.assertEqual(panel.industry.tolist(), [[0, 1, INDUSTRY_UNKNOWN], [0, 1, INDUSTRY_UNKNOWN],
                                                   [1, 1, INDUSTRY_UNKNOWN]])
        self.assertTrue(np.allclose(panel.market_return, [0.01, -0.01, 0.0]))
        self.assertEqual(panel.industry_return.shape, (3, 2))
        self.assertEqual(panel.source, "test bars; 1 securities delisted with no delisting return and none assumed: BBB")

    def test_a_window_takes_only_its_days(self):
        panel = self.source().load(date(2020, 1, 3), date(2020, 1, 3))
        self.assertEqual((panel.dates, panel.securities), ((date(2020, 1, 3),), ("AAA", "BBB", "CCC")))
        with self.assertRaises(LinkgraphError):
            self.source().load(date(2021, 1, 1), date(2021, 1, 31))

    def test_an_assumed_delisting_return_is_applied_and_stated(self):
        panel = self.source(assumed_delisting_return=-0.30).load(date(2020, 1, 1), date(2020, 1, 31))
        self.assertAlmostEqual(panel.total_return[1, 1], (1 - 0.0732) * 0.70 - 1)
        self.assertAlmostEqual(panel.total_return[0, 1], 0.025)
        self.assertIn("assumed delisting return -30.00% applied to 1 securities with none in the source: BBB", panel.source)
        self.assertAlmostEqual(panel.total_return[2, 0], 0.038)         # AAA runs to the end of the file

    def test_the_sources_own_delisting_return_wins(self):
        bars = BARS.replace(",total_return\n", ",total_return,delisting_return\n").replace(
            "BBB,2020-01-03,20.5,20.6,19.0,19.0,800,50,-0.0732", "BBB,2020-01-03,20.5,20.6,19.0,19.0,800,50,-0.0732,-0.5"
        ).replace("AAA,2020-01-06,10.4,10.9,10.3,10.8,900,100,0.038", "AAA,2020-01-06,10.4,10.9,10.3,10.8,900,100,0.038,-0.1")
        panel = self.source(bars, assumed_delisting_return=-0.30).load(date(2020, 1, 1), date(2020, 1, 31))
        self.assertAlmostEqual(panel.total_return[1, 1], (1 - 0.0732) * 0.5 - 1)
        self.assertAlmostEqual(panel.total_return[2, 0], 1.038 * 0.9 - 1)     # stated on the file's last day: still used
        self.assertEqual(panel.source, "test bars")

    def test_returns_computed_from_close_distributions_and_splits(self):
        bars = ("security,date,open,high,low,close,volume,market_cap,distribution,split_factor\n"
                "X,2020-01-02,10,10,10,10,1,1000,,\n"
                "X,2020-01-03,10,10,10,10.5,1,1000,0.5,\n"
                "X,2020-01-06,5,5,5,5.5,1,1000,,2\n")
        panel = self.source(bars, survivorship_free=True).load(date(2020, 1, 1), date(2020, 1, 31))
        self.assertTrue(np.isnan(panel.total_return[0, 0]))
        self.assertTrue(np.allclose(panel.total_return[1:, 0], [0.10, 2 * 5.5 / 10.5 - 1]))
        self.assertEqual(panel.market_cap[0, 0], 1000)
        self.assertTrue(panel.survivorship_free)

    def test_a_broken_layout_is_refused(self):
        for bars in ("security,date,open,high,low,close,volume,total_return\nX,2020-01-02,1,1,1,1,1,0\n",
                     "security,date,open,high,low,close,volume,market_cap\nX,2020-01-02,1,1,1,1,1,1\n",
                     "security,date,open,high,low,close,volume,market_cap,total_return\nX,02/01/2020,1,1,1,1,1,1,0\n",
                     BARS + "AAA,2020-01-06,1,1,1,1,1,1,0\n"):
            with self.assertRaises(LinkgraphError, msg=bars):
                self.source(bars).load(date(2020, 1, 1), date(2020, 1, 31))

    def test_two_industries_on_one_day_is_an_error(self):
        written(self.folder, "industries.csv", INDUSTRIES + "BBB,Chips,2020-01-03,2020-01-03\n")
        with self.assertRaisesRegex(LinkgraphError, "BBB has two industries on 2020-01-03"):
            self.source().load(date(2020, 1, 1), date(2020, 1, 31))
        written(self.folder, "industries.csv", "security,industry,valid_from,valid_to\nAAA,Steel,,\n")
        with self.assertRaisesRegex(LinkgraphError, "Steel"):
            self.source().load(date(2020, 1, 1), date(2020, 1, 31))


@unittest.skipIf(np is None, "needs numpy")
class French(unittest.TestCase):
    """On a file written to the published layout; not yet checked against a real download."""

    def test_the_factor_and_industry_files_give_market_and_value_weighted_industry_returns(self):
        folder = Path(tempfile.mkdtemp())
        returns = read_french(written(folder, "factors.csv", FACTORS),
                              written(folder, "industries.csv", INDUSTRY_PORTFOLIOS.replace("\n", "\r\n")), pinned=False)
        self.assertEqual(returns.dates, (date(2020, 1, 2), date(2020, 1, 3), date(2020, 1, 6)))
        self.assertEqual(returns.industries, ("Agric", "Chips", "Softw"))
        self.assertTrue(np.allclose(returns.market, [0.00866, -0.00664, 0.00366]))
        self.assertTrue(np.allclose(returns.industry, [[0.005, 0.012, np.nan], [-0.003, np.nan, 0.004],
                                                       [0.001, 0.008, 0.002]], equal_nan=True))

    def test_an_unpinned_or_changed_file_is_refused(self):
        from linkgraph.sources import pinned
        folder = Path(tempfile.mkdtemp())
        factors, industries = written(folder, "factors.csv", FACTORS), written(folder, "industries.csv", INDUSTRY_PORTFOLIOS)
        with self.assertRaisesRegex(LinkgraphError, "not pinned"):
            read_french(factors, industries)
        pinned.record(folder, "factors.csv", factors.read_bytes(), "https://example.test/f")
        pinned.record(folder, "industries.csv", industries.read_bytes(), "https://example.test/i")
        self.assertEqual(read_french(factors, industries).industries, ("Agric", "Chips", "Softw"))
        factors.write_text(FACTORS + "\n", encoding="utf-8")
        with self.assertRaisesRegex(LinkgraphError, "changed after it was fetched"):
            read_french(factors, industries)

    def test_every_block_is_parsed_with_its_title(self):
        blocks = parse_french_daily(INDUSTRY_PORTFOLIOS)
        self.assertEqual([block.title for block in blocks], ["Average Value Weighted Returns -- Daily",
                                                             "Average Equal Weighted Returns -- Daily"])
        self.assertTrue(math.isnan(blocks[0].values[1, 1]))

    def test_a_file_off_the_layout_is_refused(self):
        folder = Path(tempfile.mkdtemp())
        factors = written(folder, "factors.csv", FACTORS)
        no_weighted = written(folder, "ew.csv", INDUSTRY_PORTFOLIOS.replace("Value Weighted", "Other"))
        with self.assertRaisesRegex(LinkgraphError, "value-weighted"):
            read_french(factors, no_weighted, pinned=False)
        with self.assertRaisesRegex(LinkgraphError, "daily"):
            parse_french_daily(FACTORS.replace("20200103", "202001"))
        with self.assertRaisesRegex(LinkgraphError, "columns"):
            parse_french_daily(FACTORS.replace("0.00,    0.006", "0.00"))
        with self.assertRaisesRegex(LinkgraphError, "Mkt-RF"):
            read_french(written(folder, "bad.csv", FACTORS.replace("Mkt-RF", "Market")), written(folder, "ind.csv", INDUSTRY_PORTFOLIOS),
                        pinned=False)


@unittest.skipIf(np is None, "needs numpy")
class CorwinSchultz(unittest.TestCase):
    def test_two_equal_ranges_by_hand(self):
        # With H/L = 1.1 on both days, beta = 2 x^2 and gamma = x^2 for x = ln 1.1. Then
        # alpha = (2 - sqrt 2) x / (sqrt 2 - 1)^2 - x / (sqrt 2 - 1) = (2 + sqrt 2) x - (1 + sqrt 2) x = x,
        # so e^alpha = 1.1 and S = 2 (0.1) / 2.1.
        self.assertTrue(np.allclose(corwin_schultz(np.array([11.0, 11.0]), np.array([10.0, 10.0])), [0.2 / 2.1]))

    def test_an_overnight_gap_is_removed_before_estimating(self):
        high, low, close = np.array([11.0, 13.0]), np.array([10.0, 12.0]), np.array([10.0, 12.5])
        self.assertTrue(np.allclose(corwin_schultz(high, low, close), [0.2 / 2.1]))
        self.assertEqual(corwin_schultz(high, low).tolist(), [0.0])      # without the closes: negative, set to zero

    def test_columns_and_missing_days(self):
        high = np.array([[11.0, 11.0], [11.0, np.nan], [11.0, 11.0]])
        low = np.full((3, 2), 10.0)
        estimate = corwin_schultz(high, low)
        self.assertEqual(estimate.shape, (2, 2))
        self.assertTrue(np.allclose(estimate[:, 0], 0.2 / 2.1))
        self.assertTrue(np.isnan(estimate[:, 1]).all())


if __name__ == "__main__":
    unittest.main()
