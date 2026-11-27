"""Formation dates, the neighbour signal, the target, the controls and the universe, and that none of them looks ahead."""

import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

try:
    import numpy as np
except ImportError:      # the research code needs numpy; the rest of the suite does not
    np = None

from linkgraph.core.errors import LinkgraphError
from linkgraph.store.temporal import Provenance, Store

if np is not None:
    from linkgraph.research.calendar import HoldingPeriod, formation_cutoff, holding_periods, month_ends
    from linkgraph.research.contracts import INDUSTRY_UNKNOWN, Panel, SecurityInterval, TableSecurityMap
    from linkgraph.research.features import (controls, lookback_returns, neighbour_signal, target, universe,
                                             window_return)
    from linkgraph.research.synthetic import synthetic_market


def weekdays(first: date, last: date) -> tuple:
    days, day = [], first
    while day <= last:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return tuple(days)


DAYS = weekdays(date(2019, 1, 1), date(2019, 3, 29))
FORMATION = DAYS.index(date(2019, 2, 28))


def flat_panel(securities, days=DAYS, **changes):
    shape = (len(days), len(securities))
    fields = dict(dates=days, securities=tuple(securities), total_return=np.zeros(shape), open=np.full(shape, 10.0),
                  close=np.full(shape, 10.0), high=np.full(shape, 10.5), low=np.full(shape, 9.5),
                  volume=np.full(shape, 1e5), market_cap=np.full(shape, 1e9), industry=np.zeros(shape, dtype=int),
                  industry_return=np.zeros((len(days), 1)), market_return=np.zeros(len(days)), source="made up",
                  survivorship_free=True, synthetic=True)
    return Panel(**{**fields, **changes})


def graph(*links, available=datetime(2018, 6, 1, tzinfo=timezone.utc)) -> Store:
    built = Store()
    built.document("early", available, available, available, False)
    for source, target_ in links:
        built.assert_(built.relationship(source, target_, "supplies_to"), "early", "asserts", "made up",
                      provenance=Provenance(source_status="current"))
    return built


def mapped(*securities) -> "TableSecurityMap":
    return TableSecurityMap(SecurityInterval(f"n:{s}", s, None, None) for s in securities)


def with_window_returns(panel, values: dict):
    """Put each security's whole lookback return on the formation day."""
    returns = panel.total_return.copy()
    for security, value in values.items():
        returns[FORMATION, panel.column(security)] = value
    return replace(panel, total_return=returns)


def same(a, b) -> bool:
    return np.array_equal(np.asarray(a, dtype=float), np.asarray(b, dtype=float), equal_nan=True)


@unittest.skipIf(np is None, "needs numpy")
class Calendar(unittest.TestCase):
    def test_month_ends_leave_out_the_last_month(self):
        self.assertEqual([DAYS[i] for i in month_ends(DAYS)], [date(2019, 1, 31), date(2019, 2, 28)])

    def test_a_period_is_cut_at_the_next_formation_so_none_overlap(self):
        days = weekdays(date(2019, 1, 1), date(2019, 6, 28))
        self.assertEqual([days[p.formation] for p in holding_periods(days)],
                         [date(2019, 1, 31), date(2019, 2, 28), date(2019, 3, 29), date(2019, 4, 30), date(2019, 5, 31)])
        periods = holding_periods(days, horizon=22)        # February has 20 weekdays, so its period is cut
        january = periods[0]
        self.assertEqual((january.entry, january.exit, january.days), (january.formation + 1, periods[1].formation, 20))
        for earlier, later in zip(periods, periods[1:]):
            self.assertEqual(earlier.exit + 1, later.entry)
        self.assertEqual(holding_periods(days, horizon=5)[0].days, 5)

    def test_a_period_running_past_the_data_is_left_out(self):
        self.assertEqual([DAYS[p.formation] for p in holding_periods(DAYS)], [date(2019, 1, 31), date(2019, 2, 28)])
        self.assertEqual(holding_periods(DAYS[:FORMATION + 5]), (HoldingPeriod(DAYS.index(date(2019, 1, 31)),
                                                                              DAYS.index(date(2019, 2, 1)), FORMATION),))

    def test_the_cutoff_is_the_new_york_close(self):
        self.assertEqual(formation_cutoff(date(2019, 2, 28)), datetime(2019, 2, 28, 21, 0, tzinfo=timezone.utc))


