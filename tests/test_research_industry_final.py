import json
import math
import tempfile
import unittest
from datetime import date
from pathlib import Path

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

from linkgraph.core.errors import LinkgraphError

if np is not None:
    from linkgraph.research import industry_final as final
    from linkgraph.research import spec
    from linkgraph.research.industry_test import primary
    from tests.test_research_industry_test import made_up


def entry(question="primary", slope=0.035, digest="abc", semantic="m@p"):
    return {"kind": "Result", "provenance": {"graph_sha256": digest},
            "result": {"question": question, "semantic": semantic, "statements": [], "test": {"slope": slope}}}


@unittest.skipIf(np is None, "needs numpy")
class Final(unittest.TestCase):
    def test_agreement_is_by_sign(self):
        self.assertEqual(final.agreement(0.2, 0.035), final.AGREES)
        self.assertEqual(final.agreement(-0.2, 0.035), final.DISAGREES)
        self.assertEqual(final.agreement(math.nan, 0.035), final.UNDEFINED)
        self.assertEqual(final.agreement(0.0, 0.035), final.UNDEFINED)

    def test_the_primary_entry_must_be_unique_and_match_the_graph_and_semantic_run(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "primary.jsonl"
            log.write_text(json.dumps(entry()) + "\n" + json.dumps(entry("secondary: x")) + "\n")
            record = final.primary_record(log)
            final.check_same_as_primary(record, {"graph_sha256": "abc"}, "m@p")
            with self.assertRaises(LinkgraphError):
                final.check_same_as_primary(record, {"graph_sha256": "other"}, "m@p")
            with self.assertRaises(LinkgraphError):
                final.check_same_as_primary(record, {"graph_sha256": "abc"}, "m@other")
            log.write_text(log.read_text() + json.dumps(entry()) + "\n")
            with self.assertRaises(LinkgraphError):
                final.primary_record(log)

    def test_the_logs_are_fixed_and_apart_from_the_primarys(self):
        self.assertEqual(final.PRIMARY_LOG.name, "phase2_primary.jsonl")
        self.assertEqual(final.LOG.name, "phase3_final.jsonl")

    def test_the_phase_3_months_drop_the_last_december_and_need_the_phase_3_flag(self):
        benchmark, firms = made_up(2.0, start=date(2022, 1, 1), end=date(2026, 3, 31))
        result = primary(benchmark, firms, "Chips", synthetic=True, graph="g", semantic=None, period=spec.PHASE_3_TEST,
                         question="final", phase_3=True)
        self.assertEqual((result.first_formation[:7], result.last_formation[:7]), ("2024-01", "2025-11"))
        self.assertEqual(result.months_in_period, 23)
        with self.assertRaises(LinkgraphError):
            primary(benchmark, firms, "Chips", synthetic=False, graph="g", semantic=None, period=spec.PHASE_3_TEST)
        real = primary(benchmark, firms, "Chips", synthetic=False, graph="g", semantic=None, period=spec.PHASE_3_TEST,
                       phase_3=True)
        self.assertEqual(real.months_in_period, 23)


if __name__ == "__main__":
    unittest.main()
