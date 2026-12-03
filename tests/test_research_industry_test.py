import json
import math
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

from linkgraph.core.errors import LinkgraphError

if np is not None:
    from linkgraph.research import spec
    from linkgraph.research.calendar import month_ends
    from linkgraph.research.contracts import Link
    from linkgraph.research.industry_test import (BY_CUSTOMER, BY_INDUSTRY, CUSTOMER, SUPPLIER, Firms, industry_series,
                                                  log_result, neighbour_industries, primary, shuffle_control, shuffled,
                                                  slope_test, verdict)
    from linkgraph.research.sources import BenchmarkReturns

LABELS = ("Chips", "Hardw", "Comps", "Other")


def link(source, target):
    return Link(0, source, target, "supplies_to", "active", None, 1, None)


def made_up(effect, *, start=date(2008, 1, 1), end=date(2016, 12, 31), seed=0):
    """Business days with an industry return series in which Chips' next-month excess return loads `effect` on the
    mean lookback excess return of Hardw and Comps, the industries of its firms' customers."""
    rng = np.random.default_rng(seed)
    days = []
    day = start
    while day <= end:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    market = rng.normal(0.0003, 0.01, len(days))
    industry = market[:, None] + rng.normal(0, 0.01, (len(days), len(LABELS)))
    ends = month_ends(days)
    for k, f in enumerate(ends[:-1]):
        lookback = slice(f - spec.LOOKBACK_DAYS + 1, f + 1)
        if lookback.start < 0:
            continue
        excess = [np.prod(1 + industry[lookback, c]) - np.prod(1 + market[lookback]) for c in (1, 2)]
        signal = float(np.mean(excess))
        exit = min(f + spec.HORIZON_DAYS, ends[k + 1])
        industry[f + 1:exit + 1, 0] += effect * signal / (exit - f)
    firms_days = tuple(days[row] for row in ends)
    benchmark = BenchmarkReturns(tuple(days), market, industry, LABELS)
    firms = Firms(firms_days, {"cik:a": "Chips", "cik:b": "Chips"},
                  tuple({"cik:a": ("Hardw",), "cik:b": ("Comps",)} for _ in firms_days))
    return benchmark, firms


@unittest.skipIf(np is None, "needs numpy")
class Neighbours(unittest.TestCase):
    def setUp(self):
        self.industry = {"cik:a": "Chips", "cik:b": "Chips", "cik:c": "Hardw", "cik:d": "Comps"}
        self.nodes = {"business:a": "cik:a", "business:b": "cik:b", "name:c": "cik:c", "name:c-inc": "cik:c",
                      "name:d": "cik:d"}
        self.links = [link("business:a", "name:c"), link("business:a", "name:c-inc"),   # one customer, two nodes
                      link("business:a", "business:b"),                                 # same industry
                      link("business:a", "name:unknown"),                               # no registrant
                      link("name:d", "business:b")]                                     # b's supplier

    def neighbours(self, role):
        return neighbour_industries(lambda day: self.links, lambda node, day: self.nodes.get(node), self.industry,
                                    {"cik:a", "cik:b"}, [date(2015, 1, 30)], role)

    def test_customers_count_once_and_leave_out_the_own_industry_and_unknowns(self):
        found = self.neighbours(CUSTOMER)
        self.assertEqual(found.neighbours, ({"cik:a": ("Hardw",)},))
        self.assertEqual(found.industry, {"cik:a": "Chips", "cik:b": "Chips"})

    def test_suppliers_swap_the_ends(self):
        self.assertEqual(self.neighbours(SUPPLIER).neighbours, ({"cik:b": ("Comps",)},))

    def test_an_unknown_role_is_refused(self):
        with self.assertRaises(LinkgraphError):
            self.neighbours("rival")


@unittest.skipIf(np is None, "needs numpy")
class Series(unittest.TestCase):
    def test_the_signal_is_the_mean_over_firms_of_their_customers_lookback_excess(self):
        benchmark, firms = made_up(0.0)
        series = industry_series(benchmark, firms, "Chips")
        dates = benchmark.dates
        k = 30
        f = dates.index(series.formations[k])
        window = slice(f - spec.LOOKBACK_DAYS + 1, f + 1)
        market = np.prod(1 + benchmark.market[window]) - 1
        expected = np.mean([np.prod(1 + benchmark.industry[window, c]) - 1 - market for c in (1, 2)])
        self.assertAlmostEqual(series.signal[k], expected, places=12)
        self.assertAlmostEqual(series.controls[k, 0],
                               np.prod(1 + benchmark.industry[window, 0]) - 1 - market, places=12)
        self.assertEqual(series.firms[k], 2)

    def test_early_months_have_no_momentum_or_volatility(self):
        benchmark, firms = made_up(0.0)
        series = industry_series(benchmark, firms, "Chips")
        self.assertTrue(math.isnan(series.controls[0, 1]))
        self.assertTrue(np.isfinite(series.controls[12]).all())

    def test_an_industry_without_returns_is_refused(self):
        benchmark, firms = made_up(0.0)
        with self.assertRaisesRegex(LinkgraphError, "Semis"):
            industry_series(benchmark, firms, "Semis")


