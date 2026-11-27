"""Baselines B0 to B5, and that B5 is fitted on training periods only."""

import math
import unittest
from dataclasses import replace
from datetime import date

try:
    import numpy as np
except ImportError:      # the research code needs numpy; the rest of the suite does not
    np = None

from linkgraph.core.errors import LinkgraphError

if np is not None:
    from linkgraph.research.baselines import RelationModel, fit_relation_model, own_momentum, sector_momentum, zero
    from linkgraph.research.calendar import holding_periods
    from linkgraph.research.features import NeighbourSignal, controls, neighbour_signal, universe
    from linkgraph.research.periods import in_training
    from linkgraph.research.synthetic import synthetic_market


def training_inputs(market, periods):
    signals = [neighbour_signal(market.panel, market.store, market.securities, p.formation) for p in periods]
    return signals, [universe(market.panel, p.formation) for p in periods]


@unittest.skipIf(np is None, "needs numpy")
class Simple(unittest.TestCase):
    def setUp(self):
        self.market = synthetic_market(firms=20, links=30, days=330, seed=3)
        self.formation = holding_periods(self.market.panel.dates)[13].formation

    def test_zero_and_own_momentum(self):
        panel = self.market.panel
        self.assertEqual(zero(panel, self.formation).tolist(), [0.0] * 20)
        self.assertTrue(np.array_equal(own_momentum(panel, self.formation), controls(panel, self.formation).momentum))

    def test_sector_momentum_is_the_industry_lookback_net_of_the_market(self):
        panel = self.market.panel
        f = self.formation
        window = slice(f - 19, f + 1)
        industry = np.prod(1 + panel.industry_return[window], axis=0) - 1
        market = np.prod(1 + panel.market_return[window]) - 1
        expected = industry[panel.industry[f]] - market
        self.assertTrue(np.allclose(sector_momentum(panel, f), expected))
        codes = panel.industry.copy()
        codes[f, 0] = -1
        self.assertTrue(math.isnan(sector_momentum(replace(panel, industry=codes), f)[0]))


@unittest.skipIf(np is None, "needs numpy")
class RelationSpecific(unittest.TestCase):
    def test_the_planted_customer_effect_gets_the_larger_slope(self):
        market = synthetic_market(effect=0.5, seed=1)
        periods = [p for p in holding_periods(market.panel.dates) if in_training(market.panel, p)]
        model = fit_relation_model(market.panel, periods, *training_inputs(market, periods))
        self.assertGreater(model.customers, 0.2)
        self.assertGreater(model.customers, 4 * abs(model.suppliers))
        self.assertEqual(model.periods, len(periods))
        shrunk = fit_relation_model(market.panel, periods, *training_inputs(market, periods), ridge=1e6)
        self.assertLess(abs(shrunk.customers), abs(model.customers) / 10)

    def test_a_missing_side_reads_as_zero_and_neither_side_has_no_prediction(self):
        model = RelationModel(0.01, 2.0, -1.0, 10, 1, 0.0)
        signal = NeighbourSignal(np.array([0.1, np.nan, np.nan, 0.1]), np.array([np.nan, 0.2, np.nan, 0.2]),
                                 np.zeros(4, dtype=int), np.zeros(4, dtype=int))
        self.assertTrue(np.allclose(model.predict(signal), [0.21, -0.19, np.nan, 0.01], equal_nan=True))

    def test_a_period_outside_training_is_refused_even_on_synthetic_data(self):
        market = synthetic_market(firms=30, links=60, days=300, seed=2, start=date(2020, 3, 2))
        periods = holding_periods(market.panel.dates)
        inside = [p for p in periods if in_training(market.panel, p)]
        straddling = [p for p in periods if market.panel.dates[p.formation] == date(2020, 12, 31)]
        self.assertEqual(len(straddling), 1)             # formed in training, exits in January 2021: purged
        self.assertFalse(in_training(market.panel, straddling[0]))
        fit_relation_model(market.panel, inside, *training_inputs(market, inside))
        for chosen in (straddling, periods):
            with self.assertRaisesRegex(LinkgraphError, "spec.TRAIN"):
                fit_relation_model(market.panel, chosen, *training_inputs(market, chosen))

    def test_a_negative_ridge_is_refused(self):
        market = synthetic_market(firms=20, links=30, days=120, seed=2)
        periods = list(holding_periods(market.panel.dates))
        with self.assertRaises(LinkgraphError):
            fit_relation_model(market.panel, periods, *training_inputs(market, periods), ridge=-1.0)


if __name__ == "__main__":
    unittest.main()
