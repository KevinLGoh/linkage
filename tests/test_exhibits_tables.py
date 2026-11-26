"""A subsidiary list continued in later tables that give no header row of their own takes the column labels of the table it
continues, on the exhibit path only. Nothing is fetched: every SEC response comes from the pages below."""

import unittest
from unittest import mock

from linkgraph import filing
from linkgraph.documents import loader
from tests.test_exhibits import ENTITY, FakeSec

CIK, ACCESSION = "0000000001", "0000000001-25-000009"
BASE = "https://www.sec.gov/Archives/edgar/data/1/000000000125000009"
FILING = {"cik": CIK, "accession": ACCESSION, "form": "10-K", "primary_document": "acme-10k.htm",
          "filing_date": "2026-02-20", "report_date": "2025-12-31"}

INDEX = b"""<table class="tableFile"><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th></tr>
<tr><td>1</td><td>10-K</td><td>acme-10k.htm</td><td>10-K</td></tr><tr><td>2</td><td>SUBSIDIARIES</td><td>ex21.htm</td><td>EX-21</td></tr></table>"""

PRIMARY = b"""<html><body><p><b>Item 1. Business</b></p><p>Acme Corp makes anvils and sells them through its subsidiaries worldwide.</p>
<p>(In millions)</p><table><tr><td></td><td>2025</td><td>2024</td></tr><tr><td>Revenue</td><td>1,200</td><td>1,100</td></tr></table></body></html>"""


def rows(names, places):
    return "".join(f"<tr><td>{name}</td><td>{place}</td></tr>" for name, place in zip(names, places))


EUROPE = rows(["Acme Anvils Ltd.", "Acme Nordic AB", "Acme Iberia S.L."], ["England", "Sweden", "Spain"])
ASIA = rows(["Acme Japan K.K.", "Acme Korea Co., Ltd.", "Acme India Private Limited"], ["Japan", "Korea", "India"])
AMERICAS = rows(["Acme Canada Inc.", "Acme Brasil Ltda.", "Acme Chile SpA"], ["Ontario", "Brazil", "Chile"])
HEADER = "<tr><td>Name</td><td>Jurisdiction</td></tr>"


def exhibit(*tables, between=""):
    return f"<html><body><p><b>EXHIBIT 21</b></p><p>Subsidiaries of Acme Corp</p>{between.join(tables)}</body></html>".encode()


class Case(unittest.TestCase):
    def setUp(self):
        loader.clear_cache()
        self.addCleanup(loader.clear_cache)
        self.serve(exhibit(f"<table>{HEADER}{EUROPE}</table>", f"<table>{ASIA}</table>", f"<table>{AMERICAS}</table>"))
        for target, value in (("linkgraph.filing.resolve_entity", mock.Mock(return_value=ENTITY)),
                              ("linkgraph.filing._filing", mock.Mock(return_value=dict(FILING)))):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def serve(self, ex21):
        loader.clear_cache()
        patcher = mock.patch("linkgraph.sources.sec.transport.http_get", FakeSec({
            f"{BASE}/{ACCESSION}-index.htm": INDEX, f"{BASE}/acme-10k.htm": PRIMARY, f"{BASE}/ex21.htm": ex21}))
        patcher.start()
        self.addCleanup(patcher.stop)

    def tables(self):
        [listed] = filing.exhibits(ACCESSION, "ACME", None, types=("EX-21",))["exhibits"]
        return [filing.read_table(accession=ACCESSION, narrative_id=start, ticker="ACME", exhibit="ex21.htm") for start in listed["tables"]]


class ContinuedTableTest(Case):
    def test_continuation_tables_take_the_labels_marked_as_carried(self):
        first, second, third = self.tables()
        self.assertEqual((first["column_labels"], first["column_labels_carried_from"]), (["Name", "Jurisdiction"], None))
        for table in (second, third):
            self.assertEqual((table["column_labels"], table["header_lines"]), (["Name", "Jurisdiction"], []))
            self.assertEqual(table["column_labels_carried_from"], first["narrative_id"])
        self.assertEqual(second["rows"][0], ["Acme Japan K.K.", "Japan"])

    def test_carried_labels_are_not_quotable(self):
        second = self.tables()[1]
        out = filing.verify_citations(accession=ACCESSION, ticker="ACME", exhibit="ex21.htm", citations=[
            {"narrative_id": second["narrative_id"], "quote": "Acme Japan K.K. Japan"},
            {"narrative_id": second["narrative_id"], "quote": "Name Jurisdiction"}])
        self.assertEqual([c["verified"] for c in out["citations"]], [True, False])

    def test_tables_that_do_not_continue_the_list_keep_no_labels(self):
        three = "<tr><td>Acme Japan K.K.</td><td>Japan</td><td>Tokyo</td></tr><tr><td>Acme Korea Co., Ltd.</td><td>Korea</td><td>Seoul</td></tr>"
        owned = "<tr><td>Name</td><td>Owned</td></tr><tr><td>Acme Holdings LLC</td><td>100%</td></tr><tr><td>Acme Europe B.V.</td><td>60%</td></tr>"
        for name, page in (
                ("prose between", exhibit(f"<table>{HEADER}{EUROPE}</table>", f"<table>{ASIA}</table>", between="<p>Joint ventures of Acme Corp:</p>")),
                ("other columns", exhibit(f"<table>{HEADER}{EUROPE}</table>", f"<table>{three}</table>")),
                ("data table before", exhibit(f"<table>{owned}</table>", f"<table>{ASIA}</table>")),
                ("no labels before", exhibit(f"<table>{EUROPE}</table>", f"<table>{ASIA}</table>"))):
            with self.subTest(name):
                self.serve(page)
                last = self.tables()[-1]
                self.assertFalse(any(last["column_labels"]), last["column_labels"])
                self.assertIsNone(last["column_labels_carried_from"])

    def test_a_header_table_under_title_rows_labels_the_tables_after_it(self):
        # As CAT sets its list: a table of title rows and the header row alone, then the entries in tables of their own.
        titles = ("<tr><td colspan='2'>EXHIBIT 21</td></tr><tr><td colspan='2'>List of Subsidiaries (as of December 31, 2025)</td></tr>"
                  "<tr><td colspan='2'>Wholly-Owned Subsidiaries</td></tr><tr><td>Name of Company</td><td>Where Organized</td></tr>")
        self.serve(exhibit(f"<table>{titles}</table>", f"<table>{EUROPE}</table>", f"<table>{ASIA}</table>"))
        first, second, third = self.tables()
        self.assertEqual((first["column_labels"], first["rows"]), (["Name of Company", "Where Organized"], [["Wholly-Owned Subsidiaries", ""]]))
        self.assertEqual(first["header_lines"], ["EXHIBIT 21", "List of Subsidiaries (as of December 31, 2025)", "Name of Company Where Organized"])
        for table in (second, third):
            self.assertEqual((table["column_labels"], table["column_labels_carried_from"]), (["Name of Company", "Where Organized"], first["narrative_id"]))

    def test_tables_of_the_filing_itself_have_no_such_field(self):
        _, _, loaded = filing.load(ACCESSION, "ACME", None)
        table = next(p for p in loaded.result.blocks if p.kind == "table")
        out = filing.read_table(accession=ACCESSION, narrative_id=table.narrative_id, ticker="ACME")
        self.assertNotIn("column_labels_carried_from", out)


if __name__ == "__main__":
    unittest.main()
