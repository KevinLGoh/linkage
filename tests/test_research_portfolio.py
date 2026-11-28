"""The long-short portfolio: legs, hand-worked gross and net returns under both cost cases, turnover and spreads."""

import math
import unittest
from dataclasses import replace
from datetime import date, timedelta

try:
    import numpy as np
except ImportError:      # the research code needs numpy; the rest of the suite does not
    np = None

from linkgraph.core.errors import LinkgraphError

if np is not None:
    from linkgraph.research.calendar import holding_periods
    from linkgraph.research.contracts import Panel
    from linkgraph.research.features import target, universe
    from linkgraph.research.portfolio import (ADVERSE, BASE, backtest, held_weights, holding_return, leg_weights,
                                              performance, spread_estimate)
    from linkgraph.research.sources import corwin_schultz
    from linkgraph.research.synthetic import synthetic_market
    from linkgraph.validation.ledger import _leg


def weekdays(first: date, last: date) -> tuple:
    days, day = [], first
    while day <= last:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return tuple(days)


DAYS = weekdays(date(2019, 1, 1), date(2019, 3, 29))


def flat_panel(securities, **changes):
    shape = (len(DAYS), len(securities))
    fields = dict(dates=DAYS, securities=tuple(securities), total_return=np.zeros(shape), open=np.full(shape, 10.0),
                  close=np.full(shape, 10.0), high=np.full(shape, 10.5), low=np.full(shape, 9.5),
                  volume=np.full(shape, 1e5), market_cap=np.full(shape, 1e9), industry=np.zeros(shape, dtype=int),
                  industry_return=np.zeros((len(DAYS), 1)), market_return=np.zeros(len(DAYS)), source="made up",
                  survivorship_free=True, synthetic=True)
    return Panel(**{**fields, **changes})


@unittest.skipIf(np is None, "needs numpy")
class Legs(unittest.TestCase):
    def test_quintiles_are_value_weighted(self):
        signal = np.arange(10.0)
        caps = np.array([1, 3, 5, 5, 5, 5, 5, 5, 2, 6], dtype=float)
        long, short = leg_weights(signal, caps, np.ones(10, dtype=bool))
        self.assertTrue(np.allclose(long, [0] * 8 + [0.25, 0.75]))
        self.assertTrue(np.allclose(short, [0.25, 0.75] + [0] * 8))

    def test_untradable_firms_are_left_out_before_the_quintile_is_cut(self):
        tradable = np.ones(10, dtype=bool)
        tradable[9] = False
        long, short = leg_weights(np.arange(10.0), np.ones(10), tradable)
        self.assertTrue(np.allclose(long, [0] * 8 + [1, 0]))        # nine firms: a fifth floors to a leg of one
        self.assertTrue(np.allclose(short, [1] + [0] * 9))

    def test_ties_constant_signals_and_too_few_firms_take_no_position(self):
        for signal in (np.zeros(10), np.array([np.nan] * 9 + [1.0]), np.array([1.0, 1.0, 2.0])):
            long, short = leg_weights(signal, np.ones(len(signal)), np.ones(len(signal), dtype=bool))
            self.assertFalse(long.any() or short.any(), msg=str(signal))
        long, short = leg_weights(np.array([1.0, 2.0]), np.ones(2), np.ones(2, dtype=bool))
        self.assertEqual((long.tolist(), short.tolist()), ([0.0, 1.0], [1.0, 0.0]))


