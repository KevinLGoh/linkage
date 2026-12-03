"""The final test: the selected variant runs once on the Phase 3 test period under a verified manifest, and never again.
Every number comes from made-up data."""

import json
import unittest
from dataclasses import replace
from datetime import date
from unittest import mock

try:
    import numpy as np
except ImportError:      # the research code needs numpy; the rest of the suite does not
    np = None

from linkgraph.core.errors import LinkgraphError

if np is not None:
    from linkgraph.research import spec
    from linkgraph.research.evaluate import SYNTHETIC_STATEMENT, Variant, evaluate, read_log, variant_count
    from linkgraph.validation.final import final_test
    from linkgraph.validation.manifest import manifest_problems, phase_3_result, read_manifest
    from linkgraph.validation.selection import MARKER, select
    from tests.test_validation_support import Phase3Folder, market_study


@unittest.skipIf(np is None, "needs numpy")
class FinalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.market, cls.study = market_study()

    def setUp(self):
        self.case = Phase3Folder(self.study)
        self.made = self.case.freeze()

    def tearDown(self):
        self.case.close()

    def test_it_runs_once_on_the_phase_3_period_and_logs_two_lines(self):
        lines, variants = len(read_log(self.case.log)), variant_count(self.case.log)
        result = final_test(self.study, self.case.manifest)
        evaluation = result.evaluation
        self.assertEqual(evaluation.variant.baseline, "B3")
        self.assertEqual((evaluation.formations[0], evaluation.formations[-1]), (date(2024, 1, 31), date(2025, 12, 31)))
        self.assertIn(SYNTHETIC_STATEMENT, result.statements)
        self.assertTrue(result.synthetic)
        logged = read_log(self.case.log)
        self.assertEqual(len(logged), lines + 2)
        self.assertEqual(logged[-1][MARKER]["manifest_digest"], self.made.digest)
        self.assertEqual(logged[-1][MARKER]["result_sha256"], result.result_sha256)
        self.assertEqual(logged[-1]["run"], logged[-2]["run"])
        self.assertEqual(variant_count(self.case.log), variants + 1)      # the marker is not another variant
        self.assertEqual(manifest_problems(self.case.manifest, study=self.study)[1], [])
        found, _ = phase_3_result(read_manifest(self.case.manifest))
        self.assertEqual(found["result"]["rank_ic"]["mean"], evaluation.rank_ic_test.mean)

    def test_a_second_run_is_refused(self):
        final_test(self.study, self.case.manifest)
        before = self.case.log.read_bytes()
        with self.assertRaisesRegex(LinkgraphError, "runs once"):
            final_test(self.study, self.case.manifest)
        self.assertEqual(self.case.log.read_bytes(), before)

    def test_after_it_nothing_is_selected_or_frozen_again(self):
        final_test(self.study, self.case.manifest)
        with self.assertRaisesRegex(LinkgraphError, "Phase 3"):
            select(self.case.evaluations, self.case.criteria, log=self.case.log)
        with self.assertRaisesRegex(LinkgraphError, "Phase 3"):
            self.case.freeze(name="again.json")

    def test_without_a_verified_manifest_it_is_refused(self):
        before = self.case.log.read_bytes()
        with self.assertRaises((LinkgraphError, OSError)):
            final_test(self.study, self.case.folder / "missing.json")
        (self.case.tree / "sub" / "b.py").write_text("import json\nMETHOD = 'made_up_method_v2'\n")
        with self.assertRaisesRegex(LinkgraphError, "does not verify"):
            final_test(self.study, self.case.manifest)
        self.assertEqual(self.case.log.read_bytes(), before)

    def test_another_graph_is_refused(self):
        other = replace(self.study, conventional=self.market.store)
        with self.assertRaisesRegex(LinkgraphError, "graph is not the one"):
            final_test(other, self.case.manifest)

    def test_a_result_line_without_its_marker_fails_closed(self):
        # A run stopped between its two lines leaves a Phase 3 line the manifest cannot account for.
        evaluate(self.study, Variant(), log=self.case.log, start=spec.PHASE_3_TEST[0], end=spec.PHASE_3_TEST[1],
                 phase_3=True)
        with self.assertRaisesRegex(LinkgraphError, "not this manifest's Phase 3 run"):
            final_test(self.study, self.case.manifest)

    @mock.patch.object(spec, "FROZEN", False)      # the draft state, before the sign-off of 3 December 2026
    def test_a_real_panel_is_refused_while_the_specification_is_not_frozen(self):
        real = replace(self.study, panel=replace(self.study.panel, synthetic=False))
        before = self.case.log.read_bytes()
        self.assertFalse(spec.FROZEN)
        with self.assertRaisesRegex(LinkgraphError, "not frozen"):
            final_test(real, self.case.manifest)
        with mock.patch.object(spec, "FROZEN", True):
            # Frozen, the synthetic manifest still does not cover a real panel.
            with self.assertRaisesRegex(LinkgraphError, "synthetic"):
                final_test(real, self.case.manifest)
        self.assertEqual(self.case.log.read_bytes(), before)

    def test_spreads_must_match_the_selection(self):
        spreads = np.full(self.study.panel.close.shape, 0.002)
        with self.assertRaisesRegex(LinkgraphError, "spreads"):
            final_test(self.study, self.case.manifest, spreads=spreads)
        self.assertEqual(json.loads(self.case.log.read_text().splitlines()[-1])["run"]["dates"]["requested_end"],
                         "2023-11-30")


if __name__ == "__main__":
    unittest.main()