@unittest.skipIf(np is None, "needs numpy")
class Signal(unittest.TestCase):
    def setUp(self):
        self.panel = with_window_returns(flat_panel(("S", "C1", "C2", "C3")), {"C1": 0.05, "C2": -0.02, "C3": 0.03})
        self.store = graph(("n:S", "n:C1"), ("n:S", "n:C2"), ("n:S", "n:C3"))
        self.map = mapped("S", "C1", "C2", "C3")

    def test_the_plans_worked_example(self):
        share = {"n:C1": 0.6, "n:C2": 0.2, "n:C3": 0.2}
        weighted = neighbour_signal(self.panel, self.store, self.map, FORMATION, weight=lambda link: share[link.target])
        self.assertAlmostEqual(weighted.customers[0], 0.032)
        equal = neighbour_signal(self.panel, self.store, self.map, FORMATION)
        self.assertAlmostEqual(equal.customers[0], 0.02)
        self.assertEqual((equal.customer_count[0], equal.supplier_count[0]), (3, 0))
        self.assertTrue(np.isnan(equal.suppliers[0]))
        self.assertTrue(same(equal.suppliers[1:], [0.0, 0.0, 0.0]))
        self.assertTrue(np.isnan(equal.customers[1:]).all())

    def test_the_window_ends_at_the_formation_close(self):
        returns = self.panel.total_return.copy()
        returns[FORMATION - 19, 1] = 0.10            # first day of the 20-day window
        returns[FORMATION - 20, 2] = 0.50            # the day before it
        moved = neighbour_signal(replace(self.panel, total_return=returns), self.store, self.map, FORMATION)
        self.assertAlmostEqual(moved.customers[0], ((1.05 * 1.10 - 1) - 0.02 + 0.03) / 3)

    def test_excess_is_net_of_the_market_by_default(self):
        market = np.zeros(len(DAYS))
        market[FORMATION] = 0.01
        panel = replace(self.panel, market_return=market)
        self.assertAlmostEqual(neighbour_signal(panel, self.store, self.map, FORMATION).customers[0], 0.01)
        self.assertAlmostEqual(neighbour_signal(panel, self.store, self.map, FORMATION, adjust="none").customers[0], 0.02)
        industry = np.zeros((len(DAYS), 2))
        industry[FORMATION, 1] = 0.05
        codes = np.zeros((len(DAYS), 4), dtype=int)
        codes[:, 1] = 1
        by_industry = lookback_returns(replace(panel, industry=codes, industry_return=industry), FORMATION, adjust="industry")
        self.assertTrue(np.allclose(by_industry, [0.0, 0.0, -0.02, 0.03]))
        with self.assertRaises(LinkgraphError):
            lookback_returns(panel, FORMATION, adjust="sector")

    def test_reversing_a_link_moves_the_firm_from_customers_to_suppliers(self):
        panel = with_window_returns(flat_panel(("A", "B")), {"B": 0.04})
        forward = neighbour_signal(panel, graph(("n:A", "n:B")), mapped("A", "B"), FORMATION)
        self.assertAlmostEqual(forward.customers[0], 0.04)
        self.assertTrue(np.isnan(forward.suppliers[0]))
        backward = neighbour_signal(panel, graph(("n:B", "n:A")), mapped("A", "B"), FORMATION)
        self.assertAlmostEqual(backward.suppliers[0], 0.04)
        self.assertTrue(np.isnan(backward.customers[0]))

    def test_a_neighbour_without_a_security_or_a_return_is_left_out_not_zero(self):
        returns = self.panel.total_return.copy()
        returns[FORMATION - 3, 2] = np.nan           # C2 missed a day of the window
        panel = replace(self.panel, total_return=returns)
        partial = mapped("S", "C1", "C2")            # C3 has no security
        signal = neighbour_signal(panel, self.store, partial, FORMATION)
        self.assertAlmostEqual(signal.customers[0], 0.05)
        self.assertEqual(signal.customer_count[0], 1)
        alone = neighbour_signal(panel, graph(("n:S", "n:C2"), ("n:S", "n:C3")), partial, FORMATION)
        self.assertTrue(np.isnan(alone.customers[0]))
        self.assertEqual(alone.customer_count[0], 0)

    def test_a_neighbour_outside_the_panel_or_itself_is_left_out(self):
        mapping = TableSecurityMap([SecurityInterval("n:S", "S", None, None), SecurityInterval("n:C1", "C1", None, None),
                                    SecurityInterval("n:C2", "ELSEWHERE", None, None), SecurityInterval("n:C3", "S", None, None)])
        self.assertAlmostEqual(neighbour_signal(self.panel, self.store, mapping, FORMATION).customers[0], 0.05)

    def test_a_security_reached_twice_counts_once_with_its_largest_weight(self):
        store = graph(("n:S", "n:C1"), ("n:S", "alias:C1"), ("n:S", "n:C2"))
        mapping = TableSecurityMap([*(SecurityInterval(f"n:{s}", s, None, None) for s in ("S", "C1", "C2")),
                                    SecurityInterval("alias:C1", "C1", None, None)])
        share = {"n:C1": 0.1, "alias:C1": 3.0, "n:C2": 1.0}
        signal = neighbour_signal(self.panel, store, mapping, FORMATION, weight=lambda link: share[link.target])
        self.assertAlmostEqual(signal.customers[0], (3.0 * 0.05 + 1.0 * -0.02) / 4.0)
        self.assertEqual(signal.customer_count[0], 2)

    def test_weights_none_leaves_out_and_negative_is_refused(self):
        skip = neighbour_signal(self.panel, self.store, self.map, FORMATION,
                                weight=lambda link: None if link.target == "n:C2" else 1.0)
        self.assertAlmostEqual(skip.customers[0], 0.04)
        with self.assertRaises(LinkgraphError):
            neighbour_signal(self.panel, self.store, self.map, FORMATION, weight=lambda link: -1.0)

    def test_a_document_available_after_the_cutoff_changes_nothing(self):
        cutoff = formation_cutoff(DAYS[FORMATION])
        panel = with_window_returns(flat_panel(("S", "C1", "C2", "C3", "LATE")),
                                    {"C1": 0.05, "C2": -0.02, "C3": 0.03, "LATE": 0.40})
        securities = mapped("S", "C1", "C2", "C3", "LATE")
        links = (("n:S", "n:C1"), ("n:S", "n:C2"), ("n:S", "n:C3"))
        base = neighbour_signal(panel, graph(*links), securities, FORMATION)
        for delay, visible in ((timedelta(seconds=1), False), (timedelta(0), True)):
            store = graph(*links)
            store.document("late", cutoff + delay, cutoff + delay, cutoff + delay, False)
            store.assert_(store.relationship("n:S", "n:LATE", "supplies_to"), "late", "asserts", "made up",
                          provenance=Provenance(source_status="current"))
            signal = neighbour_signal(panel, store, securities, FORMATION)
            unchanged = all(same(getattr(signal, name), getattr(base, name))
                            for name in ("customers", "suppliers", "customer_count", "supplier_count"))
            self.assertEqual(unchanged, not visible, msg=str(delay))
        self.assertAlmostEqual(signal.customers[0], (0.05 - 0.02 + 0.03 + 0.40) / 4)