@unittest.skipIf(np is None, "needs numpy")
class HandWorked(unittest.TestCase):
    """Two stocks: long A, short B, one period of 20 trading days."""

    def setUp(self):
        self.long, self.short = np.array([[1.0, 0.0]]), np.array([[0.0, 1.0]])
        self.returns = np.array([[0.10, -0.05]])
        self.entry, self.exit = np.array([[0.02, 0.04]]), np.array([[0.03, 0.01]])

    def test_base_costs(self):
        result = performance(self.long, self.short, self.returns, self.entry, self.exit, [20], BASE)
        self.assertAlmostEqual(result.gross[0], 0.15)
        entry = (0.02 / 2 + 0.0005) + (0.04 / 2 + 0.0005)                 # 0.031
        exit = 1.10 * (0.03 / 2 + 0.0005) + 0.95 * (0.01 / 2 + 0.0005)    # 0.022275, on the dollars held at exit
        borrow = 0.0050 * 20 / 252
        self.assertAlmostEqual(result.net[0], 0.15 - entry - exit - borrow)
        self.assertAlmostEqual(result.net[0], 0.0963281746, places=9)

    def test_adverse_costs_double_spread_and_commission_and_raise_borrow(self):
        result = performance(self.long, self.short, self.returns, self.entry, self.exit, [20], ADVERSE)
        entry = (0.02 + 0.001) + (0.04 + 0.001)                           # 0.062
        exit = 1.10 * (0.03 + 0.001) + 0.95 * (0.01 + 0.001)              # 0.04455
        borrow = 0.0200 * 20 / 252
        self.assertAlmostEqual(result.gross[0], 0.15)
        self.assertAlmostEqual(result.net[0], 0.15 - entry - exit - borrow)
        self.assertAlmostEqual(result.net[0], 0.0418626984, places=9)

    def test_turnover_by_hand(self):
        # Period 1 from cash; period 2 swaps the legs; period 3 holds them.
        long = np.array([[1.0, 0.0], [0.0, 1.0], [0.0, 1.0]])
        result = performance(long, long[:, ::-1], np.zeros((3, 2)), np.zeros((3, 2)), np.zeros((3, 2)), [20] * 3, BASE)
        self.assertTrue(np.allclose(result.turnover, [0.5, 1.0, 0.0]))
        self.assertAlmostEqual(result.mean_turnover, 0.5)
        # Two names drift apart in the long leg: A +20%, B 0% leaves 0.6/1.1 and 0.5/1.1, rebalanced to halves.
        long = np.array([[0.5, 0.5, 0.0], [0.5, 0.5, 0.0]])
        short = np.array([[0.0, 0.0, 1.0], [0.0, 0.0, 1.0]])
        returns = np.array([[0.2, 0.0, 0.0], [0.0, 0.0, 0.0]])
        drifted = performance(long, short, returns, np.zeros((2, 3)), np.zeros((2, 3)), [20, 20], BASE)
        moved = (abs(0.5 - 0.6 / 1.1) + abs(0.5 - 0.5 / 1.1)) / 2
        self.assertAlmostEqual(drifted.turnover[1], (moved + 0.0) / 2)

    def test_no_position_costs_nothing_and_a_held_security_needs_a_spread(self):
        nothing = performance(np.zeros((1, 2)), np.zeros((1, 2)), self.returns, self.entry, self.exit, [20], ADVERSE)
        self.assertEqual((nothing.gross[0], nothing.net[0], bool(nothing.traded[0])), (0.0, 0.0, False))
        with self.assertRaises(LinkgraphError):
            performance(self.long, self.short, self.returns, np.array([[np.nan, 0.04]]), self.exit, [20], BASE)

    def test_sharpe_is_annualised_from_monthly_net_returns(self):
        long = np.tile([1.0, 0.0], (4, 1))
        returns = np.array([[0.02, 0.0], [0.01, 0.0], [0.03, 0.0], [0.00, 0.0]])
        free = replace(BASE, commission_bps=0.0, borrow_bps=0.0)
        result = performance(long, long[:, ::-1], returns, np.zeros((4, 2)), np.zeros((4, 2)), [20] * 4, free)
        net = returns[:, 0]
        self.assertAlmostEqual(result.net_sharpe, net.mean() / net.std(ddof=1) * math.sqrt(12))
        self.assertTrue(math.isnan(performance(long[:1], long[:1, ::-1], returns[:1], np.zeros((1, 2)),
                                               np.zeros((1, 2)), [20], free).net_sharpe))


@unittest.skipIf(np is None, "needs numpy")
class OnAPanel(unittest.TestCase):
    def test_flat_prices_lose_exactly_the_costs(self):
        panel = flat_panel(("A", "B"))
        periods = holding_periods(DAYS)
        signals = [np.array([2.0, 1.0])] * len(periods)
        universes = [np.ones(2, dtype=bool)] * len(periods)
        spreads = np.full(panel.close.shape, 0.02)
        base, adverse = backtest(panel, periods, signals, universes, spreads=spreads)
        for period, gross, net in zip(periods, base.gross, base.net):
            self.assertEqual(gross, 0.0)
            self.assertAlmostEqual(net, -2 * 2 * (0.01 + 0.0005) - 0.005 * period.days / 252)
        self.assertAlmostEqual(adverse.net[0], -2 * 2 * (0.02 + 0.001) - 0.02 * periods[0].days / 252)

    def test_a_missing_spread_takes_the_median_of_the_day(self):
        panel = flat_panel(("A", "B", "C"))
        period = holding_periods(DAYS)[:1]
        spreads = np.tile([np.nan, 0.02, 0.04], (len(DAYS), 1))
        base, _ = backtest(panel, period, [np.array([2.0, 1.0, np.nan])], [np.ones(3, dtype=bool)], spreads=spreads)
        self.assertAlmostEqual(base.net[0], -(0.0155 + 0.0105) * 2 - 0.005 * period[0].days / 252)

    def test_holding_return_is_the_target_without_its_industry(self):
        market = synthetic_market(firms=20, links=30, days=200, seed=8)
        period = holding_periods(market.panel.dates)[4]
        industry = np.prod(1 + market.panel.industry_return[period.entry:period.exit + 1], axis=0) - 1
        own = holding_return(market.panel, period)
        self.assertTrue(np.allclose(own - industry[market.panel.industry[period.formation]],
                                    target(market.panel, period)))

    def test_the_spread_estimate_reads_nothing_after_its_day(self):
        market = synthetic_market(firms=10, links=10, days=120, seed=8)
        panel, day = market.panel, 70
        expected = np.nanmean(corwin_schultz(panel.high[day - 20:day + 1], panel.low[day - 20:day + 1],
                                             panel.close[day - 20:day + 1]), axis=0)
        self.assertTrue(np.allclose(spread_estimate(panel, day), expected))
        high = panel.high.copy()
        high[day + 1:] *= 3
        self.assertTrue(np.array_equal(spread_estimate(replace(panel, high=high), day), spread_estimate(panel, day)))


