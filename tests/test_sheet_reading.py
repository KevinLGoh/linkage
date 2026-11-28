"""A drawn sheet's rows as the current parser reads them, on a made-up filing. Every firm here is fictional."""

import contextlib
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linkgraph.annotation import eval_sheets, sheet_reading
from linkgraph.annotation.relations_sheet import COLUMNS, _flat, rules_sha256
from linkgraph.parsing import build_index
from linkgraph.parsing.document import narrative
from linkgraph.parsing.model import INDEX

from . import hints

SLOT = "zz_example_2030"
CUSTOMER = "Sales to Northwind Widgets Inc. accounted for 25% of our net revenue in fiscal 2030, and we expect that to continue."
OTHER = "We lease our headquarters in a building of about fifty thousand square feet, under a lease that runs for ten more years."
TABLE = ("<table><tr><td>Customer</td><td>2030</td><td>2029</td></tr><tr><td>Northwind Widgets Inc.</td><td>25%</td><td>21%</td></tr>"
         "<tr><td>Contoso Foundry Ltd.</td><td>12%</td><td>14%</td></tr></table>")


def enveloped(kind: str, name: str, body: str) -> bytes:
    return f"<DOCUMENT>\n<TYPE>{kind}\n<SEQUENCE>1\n<FILENAME>{name}\n<DESCRIPTION>A DOCUMENT\n<TEXT>\n<html><body>{body}</body></html>\n</TEXT>\n</DOCUMENT>\n".encode()


PRIMARY = enveloped("10-K", "x.htm", f"<p><b>Item 1. Business</b></p><p>{CUSTOMER}</p><p>{OTHER}</p>{TABLE}")
EXHIBIT = enveloped("EX-21", "ex21.htm", "<p>Example Sub One</p><p>Example Sub Two</p>")


class Fixture(unittest.TestCase):
    """A corpus of one filing, and a sheet whose rows are the filing's passages as source_index_v1 cuts them, under made-up
    older ids: "o" before each v1 id."""

    def setUp(self):
        stand_in = mock.patch("linkgraph.pipeline._asked", hints.asked)
        stand_in.start()
        self.addCleanup(stand_in.stop)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for name, raw in (("x.htm", PRIMARY), ("ex21.htm", EXHIBIT)):
            (self.root / name).write_bytes(raw)
        self.entry = {"slot": SLOT, "anchor": "zz_example", "cik": "0000000001", "company": "EXAMPLE CORP", "filing_date": "2030-02-01",
                      "report_date": "2029-12-31", "form": "10-K", "status": "ok",
                      "documents": [{"path": "x.htm", "name": "x.htm", "type": "10-K"}, {"path": "ex21.htm", "name": "ex21.htm", "type": "EX-21"}]}
        (self.root / "semis_all_manifest.json").write_text(json.dumps({"slots": {SLOT: self.entry}}))
        old_index = build_index(PRIMARY, "x.htm", index="source_index_v1")
        self.new = {block.text: block for block in narrative([build_index(PRIMARY, "x.htm")], form="10-K").blocks}
        self.rows = []
        for block in narrative([old_index], form="10-K").blocks:
            if block.kind not in ("heading", "table"):
                self.rows.append(self.row(f"d{len(self.rows) + 1:03d}", "recall", "o" + block.narrative_id, _flat(block.text)))
        self.older = {"content_sha256": old_index.content_sha256,
                      "map": {"o" + block.narrative_id: block.narrative_id for block in narrative([old_index], form="10-K").blocks}}
        self.table_id = next("o" + block.narrative_id for block in narrative([old_index], form="10-K").blocks if block.kind == "table")

    def row(self, row_id, frame, narrative_id, text, relationships=""):
        return {**dict.fromkeys(COLUMNS, ""), "row_id": row_id, "frame": frame, "slot": SLOT, "filing_date": "2030-02-01",
                "issuer": "EXAMPLE CORP", "document": "x.htm", "narrative_id": narrative_id, "text": text, "relationships": relationships}

    def read(self, rows=None, older=None, **options):
        return sheet_reading.slot_reading(self.root, self.entry, rows or self.rows, self.older if older is None else older, **options)["rows"]

    def by_text(self, text):
        return next(row for row in self.rows if row["text"] == text)