@unittest.skipIf(np is None, "needs numpy")
class Target(unittest.TestCase):
    def test_entry_at_the_open_and_net_of_the_industry_at_formation(self):
        panel = flat_panel(("X", "Y"))
        period = holding_periods(DAYS)[1]
        open_, close, returns = panel.open.copy(), panel.close.copy(), panel.total_return.copy()
        open_[period.entry, 0], close[period.entry, 0] = 10.0, 11.0
        returns[period.entry, 0] = 0.5               # close to close, with the overnight move: not earned
        returns[period.entry + 1, 0], returns[period.exit, 0] = 0.02, -0.01
        returns[period.exit + 1, 0] = 0.30           # after the exit
        industry_return = np.zeros((len(DAYS), 2))
        industry_return[period.entry, 1], industry_return[period.exit, 1] = 0.01, 0.02
        codes = np.zeros((len(DAYS), 2), dtype=int)
        codes[:period.formation + 1, 0] = 1           # X moves to industry 0 after formation; industry 1 counts
        codes[:, 1] = INDUSTRY_UNKNOWN
        panel = replace(panel, open=open_, close=close, total_return=returns, industry=codes,
                        industry_return=industry_return)
        result = target(panel, period)
        self.assertAlmostEqual(result[0], 1.1 * 1.02 * 0.99 - 1 - (1.01 * 1.02 - 1))
        self.assertTrue(np.isnan(result[1]))

    def test_after_a_delisting_the_proceeds_earn_nothing(self):
        panel = flat_panel(("X",))
        period = holding_periods(DAYS)[1]
        returns, close = panel.total_return.copy(), panel.close.copy()
        returns[period.entry + 2, 0] = -0.30
        returns[period.entry + 3:, 0], close[period.entry + 3:, 0] = np.nan, np.nan
        self.assertAlmostEqual(target(replace(panel, total_return=returns, close=close), period)[0], -0.30)

    def test_no_entry_price_means_no_target(self):
        panel = flat_panel(("X",))
        period = holding_periods(DAYS)[1]
        open_ = panel.open.copy()
        open_[period.entry, 0] = np.nan
        self.assertTrue(np.isnan(target(replace(panel, open=open_), period)[0]))