@unittest.skipIf(np is None, "needs numpy")
class EntryDay(unittest.TestCase):
    """What is held is fixed before the entry open; the entry close only sets a held position's return."""

    def test_changing_or_removing_any_entry_close_changes_no_weight_held(self):
        market = synthetic_market(firms=30, links=60, days=330, seed=5)
        panel, periods = market.panel, holding_periods(market.panel.dates)
        rng = np.random.default_rng(1)
        signals = [rng.normal(size=30) for _ in periods]
        universes = [universe(panel, p.formation) for p in periods]
        close = panel.close.copy()
        entries = [p.entry for p in periods]
        close[entries] *= rng.uniform(0.5, 2.0, close[entries].shape)
        close[entries, ::3] = np.nan
        moved = replace(panel, close=close)
        for period, signal, eligible in zip(periods, signals, universes):
            for before, after in zip(held_weights(panel, period, signal, eligible),
                                     held_weights(moved, period, signal, eligible)):
                self.assertTrue(np.array_equal(before, after))
        base, moved_base = backtest(panel, periods, signals, universes)[0], backtest(moved, periods, signals, universes)[0]
        self.assertTrue(np.array_equal(base.traded, moved_base.traded))
        self.assertTrue(np.isfinite(moved_base.net).all())

    def test_a_security_that_does_not_open_is_left_out_after_the_cut(self):
        panel = flat_panel(tuple("ABCDEFGHIJ"), market_cap=np.tile([1.0] * 8 + [1.0, 3.0], (len(DAYS), 1)))
        period = holding_periods(DAYS)[0]
        open_ = panel.open.copy()
        open_[period.entry, 9] = np.nan
        long, short = held_weights(replace(panel, open=open_), period, np.arange(10.0), np.ones(10, dtype=bool))
        self.assertEqual(long.tolist(), [0.0] * 8 + [1.0, 0.0])         # cut as {I: 0.25, J: 0.75}; J is not bought
        self.assertEqual(short.tolist(), [0.5, 0.5] + [0.0] * 8)

    def test_a_position_without_an_entry_close_earns_nothing_that_day(self):
        period = holding_periods(DAYS)[0]
        signals, universes = [np.array([2.0, 1.0])], [np.ones(2, dtype=bool)]
        spreads = np.full((len(DAYS), 2), 0.02)
        halted = flat_panel(("A", "B"))
        close, returns = halted.close.copy(), halted.total_return.copy()
        close[period.entry, 0] = np.nan
        returns[period.entry, 0] = 0.40               # not read: the entry day earns close over open
        returns[period.entry + 1, 0] = 0.05           # from the formation close of 10 to 10.50
        halted = replace(halted, close=close, total_return=returns)
        delisted = flat_panel(("A", "B"))
        close, open_, returns = delisted.close.copy(), delisted.open.copy(), delisted.total_return.copy()
        close[period.entry:, 0], open_[period.entry + 1:, 0], returns[period.entry + 1:, 0] = np.nan, np.nan, np.nan
        delisted = replace(delisted, close=close, open=open_, total_return=returns)
        for panel, own in ((halted, 0.05), (delisted, 0.0)):
            self.assertAlmostEqual(holding_return(panel, period)[0], own)
            self.assertAlmostEqual(target(panel, period)[0], own)              # the industry earns nothing here
            base, _ = backtest(panel, (period,), signals, universes, spreads=spreads)
            self.assertAlmostEqual(base.gross[0], own)
            costs = 2 * (0.01 + 0.0005) + (1 + own) * (0.01 + 0.0005) + (0.01 + 0.0005) + 0.005 * period.days / 252
            self.assertAlmostEqual(base.net[0], own - costs)
            leg, dropped = _leg(panel, {"A": 1.0}, holding_return(panel, period))
            self.assertEqual((leg.tolist(), dropped), ([1.0, 0.0], []))      # the ledger keeps it too


if __name__ == "__main__":
    unittest.main()