@unittest.skipIf(np is None, "needs numpy")
class Slope(unittest.TestCase):
    def test_a_planted_effect_is_found_and_none_is_not(self):
        planted = primary(*made_up(3.0), "Chips", synthetic=True, graph="made up", semantic=None,
                          period=(date(2009, 1, 1), date(2016, 12, 31)))
        self.assertTrue(planted.test.rejects)
        self.assertEqual(planted.verdict, "go")
        self.assertAlmostEqual(planted.test.slope, 3.0, delta=0.6)
        rejections = sum(primary(*made_up(0.0, seed=seed), "Chips", synthetic=True, graph="made up", semantic=None,
                                 period=(date(2009, 1, 1), date(2016, 12, 31))).test.rejects for seed in range(20))
        self.assertLessEqual(rejections, 4)

    def test_with_no_lags_the_error_is_whites_with_the_small_sample_factor(self):
        rng = np.random.default_rng(1)
        signal, controls = rng.normal(size=40), rng.normal(size=(40, 3))
        target = 0.5 * signal + rng.normal(size=40)
        test = slope_test(target, signal, controls, lags=0)
        x = np.column_stack([np.ones(40), signal, controls])
        inverse = np.linalg.inv(x.T @ x)
        residual = target - x @ (inverse @ x.T @ target)
        white = inverse @ (x.T * residual ** 2) @ x @ inverse * 40 / 35
        self.assertAlmostEqual(test.standard_error, math.sqrt(white[1, 1]), places=12)
        self.assertEqual(test.degrees_of_freedom, 35)

    def test_a_constant_signal_is_undefined(self):
        test = slope_test(np.arange(10.0), np.ones(10), np.zeros((10, 3)) + np.arange(10.0)[:, None] ** [1, 2, 3])
        self.assertTrue(math.isnan(test.slope))
        self.assertFalse(test.rejects)

    def test_verdicts(self):
        test = slope_test(np.arange(10.0), np.ones(10), np.zeros((10, 3)))
        self.assertEqual(verdict(test.__class__(10, 0.1, 1, 0.1, 5, 0.4, False)), "inconclusive")
        self.assertEqual(verdict(test.__class__(10, -0.1, 1, -0.1, 5, 0.6, False)), "no-go")
        self.assertEqual(verdict(test.__class__(10, 0.1, 0.01, 10, 5, 0.001, True)), "go")


@unittest.skipIf(np is None, "needs numpy")
class Guard(unittest.TestCase):
    @mock.patch.object(spec, "FROZEN", False)      # the draft state, before the sign-off of 3 December 2026
    def test_real_returns_are_refused_before_the_freeze(self):
        benchmark, firms = made_up(0.0)
        with self.assertRaisesRegex(LinkgraphError, "until RESEARCH.md is frozen"):
            primary(benchmark, firms, "Chips", synthetic=False, graph="made up", semantic=None,
                    period=(date(2010, 1, 1), date(2016, 12, 31)))

    def test_the_period_keeps_only_months_whose_target_ends_in_it(self):
        benchmark, firms = made_up(0.0)
        with mock.patch.object(spec, "FROZEN", True):
            result = primary(benchmark, firms, "Chips", synthetic=False, graph="made up", semantic=None,
                             period=(date(2010, 1, 1), date(2015, 12, 31)))
        self.assertEqual(result.first_formation, "2010-01-29")
        self.assertEqual(result.last_formation, "2015-11-30")
        self.assertLessEqual(result.reads[1], "2015-12-31")
        self.assertEqual(result.reads[0][:7], "2009-02")

    def test_the_phase_3_period_needs_the_phase_3_run(self):
        benchmark, firms = made_up(0.0, end=date(2025, 12, 31))
        with mock.patch.object(spec, "FROZEN", True):
            with self.assertRaisesRegex(LinkgraphError, "Phase 3"):
                primary(benchmark, firms, "Chips", synthetic=False, graph="made up", semantic=None,
                        period=(date(2022, 1, 1), date(2024, 6, 30)))

    def test_the_result_is_logged_with_the_specification(self):
        result = primary(*made_up(0.0), "Chips", synthetic=True, graph="made up", semantic=None,
                         period=(date(2009, 1, 1), date(2016, 12, 31)))
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "variants.jsonl"
            log_result(result, log)
            log_result(result, log)
            lines = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0]["result"]["synthetic"])
        self.assertEqual(lines[0]["spec"]["lags"], spec.NEWEY_WEST_LAGS)


