"""An 8-K's EX-99 exhibits, such as the EX-99.1 press release most items point to, loaded on request. Nothing is fetched: every
SEC response comes from the pages below."""

import unittest
from unittest import mock

from linkgraph import filing
from linkgraph.core.errors import LinkgraphError
from linkgraph.documents import loader
from tests.test_exhibits import ENTITY, FakeSec

CIK, ACCESSION = "0000000001", "0000000001-26-000007"
BASE = "https://www.sec.gov/Archives/edgar/data/1/000000000126000007"
FILING = {"cik": CIK, "accession": ACCESSION, "form": "8-K", "primary_document": "acme-8k.htm",
          "filing_date": "2026-04-30", "report_date": "2026-04-30"}

INDEX = b"""<html><body>
<table class="tableFile" summary="Document Format Files">
  <tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>
  <tr><td>1</td><td>8-K</td><td><a href="x">acme-8k.htm</a></td><td>8-K</td><td>30 KB</td></tr>
  <tr><td>2</td><td>PRESS RELEASE</td><td>ex99-1.htm</td><td>EX-99.1</td><td>90 KB</td></tr>
  <tr><td>3</td><td>INVESTOR PRESENTATION</td><td>ex99-2.htm</td><td>EX-99.2</td><td>9 KB</td></tr>
  <tr><td>4</td><td>PRESENTATION SLIDES</td><td>ex99-3.pdf</td><td>EX-99.3</td><td>9 MB</td></tr>
  <tr><td>5</td><td>COVER PAGE</td><td>acme-8k_lab.htm</td><td>EX-101.LAB</td><td>9 KB</td></tr>
</table></body></html>"""

PRIMARY = b"""<html><body><p>UNITED STATES SECURITIES AND EXCHANGE COMMISSION</p><p>FORM 8-K</p><p>ACME CORP</p>
<p><b>Item 2.02 Results of Operations and Financial Condition.</b></p>
<p>On April 30, 2026, Acme Corp issued a press release announcing its results for the first quarter. It is furnished as Exhibit 99.1.</p>
<p><b>Item 9.01 Financial Statements and Exhibits.</b></p><p>(d) Exhibits. 99.1 Press release dated April 30, 2026.</p>
<p><b>SIGNATURES</b></p><p>Acme Corp, by Jane Roe, Chief Financial Officer</p></body></html>"""

PRESS_RELEASE = b"""<html><body><table><tr><td><b>Acme Corp News</b></td></tr></table><p><b>Acme Reports First Quarter Results</b></p>
<p>SPRINGFIELD, April 30, 2026 -- Acme Corp today reported revenue of $1.3 billion for the quarter, up 8 percent.</p>
<p>Iron Works Inc. remained the largest supplier of steel for anvils.</p>
<p>ACME CORP CONDENSED CONSOLIDATED STATEMENTS OF OPERATIONS (In millions, except per share amounts)</p>
<table><tr><td></td><td colspan="2">Three Months Ended</td></tr>
<tr><td></td><td>March 31, 2026</td><td>March 31, 2025</td></tr>
<tr><td>Net sales</td><td>1,300</td><td>1,204</td></tr>
<tr><td>Net income</td><td>210</td><td>190</td></tr>
<tr><td>Diluted earnings per share</td><td>1.05</td><td>0.95</td></tr></table>
<table><tr><td>Contact:</td><td>Investor Relations</td></tr><tr><td>Phone:</td><td>Springfield office</td></tr></table>
</body></html>"""

PRESENTATION = b"""<html><body><p><b>First Quarter 2026 Investor Presentation</b></p>
<p>Acme expects to open two plants in 2027.</p></body></html>"""

PAGES = {f"{BASE}/{ACCESSION}-index.htm": INDEX, f"{BASE}/acme-8k.htm": PRIMARY, f"{BASE}/ex99-1.htm": PRESS_RELEASE,
         f"{BASE}/ex99-2.htm": PRESENTATION}


class Case(unittest.TestCase):
    def setUp(self):
        loader.clear_cache()
        self.sec = FakeSec(PAGES)
        for target, value in (("linkgraph.sources.sec.transport.http_get", self.sec), ("linkgraph.filing.resolve_entity", mock.Mock(return_value=ENTITY)),
                              ("linkgraph.filing._filing", mock.Mock(return_value=dict(FILING)))):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(loader.clear_cache)

    def press_release(self):
        return next(e for e in filing.exhibits(ACCESSION, "ACME", None, types=("EX-99",))["exhibits"] if e["name"] == "ex99-1.htm")


