import json
import math
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

from linkgraph.core.errors import LinkgraphError

if np is not None:
    from linkgraph.research import industry_secondary as sec
    from linkgraph.research import spec
    from linkgraph.research.contracts import Link
    from linkgraph.research.industry_test import (BY_EXPOSURE, CUSTOMER, Firms, exposure_weight, industry_series,
                                                  log_result, neighbour_industries, primary, primary_series,
                                                  slope_test)
    from tests.test_research_industry_test import made_up


def link(source, target, exposure=None):
    return Link(0, source, target, "supplies_to", "active", None, 1, exposure)


@unittest.skipIf(np is None, "needs numpy")
class Exposure(unittest.TestCase):
    def test_a_share_of_revenue_is_read_and_anything_else_is_unknown(self):
        self.assertEqual(exposure_weight("more than 10% revenue"), 10.0)
        self.assertEqual(exposure_weight("approximately 25.2% of net sales"), 25.2)
        for text in (None, "named", "major", "% SalesRevenueNet", "12% accounts receivable", "0% revenue"):
            self.assertIsNone(exposure_weight(text), text)

    def test_each_customer_keeps_its_largest_disclosed_weight(self):
        nodes = {"a": "cik:a", "c": "cik:c", "c2": "cik:c", "d": "cik:d", "e": "cik:e"}
        links = [link("a", "c", "10% revenue"), link("a", "c2", "15% revenue"), link("a", "d", "named"),
                 link("a", "e", "12% revenue")]
        industry = {"cik:a": "Chips", "cik:c": "Hardw", "cik:d": "Comps", "cik:e": "Chips"}
        found = neighbour_industries(lambda day: links, lambda node, day: nodes.get(node), industry, {"cik:a"},
                                     [date(2015, 1, 30)], CUSTOMER, exposures=True)
        self.assertEqual(found.neighbours, ({"cik:a": ("Comps", "Hardw")},))
        self.assertTrue(math.isnan(found.weights[0]["cik:a"][0]))
        self.assertEqual(found.weights[0]["cik:a"][1], 15.0)
        kept = neighbour_industries(lambda day: links, lambda node, day: nodes.get(node), industry, {"cik:a"},
                                    [date(2015, 1, 30)], CUSTOMER, same_industry=True)
        self.assertEqual(kept.neighbours, ({"cik:a": ("Chips", "Comps", "Hardw")},))
        self.assertIsNone(kept.weights)

    def test_the_signal_weights_disclosed_customers_and_skips_firms_with_none(self):
        benchmark, firms = made_up(0.0)
        months = len(firms.formations)
        weighted = Firms(firms.formations, {"cik:a": "Chips", "cik:b": "Chips"},
                         tuple({"cik:a": ("Comps", "Hardw"), "cik:b": ("Comps",)} for _ in range(months)),
                         tuple({"cik:a": (30.0, 10.0), "cik:b": (math.nan,)} for _ in range(months)))
        series = industry_series(benchmark, weighted, "Chips", weighting=BY_EXPOSURE)
        only_a = Firms(firms.formations, {"cik:a": "Chips"},
                       tuple({"cik:a": ("Comps", "Comps", "Comps", "Hardw")} for _ in range(months)))
        expected = industry_series(benchmark, only_a, "Chips")
        np.testing.assert_allclose(series.signal, expected.signal)
        self.assertTrue((series.firms == 1).all())
        with self.assertRaises(LinkgraphError):
            industry_series(benchmark, firms, "Chips", weighting=BY_EXPOSURE)


@unittest.skipIf(np is None, "needs numpy")
class Pooled(unittest.TestCase):
    def test_one_industry_with_each_month_its_own_cluster_matches_whites_error(self):
        benchmark, firms = made_up(2.0)
        series = primary_series(benchmark, firms, "Chips", period=(date(2009, 1, 1), date(2016, 12, 31)))
        pooled, months = sec.pooled_test([series])
        white = slope_test(series.target, series.signal, series.controls, lags=0)
        self.assertAlmostEqual(pooled.slope, white.slope)
        self.assertAlmostEqual(pooled.standard_error, white.standard_error)
        self.assertEqual(pooled.degrees_of_freedom, months - 1)

    def test_too_few_months_is_undefined(self):
        benchmark, firms = made_up(0.0)
        series = primary_series(benchmark, firms, "Chips", period=(date(2010, 1, 1), date(2010, 3, 31)))
        pooled, _ = sec.pooled_test([series])
        self.assertTrue(math.isnan(pooled.t))
        self.assertFalse(pooled.rejects)


