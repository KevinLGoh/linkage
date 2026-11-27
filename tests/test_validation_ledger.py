"""The paper-trading ledger: the hash chain and what breaks it, decisions only before their entry session opens and only
under a verified manifest, outcomes once per decision, criteria that cannot be replaced, and the report's three answers.
Every number comes from made-up data, and the clock is a test's."""

import json
import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:
    import numpy as np
except ImportError:      # the research code needs numpy; the rest of the suite does not
    np = None

from linkgraph.core.errors import LinkgraphError

if np is not None:
    from linkgraph.research.calendar import formation_cutoff, holding_periods
    from linkgraph.research.evaluate import MINIMUM_TRAINING_PERIODS, Variant, _scores
    from linkgraph.research.features import universe
    from linkgraph.research.relations import Study
    from linkgraph.research.synthetic import synthetic_market
    from linkgraph.store.temporal import next_session_open
    from linkgraph.validation import ledger
    from linkgraph.validation.final import final_test
    from linkgraph.validation.ledger import (CONSISTENT, NOT_CONSISTENT, TOO_FEW, Measure, PaperCriteria, head_path,
                                             record_decision, record_outcome, report, start_ledger, verify)
    from linkgraph.validation.records import canonical, sha256
    from tests.test_validation_support import Phase3Folder, market_study, through

JANUARY, FEBRUARY = date(2026, 1, 30), date(2026, 2, 27)


def at(moment):
    return lambda: moment