class LoadExhibitsTest(Case):
    def test_ex99_exhibits_of_an_8k(self):
        loaded = loader.load_exhibits(FILING, ("EX-99",))
        self.assertEqual([(e.type, e.name) for e in loaded.exhibits], [("EX-99.1", "ex99-1.htm"), ("EX-99.2", "ex99-2.htm")])
        self.assertEqual(loaded.notes, ())
        for exhibit in loaded.exhibits:
            result = exhibit.narrative.result
            self.assertEqual((result.form, result.status), (exhibit.type, "unsupported_form"))
            self.assertEqual({p.section_key for p in result.blocks}, {"exhibit_99"})

    def test_the_8k_load_is_unchanged(self):
        before = loader.load(FILING)
        loader.clear_cache()
        loader.load_exhibits(FILING, ("EX-99",))
        after = loader.load(FILING)
        self.assertEqual((after.result.digest, after.notes), (before.result.digest, before.notes))
        self.assertEqual([d.source.name for d in after.documents], ["acme-8k.htm"])
        self.assertIn("item_2_02", [s.key for s in after.result.sections])


class FilingExhibitsTest(Case):
    def test_listing(self):
        out = filing.exhibits(ACCESSION, "ACME", None, types=("EX-99",))
        self.assertEqual([(e["type"], e["name"], e["status"]) for e in out["exhibits"]],
                         [("EX-99.1", "ex99-1.htm", "unsupported_form"), ("EX-99.2", "ex99-2.htm", "unsupported_form")])
        self.assertEqual(out["filing"]["form"], "8-K")
        self.assertNotIn(f"{BASE}/acme-8k.htm", self.sec.asked)
        release = self.press_release()
        self.assertEqual(len(release["tables"]), 2)
        box = next(p for p in release["passages"] if p["text"] == "Acme Corp News")
        self.assertNotIn(box["narrative_id"], release["tables"])
        with self.assertRaises(LinkgraphError) as caught:
            filing.read_table(accession=ACCESSION, narrative_id=box["narrative_id"], ticker="ACME", exhibit="ex99-1.htm")
        self.assertIn("not inside a table with rows", str(caught.exception))

    def test_read_table_on_the_press_release_statement(self):
        statement = self.press_release()["tables"][0]
        out = filing.read_table(accession=ACCESSION, narrative_id=statement, ticker="ACME", exhibit="ex99-1.htm")
        self.assertEqual(out["section"], "exhibit_99")
        self.assertEqual(out["rows"], [["Net sales", "1,300", "1,204"], ["Net income", "210", "190"], ["Diluted earnings per share", "1.05", "0.95"]])
        self.assertEqual(len(out["column_labels"]), 3)
        self.assertIn("March 31, 2026", out["column_labels"][1])
        self.assertEqual(out["scales"][0]["multiplier"], 1_000_000)

    def test_read_table_on_a_layout_table_without_a_header_row(self):
        contact = self.press_release()["tables"][1]
        out = filing.read_table(accession=ACCESSION, narrative_id=contact, ticker="ACME", exhibit="ex99-1.htm")
        self.assertEqual((out["column_labels"], out["header_lines"]), (["", ""], []))
        self.assertEqual(out["rows"], [["Contact:", "Investor Relations"], ["Phone:", "Springfield office"]])

    def test_verify_citations_in_the_press_release(self):
        release = self.press_release()
        prose = next(p for p in release["passages"] if "revenue of $1.3 billion" in p["text"])
        statement = release["tables"][0]
        out = filing.verify_citations(accession=ACCESSION, ticker="ACME", exhibit="ex99-1.htm", citations=[
            {"narrative_id": prose["narrative_id"], "quote": "revenue of $1.3 billion for the quarter"},
            {"narrative_id": statement, "quote": "Net income 210 190"},
            {"narrative_id": statement, "quote": "Net income 999"}])
        self.assertEqual([c["verified"] for c in out["citations"]], [True, True, False])
        self.assertEqual(out["sources"][0]["name"], "ex99-1.htm")

    def test_an_exhibit_is_named_whatever_its_type(self):
        with self.assertRaises(LinkgraphError):
            loader.load_exhibit(FILING, "ex99-2.htm")
        presentation = loader.load_exhibit(FILING, "ex99-2.htm", None)
        passage = presentation.narrative.result.blocks[1]
        out = filing.verify_citations(accession=ACCESSION, ticker="ACME", exhibit="ex99-2.htm", citations=[
            {"narrative_id": passage.narrative_id, "quote": "two plants in 2027"}])
        self.assertTrue(out["all_verified"])
        for name in ("ex99-3.pdf", "acme-8k.htm", "missing.htm"):
            with self.subTest(name=name), self.assertRaises(LinkgraphError):
                filing.verify_citations(accession=ACCESSION, ticker="ACME", exhibit=name, citations=[{"narrative_id": passage.narrative_id, "quote": "x"}])

    def test_filing_citations_without_an_exhibit(self):
        _, _, loaded = filing.load(ACCESSION, "ACME", None)
        paragraph = next(p for p in loaded.result.blocks if p.section_key == "item_2_02" and p.kind == "paragraph")
        out = filing.verify_citations(accession=ACCESSION, ticker="ACME", citations=[{"narrative_id": paragraph.narrative_id, "quote": "furnished as Exhibit 99.1"}])
        self.assertTrue(out["all_verified"])
        self.assertEqual(out["digest"], loaded.result.digest)


if __name__ == "__main__":
    unittest.main()
