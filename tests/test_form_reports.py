"""Reading 10-Qs and 8-Ks for extraction: every document, exhibits under their SEC type, and the filter's measure by form."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from linkgraph.extract import form_reports as fr
from linkgraph.extract import passage_filter as pf

PRIMARY = "<html><body><p>Item 8.01 Other Events.</p><p>The company signed a supply agreement with Apple Inc.</p></body></html>"
EXHIBIT = "<html><body><p>One customer accounted for 14% of revenue in the quarter.</p></body></html>"


class FormReportsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        folder = self.root / "filings" / "semis" / "acme_8k_a-1"
        folder.mkdir(parents=True)
        (folder / "doc.htm").write_text(PRIMARY)
        (folder / "ex99.htm").write_text(EXHIBIT)
        self.entry = {"slot": "acme_8k_a-1", "anchor": "acme", "form": "8-K", "company": "ACME CORP", "status": "ok",
                      "filing_date": "2024-05-01", "acceptance_datetime": "2024-05-01T21:00:00.000Z",
                      "documents": [{"name": "doc.htm", "type": "8-K", "path": "filings/semis/acme_8k_a-1/doc.htm"},
                                    {"name": "ex99.htm", "type": "EX-99.1", "path": "filings/semis/acme_8k_a-1/ex99.htm"}]}

    def test_every_document_is_read_and_exhibits_carry_their_type(self) -> None:
        found = fr.filing_passages(self.root, self.entry)
        self.assertTrue(any("Apple" in p.text and p.section != "ex-99.1" for p in found))
        self.assertTrue(any("14%" in p.text and p.section == "ex-99.1" for p in found))

    def test_the_filter_chooses_rows_of_a_quarterly_report(self) -> None:
        keep = pf.PassageFilter(pf.KnownNames({("apple",)}, {}), pf.Similarity({}, 0.0, {}), 1.0)
        quarterly = dict(self.entry, form="10-Q")
        everything = fr.form_rows(self.root, [quarterly])
        kept = fr.form_rows(self.root, [quarterly], keep)
        self.assertGreater(len(everything), len(kept))
        self.assertTrue(kept and all("Apple" in r["text"] for r in kept))

    def test_a_current_report_is_read_whole(self) -> None:
        keep = pf.PassageFilter(pf.KnownNames(set(), {}), pf.Similarity({}, 0.0, {}), 1.0)
        self.assertEqual(fr.form_rows(self.root, [self.entry], keep), fr.form_rows(self.root, [self.entry]))

    def test_entries_are_chosen_by_anchor(self) -> None:
        other = dict(self.entry, slot="other_8k_a-2", anchor="other")
        failed = dict(self.entry, slot="acme_8k_a-3", status="failed")
        manifest = {"schema": 1, "slots": {e["slot"]: e for e in (self.entry, other, failed)}}
        (self.root / "forms.json").write_text(json.dumps(manifest))
        self.assertEqual([e["slot"] for e in fr.chosen_entries(self.root, ["acme"], "forms.json")], ["acme_8k_a-1"])
        self.assertEqual(len(fr.chosen_entries(self.root, None, "forms.json")), 2)


if __name__ == "__main__":
    unittest.main()
