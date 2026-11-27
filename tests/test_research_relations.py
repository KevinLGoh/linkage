"""The relationship data as a switch (E0 to E5) and the ablations that change the neighbour sets."""

import unittest
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

try:
    import numpy as np
except ImportError:      # the research code needs numpy; the rest of the suite does not
    np = None

from linkgraph.core.errors import LinkgraphError
from linkgraph.store.temporal import Provenance, Store

if np is not None:
    from linkgraph.research.calendar import formation_cutoff, holding_periods
    from linkgraph.research.contracts import Panel, SecurityInterval, TableSecurityMap
    from linkgraph.research.features import neighbour_signal
    from linkgraph.research.relations import (Edge, Study, industry_edges, neighbour_signals, resolved_parameter,
                                              reversed_edges, shuffled_edges, store_edges, without_hubs)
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


def flat_panel(securities, **changes):
    shape = (len(DAYS), len(securities))
    fields = dict(dates=DAYS, securities=tuple(securities), total_return=np.zeros(shape), open=np.full(shape, 10.0),
                  close=np.full(shape, 10.0), high=np.full(shape, 10.5), low=np.full(shape, 9.5),
                  volume=np.full(shape, 1e5), market_cap=np.full(shape, 1e9), industry=np.zeros(shape, dtype=int),
                  industry_return=np.zeros((len(DAYS), 2)), market_return=np.zeros(len(DAYS)), source="made up",
                  survivorship_free=True, synthetic=True)
    return Panel(**{**fields, **changes})


def with_window_returns(panel, values: dict):
    returns = panel.total_return.copy()
    for security, value in values.items():
        returns[FORMATION, panel.column(security)] = value
    return replace(panel, total_return=returns)


def graph(*links, available=datetime(2018, 6, 1, tzinfo=timezone.utc), exposure=None) -> Store:
    built = Store()
    built.document("early", available, available, available, False)
    for source, target in links:
        built.assert_(built.relationship(source, target, "supplies_to"), "early", "asserts", "made up",
                      exposure=(exposure or {}).get((source, target)), provenance=Provenance(source_status="current"))
    return built


def mapped(*securities):
    return TableSecurityMap(SecurityInterval(f"n:{s}", s, None, None) for s in securities)


def same(a, b) -> bool:
    return np.array_equal(np.asarray(a, dtype=float), np.asarray(b, dtype=float), equal_nan=True)


@unittest.skipIf(np is None, "needs numpy")
class Switch(unittest.TestCase):
    def setUp(self):
        self.panel = with_window_returns(flat_panel(("S", "C1", "C2", "C3")), {"C1": 0.05, "C2": -0.02, "C3": 0.03})
        self.securities = mapped("S", "C1", "C2", "C3")

    def test_e3_alone_reproduces_neighbour_signal_exactly(self):
        market = synthetic_market(firms=60, links=150, days=400, seed=4)
        study = Study(market.panel, market.securities, extracted=market.store)
        share = lambda link: None if link.relationship_id % 7 == 0 else 1 + link.relationship_id % 3
        for period in holding_periods(market.panel.dates)[::3]:
            for weight, adjust in ((None, "market"), (share, "none")):
                expected = neighbour_signal(market.panel, market.store, market.securities, period.formation,
                                            weight=weight, adjust=adjust)
                found = neighbour_signals(study, "E3", period.formation, weight=weight, adjust=adjust).signal
                for name in ("customers", "suppliers", "customer_count", "supplier_count"):
                    self.assertTrue(np.array_equal(getattr(found, name), getattr(expected, name), equal_nan=True),
                                    msg=f"{name} at {period.formation}")

    def test_e0_has_no_neighbours_and_e2_reads_the_conventional_store(self):
        conventional = graph(("n:S", "n:C1"))
        study = Study(self.panel, self.securities, conventional=conventional, extracted=graph(("n:S", "n:C2")))
        none = neighbour_signals(study, "E0", FORMATION).signal
        self.assertTrue(np.isnan(none.customers).all() and np.isnan(none.suppliers).all())
        self.assertAlmostEqual(neighbour_signals(study, "E2", FORMATION).signal.customers[0], 0.05)
        self.assertAlmostEqual(neighbour_signals(study, "E3", FORMATION).signal.customers[0], -0.02)

    def test_e5_combines_both_and_counts_a_shared_pair_once_with_its_larger_weight(self):
        exposure = lambda link: {"big": 3.0, "small": 1.0}.get(link.exposure)
        conventional = graph(("n:S", "n:C1"), ("n:S", "n:C2"),
                             exposure={("n:S", "n:C1"): "small", ("n:S", "n:C2"): "small"})
        extracted = graph(("n:S", "n:C1"), ("n:S", "n:C3"), exposure={("n:S", "n:C1"): "big", ("n:S", "n:C3"): "small"})
        study = Study(self.panel, self.securities, conventional=conventional, extracted=extracted)
        both = neighbour_signals(study, "E5", FORMATION, weight=exposure).signal
        self.assertAlmostEqual(both.customers[0], (3.0 * 0.05 + 1.0 * -0.02 + 1.0 * 0.03) / 5.0)
        self.assertEqual(both.customer_count[0], 3)

    def test_a_missing_store_or_an_unknown_experiment_is_refused(self):
        study = Study(self.panel, self.securities, extracted=graph(("n:S", "n:C1")))
        for experiment in ("E2", "E5", "E4", "E9"):
            with self.assertRaises(LinkgraphError, msg=experiment):
                neighbour_signals(study, experiment, FORMATION)

    def test_e1_links_every_pair_in_an_industry_at_formation(self):
        codes = np.tile(np.array([0, 0, 1, 0, -1]), (len(DAYS), 1))
        codes[FORMATION + 1:, 2] = 0                 # a later change of industry is not seen
        panel = replace(with_window_returns(flat_panel(("A", "B", "C", "D", "E")), {"B": 0.06, "D": 0.02, "E": 0.5}),
                        industry=codes)
        study = Study(panel, mapped("A", "B", "C", "D", "E"))
        signal = neighbour_signals(study, "E1", FORMATION).signal
        self.assertTrue(np.allclose(signal.customers, [0.04, 0.01, np.nan, 0.03, np.nan], equal_nan=True))
        self.assertTrue(same(signal.customers, signal.suppliers))
        self.assertEqual(len(industry_edges(panel, FORMATION)), 6)
        with self.assertRaises(LinkgraphError):
            neighbour_signals(study, "E1", FORMATION, weight=lambda link: 1.0)
        replaced = neighbour_signals(Study(panel, mapped("A", "B", "C", "D", "E"), extracted=graph(("n:A", "n:C"))),
                                     "E3", FORMATION, ablation="industry_edges").signal
        self.assertTrue(same(replaced.customers, signal.customers))