@unittest.skipIf(np is None, "needs numpy")
class Weighting(unittest.TestCase):
    def test_each_industry_once_gives_two_customers_in_one_industry_one_vote(self):
        benchmark, firms = made_up(0.0)
        firms = Firms(firms.formations, {"cik:a": "Chips"}, tuple({"cik:a": ("Comps", "Hardw", "Hardw")}
                                                                 for _ in firms.formations))
        by_customer = industry_series(benchmark, firms, "Chips", weighting=BY_CUSTOMER)
        by_industry = industry_series(benchmark, firms, "Chips", weighting=BY_INDUSTRY)
        f = benchmark.dates.index(by_customer.formations[30])
        window = slice(f - spec.LOOKBACK_DAYS + 1, f + 1)
        market = np.prod(1 + benchmark.market[window]) - 1
        hardw, comps = (np.prod(1 + benchmark.industry[window, c]) - 1 - market for c in (1, 2))
        self.assertAlmostEqual(by_customer.signal[30], (2 * hardw + comps) / 3, places=12)
        self.assertAlmostEqual(by_industry.signal[30], (hardw + comps) / 2, places=12)
        with self.assertRaises(LinkgraphError):
            industry_series(benchmark, firms, "Chips", weighting="exposure")


@unittest.skipIf(np is None, "needs numpy")
class Shuffle(unittest.TestCase):
    PERIOD = (date(2009, 1, 1), date(2016, 12, 31))

    def test_a_shuffle_keeps_each_firms_number_of_links(self):
        _, firms = made_up(0.0)
        firms = Firms(firms.formations, firms.industry, tuple({"cik:a": ("Hardw", "Hardw"), "cik:b": ("Comps",)}
                                                              for _ in firms.formations))
        moved = shuffled(firms, np.random.default_rng(3))
        self.assertEqual({f: len(v) for f, v in moved.neighbours[0].items()}, {"cik:a": 2, "cik:b": 1})
        self.assertEqual(moved.neighbours[0], moved.neighbours[-1])
        self.assertEqual(len(set(moved.neighbours[0]["cik:a"])), 1)

    def test_the_planted_effect_beats_its_shuffles_and_the_draws_are_fixed(self):
        benchmark, firms = made_up(3.0)
        # S weighs each industry by its share of the firms' customers, and a relabelling changes S only where those
        # shares differ: here Comps 1/6, Hardw 1/2 and Other 1/3.
        firms = Firms(firms.formations, {"cik:a": "Chips", "cik:b": "Chips", "cik:c": "Chips"},
                      tuple({"cik:a": ("Comps", "Hardw"), "cik:b": ("Hardw",), "cik:c": ("Other",)}
                            for _ in firms.formations))
        observed = primary(benchmark, firms, "Chips", synthetic=True, graph="made up", semantic=None, period=self.PERIOD)
        control = shuffle_control(benchmark, firms, "Chips", observed, synthetic=True, period=self.PERIOD, draws=19, seed=1)
        again = shuffle_control(benchmark, firms, "Chips", observed, synthetic=True, period=self.PERIOD, draws=19, seed=1)
        self.assertEqual(control.t_values, again.t_values)
        self.assertEqual(len(control.t_values), 19)
        self.assertTrue(any(t < observed.test.t - 1 for t in control.t_values))
        self.assertLess(control.p_value, 0.8)

    @mock.patch.object(spec, "FROZEN", False)      # the draft state, before the sign-off of 3 December 2026
    def test_the_control_is_guarded_like_the_primary(self):
        benchmark, firms = made_up(0.0)
        observed = primary(benchmark, firms, "Chips", synthetic=True, graph="made up", semantic=None, period=self.PERIOD)
        with self.assertRaisesRegex(LinkgraphError, "until RESEARCH.md is frozen"):
            shuffle_control(benchmark, firms, "Chips", observed, synthetic=False, period=self.PERIOD, draws=2)

    def test_a_control_with_undefined_values_is_logged_as_json(self):
        benchmark, firms = made_up(0.0)
        observed = primary(benchmark, firms, "Chips", synthetic=True, graph="made up", semantic=None, period=self.PERIOD)
        control = shuffle_control(benchmark, firms, "Chips", observed, synthetic=True, period=self.PERIOD, draws=2)
        undefined = slope_test(np.arange(10.0), np.ones(10), np.zeros((10, 3)))
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "variants.jsonl"
            log_result(control, log)
            log_result(primary(benchmark, firms, "Chips", synthetic=True, graph="x", semantic=None,
                               period=self.PERIOD).__class__(**{**observed.__dict__, "test": undefined}), log)
            lines = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual(lines[0]["kind"], "ShuffleControl")
        self.assertIsNone(lines[1]["result"]["test"]["slope"])


if __name__ == "__main__":
    unittest.main()