@unittest.skipIf(np is None, "needs numpy")
class HolmAdjustment(unittest.TestCase):
    def test_step_down_with_monotone_adjusted_values(self):
        adjusted = sec.holm({"a": 0.01, "b": 0.04, "c": 0.03, "d": 0.5, "e": math.nan})
        self.assertAlmostEqual(adjusted["a"], 0.04)
        self.assertAlmostEqual(adjusted["c"], 0.09)
        self.assertAlmostEqual(adjusted["b"], 0.09)
        self.assertAlmostEqual(adjusted["d"], 0.5)
        self.assertTrue(math.isnan(adjusted["e"]))


@unittest.skipIf(np is None, "needs numpy")
class Run(unittest.TestCase):
    PERIOD = (date(2009, 1, 1), date(2016, 12, 31))

    def setUp(self):
        self.benchmark, firms = made_up(2.0)
        months = len(firms.formations)
        self.firms = Firms(firms.formations, firms.industry, firms.neighbours,
                           tuple({"cik:a": (20.0,), "cik:b": (5.0,)} for _ in range(months)))

    def load(self, role=CUSTOMER, same_industry=False, exposures=False):
        return self.firms, "Chips"

    def test_every_secondary_and_control_runs_and_seven_are_adjusted(self):
        results, adjusted = sec.run(self.benchmark, self.load, synthetic=True, graph="made-up", semantic=None,
                                    secondary_6_p=0.39, period=self.PERIOD)
        questions = [getattr(r, "question", None) for r in results]
        self.assertEqual(questions, ["secondary: supplier signal", "secondary: pooled industries",
                                     "secondary: exposure weights", "secondary: horizon 1", "secondary: horizon 5",
                                     "secondary: same-industry links kept", None])
        self.assertEqual(set(adjusted), set(sec.SECONDARIES))
        self.assertEqual([r.horizon for r in results if hasattr(r, "horizon")], [20, 20, 1, 5, 20])
        controls = results[-1]
        self.assertGreater(controls.r_squared_with_graph, controls.r_squared_without_graph)
        self.assertLess(results[0].test.p_value, 0.05)

    def test_real_returns_are_refused_before_the_freeze(self):
        with mock.patch.object(spec, "FROZEN", False), self.assertRaises(LinkgraphError):
            sec.run(self.benchmark, self.load, synthetic=False, graph="g", semantic=None, secondary_6_p=0.39,
                    period=self.PERIOD)

    def test_the_phase_3_period_is_refused(self):
        benchmark, firms = made_up(2.0, start=date(2021, 1, 1), end=date(2024, 6, 30))
        weighted = Firms(firms.formations, firms.industry, firms.neighbours,
                         tuple({"cik:a": (20.0,), "cik:b": (5.0,)} for _ in firms.formations))
        with self.assertRaises(LinkgraphError):
            sec.run(benchmark, lambda **_: (weighted, "Chips"), synthetic=False, graph="g", semantic=None,
                    secondary_6_p=0.39, period=(date(2022, 1, 1), date(2024, 6, 30)))


@unittest.skipIf(np is None, "needs numpy")
class Logs(unittest.TestCase):
    def test_secondary_6_is_read_once_from_the_primary_log_and_a_second_run_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "primary.jsonl"
            entry = {"kind": "Result", "result": {"question": sec.SECONDARY_6_QUESTION, "test": {"p_value": 0.39}}}
            log.write_text(json.dumps({"kind": "Result", "result": {"question": "primary"}}) + "\n" + json.dumps(entry) + "\n")
            self.assertEqual(sec.secondary_6_p_value(log), 0.39)
            log.write_text(log.read_text() + json.dumps(entry) + "\n")
            with self.assertRaises(LinkgraphError):
                sec.secondary_6_p_value(log)
            ran = Path(folder) / "secondary.jsonl"
            sec.refuse_a_second_run(ran)
            ran.write_text("")
            with self.assertRaises(LinkgraphError):
                sec.refuse_a_second_run(ran)

    def test_the_log_records_the_horizon_and_period_used(self):
        benchmark, firms = made_up(0.0)
        result = primary(benchmark, firms, "Chips", synthetic=True, graph="g", semantic=None,
                         period=(date(2009, 1, 1), date(2016, 12, 31)), horizon=5)
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "log.jsonl"
            log_result(result, log, period=(date(2009, 1, 1), date(2016, 12, 31)))
            record = json.loads(log.read_text())
        self.assertEqual(record["spec"]["horizon"], 5)
        self.assertEqual(record["spec"]["period"], ["2009-01-01", "2016-12-31"])
        self.assertEqual(record["result"]["horizon"], 5)


if __name__ == "__main__":
    unittest.main()
