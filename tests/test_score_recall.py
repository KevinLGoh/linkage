"""The recall scorer by filing, on a made-up recall sheet and freeze. Every firm and label here is fictional."""

import contextlib
import csv
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linkgraph.annotation import score_recall, score_relations
from linkgraph.extract import arm_tags

SLOT, PARTIAL = "zz_example_2030", "zz_sample_2031"
COLUMNS = ("row_id", "frame", "slot", "filing_date", "issuer", "document", "section", "heading", "narrative_id", "text",
           "relationships", "notes")
ROWS = [
    ("d001", "recall", "n1", "item_1", "Sales to Northwind Widgets Inc. accounted for 20% of revenue.",
     "Northwind Widgets Inc. | customer | current | 20% revenue | Northwind Widgets Inc. accounted for 20%"),
    ("d002", "recall", "n2", "item_7", "Northwind bought more, and Contoso Foundry made our wafers.",
     "Northwind | customer | current | named | Northwind bought more ;; Contoso Foundry | supplier | current | named | Contoso Foundry"),
    ("d003", "recall", "n3", "item_1", "We compete with Fabrikam Systems.", "Fabrikam Systems | competitor | current | | Fabrikam Systems"),
    ("d004", "tables", "n4", "item_8", " || Customer || Tailspin Toys 12 %", "Tailspin Toys | customer | current | 12% revenue | Tailspin Toys 12 %"),
    ("d005", "recall", "n5", "item_1a", "Proseware supplies our substrates.", "Proseware | supplier | current | named | Proseware"),
    ("d006", "recall", "n6", "item_7", "Margie Travel bought our boards.", "Margie Travel | customer | current | named | Margie Travel"),
    ("d007", "recall", "n7", "item_1", "Adventure Works Cycles is a customer.", "Adventure Works Cycles | customer | current | named | Adventure Works Cycles"),
    ("d008", "recall", "n8", "item_1", "Works Cycles placed orders.", "none"),
    ("d009", "recall", "n9", "item_8", "One customer accounted for 15% of revenue.", "unnamed | customer | current | 15% revenue | One customer"),
    ("d010", "ex21", "", "", "EX-21 / Example Sub One / Example Sub Two / Example Sub Three", "subsidiaries | subsidiary | current | | 3"),
    ("d011", "recall", "p1", "item_1", "Sales to Litware Labs grew.", "Litware Labs | customer | current | named | Litware Labs"),
    ("d012", "recall", "p2", "item_7", "Our largest customer is Litware Labs.", ""),
]


def link(name, role="customer", narrative_id="", source="text", slot=SLOT):
    return {"slot": slot, "counterparty": name, "role": role, "status": "current", "exposure": "named", "quote": name,
            "narrative_id": narrative_id, "source": source}


LINKS = {SLOT: [link("Northwind Widgets", narrative_id="n1"), link("Northwind Widgets", narrative_id="n2"),
                link("Contoso Foundry Ltd", "supplier", "n2"), link("Fabrikam Systems", "partner", "n3"),
                link("Blue Yonder", "competitor", "n6"), link("Works Cycles", narrative_id="n8"),
                link("Northwind Widgets", source="xbrl"), link("Lucerne Publishing", source="xbrl"),
                link("Example Sub One", "subsidiary", source="ex21"), link("Example Sub Two", "subsidiary", source="ex21")],
         PARTIAL: [link("Litware Labs", narrative_id="p1", slot=PARTIAL)]}


