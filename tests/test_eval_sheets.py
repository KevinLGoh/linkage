"""The resolution sheet: a seeded draw in proportion to the year bands, names already judged left out, and the freeze."""

import contextlib
import csv
import io
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

from linkgraph.annotation import eval_sheets, resolve_semis


class AllocateTest(unittest.TestCase):
    def test_proportional_by_largest_remainder(self):
        self.assertEqual(eval_sheets.allocate(10, {"a": 1, "b": 1, "c": 1}, {"a": 9, "b": 9, "c": 9}), {"a": 4, "b": 3, "c": 3})
        self.assertEqual(eval_sheets.allocate(7, {"a": 3, "b": 1}, {"a": 100, "b": 100}), {"a": 5, "b": 2})

    def test_a_capped_key_passes_its_excess_on(self):
        self.assertEqual(eval_sheets.allocate(10, {"a": 8, "b": 1, "c": 1}, {"a": 4, "b": 9, "c": 9}), {"a": 4, "b": 3, "c": 3})

    def test_never_more_than_the_caps(self):
        self.assertEqual(eval_sheets.allocate(50, {"a": 1, "b": 1}, {"a": 2, "b": 3}), {"a": 2, "b": 3})


class DrawTest(unittest.TestCase):
    """The command line end to end, the freeze, and what is written."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root, self.out = Path(directory.name) / "root", Path(directory.name) / "out"
        self.labels = self.root / "labels"
        self.labels.mkdir(parents=True)

    def snapshot(self, top):
        return {str(p.relative_to(top)): p.read_bytes() for p in sorted(top.rglob("*")) if p.is_file()}

    def run_main(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = eval_sheets.main([*argv, "--root", str(self.root), "--labels", str(self.labels), "--out", str(self.out)])
        return code, out.getvalue()

    def test_resolution_sheet_end_to_end(self):
        (self.root / "semis_all_links.json").write_text(json.dumps({"acme_2019": {"links": [
            {"counterparty": "Apple Inc.", "role": "customer", "filing_date": "2019-02-01"},
            {"counterparty": "Apple", "role": "customer", "filing_date": "2019-02-01"},
            {"counterparty": "Diodes Incorporated", "role": "supplier", "filing_date": "2019-02-01"},
            {"counterparty": "Zeta Holdings", "role": "subsidiary", "filing_date": "2019-02-01"},
            {"counterparty": "Samsung Electronics", "role": "customer", "filing_date": "2012-02-01"}]}}))
        with (self.labels / "resolution_dev.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=resolve_semis.COLUMNS)
            writer.writeheader()
            writer.writerow({**dict.fromkeys(resolve_semis.COLUMNS, ""), "mention": "Apple", "verdict": "right"})
            writer.writerow({**dict.fromkeys(resolve_semis.COLUMNS, ""), "mention": "Diodes", "verdict": "right"})

        def fake(found):
            rows = resolve_semis.resolve(found, {("samsung", "electronics"): {"0000000009"}})
            return rows, {"inputs_sha256": {}, "candidates_without_history": {}}
        before = self.snapshot(self.root)
        with mock.patch.object(eval_sheets, "resolve_with_current_code", fake):
            code, _ = self.run_main("resolution")
        self.assertEqual(code, 0)
        self.assertEqual(self.snapshot(self.root), before)
        with (self.out / "resolution_eval.csv").open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(list(rows[0]), list(resolve_semis.COLUMNS))
        self.assertEqual([r["mention"] for r in rows], ["Samsung Electronics"])
        self.assertTrue(all(r["verdict"] == "" and r["notes"] == "" for r in rows))
        freeze = json.loads((self.out / "resolution_eval_freeze.json").read_text())
        self.assertEqual(freeze["predictions"]["Samsung Electronics"]["cik"], "0000000009")
        self.assertEqual(set(freeze["resolver_sha256"]), set(eval_sheets.RESOLVER_SOURCES))

        def unsaved(found):
            rows, record = fake(found)
            return rows, {**record, "candidates_without_history": {"Samsung Electronics": ["0000000009"]}}
        with mock.patch.object(eval_sheets, "resolve_with_current_code", unsaved), self.assertRaises(SystemExit):
            self.run_main("resolution", "--name", "other")
        self.assertFalse((self.out / "resolution_other.csv").exists())
        with mock.patch.object(eval_sheets, "resolve_with_current_code", unsaved):
            self.assertEqual(self.run_main("resolution", "--name", "other", "--allow-missing-histories")[0], 0)
        self.assertIn("Samsung Electronics", json.loads((self.out / "resolution_other_freeze.json").read_text())["candidates_without_history"])


class ResolutionDrawTest(unittest.TestCase):
    def test_a_sample_is_in_proportion_to_the_year_bands(self):
        found = {(f"firm{i}",): {"variants": Counter({f"Firm{i}": 1}), "roles": {"customer"},
                                 "first_filing": "2010-01-01" if i < 30 else "2020-01-01"} for i in range(40)}
        one = eval_sheets.draw_mentions(found, set(), 20, seed=5)
        self.assertEqual(one, eval_sheets.draw_mentions(found, set(), 20, seed=5))
        self.assertEqual(Counter(v["first_filing"] for v in one.values()), Counter({"2010-01-01": 15, "2020-01-01": 5}))
        self.assertEqual(len(eval_sheets.draw_mentions(found, {("firm1",)}, 0)), 39)

    def test_score_resolution_reads_the_given_sheet(self):
        seen = []
        with mock.patch.object(resolve_semis, "score", lambda with_past: seen.append(resolve_semis.SHEET) or 0):
            self.assertEqual(eval_sheets.score_resolution(Path("elsewhere.csv")), 0)
        self.assertEqual(seen, [Path("elsewhere.csv")])
        self.assertNotEqual(resolve_semis.SHEET, Path("elsewhere.csv"))


if __name__ == "__main__":
    unittest.main()
