"""The saved predictions of a sheet as a later parser read it, scored on every row and on the rows read the same."""

import contextlib
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path

from linkgraph.annotation import sheet_reading
from linkgraph.parsing.model import INDEX

LABEL = "Northwind Widgets Inc. | customer | current | 25% revenue | Northwind Widgets Inc. accounted for 25%"
FOUND = {"counterparty": "Northwind Widgets Inc", "role": "customer", "status": "current", "exposure": "25% revenue", "quote": "q"}


class ScoreTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.sheet = Path(directory.name) / "relations_eval.csv"
        self.write_sheet("", "")

    def write_sheet(self, *labels):
        with self.sheet.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, ("row_id", "frame", "slot", "text", "relationships"))
            writer.writeheader()
            for i, label in enumerate(labels, 1):
                writer.writerow({"row_id": f"d{i}", "frame": "recall", "slot": "x_2030", "text": f"text {i}", "relationships": label})

    def save(self):
        reading, predictions = sheet_reading.reading_paths(self.sheet)
        reading.write_text(json.dumps({"index": INDEX, "rows": {"d1": {"text": "same"}, "d2": {"text": "changed"}}}))
        predictions.write_text(json.dumps({"rules_sha256": "0" * 64, "predictions": {"d1": [FOUND], "d2": [FOUND]}}))

    def run_main(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = sheet_reading.main([str(self.sheet)])
        return code, out.getvalue()

    def test_a_sheet_without_its_saved_files_or_labels_is_refused(self):
        code, out = self.run_main()
        self.assertEqual((code, "Refused" in out), (1, True))
        self.save()
        code, out = self.run_main()
        self.assertEqual((code, "None of the 2 rows" in out), (1, True))

    def test_a_row_read_otherwise_counts_only_in_the_score_of_every_row(self):
        self.save()
        self.write_sheet(LABEL, "none")
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        every, same = out.split(f"{INDEX}, rows read the same (1)")
        self.assertIn(f"{INDEX}, every row (2)", every)
        self.assertIn("precision 1.0/2.0 (50%)", every)
        self.assertIn("precision 1.0/1.0 (100%)", same)


if __name__ == "__main__":
    unittest.main()
