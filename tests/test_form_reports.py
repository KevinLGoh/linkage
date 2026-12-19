"""Reading 10-Qs and 8-Ks for extraction: every document, exhibits under their SEC type, and the filter's measure by form."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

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

    def test_retry_log_only_reads_the_named_filing_and_reuses_its_cached_answers(self) -> None:
        slot = self.entry["slot"]
        other = dict(self.entry, slot="acme_8k_a-2")
        (self.root / "forms.json").write_text(json.dumps({"slots": {slot: self.entry, other["slot"]: other}}))
        log = self.root / "retry.log"
        log.write_text(f"Ignored progress line\n2 unanswered passage(s) (no usable reply): {slot}/n1, {slot}/n2\n")
        cached = fr.Passage("n1", "text", "item_8", "", "Already answered.", ())
        failed = fr.Passage("n2", "text", "item_8", "", "Retry this passage.", ())
        extra = fr.Passage("n3", "text", "item_8", "", "Outside the retry.", ())
        cache = fr.model_arm.cache_folder(self.root)
        cache.mkdir(parents=True)
        (cache / fr.model_arm.MODEL_RECORD).write_text('{"model": "test-model"}')
        cache_key = fr.model_arm.cache_key("test-model", cached.row(self.entry["company"]))
        (cache / f"{cache_key}.json").write_text('{"relationships": []}')
        output = io.StringIO()
        with patch.object(fr, "filing_passages", return_value=[cached, failed, extra]) as read, redirect_stdout(output):
            self.assertEqual(fr.main(["--root", str(self.root), "--manifest", "forms.json", "--dry-run", "--retry-log", str(log)]), 0)
        read.assert_called_once_with(self.root, self.entry)
        report = json.loads(output.getvalue())
        self.assertEqual((report["filings"], report["passages"], report["to_ask"]["passages"]), (1, 2, 1))

    def test_retry_log_refuses_a_truncated_failure_line(self) -> None:
        with self.assertRaisesRegex(ValueError, "missing or malformed"):
            fr.retry_passages(["2 unanswered passage(s) (no usable reply): acme_8k_a-1/n1"])

    def test_parallel_scan_only_asks_for_distinct_cache_misses(self) -> None:
        other = dict(self.entry, slot="acme_8k_a-2")
        (self.root / "forms.json").write_text(json.dumps({"slots": {e["slot"]: e for e in (self.entry, other)}}))
        cached = fr.Passage("n1", "text", "item_8", "", "Already answered.", ())
        failed = fr.Passage("n2", "text", "item_8", "", "Retry this passage.", ())
        cache = fr.model_arm.cache_folder(self.root)
        cache.mkdir(parents=True)
        (cache / fr.model_arm.MODEL_RECORD).write_text('{"model": "test-model"}')
        cache_key = fr.model_arm.cache_key("test-model", cached.row(self.entry["company"]))
        (cache / f"{cache_key}.json").write_text('{"relationships": []}')
        args = ["--root", str(self.root), "--manifest", "forms.json", "--dry-run", "--scan-jobs", "2"]
        with patch.object(fr, "ProcessPoolExecutor") as pool, patch.object(fr, "filing_passages", return_value=[cached, failed]):
            pool.return_value.__enter__.return_value.map.side_effect = lambda fn, entries, chunksize: map(fn, entries)
            with redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()) as progress:
                self.assertEqual(fr.main(args), 0)
            pool.assert_called_once_with(max_workers=2)
        report = json.loads(output.getvalue())
        self.assertEqual((report["filings"], report["passages"], report["to_ask"]["passages"]), (2, 4, 1))
        self.assertIn("Scanned 2/2 filings.", progress.getvalue())



class RoutedTest(unittest.TestCase):
    @staticmethod
    def passage(section: str) -> "fr.Passage":
        return fr.Passage(section, "text", section, "", f"text of {section}", ())

    def test_a_20f_is_read_by_its_counterparts_of_the_10k_items(self) -> None:
        found = [self.passage(s) for s in ("front_matter", "item_3", "item_4", "item_5", "item_6", "item_10", "item_19", "signatures")]
        read = ["item_3", "item_4", "item_5", "item_19", "signatures"]
        self.assertEqual([p.section for p in fr.routed("20-F", found)], read)
        self.assertEqual([p.section for p in fr.routed("20-F/A", found)], read)

    def test_a_20f_without_placed_items_is_read_whole(self) -> None:
        found = [self.passage("front_matter"), self.passage("exhibit_other")]
        self.assertEqual(fr.routed("20-F", found), found)

    def test_other_forms_are_not_routed(self) -> None:
        found = [self.passage("item_6"), self.passage("part_i_item_1")]
        self.assertEqual(fr.routed("40-F", found), found)
        self.assertEqual(fr.routed("10-Q", found), found)

if __name__ == "__main__":
    unittest.main()