@unittest.skipIf(np is None, "needs numpy")
class Ablations(unittest.TestCase):
    def setUp(self):
        self.panel = with_window_returns(flat_panel(("S", "C1", "C2", "C3")),
                                         {"S": 0.01, "C1": 0.05, "C2": -0.02, "C3": 0.03})
        self.study = Study(self.panel, mapped("S", "C1", "C2", "C3"), extracted=graph(("n:S", "n:C1"), ("n:S", "n:C2")))

    def test_no_edges_leaves_every_firm_without_a_signal(self):
        found = neighbour_signals(self.study, "E3", FORMATION, ablation="no_edges")
        self.assertEqual(found.edges, ())
        self.assertTrue(np.isnan(found.signal.customers).all() and np.isnan(found.signal.suppliers).all())

    def test_reversing_moves_neighbours_from_customers_to_suppliers(self):
        forward = neighbour_signals(self.study, "E3", FORMATION).signal
        backward = neighbour_signals(self.study, "E3", FORMATION, ablation="reversed").signal
        self.assertTrue(same(backward.suppliers, forward.customers) and same(backward.customers, forward.suppliers))
        self.assertEqual(reversed_edges([Edge(0, 1, 2.0)]), (Edge(1, 0, 2.0),))

    def test_equal_weights_drops_the_exposure_weight(self):
        weighted = neighbour_signals(self.study, "E3", FORMATION,
                                     weight=lambda link: 9.0 if link.target == "n:C1" else 1.0)
        equal = neighbour_signals(self.study, "E3", FORMATION, weight=lambda link: 9.0, ablation="equal_weights")
        self.assertAlmostEqual(weighted.signal.customers[0], (9 * 0.05 - 0.02) / 10)
        self.assertAlmostEqual(equal.signal.customers[0], 0.015)

    def test_an_older_snapshot_misses_links_published_since(self):
        cutoff = formation_cutoff(DAYS[FORMATION])
        store = graph(("n:S", "n:C1"))
        late = cutoff - timedelta(days=30)
        store.document("late", late, late, late, False)
        store.assert_(store.relationship("n:S", "n:C2", "supplies_to"), "late", "asserts", "made up",
                      provenance=Provenance(source_status="current"))
        study = replace(self.study, extracted=store)
        self.assertEqual(neighbour_signals(study, "E3", FORMATION).signal.customer_count[0], 2)
        self.assertEqual(neighbour_signals(study, "E3", FORMATION, ablation="older_graph", parameter=31)
                         .signal.customer_count[0], 1)
        self.assertEqual(neighbour_signals(study, "E3", FORMATION, ablation="older_graph", parameter=29)
                         .signal.customer_count[0], 2)

    def test_hubs_are_the_most_connected_share_rounded_up_with_ties(self):
        star = [Edge(0, c, 1.0) for c in (1, 2, 3, 4)] + [Edge(5, 6, 1.0), Edge(6, 7, 1.0)]
        # Eight linked securities with degrees 4 (firm 0), 2 (firm 6) and 1.
        self.assertEqual(without_hubs(star, 0.1), (Edge(5, 6, 1.0), Edge(6, 7, 1.0)))     # ceil(0.8) = 1 hub
        self.assertEqual(without_hubs(star, 0.2), ())                                      # ceil(1.6) = 2 hubs
        tied = [Edge(0, c, 1.0) for c in (1, 2, 3)] + [Edge(4, c, 1.0) for c in (5, 6, 7)] + [Edge(8, 9, 1.0)]
        self.assertEqual(without_hubs(tied, 0.1), (Edge(8, 9, 1.0),))                     # firm 4 ties firm 0
        self.assertEqual(without_hubs([], 0.1), ())

    def test_parameters_are_checked(self):
        self.assertEqual(resolved_parameter("drop_hubs", None), 0.05)
        self.assertIsNone(resolved_parameter("reversed", None))
        for ablation, value in (("reversed", 1), ("drop_hubs", 1.5), ("older_graph", -1), ("execution_delay", 0.5),
                                ("shuffle", None)):
            with self.assertRaises(LinkgraphError, msg=ablation):
                resolved_parameter(ablation, value)


