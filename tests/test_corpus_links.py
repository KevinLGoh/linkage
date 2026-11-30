"""The corpus pass saves each filing as it finishes, so a crash loses little and a rerun carries on."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linkgraph.annotation import corpus_links


def manifest(root: Path, slots: list[str]) -> None:
    entries = {slot: {"slot": slot, "anchor": "nvidia", "status": "ok"} for slot in slots}
    (root / "m.json").write_text(json.dumps({"slots": entries}), encoding="utf-8")


class Processor:
    def __init__(self, fail_on: str | None = None):
        self.seen, self.fail_on = [], fail_on

    def __call__(self, root, entry):
        if entry["slot"] == self.fail_on:
            raise RuntimeError("crash")
        self.seen.append(entry["slot"])
        return {"links": [], "economics": {}}


class ResumeTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        manifest(self.root, ["a_2014", "b_2014", "c_2014"])
        self.partial = self.root / "l.json.partial.jsonl"

    def run_pass(self, process):
        with mock.patch("builtins.print"):
            return corpus_links.run(self.root, "m.json", "l.json", process)

    def test_a_crash_keeps_finished_filings_and_a_rerun_does_the_rest(self):
        with self.assertRaises(RuntimeError):
            self.run_pass(Processor(fail_on="b_2014"))
        self.assertFalse((self.root / "l.json").exists())
        again = Processor()
        filings = self.run_pass(again)
        self.assertEqual((again.seen, list(filings)), (["b_2014", "c_2014"], ["a_2014", "b_2014", "c_2014"]))
        self.assertFalse(self.partial.exists())
        self.assertEqual(list(json.loads((self.root / "l.json").read_text())), ["a_2014", "b_2014", "c_2014"])

    def test_a_line_cut_short_is_run_again(self):
        with self.assertRaises(RuntimeError):
            self.run_pass(Processor(fail_on="c_2014"))
        with self.partial.open("a", encoding="utf-8") as handle:
            handle.write('{"slot": "c_2014", "res')
        again = Processor()
        self.run_pass(again)
        self.assertEqual(again.seen, ["c_2014"])

    def test_prototype_filings_are_marked_as_held_out(self):
        from linkgraph.annotation.relations_sheet import fresh_businesses
        manifest(self.root, ["a_2014"])
        data = json.loads((self.root / "m.json").read_text())
        data["slots"]["p_2014"] = {"slot": "p_2014", "anchor": sorted(fresh_businesses())[0], "status": "ok"}
        (self.root / "m.json").write_text(json.dumps(data))
        filings = self.run_pass(Processor())
        self.assertEqual((filings["a_2014"]["holdout"], filings["p_2014"]["holdout"]), (False, True))

    def test_a_stuck_filing_is_skipped_reported_and_retried(self):
        import time

        class Stuck(Processor):
            def __call__(self, root, entry):
                if entry["slot"] == "b_2014":
                    time.sleep(5)
                return super().__call__(root, entry)
        with self.assertRaises(SystemExit):
            with mock.patch("builtins.print"):
                corpus_links.run(self.root, "m.json", "l.json", Stuck(), limit=1)
        self.assertFalse((self.root / "l.json").exists())
        again = Processor()
        self.run_pass(again)
        self.assertEqual(again.seen, ["b_2014"])

    def test_each_filing_records_the_rules_that_extracted_it_resumed_ones_too(self):
        from linkgraph.annotation.relations_sheet import rules_sha256
        with self.assertRaises(RuntimeError):
            self.run_pass(Processor(fail_on="b_2014"))
        lines = self.partial.read_text().splitlines()
        first = json.loads(lines[1])
        del first["result"]["extraction"]       # a filing saved before the field
        self.partial.write_text("\n".join([lines[0], json.dumps(first)]) + "\n")
        self.run_pass(Processor())
        saved = json.loads((self.root / "l.json").read_text())
        self.assertEqual({slot: entry["extraction"] for slot, entry in saved.items()},
                         {slot: {"extractor": "rules", "rules_sha256": rules_sha256(), "index": "source_index_v2",
                                 "passages": "passages_v1", "result": "cited_passages_v1"}
                          for slot in ("a_2014", "b_2014", "c_2014")})

    def test_results_of_other_rules_are_not_mixed_in(self):
        self.partial.write_text(json.dumps({**corpus_links._identity(), "rules_sha256": "0" * 64}) + "\n", encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.run_pass(Processor())

    def test_results_with_passage_ids_of_another_index_are_not_mixed_in(self):
        for header in ({**corpus_links._identity(), "index": "source_index_v1"}, {"rules_sha256": corpus_links._identity()["rules_sha256"]}):
            self.partial.write_text(json.dumps(header) + "\n", encoding="utf-8")
            with self.assertRaises(SystemExit):
                self.run_pass(Processor())


if __name__ == "__main__":
    unittest.main()