@unittest.skipIf(np is None, "needs numpy")
class ControlsAndUniverse(unittest.TestCase):
    def test_window_return_reads_a_gap_as_missing(self):
        returns = np.array([[0.1, 0.1], [0.1, np.nan]])
        self.assertTrue(np.allclose(window_return(returns, 0, 1), [0.21, np.nan], equal_nan=True))
        self.assertTrue(np.isnan(window_return(returns, -1, 1)).all())

    def test_controls_on_the_synthetic_market(self):
        market = synthetic_market(firms=20, links=30, days=330, seed=3)
        panel = market.panel
        ends = month_ends(panel.dates)
        formation = ends[12]
        made = controls(panel, formation)
        returns = panel.total_return
        self.assertTrue(np.allclose(made.reversal, np.prod(1 + returns[ends[11] + 1:formation + 1], axis=0) - 1))
        self.assertTrue(np.allclose(made.momentum, np.prod(1 + returns[ends[0] + 1:ends[11] + 1], axis=0) - 1))
        self.assertTrue(np.allclose(made.volatility, returns[formation - 59:formation + 1].std(axis=0, ddof=1)))
        self.assertTrue(np.allclose(made.log_market_cap, np.log(panel.market_cap[formation])))
        dollars = panel.close[formation - 59:formation + 1] * panel.volume[formation - 59:formation + 1]
        self.assertTrue(np.allclose(made.amihud, (np.abs(returns[formation - 59:formation + 1]) / dollars * 1e6).mean(axis=0)))
        self.assertTrue(np.array_equal(made.industry, panel.industry[formation]))
        self.assertTrue(np.isnan(controls(panel, ends[11]).momentum).all())
        with self.assertRaises(LinkgraphError):
            controls(panel, formation - 1)

    def test_a_gap_leaves_the_control_missing(self):
        market = synthetic_market(firms=5, links=4, days=330, seed=3)
        formation = month_ends(market.panel.dates)[12]
        returns = market.panel.total_return.copy()
        returns[formation - 2, 0] = np.nan
        made = controls(replace(market.panel, total_return=returns), formation)
        self.assertTrue(np.isnan([made.reversal[0], made.volatility[0]]).all())
        self.assertFalse(np.isnan([made.momentum[0], made.amihud[0]]).any())     # the gap is outside momentum's months
        self.assertFalse(np.isnan(made.reversal[1:]).any())

    def test_the_universe_needs_five_dollars_and_the_size_cut(self):
        caps = np.tile(np.array([1e8, 2e8, 3e8, 4e8, 5e8, np.nan]), (len(DAYS), 1))
        closes = np.tile(np.array([10.0, 10.0, 10.0, 4.99, 10.0, 10.0]), (len(DAYS), 1))
        panel = flat_panel(("A", "B", "C", "D", "E", "F"), market_cap=caps, close=closes)
        # The 20th percentile of 1e8..5e8 is 1.8e8: A is below it, D is under $5, F has no size.
        self.assertEqual(universe(panel, FORMATION).tolist(), [False, True, True, False, True, False])


@unittest.skipIf(np is None, "needs numpy")
class NoLookAheadInPrices(unittest.TestCase):
    """Every market value after the formation day, changed at once, changes nothing at the formation but the target."""

    def setUp(self):
        self.market = synthetic_market(firms=30, links=60, days=330, seed=11)
        self.period = holding_periods(self.market.panel.dates)[12]

    def at_formation(self, panel):
        f = self.period.formation
        signal = neighbour_signal(panel, self.market.store, self.market.securities, f)
        made = controls(panel, f)
        return [signal.customers, signal.suppliers, signal.customer_count, signal.supplier_count, made.reversal,
                made.momentum, made.volatility, made.log_market_cap, made.amihud, made.industry, universe(panel, f)]

    def test_changing_everything_after_formation_changes_no_signal_control_or_universe(self):
        panel, after = self.market.panel, slice(self.period.formation + 1, None)
        rng = np.random.default_rng(0)
        changed = {}
        for name in ("open", "close", "high", "low", "volume", "market_cap"):
            changed[name] = getattr(panel, name).copy()
            changed[name][after] *= rng.uniform(0.1, 10.0, changed[name][after].shape)
        for name in ("total_return", "industry_return", "market_return"):
            changed[name] = getattr(panel, name).copy()
            changed[name][after] = rng.normal(0.0, 0.1, changed[name][after].shape)
        changed["industry"] = panel.industry.copy()
        changed["industry"][after] = (changed["industry"][after] + 1) % panel.industry_return.shape[1]
        moved = replace(panel, **changed)
        for before, now in zip(self.at_formation(panel), self.at_formation(moved)):
            self.assertTrue(same(before, now))
        self.assertFalse(same(target(panel, self.period), target(moved, self.period)))

    def test_a_return_in_the_holding_window_changes_only_that_target(self):
        panel = self.market.panel
        returns = panel.total_return.copy()
        returns[self.period.entry + 5, 7] += 0.10
        moved = replace(panel, total_return=returns)
        for before, now in zip(self.at_formation(panel), self.at_formation(moved)):
            self.assertTrue(same(before, now))
        difference = ~np.isclose(target(panel, self.period), target(moved, self.period))
        self.assertEqual(np.flatnonzero(difference).tolist(), [7])


if __name__ == "__main__":
    unittest.main()
