"""Model selection: the criteria as a saved record with a digest, results read from the variant log, the tie-break
towards the simpler model, and the refusals. Every number comes from made-up data."""

import json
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
    from linkgraph.research.evaluate import Variant, evaluate
    from linkgraph.research.relations import Study
    from linkgraph.research.synthetic import synthetic_market
    from linkgraph.validation.selection import Criteria, load_criteria, save_criteria, select
    from tests.test_validation_support import PHASE_2_END, Phase3Folder, market_study


@unittest.skipIf(np is None, "needs numpy")
class OnPhase2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.market, cls.study = market_study()

    def setUp(self):
        self.case = Phase3Folder(self.study)

    def tearDown(self):
        self.case.close()

    def test_the_same_log_and_criteria_give_the_same_choice(self):
        again = select(self.case.evaluations, self.case.criteria, log=self.case.log)
        self.assertEqual(again, self.case.selection)
        reordered = select(self.case.evaluations[::-1], self.case.criteria, log=self.case.log)
        self.assertEqual((reordered.variant, reordered.line_sha256), (again.variant, again.line_sha256))
        self.assertEqual((again.variant["baseline"], again.variant["score"]), ("B3", "customers"))
        self.assertEqual(again.criteria_digest, self.case.digest)
        self.assertTrue(again.synthetic)
        self.assertIn("synthetic", again.statements[0])

    def test_the_value_is_read_from_the_log(self):
        line = next(json.loads(raw) for raw in self.case.log.read_text().splitlines()
                    if json.loads(raw)["run"]["variant"] == self.case.selection.variant)
        self.assertEqual(self.case.selection.value, line["result"]["rank_ic"]["mean"])

    def test_ineligible_candidates_say_why(self):
        reasons = {c.variant["baseline"]: c.reasons for c in self.case.selection.candidates if not c.eligible}
        self.assertIn("has no logged rank_ic.mean", reasons["B5"])        # no exited training period before 2023
        self.assertTrue(any("under 6" in reason for reason in reasons["B1"]))    # 12-1 momentum needs a year

    def test_a_tie_goes_to_the_simpler_model(self):
        values = {c.variant["baseline"]: c.value for c in self.case.selection.candidates
                  if c.eligible and c.variant["score"] != "suppliers"}
        gap = values["B3"] - values["B2"]
        self.assertGreater(gap, 0)
        tolerances = {0.0: "B3", gap * 1.01: "B2", gap * 0.99: "B3"}
        paths = {}
        for k, tolerance in enumerate(tolerances):
            paths[tolerance] = self.case.folder / f"tie-{k}.json"
            save_criteria(Criteria("E3", "rank_ic.mean", "phase_2_test", tie_tolerance=tolerance, minimum_periods=6),
                          paths[tolerance])
        log = self.case.folder / "after.jsonl"
        evaluations = [evaluate(self.study, e.variant, log=log, end=PHASE_2_END) for e in self.case.evaluations]
        for tolerance, chosen in tolerances.items():
            found = select(evaluations, paths[tolerance], log=log)
            self.assertEqual(found.variant["baseline"], chosen, msg=tolerance)
            if chosen == "B2":
                self.assertTrue(any("simpler model is kept" in reason for reason in found.reasons))
                self.assertEqual(found.value, values["B2"])

    def test_criteria_saved_after_a_test_period_result_are_refused(self):
        later = self.case.folder / "later.json"
        save_criteria(Criteria("E3", "rank_ic.mean", "phase_2_test", minimum_periods=6), later)
        lines = [json.loads(raw) for raw in self.case.log.read_text().splitlines()]
        for line in lines:
            line["recorded_at"] = "2001-01-01T00:00:00+00:00"
        self.case.log.write_text("".join(json.dumps(line, sort_keys=True) + "\n" for line in lines))
        with self.assertRaisesRegex(LinkgraphError, "before the criteria were saved"):
            select(self.case.evaluations, later, log=self.case.log)

    def test_evaluations_not_in_the_log_are_refused(self):
        other = self.case.folder / "other.jsonl"
        stray = evaluate(self.study, Variant(lookback=10), log=other, end=PHASE_2_END)
        with self.assertRaisesRegex(LinkgraphError, "not in the log"):
            select([*self.case.evaluations, stray], self.case.criteria, log=self.case.log)
        # A logged result changed after the run no longer matches its evaluation.
        lines = self.case.log.read_text().splitlines()
        edited = json.loads(lines[2])
        edited["result"]["rank_ic"]["mean"] = 0.9
        lines[2] = json.dumps(edited, sort_keys=True)
        self.case.log.write_text("\n".join(lines) + "\n")
        with self.assertRaisesRegex(LinkgraphError, "not in the log"):
            select(self.case.evaluations, self.case.criteria, log=self.case.log)

    def test_a_log_that_reads_the_phase_3_period_is_refused(self):
        evaluate(self.study, Variant(), log=self.case.log, start=date(2024, 1, 1), phase_3=True)
        with self.assertRaisesRegex(LinkgraphError, "Phase 3"):
            select(self.case.evaluations, self.case.criteria, log=self.case.log)