class Rows(Fixture):
    def test_a_prose_row_goes_to_the_passage_at_its_place_and_reads_the_same(self):
        found = self.read()[self.by_text(CUSTOMER)["row_id"]]
        self.assertEqual(found, {"narrative_id": self.by_text(CUSTOMER)["narrative_id"], "current_id": self.new[CUSTOMER].narrative_id,
                                 "joined": "by_place", "text": "same"})

    def test_a_row_of_the_envelope_has_no_current_passage(self):
        gone = [found for found in self.read().values() if found["joined"] == "no_current_passage"]
        self.assertEqual({(found["current_id"], found["text"]) for found in gone}, {(None, "no_current_text")})
        self.assertEqual(len(gone), len(self.rows) - 2)

    def test_a_row_read_otherwise_is_listed_with_its_current_text(self):
        row = {**self.by_text(OTHER), "text": OTHER + " And a sentence the current parser does not read here."}
        self.assertEqual(self.read([row])[row["row_id"]], {"narrative_id": row["narrative_id"], "current_id": self.new[OTHER].narrative_id,
                                                           "joined": "by_place", "text": "changed", "current_text": OTHER})

    def test_an_id_the_older_map_lacks_or_a_map_of_other_bytes_joins_nothing(self):
        stranger = self.row("d900", "recall", "not-an-id", CUSTOMER)
        self.assertEqual(self.read([stranger])["d900"], {"narrative_id": "not-an-id", "current_id": None, "joined": "no_older_id", "text": "no_current_text"})
        other_bytes = {**self.older, "content_sha256": "0" * 64}
        self.assertEqual({found["joined"] for found in self.read(older=other_bytes).values()}, {"no_older_id"})

    def test_an_exhibit_row_is_read_again_without_the_envelopes_lines(self):
        row = self.row("d901", "ex21", "", "EX-21 / 1 / ex21.htm / Example Sub One / Example Sub Two")
        self.assertEqual(self.read([row])["d901"], {"joined": "exhibit", "text": "changed", "current_text": "Example Sub One / Example Sub Two"})

    def test_a_table_row_is_built_again_as_the_sheet_drawer_builds_it(self):
        now = next(r["text"] for r in eval_sheets.recall_rows(self.root, self.entry)[0] if r["frame"] == "tables")
        same, changed = self.row("d902", "tables", self.table_id, now), self.row("d903", "tables", self.table_id, now + " || A row since gone")
        found = self.read([same, changed])
        self.assertEqual((found["d902"]["text"], found["d903"]["text"], found["d903"]["current_text"]), ("same", "changed", now))
        self.assertEqual(self.read([same], with_tables=False)["d902"]["text"], "not_read")


class Predictions(Fixture):
    def test_the_rules_read_each_row_as_it_is_read_now(self):
        named, plain = self.by_text(CUSTOMER), self.by_text(OTHER)
        moved = {**plain, "text": "A text the old parser gave this row."}
        gone = self.row("d900", "recall", "not-an-id", CUSTOMER)
        exhibit = self.row("d901", "ex21", "", "Example Sub One")
        rows = [named, moved, gone, exhibit]
        reading = self.read(rows)
        reading[moved["row_id"]]["current_text"] = CUSTOMER      # as if the current parser read the customer's sentence there
        saved = sheet_reading.predictions(rows, reading)
        self.assertEqual(set(saved), {named["row_id"], moved["row_id"], "d900"})
        self.assertEqual([c["counterparty"] for c in saved[named["row_id"]]], ["Northwind Widgets Inc"])
        self.assertEqual((saved[moved["row_id"]], saved["d900"]), (saved[named["row_id"]], []))

    def test_the_summary_counts_by_frame_and_names_rows_predicted_otherwise_than_frozen(self):
        reading = self.read()
        now = sheet_reading.predictions(self.rows, reading)
        row_id = self.by_text(CUSTOMER)["row_id"]
        counts = sheet_reading.summary(self.rows, reading, now, {**now, row_id: []})
        self.assertEqual(counts["by_frame"], {"recall": {"no_current_text": len(self.rows) - 2, "same": 2}})
        self.assertEqual(counts["predictions"]["rows_predicted_otherwise_than_frozen"], [row_id])
        self.assertEqual(counts["predictions"]["of_them_with_the_same_text"], [row_id])


