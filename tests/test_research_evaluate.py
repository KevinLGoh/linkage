"""Walk-forward evaluation on the synthetic market, the primary comparison, look-ahead, the variant log and the guard on
the reserved test periods. Every number here comes from made-up data and tests the code, not the hypothesis."""

import json
import math
import tempfile
import unittest
from unittest import mock
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:
    import numpy as np
except ImportError:      # the research code needs numpy; the rest of the suite does not
    np = None

from linkgraph.core.errors import LinkgraphError
from linkgraph.store.temporal import Provenance, Store

if np is not None:
    from linkgraph.research import spec
    from linkgraph.research.baselines import fit_relation_model
    from linkgraph.research.calendar import formation_cutoff, holding_periods
    from linkgraph.research.evaluate import (SURVIVORSHIP_STATEMENT, SYNTHETIC_STATEMENT, Variant, evaluate,
                                             holm_from_log, primary_comparison, read_log, stopping_rule, variant_count)
    from linkgraph.research.features import universe
    from linkgraph.research.portfolio import backtest, holding_return
    from linkgraph.research.relations import Study
    from linkgraph.research.stats import MeanTest, holm
    from linkgraph.research.synthetic import synthetic_market


def store_of(market, pairs) -> "Store":
    """A store holding the given (supplier, customer) column pairs of the market, available before its first day."""
    built = Store()
    when = datetime.combine(market.panel.dates[0] - timedelta(days=30), datetime.min.time(), timezone.utc)
    built.document("made-up", when, when, when, False)
    for supplier, customer in pairs:
        built.assert_(built.relationship(market.nodes[supplier], market.nodes[customer], "supplies_to"), "made-up",
                      "asserts", "made up", provenance=Provenance(source_status="current"))
    return built


