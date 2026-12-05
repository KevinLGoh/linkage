"""The side-by-side arm report, on a synthetic labels folder."""

import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linkgraph.annotation import compare_arms
from linkgraph.annotation.relations_sheet import rules_sha256

COLUMNS = ("row_id", "frame", "slot", "issuer", "section", "heading", "text", "relationships", "notes")
ROWS = [
    ("t001", "Customers above 10% of revenue: || Apple Inc. 25 % || Dell Inc. 11 %",
     "Apple Inc. | customer | current | 25% revenue | Apple ;; Dell Inc. | customer | past | 11% revenue | Dell ;; "
     "Acme Partners | partner | current | | Acme"),
    ("t002", "Customers above 10% of revenue: || Customer A 30 %", "unnamed | customer | current | 30% revenue | Customer A"),
    ("t003", "Customers above 10% of revenue: || Gamma Corp 12 %", ""),
]


def link(name, role="customer", status="current", exposure="", **extra):
    return {"counterparty": name, "role": role, "status": status, "exposure": exposure, "quote": name, **extra}


# A duplicate Apple and an unlabelled Beta are false positives; Dell's status is wrong.
LLM = {"t001": [link("Apple Inc", exposure="25% of revenue"), link("Apple"), link("Dell", exposure="11%")],
       "t002": [link("Beta Corp")]}
VERIFIED = {"model": "m", "predictions": {"t001": [link("Apple Inc.", exposure="25% revenue", verdict="supported"),
                                                   link("Acme Partners", role="partner")]}}


class CompareArmsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.labels = Path(directory.name)
        for stem in compare_arms.SHEETS:
            with (self.labels / f"{stem}.csv").open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, COLUMNS)
                writer.writeheader()
                for row_id, text, relationships in ROWS:
                    writer.writerow({"row_id": row_id, "frame": "tables", "slot": "x_2024", "issuer": "Example Corp", "section": "item_8",
                                     "heading": "", "text": text, "relationships": relationships, "notes": ""})
            self.write_pools(stem, rules_sha256())

    def write_pools(self, stem, rules_hash):
        (self.labels / f"{stem}_pools.json").write_text(json.dumps({"rules_sha256": rules_hash, "pool_sizes": {"tables": 10}}))

    def add_runs(self, stem="relations_dev"):
        runs = self.labels / "runs" / stem
        runs.mkdir(parents=True)
        (runs / "llm_v1_m.json").write_text(json.dumps(LLM))
        (runs / "llm_v1_m.verified.json").write_text(json.dumps(VERIFIED))
        (runs / "hybrid_v1_m.json").write_text('{"t001": [')

    def table(self, stem="relations_dev"):
        text = compare_arms.sheet_report(self.labels, stem)
        return text, {line.split(" | ")[0].lstrip("| "): line.strip("| ").split(" | ")
                      for line in text.splitlines() if line.startswith("| ") and not line.startswith("| Arm")}

    def test_discovery_and_numbers(self):
        self.add_runs()
        (self.labels / "predictions_rules_frozen.json").write_text(json.dumps({"rules_sha256": "x", "predictions": LLM}))
        names = [arm.name for arm in compare_arms.arms(self.labels, "relations_dev")]
        self.assertEqual(names, ["rules, live", "rules, frozen", "hybrid_v1_m", "llm_v1_m", "llm_v1_m.verified"])
        self.assertEqual([arm.name for arm in compare_arms.arms(self.labels, "relations_holdout")], ["rules, live"])
        text, rows = self.table()
        self.assertEqual(rows["llm_v1_m"], ["llm_v1_m", "2/2", "50% (2/4)", "100% (2/2)", "50%", "100%", "50% (1/2)", "100% (2/2)",
                                            "67% (2/3)", "67%"])
        self.assertEqual(rows["llm_v1_m.verified"][1:], ["1/2", "100% (1/1)", "50% (1/2)", "100%", "50%", "100% (1/1)",
                                                         "100% (1/1)", "67% (2/3)", "67%"])
        self.assertEqual(rows["rules, frozen"][2], "50% (2/4)")
        self.assertTrue(rows["hybrid_v1_m"][1].startswith("unreadable"))
        self.assertIn("rules, live", rows)
        self.assertNotIn("approximate", text)
        self.assertIn("EX-21: no labelled subsidiary lists.", text)

    def test_weighted_figures_use_the_stratum_weights(self):
        self.add_runs()
        with mock.patch.object(compare_arms, "stratum_weights", return_value={"t001": 1.0, "t002": 9.0}):
            _, rows = self.table()
        # Beta, in t002, is a false positive standing for nine passages.
        self.assertEqual(rows["llm_v1_m"][4:6], ["17%", "100%"])

    def test_missing_folders_pools_and_sheets(self):
        (self.labels / "relations_dev_pools.json").unlink()
        text, rows = self.table()
        self.assertEqual(list(rows), ["rules, live"])
        self.assertEqual(rows["rules, live"][4:6], ["n/a", "n/a"])
        self.assertIn("No relations_dev_pools.json", text)
        (self.labels / "relations_holdout.csv").unlink()
        self.assertIn("No sheet at", compare_arms.sheet_report(self.labels, "relations_holdout"))

    def test_holdout_notes(self):
        self.add_runs("relations_holdout")
        self.write_pools("relations_holdout", "0" * 64)
        text, rows = self.table("relations_holdout")
        self.assertNotIn("approximate", text)
        self.assertIn("no longer unbiased", text)
        self.assertIn("rules, live (scored before)", rows)
        self.assertIn("llm_v1_m", rows)
        self.assertNotIn("no longer unbiased", self.table()[0])

    def freeze(self, rules_hash):
        (self.labels / "predictions_rules_fresh.json").write_text(json.dumps(
            {"rules_sha256": rules_hash, "predictions": {"t001": [link("Apple Inc.", exposure="25% revenue")]}}))

    def test_the_fresh_sheet_shows_its_frozen_rules_beside_the_live_ones(self):
        self.freeze(rules_sha256())
        text, rows = self.table("relations_fresh")
        self.assertIn("rules, frozen", rows)
        self.assertIn("rules, live", rows)
        self.assertIn("both rules rows are its unbiased score", text)

    def test_once_the_rules_change_only_the_frozen_row_is_unbiased(self):
        self.freeze("0" * 64)
        text, rows = self.table("relations_fresh")
        self.assertIn("rules, live (changed since the freeze)", rows)
        self.assertEqual(rows["rules, frozen"][1], "1/2")      # it answers t001 of the two labelled rows
        self.assertIn('only "rules, frozen" is an unbiased', text)
        self.assertNotIn("changed since the freeze", self.table()[0])

    def test_a_fresh_sheet_without_a_freeze_says_so(self):
        self.assertIn("the rules were not frozen on this sheet", self.table("relations_fresh")[0])

    def add_run(self, stem, name):
        runs = self.labels / "runs" / stem
        runs.mkdir(parents=True, exist_ok=True)
        (runs / f"{name}.json").write_text(json.dumps(LLM))

    def test_on_the_fresh_sheet_runs_under_later_code_are_marked(self):
        from linkgraph.extract import arm_tags
        recorded = arm_tags.current()
        (self.labels / "relations_fresh_arm_tags.json").write_text(json.dumps({"tags": recorded}))
        self.add_run("relations_fresh", f"hybrid_v1_m_{recorded['hybrid']}")
        self.add_run("relations_fresh", "hybrid_v1_m_code-0123456789ab")
        text, rows = self.table("relations_fresh")
        self.assertIn(f"hybrid_v1_m_{recorded['hybrid']}", rows)
        self.assertIn("hybrid_v1_m_code-0123456789ab (code changed since the freeze)", rows)
        self.assertIn("the unmarked runs are its unbiased model scores", text)

    def test_on_other_sheets_runs_under_older_code_are_marked(self):
        from linkgraph.extract import arm_tags
        self.add_run("relations_dev", f"llm_v1_m_{arm_tags.tag('llm')}")
        self.add_run("relations_dev", "llm_v1_m_code-0123456789ab")
        rows = self.table()[1]
        self.assertIn(f"llm_v1_m_{arm_tags.tag('llm')}", rows)
        self.assertIn("llm_v1_m_code-0123456789ab (older code)", rows)

    def test_an_arm_chosen_after_scoring_is_marked_whatever_its_tags(self):
        from linkgraph.extract import arm_tags
        recorded = arm_tags.current()
        (self.labels / "relations_fresh_arm_tags.json").write_text(json.dumps({"tags": recorded}))
        later = f"hybrid_v1_m_{recorded['hybrid']}_m_{recorded['verify']}.verified"
        self.add_run("relations_fresh", later)
        (self.labels / "relations_fresh_post_hoc.json").write_text(json.dumps({"arms": [later]}))
        text, rows = self.table("relations_fresh")
        self.assertIn(f"{later} (chosen after scoring)", rows)
        self.assertIn("score is provisional", text)

    def test_without_recorded_tags_the_fresh_sheet_says_so(self):
        self.assertIn("no model run is known to be unbiased", self.table("relations_fresh")[0])

    def test_ex21_summary(self):
        errors = [{"labelled": 10, "counted": 10, "listed": 9, "relative_error": 0.0, "listed_error": 0.1},
                  {"labelled": 20, "counted": 23, "listed": 20, "relative_error": 0.15, "listed_error": 0.0}]
        self.assertEqual(compare_arms.ex21_summary(errors),
                         "EX-21, 2 labelled list(s): line count within 15%, exact on 1; subsidiaries read within 10%, exact on 1.")

    def test_the_gate_1_sheets_are_reported_only_once_their_files_exist(self):
        report = compare_arms.report(self.labels)
        self.assertIn("## relations_eval\n", report)
        self.assertIn("## relations_recall\n", report)
        for stem in compare_arms.EVAL_SHEETS:
            (self.labels / f"{stem}.csv").unlink()
        without = compare_arms.report(self.labels)
        self.assertNotIn("relations_eval", without)
        self.assertNotIn("relations_recall", without)
        self.assertIn("## relations_fresh\n", without)

    def test_a_gate_1_sheet_shows_its_frozen_rules_and_marks_runs_by_its_recorded_tags(self):
        from linkgraph.extract import arm_tags
        recorded = arm_tags.current()
        (self.labels / "predictions_rules_eval.json").write_text(json.dumps(
            {"rules_sha256": rules_sha256(), "predictions": {"t001": [link("Apple Inc.", exposure="25% revenue")]}}))
        (self.labels / "relations_eval_arm_tags.json").write_text(json.dumps({"tags": recorded}))
        self.add_run("relations_eval", f"llm_v1_m_{recorded['llm']}")
        self.add_run("relations_eval", "llm_v1_m_code-0123456789ab")
        text, rows = self.table("relations_eval")
        self.assertEqual(list(rows)[:2], ["rules, live", "rules, frozen"])
        self.assertIn("both rules rows are its unbiased score", text)
        self.assertIn(f"llm_v1_m_{recorded['llm']}", rows)
        self.assertIn("llm_v1_m_code-0123456789ab (code changed since the freeze)", rows)
        self.assertIn("the unmarked runs are its unbiased model scores", text)
        self.assertNotIn("score_recall", text)

    def test_a_gate_1_sheet_without_its_freeze_says_so(self):
        text, rows = self.table("relations_recall")
        self.assertEqual(list(rows), ["rules, live"])
        self.assertIn("No predictions_rules_recall.json: the rules were not frozen on this sheet", text)
        self.assertIn("No relations_recall_arm_tags.json: no model run is known to be unbiased", text)
        self.assertIn("score_recall gives its recall filing by filing", text)
        (self.labels / "predictions_rules_recall.json").write_text(json.dumps({"rules_sha256": "0" * 64, "predictions": {}}))
        self.assertIn("rules, live (changed since the freeze)", self.table("relations_recall")[1])

    def test_a_corpus_sheet_is_reported_with_its_arms(self):
        stem = "relations_corpus_cars"
        (self.labels / f"{stem}.csv").write_bytes((self.labels / "relations_dev.csv").read_bytes())
        self.write_pools(stem, rules_sha256())
        self.add_runs(stem)
        text, table = self.table(stem)
        self.assertIn("llm_v1_m", table)
        self.assertIn(f"## {stem}", compare_arms.report(self.labels))

    def test_main_writes_the_report(self):
        out = self.labels / "report.md"
        with mock.patch.object(compare_arms, "report", return_value="# Extraction arms\n"), mock.patch("builtins.print"):
            self.assertEqual(compare_arms.main(["--out", str(out)]), 0)
        self.assertEqual(out.read_text(encoding="utf-8"), "# Extraction arms\n")


if __name__ == "__main__":
    unittest.main()