@unittest.skipIf(np is None, "needs numpy")
class Criteria_(unittest.TestCase):
    """On training data only, so criteria saved after the results are allowed and differ only in their digest."""

    @classmethod
    def setUpClass(cls):
        market = synthetic_market(firms=40, links=90, days=560, seed=4)
        cls.study = Study(market.panel, market.securities, extracted=market.store)

    def setUp(self):
        self.held = tempfile.TemporaryDirectory()
        self.folder = Path(self.held.name)

    def tearDown(self):
        self.held.cleanup()

    def test_changed_criteria_give_another_digest_and_the_selection_records_which(self):
        first, second = self.folder / "first.json", self.folder / "second.json"
        digest = save_criteria(Criteria("E3", "rank_ic.mean", "train"), first)
        log = self.folder / "variants.jsonl"
        evaluations = [evaluate(self.study, Variant(**fields), log=log) for fields in
                       ({"baseline": "B2"}, {}, {"baseline": "B5"})]
        before = select(evaluations, first, log=log)
        changed = save_criteria(Criteria("E3", "net_sharpe.base", "train"), second)
        after = select(evaluations, second, log=log)
        self.assertNotEqual(digest, changed)
        self.assertEqual((before.criteria_digest, after.criteria_digest), (digest, changed))
        self.assertEqual((before.metric, after.metric), ("rank_ic.mean", "net_sharpe.base"))
        self.assertEqual(load_criteria(first).digest, digest)
        # The same rule saved again has the same digest.
        self.assertEqual(save_criteria(Criteria("E3", "rank_ic.mean", "train"), self.folder / "third.json"), digest)

    def test_a_criteria_file_is_never_overwritten_or_silently_edited(self):
        path = self.folder / "criteria.json"
        save_criteria(Criteria("E3", "rank_ic.mean", "train"), path)
        with self.assertRaisesRegex(LinkgraphError, "exists"):
            save_criteria(Criteria("E3", "rank_ic.t", "train"), path)
        saved = json.loads(path.read_text())
        saved["criteria"]["tie_tolerance"] = 0.5
        path.write_text(json.dumps(saved))
        with self.assertRaisesRegex(LinkgraphError, "digest"):
            load_criteria(path)

    def test_malformed_criteria_and_the_phase_3_period_are_refused(self):
        for fields in ({"period": "phase_3_test"}, {"metric": "hit_rate"}, {"experiment": "E4"},
                       {"tie_tolerance": -0.1}, {"minimum_periods": 1}):
            with self.assertRaises(LinkgraphError, msg=str(fields)):
                save_criteria(Criteria(**{"experiment": "E3", "metric": "rank_ic.mean", "period": "train", **fields}),
                              self.folder / "bad.json")
        self.assertFalse((self.folder / "bad.json").exists())

    def test_ablations_and_other_horizons_are_not_candidates(self):
        path = self.folder / "criteria.json"
        save_criteria(Criteria("E3", "rank_ic.mean", "train"), path)
        log = self.folder / "variants.jsonl"
        evaluations = [evaluate(self.study, Variant(ablation="reversed"), log=log),
                       evaluate(self.study, Variant(horizon=5), log=log)]
        with self.assertRaisesRegex(LinkgraphError, "no candidate"):
            select(evaluations, path, log=log)
        evaluations.append(evaluate(self.study, Variant(baseline="B2"), log=log))
        self.assertEqual(select(evaluations, path, log=log).variant["baseline"], "B2")


if __name__ == "__main__":
    unittest.main()
