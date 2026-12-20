"""The run report over a small manifest, with the stand-in for edgartools."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linkgraph.benchmarks.parsing import pipeline_report

from . import hints

FILING = """<html><body>
<p><b>PART I</b></p><p><b>Item 1. Business</b></p>
<p>We sell our products to equipment makers and distributors around the world, and we rely on outside foundries in {year}.</p>
<p>Sales to Apple Inc. accounted for 25% of our net revenue in fiscal {year}, and we expect that to continue.</p>
<table><tr><td>Customer</td><td>{year}</td></tr><tr><td>Apple Inc.</td><td>25%</td></tr></table>
<p><b>Item 1A. Risk Factors</b></p><p>Our business at {name} depends on a small number of customers and the loss of one would hurt.</p>
<p><b>Item 2. Properties</b></p><p>We lease our headquarters in San Jose, California, a building of about fifty thousand feet.</p>
<p><b>Item 7. Management's Discussion and Analysis</b></p><p>Revenue at {name} rose in {year} on demand from our largest customer.</p>
<p><b>Item 8. Financial Statements</b></p><p>One customer accounted for 25% of revenue and 30% of receivables at {name} in {year}.</p>
</body></html>"""


class RunReport(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        slots = {}
        for name, body in (("acme_2019", FILING.format(name="Acme", year=2019)), ("zeta_2019", "<html><body><p>No items here at all, only a few words of text.</p></body></html>")):
            path = self.root / "filings" / name / "x.htm"
            path.parent.mkdir(parents=True)
            path.write_text(body, encoding="utf-8")
            slots[name] = {"slot": name, "form": "10-K", "filing_date": "2019-02-01",
                           "documents": [{"path": f"filings/{name}/x.htm", "name": "x.htm", "type": "10-K"},
                                         {"path": f"filings/{name}/x.htm", "name": "x.htm", "type": "EX-21"}]}
        (self.root / "manifest.json").write_text(json.dumps({"slots": slots}))
        for patch in (mock.patch("linkgraph.pipeline._asked", hints.asked), mock.patch.object(pipeline_report, "_prepare")):
            patch.start()
            self.addCleanup(patch.stop)

    def run_report(self, *more: str) -> dict:
        out = self.root / "run.json"
        with mock.patch("builtins.print"):
            self.assertEqual(pipeline_report.main(["--manifest", str(self.root / "manifest.json"), "--out", str(out), "--jobs", "1",
                                                   "--seconds", "0", "--no-cache", *more]), 0)
        return json.loads(out.read_text())

    def test_primary_documents_are_counted_by_status_and_finding(self):
        with mock.patch.object(pipeline_report, "run", lambda tasks, jobs, function, limit: [function(task) for task in tasks]):
            report = self.run_report()
        primary = report["summary"]["primary"]
        self.assertEqual((report["summary"]["documents"], report["summary"]["failed"], primary["documents"]), (2, [], 2))
        # The first filing's items are found, each with a sentence or two under it, which the validator calls short.
        self.assertEqual(primary["status"], {"partially_resolved": 1, "unresolved": 1})
        self.assertEqual(primary["documents_with_finding"], {"expected_section_short": 1, "no_section_placed": 1})
        self.assertEqual(primary["recovery_targets"], {"item_1": 1, "item_7": 1, "item_8": 1})
        self.assertEqual(primary["section_methods"], {"text_unique": 5})
        self.assertEqual(report["summary"]["exhibits"]["documents"], 0)

    def test_exhibits_are_read_with_no_sections_and_not_faulted_for_it(self):
        with mock.patch.object(pipeline_report, "run", lambda tasks, jobs, function, limit: [function(task) for task in tasks]):
            report = self.run_report("--exhibits", "--check-determinism", "2")
        self.assertEqual(report["summary"]["exhibits"]["status"], {"accepted": 2})
        again = report["summary"]["determinism"]
        self.assertEqual((again["documents_read_three_ways"], again["differ"]), (2, []))


if __name__ == "__main__":
    unittest.main()
