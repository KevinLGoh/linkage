"""Rank ICs, the incremental rank IC, Newey-West standard errors, the t distribution and Holm's adjustment."""

import math
import unittest

try:
    import numpy as np
except ImportError:      # the research code needs numpy; the rest of the suite does not
    np = None

from linkgraph.core.errors import LinkgraphError

if np is not None:
    from linkgraph.research.stats import (MINIMUM_FIRMS, holm, incomplete_beta, incremental_rank_ic, newey_west_error,
                                          one_sided_test, rank_ic, ranks, t_cdf)


@unittest.skipIf(np is None, "needs numpy")
class RankIC(unittest.TestCase):
    def test_ties_share_their_mean_rank(self):
        self.assertEqual(ranks(np.array([3.0, 1.0, 3.0, 2.0])).tolist(), [3.5, 1.0, 3.5, 2.0])

    def test_a_monotone_relation_has_ic_one_and_missing_values_are_left_out(self):
        signal = np.arange(20.0)
        target = signal ** 3
        target[4] = np.nan
        self.assertAlmostEqual(rank_ic(signal, target), 1.0)
        self.assertAlmostEqual(rank_ic(signal, -target), -1.0)
        eligible = np.ones(20, dtype=bool)
        eligible[:5] = False
        self.assertAlmostEqual(rank_ic(-signal, target, eligible), -1.0)

    def test_too_few_firms_or_a_constant_signal_is_undefined(self):
        self.assertTrue(math.isnan(rank_ic(np.arange(MINIMUM_FIRMS - 1.0), np.arange(MINIMUM_FIRMS - 1.0))))
        self.assertTrue(math.isnan(rank_ic(np.zeros(30), np.arange(30.0))))

    def test_spearman_matches_pearson_on_ranks_by_hand(self):
        signal = np.array([1.0, 2, 3, 4, 5, 6, 7, 8, 9, 10])
        target = np.array([2.0, 1, 4, 3, 6, 5, 8, 7, 10, 9])
        # Spearman without ties: 1 - 6 sum(d^2) / (n (n^2 - 1)), every d = 1.
        self.assertAlmostEqual(rank_ic(signal, target), 1 - 6 * 10 / (10 * 99))