class Logged(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.log = Path(self.folder.name) / "variants.jsonl"

    def tearDown(self):
        self.folder.cleanup()

    def lines(self) -> int:
        return len(read_log(self.log))


@unittest.skipIf(np is None, "needs numpy")
class PlantedEffect(Logged):
    @classmethod
    def setUpClass(cls):
        planted, null = synthetic_market(effect=0.5, seed=1), synthetic_market(effect=0.0, seed=1)
        cls.planted, cls.null = (Study(m.panel, m.securities, extracted=m.store) for m in (planted, null))
        cls.market = planted

    def run_on(self, study, **fields):
        return evaluate(study, Variant(**fields), log=self.log)

    def test_b3_customer_signal_predicts_and_the_test_rejects(self):
        result = self.run_on(self.planted)
        test = result.rank_ic_test
        self.assertEqual((test.months, result.variant.score), (34, "customers"))
        self.assertGreater(test.mean, 0.2)
        self.assertTrue(test.rejects)
        self.assertLess(test.p_value, 1e-6)
        self.assertIn(SYNTHETIC_STATEMENT, result.statements)

    def test_without_the_effect_nothing_rejects(self):
        for score in ("customers", "suppliers"):
            test = self.run_on(self.null, score=score).rank_ic_test
            self.assertFalse(test.rejects, msg=score)
            self.assertLess(abs(test.t), 2.5, msg=score)

    def test_randomised_edges_leave_the_ic_near_zero(self):
        planted = self.run_on(self.planted).rank_ic_test
        # With one industry the shuffle can pair a supplier with any firm, and the effect is gone.
        one = synthetic_market(effect=0.5, seed=1, industries=1)
        alone = self.run_on(Study(one.panel, one.securities, extracted=one.store), ablation="random_edges").rank_ic_test
        self.assertLess(abs(alone.t), 2)
        self.assertFalse(alone.rejects)
        # With five, a random customer in a true customer's industry still shares that industry's moves.
        shuffled = self.run_on(self.planted, ablation="random_edges").rank_ic_test
        self.assertLess(abs(shuffled.mean), planted.mean / 10)

    def test_without_edges_no_firm_has_a_signal(self):
        result = self.run_on(self.planted, ablation="no_edges")
        self.assertEqual(result.firms.tolist(), [0] * 34)
        self.assertTrue(np.isnan(result.rank_ic).all() and np.isnan(result.incremental_ic).all())
        self.assertFalse(result.rank_ic_test.rejects or result.base.traded.any())
        e0 = self.run_on(self.planted, experiment="E0")
        self.assertEqual(e0.firms.sum(), 0)

    def test_reversing_direction_moves_the_effect_to_the_supplier_signal(self):
        forward = {score: self.run_on(self.planted, score=score) for score in ("customers", "suppliers")}
        backward = {score: self.run_on(self.planted, score=score, ablation="reversed")
                    for score in ("customers", "suppliers")}
        self.assertTrue(np.array_equal(backward["suppliers"].rank_ic, forward["customers"].rank_ic, equal_nan=True))
        self.assertTrue(np.array_equal(backward["customers"].rank_ic, forward["suppliers"].rank_ic, equal_nan=True))
        self.assertTrue(backward["suppliers"].rank_ic_test.rejects)
        self.assertLess(backward["customers"].rank_ic_test.mean, backward["suppliers"].rank_ic_test.mean / 4)

    def test_exposure_weights_are_never_invented(self):
        # The synthetic links state no exposure, so an exposure-based weight leaves every link out.
        weight = lambda link: None if link.exposure is None else 1.0
        result = evaluate(self.planted, Variant(baseline="B4", weights="stated exposure"), log=self.log, weight=weight)
        self.assertEqual(result.firms.sum(), 0)
        unit = evaluate(self.planted, Variant(baseline="B4", weights="unit"), log=self.log, weight=lambda link: 1.0)
        self.assertTrue(np.array_equal(unit.rank_ic, self.run_on(self.planted).rank_ic, equal_nan=True))

    def test_b5_walks_forward_and_finds_the_effect(self):
        result = self.run_on(self.planted, baseline="B5")
        self.assertEqual(int(np.isnan(result.rank_ic).sum()), 12)          # no model before twelve exited periods
        self.assertTrue(result.rank_ic_test.rejects)

    def test_an_execution_delay_moves_entry_and_exit_and_keeps_the_signal(self):
        prompt = self.run_on(self.planted)
        late = self.run_on(self.planted, ablation="execution_delay", ablation_parameter=2)
        self.assertEqual(late.variant.ablation_parameter, 2)
        for now, delayed in zip(prompt.periods, late.periods):
            self.assertEqual((delayed.formation, delayed.entry, delayed.exit),
                             (now.formation, now.entry + 2, now.exit + 2))
        kept = len(late.periods)
        self.assertEqual(kept, len(prompt.periods) - 1)                    # the last would exit after the data
        self.assertTrue(np.array_equal(late.firms_both, prompt.firms_both[:kept]))     # the same signal
        self.assertFalse(np.array_equal(late.rank_ic, prompt.rank_ic[:kept]))
        self.assertLess(late.rank_ic_test.mean, prompt.rank_ic_test.mean)       # the drift starts at the entry

    def test_malformed_variants_are_refused(self):
        for fields, weight in (({"baseline": "B4"}, None), ({"baseline": "B4", "weights": "x"}, None),
                               ({}, lambda link: 1.0), ({"baseline": "B1", "ablation": "reversed"}, None),
                               ({"score": "competitors"}, None), ({"experiment": "E4"}, None)):
            with self.assertRaises(LinkgraphError, msg=str(fields)):
                evaluate(self.planted, Variant(**fields), log=self.log, weight=weight)
        self.assertEqual(self.lines(), 0)


@unittest.skipIf(np is None, "needs numpy")
class Primary(Logged):
    @classmethod
    def setUpClass(cls):
        cls.market = synthetic_market(effect=0.5, seed=1)

    def test_extracted_links_beyond_a_conventional_subset_add_value(self):
        conventional = store_of(self.market, self.market.links[::2])
        study = Study(self.market.panel, self.market.securities, conventional=conventional,
                      extracted=store_of(self.market, self.market.links))
        result = primary_comparison(study, log=self.log)
        self.assertGreater(result.mean_incremental_ic, 0.1)
        self.assertTrue(result.passed)
        self.assertAlmostEqual(result.t, result.mean_incremental_ic / result.standard_error)
        self.assertEqual(self.lines(), 1)
        self.assertEqual((result.synthetic, result.survivorship_free), (True, True))
        self.assertIn("synthetic", result.source)
        self.assertIn(SYNTHETIC_STATEMENT, result.statements)
        self.assertEqual(len(result.firms_per_month), 34)
        # About 70 firms a month have a neighbour in both, under RESEARCH.md's 100: underpowered by its rule.
        self.assertTrue(result.underpowered)
        self.assertEqual((result.rule_outcome, result.outcome), ("go", "inconclusive"))

    def test_identical_stores_give_an_undefined_increment_never_a_positive(self):
        study = Study(self.market.panel, self.market.securities, conventional=self.market.store,
                      extracted=self.market.store)
        result = primary_comparison(study, log=self.log)
        self.assertTrue(np.isnan(result.evaluation.incremental_ic).all())
        self.assertEqual(result.evaluation.incremental_test.months, 0)
        self.assertTrue(math.isnan(result.mean_incremental_ic))
        self.assertFalse(result.passed)
        self.assertEqual(result.rule_outcome, "no-go")
        line = read_log(self.log)[0]
        self.assertIsNone(line["result"]["incremental_ic"]["mean"])

    def test_a_panel_with_survivorship_bias_says_so(self):
        panel = replace(self.market.panel, survivorship_free=False)
        study = Study(panel, self.market.securities, conventional=self.market.store, extracted=self.market.store)
        result = primary_comparison(study, log=self.log)
        self.assertFalse(result.survivorship_free)
        self.assertIn(SURVIVORSHIP_STATEMENT, result.statements)
        self.assertFalse(read_log(self.log)[0]["run"]["survivorship_free"])

    def test_the_stopping_rule(self):
        def test(mean, rejects):
            return MeanTest(30, mean, 0.01, mean / 0.01, 0.01 if rejects else 0.2, rejects)
        self.assertEqual(stopping_rule(test(0.03, True), 0.5, 0.001), "go")
        self.assertEqual(stopping_rule(test(0.03, True), 0.49, 0.001), "no-go")
        self.assertEqual(stopping_rule(test(0.03, True), 0.8, -0.001), "no-go")
        self.assertEqual(stopping_rule(test(0.01, False), 2.0, 0.01), "inconclusive")
        self.assertEqual(stopping_rule(test(-0.01, False), 2.0, 0.01), "no-go")
        self.assertEqual(stopping_rule(test(math.nan, False), math.nan, math.nan), "no-go")


@unittest.skipIf(np is None, "needs numpy")
class NoLookAhead(Logged):
    K = 20

    def results(self, result):
        k = self.K + 1
        return [result.rank_ic[:k], result.incremental_ic[:k], result.firms[:k], result.base.gross[:k],
                result.base.net[:k], result.adverse.net[:k], result.base.turnover[:k]]

    def test_prices_after_a_formations_exit_change_nothing_for_it(self):
        market = synthetic_market(effect=0.5, seed=6)
        study = Study(market.panel, market.securities, extracted=market.store)
        exit = holding_periods(market.panel.dates)[self.K].exit
        panel, after, rng = market.panel, slice(exit + 1, None), np.random.default_rng(0)
        changed = {}
        for name in ("open", "close", "high", "low", "volume", "market_cap"):
            changed[name] = getattr(panel, name).copy()
            changed[name][after] *= rng.uniform(0.5, 2.0, changed[name][after].shape)
        for name in ("total_return", "industry_return", "market_return"):
            changed[name] = getattr(panel, name).copy()
            changed[name][after] = rng.normal(0.0, 0.05, changed[name][after].shape)
        moved = replace(study, panel=replace(panel, **changed))
        for baseline in ("B3", "B5"):
            before, now = (evaluate(s, Variant(baseline=baseline), log=self.log) for s in (study, moved))
            for a, b in zip(self.results(before), self.results(now)):
                self.assertTrue(np.array_equal(a, b, equal_nan=True), msg=baseline)
            self.assertFalse(np.array_equal(before.base.gross, now.base.gross), msg=baseline)

    def test_a_link_available_after_the_cutoff_changes_nothing_for_it(self):
        market = synthetic_market(effect=0.5, seed=6)
        study = Study(market.panel, market.securities, extracted=market.store)
        before = evaluate(study, Variant(), log=self.log)
        formation = holding_periods(market.panel.dates)[self.K].formation
        late = formation_cutoff(market.panel.dates[formation]) + timedelta(seconds=1)
        market.store.document("late", late, late, late, False)
        for supplier in range(0, 60, 3):
            relationship = market.store.relationship(market.nodes[supplier], market.nodes[supplier + 1], "supplies_to")
            market.store.assert_(relationship, "late", "asserts", "made up",
                                 provenance=Provenance(source_status="current"))
        now = evaluate(study, Variant(), log=self.log)
        for a, b in zip(self.results(before), self.results(now)):
            self.assertTrue(np.array_equal(a, b, equal_nan=True))
        self.assertNotEqual(before.rank_ic[self.K + 1], now.rank_ic[self.K + 1])


@unittest.skipIf(np is None, "needs numpy")
class VariantLog(Logged):
    @classmethod
    def setUpClass(cls):
        market = synthetic_market(firms=40, links=90, days=330, seed=2)
        cls.study = Study(market.panel, market.securities, extracted=market.store)

    def test_every_evaluation_appends_exactly_one_line_saying_what_ran(self):
        for count, variant in enumerate((Variant(), Variant(experiment="E0"), Variant(baseline="B2")), start=1):
            evaluate(self.study, variant, log=self.log, start=date(2015, 3, 1))
            self.assertEqual(self.lines(), count)
        line = json.loads(self.log.read_text().splitlines()[0])
        run = line["run"]
        self.assertEqual({key: run["variant"][key] for key in ("experiment", "baseline", "score", "horizon", "lookback",
                                                               "weights", "ablation")},
                         {"experiment": "E3", "baseline": "B3", "score": "customers", "horizon": 20, "lookback": 20,
                          "weights": "equal", "ablation": "none"})
        self.assertEqual((run["synthetic"], run["survivorship_free"]), (True, True))
        self.assertIn("synthetic", run["panel_source"])
        self.assertEqual(run["dates"]["requested_start"], "2015-03-01")
        self.assertEqual(run["dates"]["first_formation"], "2015-03-31")
        self.assertIn("rank_ic", line["result"])
        self.assertIn("base", line["result"]["portfolio"])

    def test_an_evaluation_without_a_log_is_refused(self):
        for log in (None, "", "  "):
            with self.assertRaisesRegex(LinkgraphError, "log"):
                evaluate(self.study, Variant(), log=log)
            with self.assertRaisesRegex(LinkgraphError, "log"):
                primary_comparison(replace(self.study, conventional=self.study.extracted), log=log)
        with self.assertRaises(TypeError):
            evaluate(self.study, Variant())
        self.assertFalse(self.log.exists())

    def test_holms_count_comes_from_the_log(self):
        for variant in (Variant(), Variant(score="suppliers"), Variant(baseline="B1"), Variant()):
            evaluate(self.study, variant, log=self.log)
        self.assertEqual((self.lines(), variant_count(self.log)), (4, 3))      # the rerun is the same variant
        p_values = [0.01, 0.03]
        self.assertTrue(np.array_equal(holm_from_log(p_values, self.log), holm(np.array(p_values), 3)))
        self.assertTrue(np.allclose(holm_from_log(p_values, self.log), [0.03, 0.06]))
        with self.assertRaises(LinkgraphError):
            holm_from_log([0.01] * 4, self.log)


@unittest.skipIf(np is None, "needs numpy")
@mock.patch.object(spec, "FROZEN", False)          # the draft state, before the sign-off of 3 December 2026
class ReservedPeriods(Logged):
    """The last formation, 31 December 2020, holds into January 2021: the Phase 2 test period."""

    @classmethod
    def setUpClass(cls):
        market = synthetic_market(firms=30, links=60, days=283, seed=5, start=date(2020, 1, 1))
        cls.periods = holding_periods(market.panel.dates)
        cls.december = cls.periods[-1]
        cls.fake = Study(market.panel, market.securities, conventional=market.store, extracted=market.store)
        cls.real = replace(cls.fake, panel=replace(market.panel, synthetic=False))

    def test_the_dates_are_as_intended(self):
        dates = self.real.panel.dates
        self.assertEqual((dates[self.december.formation], dates[self.december.exit].year), (date(2020, 12, 31), 2021))
        self.assertEqual(spec.period_of(dates[self.december.formation]), "train")
        self.assertFalse(spec.FROZEN)

    def test_a_real_panel_reading_january_2021_is_refused_everywhere(self):
        panel = self.real.panel
        universes = [universe(panel, p.formation) for p in self.periods]
        signals = [np.ones(len(panel.securities))] * len(self.periods)
        refused = {
            "evaluate": lambda: evaluate(self.real, Variant(), log=self.log),
            "evaluate B5": lambda: evaluate(self.real, Variant(baseline="B5"), log=self.log),
            "evaluate, phase 3": lambda: evaluate(self.real, Variant(), log=self.log, phase_3=True),
            "primary": lambda: primary_comparison(self.real, log=self.log),
            "primary from December": lambda: primary_comparison(self.real, log=self.log, start=date(2020, 12, 1)),
            "backtest": lambda: backtest(panel, self.periods, signals, universes),
            "holding return": lambda: holding_return(panel, self.december),
        }
        for name, attempt in refused.items():
            with self.assertRaisesRegex(LinkgraphError, "until RESEARCH.md is frozen", msg=name):
                attempt()
        with self.assertRaisesRegex(LinkgraphError, "spec.TRAIN"):
            fit_relation_model(panel, [self.december], [None], [universes[-1]])
        self.assertFalse(self.log.exists())

    def test_the_same_panel_on_training_days_is_allowed_only_after_the_freeze(self):
        november = date(2020, 11, 30)
        with self.assertRaisesRegex(LinkgraphError, "until RESEARCH.md is frozen"):
            evaluate(self.real, Variant(), log=self.log, end=november)
        with mock.patch.object(spec, "FROZEN", True):
            self.evaluate_training_days(november)

    def evaluate_training_days(self, november):
        result = evaluate(self.real, Variant(), log=self.log, end=november)
        self.assertEqual(result.formations[-1], november)
        self.assertLessEqual(result.last_exit, date(2020, 12, 31))
        self.assertFalse(result.synthetic)
        self.assertNotIn(SYNTHETIC_STATEMENT, result.statements)
        primary_comparison(self.real, log=self.log, end=november)
        backtest(self.real.panel, self.periods[:-1], [np.ones(30)] * (len(self.periods) - 1),
                 [universe(self.real.panel, p.formation) for p in self.periods[:-1]])
        self.assertEqual(self.lines(), 2)

    def test_the_guard_sees_the_days_a_delay_adds(self):
        november = date(2020, 11, 30)
        with self.assertRaisesRegex(LinkgraphError, "to 2020-12-31,"):
            evaluate(self.real, Variant(ablation="execution_delay", ablation_parameter=3), log=self.log, end=november)
        with self.assertRaisesRegex(LinkgraphError, "to 2021-01-"):
            evaluate(self.real, Variant(ablation="execution_delay", ablation_parameter=4), log=self.log, end=november)
        self.assertFalse(self.log.exists())

    def test_a_synthetic_panel_is_never_refused(self):
        result = evaluate(self.fake, Variant(), log=self.log)
        self.assertEqual(result.formations[-1], date(2020, 12, 31))
        primary_comparison(self.fake, log=self.log)
        holding_return(self.fake.panel, self.december)


if __name__ == "__main__":
    unittest.main()