@unittest.skipIf(np is None, "needs numpy")
class Shuffle(unittest.TestCase):
    def setUp(self):
        self.market = synthetic_market(firms=80, links=240, days=60, industries=4, seed=9)
        self.formation = 40
        self.edges = store_edges(self.market.panel, (self.market.store,), self.market.securities, self.formation,
                                 weight=lambda link: float(link.relationship_id))
        self.industry = self.market.panel.industry[self.formation]

    def test_degrees_weights_and_industry_pairs_are_kept(self):
        shuffled, dropped = shuffled_edges(self.edges, self.industry, 3)
        self.assertEqual(dropped, 0)
        self.assertNotEqual(set(shuffled), set(self.edges))
        for key in (lambda e: e.supplier, lambda e: e.customer, lambda e: (e.supplier, self.industry[e.customer]),
                    lambda e: (e.supplier, e.weight)):
            self.assertEqual(Counter(map(key, shuffled)), Counter(map(key, self.edges)))
        pairs = [(e.supplier, e.customer) for e in shuffled]
        self.assertEqual(len(pairs), len(set(pairs)))
        self.assertFalse(any(s == c for s, c in pairs))
        self.assertEqual(set(pairs) & {(e.supplier, e.customer) for e in self.edges}, set())

    def test_the_same_seed_gives_the_same_shuffle(self):
        self.assertEqual(shuffled_edges(self.edges, self.industry, 3), shuffled_edges(self.edges, self.industry, 3))
        self.assertNotEqual(shuffled_edges(self.edges, self.industry, 3), shuffled_edges(self.edges, self.industry, 4))

    def test_a_link_with_nowhere_to_go_is_dropped_and_counted(self):
        # Supplier 1 cannot take customer 1, and customer 0 would restore its original link: it has nowhere to go.
        edges = [Edge(1, 0, 1.0), Edge(0, 1, 1.0), Edge(2, 1, 1.0)]
        for seed in range(20):
            shuffled, dropped = shuffled_edges(edges, np.zeros(3, dtype=int), seed)
            pairs = {(e.supplier, e.customer) for e in shuffled}
            self.assertGreaterEqual(dropped, 1, msg=seed)
            self.assertEqual(len(shuffled) + dropped, 3, msg=seed)
            self.assertFalse(pairs & {(e.supplier, e.customer) for e in edges} or any(s == c for s, c in pairs))

    def test_duplicates_are_merged_before_the_shuffle(self):
        twice = [Edge(0, 1, 1.0), Edge(0, 1, 4.0), Edge(2, 3, 1.0)]
        shuffled, dropped = shuffled_edges(twice, np.zeros(4, dtype=int), 0)
        self.assertEqual((sorted(shuffled), dropped), ([Edge(0, 3, 4.0), Edge(2, 1, 1.0)], 0))


if __name__ == "__main__":
    unittest.main()
