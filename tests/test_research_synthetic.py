"""The synthetic market: its planted effect shows through the signal and the target, and nothing shows without it."""

import unittest
from datetime import date

try:
    import numpy as np
except ImportError:      # the research code needs numpy; the rest of the suite does not
    np = None

from linkgraph.core.errors import LinkgraphError

if np is not None:
    from linkgraph.research.calendar import formation_cutoff, holding_periods
    from linkgraph.research.contracts import links_as_of
    from linkgraph.research.features import neighbour_signal, target
    from linkgraph.research.synthetic import synthetic_market


def correlations(market):
    """Per holding period, the cross-sectional correlation of target with the customer and with the supplier signal."""
    found = {"customers": [], "suppliers": []}
    for period in holding_periods(market.panel.dates):
        signal = neighbour_signal(market.panel, market.store, market.securities, period.formation)
        outcome = target(market.panel, period)
        for name in found:
            values = getattr(signal, name)
            usable = ~np.isnan(values) & ~np.isnan(outcome)
            if usable.sum() > 10:
                found[name].append(np.corrcoef(values[usable], outcome[usable])[0, 1])
    return {name: np.array(values) for name, values in found.items()}


def mean_and_error(values):
    return values.mean(), values.std(ddof=1) / np.sqrt(len(values))


@unittest.skipIf(np is None, "needs numpy")
class Synthetic(unittest.TestCase):
    # Thresholds are in standard errors of the mean monthly correlation: about 0.018 with 100 firms over 34 months.
    @classmethod
    def setUpClass(cls):
        cls.planted = correlations(synthetic_market(effect=0.5, seed=1))
        cls.null = correlations(synthetic_market(effect=0.0, seed=1))

    def test_the_planted_effect_shows_in_the_customer_signal(self):
        mean, error = mean_and_error(self.planted["customers"])
        self.assertGreater(len(self.planted["customers"]), 30)
        self.assertGreater(mean, 0.15)
        self.assertGreater(mean, 6 * error)

    def test_the_supplier_signal_carries_none_of_it(self):
        mean, error = mean_and_error(self.planted["suppliers"])
        self.assertLess(abs(mean), 4 * error)

    def test_without_the_effect_the_signal_predicts_nothing(self):
        for name in ("customers", "suppliers"):
            mean, error = mean_and_error(self.null[name])
            self.assertLess(abs(mean), 4 * error, msg=name)

    def test_the_same_seed_gives_the_same_market(self):
        first, again, other = (synthetic_market(firms=20, links=40, days=120, seed=s) for s in (5, 5, 6))
        for name in ("total_return", "open", "close", "high", "low", "volume", "market_cap", "industry",
                     "industry_return", "market_return"):
            self.assertTrue(np.array_equal(getattr(first.panel, name), getattr(again.panel, name)), msg=name)
        self.assertEqual(first.links, again.links)
        self.assertFalse(np.array_equal(first.panel.total_return, other.panel.total_return))

    def test_it_is_marked_synthetic_and_its_graph_matches_its_links(self):
        market = synthetic_market(firms=20, links=40, days=120, seed=5)
        self.assertTrue(market.panel.synthetic)
        self.assertIn("synthetic", market.panel.source)
        seen = links_as_of(market.store, formation_cutoff(market.panel.dates[30]))
        column = {node: j for j, node in enumerate(market.nodes)}
        self.assertEqual(sorted((column[link.source], column[link.target]) for link in seen), list(market.links))
        late = synthetic_market(firms=20, links=40, days=760, seed=5)
        last = holding_periods(late.panel.dates)[-1].formation
        self.assertEqual(len(links_as_of(late.store, formation_cutoff(late.panel.dates[last]), statuses=("active",))), 40)
        self.assertEqual(market.securities.security_of(market.nodes[3], date(2015, 3, 2)), market.panel.securities[3])
        with self.assertRaises(LinkgraphError):
            synthetic_market(firms=3, links=7)


if __name__ == "__main__":
    unittest.main()