class Fixture(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.sheet = self.dir / "relations_recall.csv"
        with self.sheet.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, COLUMNS)
            writer.writeheader()
            for row_id, frame, narrative_id, section, text, relationships in ROWS:
                slot = PARTIAL if narrative_id.startswith("p") else SLOT
                writer.writerow({"row_id": row_id, "frame": frame, "slot": slot, "filing_date": "2030-02-01", "issuer": "EXAMPLE CORP",
                                 "document": "x.htm", "section": section, "heading": "", "narrative_id": narrative_id, "text": text,
                                 "relationships": relationships, "notes": ""})
        self.links = self.dir / "semis_all_links.json"
        self.write_links(LINKS)
        documents = [{"slot": SLOT, "company": "EXAMPLE CORP", "weight": 61.0}, {"slot": PARTIAL, "company": "SAMPLE INC", "weight": 58.0}]
        self.documents = {"documents": documents, "links_sha256": self.digest(), "pipeline_links": LINKS}
        self.write_json("relations_recall_documents.json", self.documents)
        self.write_json("relations_recall_arm_tags.json", {"tags": arm_tags.current(), "rules_sha256": "0" * 64})

    def write_links(self, by_slot):
        self.links.write_text(json.dumps({slot: {"links": links} for slot, links in by_slot.items()}), encoding="utf-8")

    def digest(self):
        return hashlib.sha256(self.links.read_bytes()).hexdigest()

    def write_json(self, name, data):
        (self.dir / name).write_text(json.dumps(data), encoding="utf-8")

    def run_main(self, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = score_recall.main([str(self.sheet), "--links", str(self.links), *extra])
        return code, out.getvalue()

    def scored(self, predictions=None):
        rows = score_recall.read_sheet(self.sheet)
        return score_recall.score(rows, self.documents, LINKS, predictions)


class ScoreTest(Fixture):
    def test_each_owner_relationship_counts_once_and_each_miss_has_its_class(self):
        result = self.scored()
        filing, partial = result["filings"]
        self.assertTrue(filing["scored"])
        self.assertEqual(dict(filing["owner"]), {"customer": 4, "supplier": 2, "competitor": 1})
        self.assertEqual(dict(filing["found"]), {"customer": 1, "supplier": 1})
        self.assertEqual({m["name"]: m["class"] for m in filing["misses"]},
                         {"Fabrikam Systems": "other role", "Tailspin Toys": "table", "Proseware": "rules silent",
                          "Margie Travel": "other names", "Adventure Works Cycles": "other spelling"})
        details = {m["name"]: m["detail"] for m in filing["misses"]}
        self.assertEqual(details["Fabrikam Systems"], "'Fabrikam Systems' as partner")
        self.assertEqual(details["Adventure Works Cycles"], "'Works Cycles'")
        self.assertIn("other table, not read", details["Tailspin Toys"])
        self.assertEqual(filing["unnamed"], 1)
        self.assertEqual(filing["ex21"], (3, 2))
        self.assertEqual({(c["name"], c["where"]) for c in filing["candidates"]},
                         {("Fabrikam Systems", "d003"), ("Blue Yonder", "d006"), ("Works Cycles", "d008"), ("Lucerne Publishing", "XBRL")})
        self.assertEqual((partial["scored"], partial["blank"], partial["rows"]), (False, 1, 2))
        totals = result["totals"]
        self.assertEqual((totals["customers and suppliers"]["found"], totals["customers and suppliers"]["gold"]), (2, 6))
        self.assertEqual((totals["all roles"]["found"], totals["all roles"]["gold"]), (2, 7))
        self.assertNotIn("subsidiary", totals)

    def test_a_link_from_a_passage_not_on_the_sheet_is_listed_as_off_the_sheet(self):
        rows = [r for r in score_recall.read_sheet(self.sheet) if r["slot"] == SLOT]
        filing = score_recall.score_filing(SLOT, rows, [*LINKS[SLOT], link("Wide World Importers", narrative_id="n99")])
        self.assertIn(("Wide World Importers", "off the sheet"), {(c["name"], c["where"]) for c in filing["candidates"]})

    def test_a_near_miss_is_not_found_unless_same_firm_says_so(self):
        self.assertFalse(score_relations.same_firm("Adventure Works Cycles", "Works Cycles"))
        self.assertTrue(score_relations.same_firm("Northwind Widgets Inc.", "Northwind"))

    def test_the_row_predictions_say_whether_the_rules_found_a_miss_on_its_row(self):
        predictions = {"d005": [{"counterparty": "Proseware Inc.", "role": "supplier"}]}
        misses = {m["name"]: m["found_on_rows"] for m in self.scored(predictions)["filings"][0]["misses"]}
        self.assertTrue(misses["Proseware"])
        self.assertFalse(misses["Margie Travel"])
        self.assertIsNone(self.scored()["filings"][0]["misses"][0]["found_on_rows"])

    def test_grouping_compares_each_relationship_under_its_first_spelling(self):
        names = lambda units: [(u.name, u.names) for u in units]
        first = score_recall.grouped([("Acme", "customer", 1), ("Acme Rockets", "customer", 2), ("Acme Anvils", "customer", 3)])
        self.assertEqual(names(first), [("Acme", ["Acme", "Acme Rockets", "Acme Anvils"])])
        later = score_recall.grouped([("Acme Rockets", "customer", 1), ("Acme Anvils", "customer", 2), ("Acme", "customer", 3),
                                      ("Acme Rockets", "supplier", 4)])
        self.assertEqual(names(later), [("Acme Rockets", ["Acme Rockets", "Acme"]), ("Acme Anvils", ["Acme Anvils"]),
                                        ("Acme Rockets", ["Acme Rockets"])])

    def test_a_spelling_absorbed_under_a_shorter_first_one_still_finds_its_firm_once(self):
        rows = [{"row_id": f"r{i}", "frame": "recall", "narrative_id": f"m{i}", "section": "item_1", "text": name,
                 "relationships": f"{name} | customer | current | named | {name}"} for i, name in enumerate(("Acme Anvils", "Acme Rockets"), 1)]
        both = [link("Acme", narrative_id="m1"), link("Acme Rockets", narrative_id="m2")]
        filing = score_recall.score_filing(SLOT, rows, both)
        self.assertEqual((filing["found"]["customer"], filing["rescued"], filing["candidates"]),
                         (2, [("Acme Rockets", "customer", "Acme Rockets")], []))
        filing = score_recall.score_filing(SLOT, rows, both[:1])
        self.assertEqual(filing["found"]["customer"], 1)
        self.assertEqual([(m["name"], m["class"]) for m in filing["misses"]], [("Acme Rockets", "rules silent")])

    def test_a_matcher_that_disagrees_with_score_relations_stops_the_score(self):
        with mock.patch.object(score_recall, "match", return_value={}), self.assertRaises(RuntimeError):
            self.scored()

    def test_wilson_reproduces_the_published_resolution_intervals(self):
        low, high = score_recall.wilson(70, 71)
        self.assertEqual((round(low * 100, 1), round(high * 100, 1)), (92.4, 99.8))
        low, high = score_recall.wilson(70, 114)
        self.assertEqual((round(low * 100), round(high * 100)), (52, 70))
        self.assertIsNone(score_recall.wilson(0, 0))


class MainTest(Fixture):
    def test_a_frozen_sheet_is_scored_as_the_frozen_score(self):
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertIn("The frozen score", out)
        self.assertIn("customers and suppliers  2/6 (33.3%; 95% interval 9.7-70.0%)", out)
        self.assertIn("Misses by class: other role 1, other spelling 1, table 1, rules silent 1, other names 1", out)
        self.assertIn("not counted wrong (4)", out)
        self.assertIn("Not scored, since a row is blank: zz_sample_2031 (1 blank of 2)", out)
        self.assertIn("no row predictions saved", out)

    def test_a_sheet_without_its_documents_file_is_refused(self):
        (self.dir / "relations_recall_documents.json").unlink()
        code, out = self.run_main("--allow-changed")
        self.assertEqual(code, 1)
        self.assertIn("Refused", out)
        self.write_json("relations_recall_documents.json", {"documents": self.documents["documents"]})
        code, out = self.run_main("--allow-changed")
        self.assertEqual(code, 1)
        self.assertIn("without the corpus links", out)

    def test_changed_links_are_refused_and_with_leave_score_the_current_links_marked(self):
        self.write_links({**LINKS, SLOT: [*LINKS[SLOT], link("Proseware", "supplier", "n5")]})
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("semis_all_links.json changed since the sheet was drawn", out)
        code, out = self.run_main("--allow-changed")
        self.assertEqual(code, 0, out)
        self.assertIn("NOT the frozen score", out)
        self.assertIn("customers and suppliers  3/6", out)

    def test_changed_code_tags_are_refused_and_with_leave_score_the_frozen_links_marked(self):
        self.write_json("relations_recall_arm_tags.json", {"tags": {**arm_tags.current(), "hybrid": "code-000000000000"},
                                                           "rules_sha256": "0" * 64})
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("code tags changed since the freeze: hybrid", out)
        code, out = self.run_main("--allow-changed")
        self.assertEqual(code, 0, out)
        self.assertIn("NOT the frozen score", out)
        self.assertIn("Scored against the links frozen in relations_recall_documents.json", out)
        (self.dir / "relations_recall_arm_tags.json").unlink()
        self.assertIn("is not recorded", self.run_main()[1])

    def reading(self, **changes):
        rows = {row_id: {"text": "same"} for row_id, *_ in ROWS}
        rows["d004"] = {"text": "changed", "current_text": "Our largest customers were: || Tailspin Toys 12 %"}
        record = {"index": "source_index_v9", "recorded": "2030-03-01", "rows_labelled_when_read": 0, "rules_sha256": "0" * 64,
                  "rows": rows, "pipeline_links": {**LINKS, SLOT: [*LINKS[SLOT], link("Proseware", "supplier", "n5")]}, **changes}
        self.write_json("relations_recall_reading_source_index_v9.json", record)
        return "--reading", str(self.dir / "relations_recall_reading_source_index_v9.json")

    def test_another_parsers_reading_is_scored_from_its_own_freeze_and_named(self):
        # Neither the links file nor a code tag is consulted: both differ from the sheet's freeze here.
        self.write_links({SLOT: []})
        self.write_json("relations_recall_arm_tags.json", {"tags": {**arm_tags.current(), "hybrid": "code-000000000000"},
                                                           "rules_sha256": "0" * 64})
        self.write_json("predictions_rules_recall_source_index_v9.json", {"predictions": {}})
        code, out = self.run_main(*self.reading())
        self.assertEqual(code, 0, out)
        self.assertIn("NOT the score of the pipeline the sheet was drawn with: the links source_index_v9 draws", out)
        self.assertIn("on 2030-03-01 with 0 row(s) labelled, under the rules of the draw", out)
        self.assertIn("customers and suppliers  3/6", out)
        self.assertIn("customer table", out)             # the table row, classed as that parser reads it
        self.assertNotIn("other table, not read", out)
        self.assertNotIn("no row predictions saved", out)

    def test_a_reading_of_rows_alone_or_of_another_sheet_is_refused(self):
        reading = self.reading()
        record = json.loads(Path(reading[1]).read_text())
        for broken, why in (({k: v for k, v in record.items() if k != "pipeline_links"}, "holds no links"),
                            ({**record, "rows": {"d001": {"text": "same"}}}, "not a reading of this sheet"),
                            ({**record, "pipeline_links": {PARTIAL: []}}, "not a reading of this sheet")):
            Path(reading[1]).write_text(json.dumps(broken))
            code, out = self.run_main(*reading)
            self.assertEqual(code, 1)
            self.assertIn(why, out)

    def test_an_unlabelled_sheet_reports_that_nothing_is_labelled(self):
        rows = score_recall.read_sheet(self.sheet)
        with self.sheet.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, COLUMNS)
            writer.writeheader()
            writer.writerows({**row, "relationships": ""} for row in rows)
        code, out = self.run_main()
        self.assertEqual((code, out), (1, f"None of the {len(ROWS)} rows is labelled yet.\n"))

    def test_an_unreadable_label_stops_the_score(self):
        text = self.sheet.read_text(encoding="utf-8").replace("Proseware | supplier | current", "Proseware | vendor | current")
        self.sheet.write_text(text, encoding="utf-8")
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("d005: role 'vendor'", out)


if __name__ == "__main__":
    unittest.main()