class Links(Fixture):
    def test_each_link_is_placed_on_the_sheet_row_of_its_passage(self):
        on_row, off_sheet = self.new[CUSTOMER].narrative_id, "f" * 16
        drawn = {"links": [{"counterparty": "Northwind Widgets Inc.", "role": "customer", "narrative_id": on_row, "source": "text"},
                           {"counterparty": "Contoso Foundry Ltd.", "role": "customer", "narrative_id": off_sheet, "source": "table"},
                           {"counterparty": "Example Sub One", "role": "subsidiary", "narrative_id": "", "source": "ex21"}]}
        with mock.patch("linkgraph.annotation.corpus_links.filing_links", return_value=drawn):
            links = sheet_reading.slot_reading(self.root, self.entry, self.rows, self.older, with_links=True)["links"]
        self.assertEqual([(link["narrative_id"], link["current_narrative_id"]) for link in links],
                         [(self.by_text(CUSTOMER)["narrative_id"], on_row), ("", off_sheet), ("", "")])
        frozen = {SLOT: [{**drawn["links"][0], "narrative_id": "o1"}, {"counterparty": "Tailspin Toys", "role": "customer", "source": "table"}]}
        counts = sheet_reading.links_summary({SLOT: links}, frozen)
        self.assertEqual(counts["by_source"], {"ex21": {"now_only": 1}, "table": {"frozen_only": 1, "now_only": 1}, "text": {"same": 1}})
        self.assertEqual((counts["links_of_a_passage"], counts["of_them_on_a_sheet_row"]), (2, 1))


class Main(Fixture):
    def setUp(self):
        super().setUp()
        self.labels = self.root / "labels"
        self.labels.mkdir()
        self.sheet = self.labels / "relations_eval.csv"
        self.write_sheet(self.rows)
        self.map = self.root / "older.json"
        self.map.write_text(json.dumps({"slots": {SLOT: self.older}}))

    def write_sheet(self, rows):
        with self.sheet.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(rows)

    def run_main(self, *arguments):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = sheet_reading.main([str(self.sheet), "--root", str(self.root), "--jobs", "1", *arguments])
            except SystemExit as stopped:
                code = stopped.code
        return code, out.getvalue()

    def test_the_reading_and_the_predictions_are_written_once_and_the_sheet_is_left_as_it_was(self):
        before = self.sheet.read_bytes()
        code, out = self.run_main("--older-map", str(self.map), "--counts-only")
        self.assertEqual((code, sorted(p.name for p in self.labels.iterdir())), (0, ["relations_eval.csv"]), out)
        code, out = self.run_main("--older-map", str(self.map))
        self.assertEqual(code, 0, out)
        reading_path, predictions_path = sheet_reading.reading_paths(self.sheet)
        record, saved = json.loads(reading_path.read_text()), json.loads(predictions_path.read_text())
        self.assertEqual((record["index"], record["rules_sha256"], record["rows_labelled_when_read"]), (INDEX, rules_sha256(), 0))
        self.assertEqual(record["summary"]["text"], {"no_current_text": len(self.rows) - 2, "same": 2})
        self.assertEqual(list(record["rows"]), [row["row_id"] for row in self.rows])
        self.assertEqual((saved["rules_sha256"], len(saved["predictions"][self.by_text(CUSTOMER)["row_id"]])), (rules_sha256(), 1))
        self.assertNotIn("pipeline_links", record)
        self.assertEqual(self.sheet.read_bytes(), before)
        code, out = self.run_main("--older-map", str(self.map))
        self.assertIn("exist", str(code))       # refused, with the reason as the exit message

    def test_a_reading_that_leaves_rows_unread_is_never_written(self):
        for option in (("--sample", "1"), ("--no-tables",)):
            code, _ = self.run_main("--older-map", str(self.map), *option)
            self.assertEqual((code, sorted(p.name for p in self.labels.iterdir())), (2, ["relations_eval.csv"]))

    def test_the_saved_predictions_are_scored_on_every_row_and_on_the_rows_read_the_same(self):
        self.assertEqual(self.run_main("--older-map", str(self.map))[0], 0)
        code, out = self.run_main("--score")
        self.assertEqual(code, 1)
        self.assertIn("None of the", out)
        labelled = [{**row, "relationships": "none"} for row in self.rows]
        named = next(row for row in labelled if row["text"] == CUSTOMER)
        named["relationships"] = "Northwind Widgets Inc. | customer | current | 25% revenue | Northwind Widgets Inc. accounted for 25%"
        self.write_sheet(labelled)
        code, out = self.run_main("--score")
        self.assertEqual(code, 0, out)
        self.assertIn(f"{INDEX}, every row ({len(self.rows)})", out)
        self.assertIn(f"{INDEX}, rows read the same (2)", out)
        self.assertEqual(out.count("precision 1.0/1.0 (100%)"), 2, out)


if __name__ == "__main__":
    unittest.main()