@unittest.skipIf(np is None, "needs numpy")
class IncrementalIC(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(0)
        self.n = 300
        self.benchmark, self.extra, self.control = rng.normal(size=(3, self.n))
        self.target = self.extra + 0.5 * rng.normal(size=self.n)
        self.industry = rng.integers(0, 4, self.n)

    def test_what_the_candidate_adds_beyond_the_benchmark_is_measured(self):
        ic, firms = incremental_rank_ic(self.target, self.benchmark + self.extra,
                                        np.column_stack([self.benchmark, self.control]), self.industry)
        self.assertEqual(firms, self.n)
        self.assertGreater(ic, 0.7)

    def test_a_candidate_that_repeats_the_benchmark_is_undefined_not_noise(self):
        ic, firms = incremental_rank_ic(self.target, self.benchmark, np.column_stack([self.benchmark, self.control]),
                                        self.industry)
        self.assertTrue(math.isnan(ic))
        scaled, _ = incremental_rank_ic(self.target, 3 * self.benchmark + 2 * self.control + self.industry,
                                        np.column_stack([self.benchmark, self.control]), self.industry)
        self.assertTrue(math.isnan(scaled))         # a mix of regressors and industry dummies leaves nothing

    def test_industry_enters_as_dummies(self):
        candidate = self.industry.astype(float) ** 2 + 1e-3 * self.extra
        ic, _ = incremental_rank_ic(self.target, candidate, self.control.reshape(-1, 1), self.industry)
        self.assertGreater(ic, 0.7)                  # only the small extra part is left after the dummies

    def test_a_firm_missing_a_regressor_or_industry_is_left_out(self):
        regressors = np.column_stack([self.benchmark, self.control])
        regressors[:10, 1] = np.nan
        industry = self.industry.copy()
        industry[10:15] = -1
        _, firms = incremental_rank_ic(self.target, self.benchmark + self.extra, regressors, industry)
        self.assertEqual(firms, self.n - 15)
        few = np.zeros(self.n, dtype=bool)
        few[:15] = True                              # 15 firms, rank 7 (2 regressors, 5 industries): 8 left, under 10
        self.assertTrue(math.isnan(incremental_rank_ic(self.target, self.benchmark + self.extra,
                                                       np.column_stack([self.benchmark, self.control]),
                                                       np.arange(self.n) % 5, few)[0]))


@unittest.skipIf(np is None, "needs numpy")
class NeweyWest(unittest.TestCase):
    def test_hand_worked_one_and_three_lags(self):
        x = np.array([1.0, 2.0, 3.0, 4.0])
        # e = (-1.5, -0.5, 0.5, 1.5); gamma0 = 5/4, gamma1 = 1.25/4, gamma2 = -1.5/4, gamma3 = -2.25/4.
        one = (1.25 + 2 * 0.5 * 0.3125) * 4 / 3 / 4
        self.assertAlmostEqual(newey_west_error(x, 1), math.sqrt(one))
        three = (1.25 + 2 * (0.75 * 0.3125 + 0.5 * -0.375 + 0.25 * -0.5625)) * 4 / 3 / 4
        self.assertAlmostEqual(newey_west_error(x, 3), math.sqrt(three))
        self.assertAlmostEqual(newey_west_error(x, 3), 0.5951190357119042)

    def test_zero_lags_is_the_plain_standard_error(self):
        x = np.random.default_rng(1).normal(size=37)
        self.assertAlmostEqual(newey_west_error(x, 0), x.std(ddof=1) / math.sqrt(len(x)))

    def test_missing_months_are_dropped_and_too_few_is_undefined(self):
        self.assertAlmostEqual(newey_west_error(np.array([1.0, np.nan, 2.0, 3.0, 4.0]), 1),
                               newey_west_error(np.array([1.0, 2.0, 3.0, 4.0]), 1))
        self.assertTrue(math.isnan(newey_west_error(np.array([1.0, np.nan]))))
        with self.assertRaises(LinkgraphError):
            newey_west_error(np.ones(5), -1)


@unittest.skipIf(np is None, "needs numpy")
class TDistribution(unittest.TestCase):
    def test_closed_forms_for_one_two_and_three_degrees_of_freedom(self):
        for t in (-7.5, -2.0, -0.3, 0.0, 0.4, 1.0, 1.812, 3.3, 25.0):
            self.assertAlmostEqual(t_cdf(t, 1), 0.5 + math.atan(t) / math.pi, places=12, msg=t)
            self.assertAlmostEqual(t_cdf(t, 2), 0.5 + t / (2 * math.sqrt(2 + t * t)), places=12, msg=t)
            u = t / math.sqrt(3)
            self.assertAlmostEqual(t_cdf(t, 3), 0.5 + (u / (1 + u * u) + math.atan(u)) / math.pi, places=12, msg=t)

    def test_many_degrees_of_freedom_approach_the_normal(self):
        for t in (-2.5, -1.0, 0.5, 1.645, 3.0):
            self.assertAlmostEqual(t_cdf(t, 1e7), 0.5 * math.erfc(-t / math.sqrt(2)), places=6, msg=t)

    def test_symmetry_and_the_incomplete_beta_edges(self):
        for df in (4, 9.5, 33):
            self.assertAlmostEqual(t_cdf(-1.7, df), 1 - t_cdf(1.7, df), places=13)
        self.assertEqual((incomplete_beta(2, 3, 0.0), incomplete_beta(2, 3, 1.0)), (0.0, 1.0))
        self.assertAlmostEqual(incomplete_beta(1, 1, 0.37), 0.37)
        self.assertAlmostEqual(incomplete_beta(2, 1, 0.6), 0.36)       # I_x(2, 1) = x^2


@unittest.skipIf(np is None, "needs numpy")
class MeanAboveZero(unittest.TestCase):
    def test_a_positive_series_rejects_and_a_centred_one_does_not(self):
        rng = np.random.default_rng(2)
        strong = one_sided_test(0.05 + 0.05 * rng.normal(size=60))
        self.assertTrue(strong.rejects)
        self.assertAlmostEqual(strong.t, strong.mean / strong.standard_error)
        self.assertAlmostEqual(strong.p_value, 1 - t_cdf(strong.t, 59))
        self.assertFalse(one_sided_test(-0.05 + 0.05 * rng.normal(size=60)).rejects)

    def test_an_undefined_series_never_rejects(self):
        for values in (np.full(30, np.nan), np.array([0.1]), np.full(10, 0.02)):
            result = one_sided_test(values)
            self.assertFalse(result.rejects)
            self.assertTrue(math.isnan(result.p_value))


@unittest.skipIf(np is None, "needs numpy")
class Holm(unittest.TestCase):
    def test_hand_worked_adjustment(self):
        self.assertTrue(np.allclose(holm(np.array([0.01, 0.04, 0.03]), 3), [0.03, 0.06, 0.06]))

    def test_untested_variants_raise_the_multipliers_and_nan_is_one(self):
        self.assertTrue(np.allclose(holm(np.array([0.01, 0.04, 0.03]), 5), [0.05, 0.12, 0.12]))
        self.assertTrue(np.allclose(holm(np.array([np.nan, 0.2]), 2), [1.0, 0.4]))
        with self.assertRaises(LinkgraphError):
            holm(np.array([0.01, 0.02]), 1)


if __name__ == "__main__":
    unittest.main()