@unittest.skipIf(np is None, "needs numpy")
class Ledger(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.market, cls.study = market_study()
        cls.case = Phase3Folder(cls.study)
        cls.case.freeze()
        cls.final = final_test(cls.study, cls.case.manifest)
        cls.periods = {cls.market.panel.dates[p.formation]: p for p in holding_periods(cls.market.panel.dates)}

    @classmethod
    def tearDownClass(cls):
        cls.case.close()

    def setUp(self):
        self.held = tempfile.TemporaryDirectory()
        self.path = Path(self.held.name) / "paper.jsonl"

    def tearDown(self):
        self.held.cleanup()

    def start(self, criteria=None, *, when=datetime(2024, 1, 1, tzinfo=timezone.utc), path=None):
        criteria = criteria or PaperCriteria(3, 2, (Measure("mean_net_base", 1.96), Measure("mean_rank_ic", 1.96)))
        return start_ledger(path or self.path, self.case.manifest, criteria, clock=at(when))

    def decide(self, formation, *, after=timedelta(hours=1), study=None, path=None):
        study = study or replace(self.study, panel=through(self.market.panel, formation))
        return record_decision(path or self.path, self.case.manifest, study, formation,
                               clock=at(formation_cutoff(formation) + after))

    def settle(self, seq, *, after=timedelta(hours=2), path=None):
        entries = verify(path or self.path)
        formation = date.fromisoformat(entries[seq].body["formation"])
        exit = self.market.panel.dates[self.periods[formation].exit]
        return record_outcome(path or self.path, seq, self.market.panel, clock=at(formation_cutoff(exit) + after))

    def full(self, criteria=None, path=None):
        self.start(criteria, path=path)
        for formation in (JANUARY, FEBRUARY):
            self.decide(formation, path=path)
        for seq in (1, 2):
            head = self.settle(seq, path=path)
        return head

    def lines(self):
        return self.path.read_bytes().splitlines(keepends=True)

    def test_the_chain_verifies_and_each_append_returns_the_head(self):
        head = self.full()
        entries = verify(self.path, head=head)
        self.assertEqual([e.kind for e in entries], ["criteria", "decision", "decision", "outcome", "outcome"])
        self.assertEqual(entries[-1].sha256, head)
        self.assertEqual(json.loads(head_path(self.path).read_text())["sha256"], head)
        first = entries[0].body
        self.assertTrue(first["synthetic"])
        self.assertEqual(first["manifest_digest"], self.final.manifest_digest)
        self.assertEqual(first["reference"]["line_sha256"], self.final.result_sha256)
        decision = entries[1].body
        self.assertEqual(decision["entry_open"], "2026-02-02T14:30:00.000000+00:00")
        self.assertAlmostEqual(sum(decision["long"].values()), 1.0)
        self.assertAlmostEqual(sum(decision["short"].values()), 1.0)
        self.assertFalse(set(decision["long"]) & set(decision["short"]))
        self.assertIn("Synthetic", decision["statements"][0])

    def test_editing_deleting_or_reordering_any_entry_is_detected(self):
        self.full()
        original = self.lines()
        cases = {}
        for k, line in enumerate(original):
            cases[f"edit {k}"] = original[:k] + [line.replace(b'"seq":', b'"seq": ', 1)] + original[k + 1:]
            item = json.loads(line)
            item["recorded_at"] = item["recorded_at"].replace("00.000000", "01.000000")
            cases[f"re-encode {k}"] = original[:k] + [canonical(item) + b"\n"] + original[k + 1:]
            cases[f"delete {k}"] = original[:k] + original[k + 1:]
        for k in range(len(original) - 1):
            cases[f"swap {k}"] = original[:k] + [original[k + 1], original[k]] + original[k + 2:]
        for name, lines in cases.items():
            if lines == original:
                continue
            self.path.write_bytes(b"".join(lines))
            with self.assertRaises(LinkgraphError, msg=name):
                verify(self.path)
        self.path.write_bytes(b"".join(original))
        verify(self.path)

    def test_a_decision_after_the_session_opened_is_refused(self):
        self.start()
        opens = next_session_open(formation_cutoff(JANUARY))
        for after in (opens - formation_cutoff(JANUARY), opens - formation_cutoff(JANUARY) + timedelta(days=3)):
            with self.assertRaisesRegex(LinkgraphError, "would be a backtest"):
                self.decide(JANUARY, after=after)
        with self.assertRaisesRegex(LinkgraphError, "before the formation close"):
            self.decide(JANUARY, after=-timedelta(minutes=1))
        self.decide(JANUARY, after=opens - formation_cutoff(JANUARY) - timedelta(seconds=1))
        self.assertEqual(len(verify(self.path)), 2)

    def test_a_decision_reads_data_through_the_formation_only(self):
        self.start()
        with self.assertRaisesRegex(LinkgraphError, "not the formation"):
            self.decide(JANUARY, study=self.study)

    def test_a_decision_with_an_unverified_manifest_is_refused(self):
        self.start()
        other = synthetic_market(firms=40, links=91, days=1020, seed=3, start=date(2022, 7, 1))
        moved = replace(self.study, panel=through(self.market.panel, JANUARY), extracted=other.store)
        with self.assertRaisesRegex(LinkgraphError, "does not verify"):
            self.decide(JANUARY, study=moved)
        pinned = self.case.tree / "sub" / "b.py"
        original = pinned.read_bytes()
        try:
            pinned.write_bytes(original + b"\n")
            with self.assertRaisesRegex(LinkgraphError, "does not verify"):
                self.decide(JANUARY)
        finally:
            pinned.write_bytes(original)
        self.assertEqual(len(verify(self.path)), 1)

    def test_a_decision_needs_the_final_test_still_in_the_log(self):
        fresh = Phase3Folder(self.study)
        try:
            made = fresh.freeze()
            final_test(self.study, fresh.manifest)
            start_ledger(self.path, fresh.manifest, PaperCriteria(1, 1, (Measure("mean_net_base", 1.0),)),
                         clock=at(datetime(2024, 1, 1, tzinfo=timezone.utc)))
            fresh.log.write_bytes(fresh.log.read_bytes()[:made.record["log"]["bytes"]])
            with self.assertRaisesRegex(LinkgraphError, "no longer holds the final test"):
                record_decision(self.path, fresh.manifest, replace(self.study, panel=through(self.market.panel, JANUARY)),
                                JANUARY, clock=at(formation_cutoff(JANUARY) + timedelta(hours=1)))
        finally:
            fresh.close()
        self.assertEqual(len(verify(self.path)), 1)

    def test_the_clock_cannot_run_backwards_or_past_the_plan(self):
        self.start(PaperCriteria(1, 1, (Measure("mean_net_base", 1.0),)),
                   when=formation_cutoff(JANUARY) + timedelta(hours=3))
        with self.assertRaisesRegex(LinkgraphError, "earlier than the last entry"):
            self.decide(JANUARY)
        self.decide(JANUARY, after=timedelta(hours=4))
        with self.assertRaisesRegex(LinkgraphError, "every planned period"):
            self.decide(FEBRUARY)

    def test_an_outcome_without_its_decision_or_a_second_one_is_refused(self):
        self.start()
        self.decide(JANUARY)
        for seq in (0, 7):
            with self.assertRaisesRegex(LinkgraphError, "not a decision"):
                record_outcome(self.path, seq, self.market.panel,
                               clock=at(datetime(2026, 5, 1, tzinfo=timezone.utc)))
        with self.assertRaisesRegex(LinkgraphError, "not known yet"):
            self.settle(1, after=-timedelta(minutes=1))
        with self.assertRaisesRegex(LinkgraphError, "no ended holding period"):
            record_outcome(self.path, 1, through(self.market.panel, date(2026, 2, 26)),
                           clock=at(datetime(2026, 5, 1, tzinfo=timezone.utc)))
        self.settle(1)
        with self.assertRaisesRegex(LinkgraphError, "already has its outcome"):
            self.settle(1, after=timedelta(days=1))

    def test_the_criteria_entry_cannot_be_replaced(self):
        self.start()
        self.decide(JANUARY)
        first_head = verify(self.path)[-1].sha256
        with self.assertRaisesRegex(LinkgraphError, "new ledger"):
            self.start(PaperCriteria(3, 1, (Measure("mean_net_base", 100.0),)))
        # A second criteria entry, chained and with the head file rewritten, is still refused.
        entries = verify(self.path)
        forged = canonical({"seq": 2, "kind": "criteria", "recorded_at": entries[-1].recorded_at,
                            "previous": entries[-1].sha256, "body": entries[0].body})
        self.path.write_bytes(self.path.read_bytes() + forged + b"\n")
        head_path(self.path).write_text(json.dumps({"seq": 2, "sha256": sha256(forged)}))
        with self.assertRaisesRegex(LinkgraphError, "first and only the first"):
            verify(self.path)
        # Rewriting the whole chain under new criteria is seen only against a head kept elsewhere.
        rewritten, previous = [], "0" * 64
        for k, entry in enumerate(entries):
            body = dict(entry.body)
            if k == 0:
                body["criteria"] = {**body["criteria"], "minimum_periods": 1}
            line = canonical({"seq": k, "kind": entry.kind, "recorded_at": entry.recorded_at, "previous": previous,
                               "body": body})
            rewritten.append(line + b"\n")
            previous = sha256(line)
        self.path.write_bytes(b"".join(rewritten))
        head_path(self.path).write_text(json.dumps({"seq": len(entries) - 1, "sha256": previous}))
        verify(self.path)
        with self.assertRaisesRegex(LinkgraphError, "not the head given"):
            verify(self.path, head=first_head)

    def test_the_paper_trade_agrees_with_the_backtest_it_replays(self):
        formation = date(2024, 5, 31)
        self.start()
        self.decide(formation)
        self.settle(1)
        outcome = verify(self.path)[-1].body
        k = self.final.evaluation.formations.index(formation)
        self.assertAlmostEqual(outcome["gross"], float(self.final.evaluation.base.gross[k]), places=12)
        self.assertAlmostEqual(outcome["net_base"], float(self.final.evaluation.base.net[k]), places=12)
        self.assertAlmostEqual(outcome["net_adverse"], float(self.final.evaluation.adverse.net[k]), places=12)
        self.assertAlmostEqual(outcome["rank_ic"], float(self.final.evaluation.rank_ic[k]), places=12)

    def test_the_report_gives_each_of_its_three_answers(self):
        cases = {
            TOO_FEW: PaperCriteria(3, 3, (Measure("mean_net_base", 1e6),)),
            CONSISTENT: PaperCriteria(3, 2, (Measure("mean_net_base", 1e6), Measure("mean_rank_ic", 1e6))),
            NOT_CONSISTENT: PaperCriteria(3, 2, (Measure("mean_net_base", 1e6), Measure("mean_rank_ic", 0.0, True))),
        }
        for verdict, criteria in cases.items():
            path = Path(self.held.name) / f"{verdict}.jsonl"
            head = self.full(criteria, path=path)
            before = path.read_bytes()
            found = report(path, head=head)
            self.assertEqual(found.verdict, verdict)
            self.assertEqual((found.decisions, found.outcomes, found.planned_periods), (2, 2, 3))
            self.assertTrue(found.synthetic)
            self.assertEqual(path.read_bytes(), before)
        self.assertIsNone(report(Path(self.held.name) / f"{TOO_FEW}.jsonl").measures[0]["passed"])

    def test_a_real_ledger_reads_only_the_system_clock(self):
        with self.assertRaisesRegex(LinkgraphError, "system clock"):
            ledger._now(at(datetime(2026, 1, 1, tzinfo=timezone.utc)), False)
        with self.assertRaisesRegex(LinkgraphError, "time zone"):
            self.start(when=datetime(2024, 1, 1))

    def test_a_ledger_needs_the_final_test_first(self):
        fresh = Phase3Folder(self.study)
        try:
            fresh.freeze()
            with self.assertRaisesRegex(LinkgraphError, "final test has not run"):
                start_ledger(self.path, fresh.manifest, PaperCriteria(1, 1, (Measure("mean_net_base", 1.0),)),
                             clock=at(datetime(2024, 1, 1, tzinfo=timezone.utc)))
        finally:
            fresh.close()
        self.assertFalse(self.path.exists())


@unittest.skipIf(np is None, "needs numpy")
class Scoring(unittest.TestCase):
    """A decision's scores are those `evaluate` gives the same formation, B5 included."""

    def test_each_candidate_scores_a_cut_panel_as_evaluate_scores_the_full_one(self):
        market = synthetic_market(firms=40, links=90, days=560, seed=4)
        study = Study(market.panel, market.securities, extracted=market.store)
        every = holding_periods(market.panel.dates)
        period = every[17]
        self.assertGreaterEqual(sum(q.exit <= period.formation for q in every), MINIMUM_TRAINING_PERIODS)
        formation = market.panel.dates[period.formation]
        cut = replace(study, panel=through(market.panel, formation))
        for fields in ({"baseline": "B1"}, {"baseline": "B2"}, {}, {"score": "suppliers"}, {"baseline": "B5"},
                       {"baseline": "B5", "ridge": 2.0}):
            variant = Variant(**fields).resolved()
            expected = _scores(study, variant, every, (period,), None, False)[0][0]
            score, long, short, _ = ledger.target_weights(cut, variant)
            eligible = universe(market.panel, period.formation)
            self.assertTrue(np.array_equal(score, np.where(eligible, expected, np.nan), equal_nan=True), msg=fields)
            self.assertTrue(np.isfinite(score).sum() > 10, msg=fields)
            self.assertAlmostEqual(long.sum(), 1.0, msg=fields)


if __name__ == "__main__":
    unittest.main()
