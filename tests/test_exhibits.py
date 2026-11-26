"""Exhibits 21 and 10, loaded on request from a filing's own index, and the filing load they must leave unchanged. Nothing is fetched:
every SEC response comes from the pages below."""

import unittest
from unittest import mock

from linkgraph.core.errors import LinkgraphError
from linkgraph.core.refs import Document, FilingId
from linkgraph.documents import loader
from linkgraph.documents.blocks import extract
from linkgraph.documents.passages import extract_narrative

CIK, ACCESSION = "0000000001", "0000000001-25-000001"
BASE = "https://www.sec.gov/Archives/edgar/data/1/000000000125000001"
FILING = {"cik": CIK, "accession": ACCESSION, "form": "10-K", "primary_document": "acme-20251231.htm",
          "filing_date": "2026-02-20", "report_date": "2025-12-31"}
ENTITY = {"cik": CIK, "ticker": "ACME", "company_name": "Acme Corp"}

INDEX = b"""<html><body>
<table class="tableFile" summary="Document Format Files">
  <tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>
  <tr><td>1</td><td>10-K</td><td><a href="x">acme-20251231.htm</a> iXBRL</td><td>10-K</td><td>1 MB</td></tr>
  <tr><td>2</td><td>CONTRACT</td><td>ex10-1.htm</td><td>EX-10.1</td><td>9 KB</td></tr>
  <tr><td>3</td><td>CONTRACT</td><td>ex10-2.htm</td><td>EX-10.2</td><td>9 KB</td></tr>
  <tr><td>4</td><td>CONTRACT</td><td>ex10-3.pdf</td><td>EX-10.3</td><td>9 KB</td></tr>
  <tr><td>5</td><td>CONTRACT</td><td>ex10-4.htm</td><td>EX-10.4</td><td>1 KB</td></tr>
  <tr><td>6</td><td>ANNUAL REPORT</td><td>ex13.htm</td><td>EX-13</td><td>2 MB</td></tr>
  <tr><td>7</td><td>SUBSIDIARIES</td><td>ex21.htm</td><td>EX-21</td><td>9 KB</td></tr>
  <tr><td>8</td><td>MORE SUBSIDIARIES</td><td>ex21-1.htm</td><td>ex-21.1</td><td>9 KB</td></tr>
  <tr><td>9</td><td>Nested</td><td><table><tr><td>inner</td></tr></table>ex99.htm</td><td>EX-99</td><td>1 KB</td></tr>
  <tr><td>10</td><td>XBRL SCHEMA</td><td>acme-20251231_def.htm</td><td>EX-101.SCH</td><td>1 KB</td></tr>
  <tr><td>11</td><td>SUBSIDIARIES AGAIN</td><td>ex21.htm</td><td>EX-21</td><td>9 KB</td></tr>
</table>
<table><tr><th>Document</th><th>Type</th></tr><tr><td>outside.htm</td><td>EX-21</td></tr></table>
</body></html>"""

PRIMARY = b"""<html><body><p>ACME CORP ANNUAL REPORT ON FORM 10-K</p><p><b>Item 1. Business</b></p>
<p>Acme Corp makes anvils and sells them to customers in North America, Europe and Japan through its subsidiaries.</p>
<p><b>Item 7. Management's Discussion and Analysis</b></p><p>Revenue grew because anvil prices rose during the year.</p></body></html>"""

EX13 = b"""<html><body><p><b>Letter to Shareholders</b></p><p>Acme had a good year, and we thank our customers for it.</p></body></html>"""

EX21 = b"""<html><body><p style="text-align:center"><b>EXHIBIT 21</b></p><p>Subsidiaries of Acme Corp</p>
<table><tr><td><b>Name</b></td><td><b>Jurisdiction</b></td><td><b>Ownership</b></td></tr>
<tr><td>Acme Holdings LLC</td><td>Delaware</td><td>100%</td></tr>
<tr><td>Acme Europe B.V.</td><td>Netherlands</td><td>100%</td></tr>
<tr><td>Acme Japan K.K.</td><td>Japan</td><td>60%</td></tr></table></body></html>"""

# Two columns with no figures: the block rules read this as a layout table, so its rows are text passages.
EX21_1 = b"""<html><body><p><b>EXHIBIT 21.1</b></p>
<table><tr><td>Acme Anvils Ltd.</td><td>England</td></tr><tr><td>Acme Canada Inc.</td><td>Ontario</td></tr>
<tr><td>Acme Brasil Ltda.</td><td>Brazil</td></tr></table></body></html>"""

EX10_1 = b"""<html><body><p><b>EMPLOYMENT AGREEMENT</b></p>
<p>This Employment Agreement is made between Acme Corp and Jane Roe, effective January 1, 2025.</p>
<p><b>1. Duties.</b> The Executive shall serve as Chief Financial Officer.</p>
<p><b>2. Salary.</b> The Company shall pay a base salary of $500,000 per year.</p></body></html>"""

EX10_2 = b"""<html><body><p><b>SUPPLY AGREEMENT</b></p>
<p>Iron Works Inc. shall supply Acme Corp with steel for anvils until December 31, 2027.</p></body></html>"""

PAGES = {f"{BASE}/{ACCESSION}-index.htm": INDEX, f"{BASE}/acme-20251231.htm": PRIMARY, f"{BASE}/ex13.htm": EX13,
         f"{BASE}/ex21.htm": EX21, f"{BASE}/ex21-1.htm": EX21_1, f"{BASE}/ex10-1.htm": EX10_1, f"{BASE}/ex10-2.htm": EX10_2,
         f"{BASE}/ex10-4.htm": b"Plain text only, with no markup at all.", f"{BASE}/ex99.htm": EX13}


class FakeSec:
    """Serves PAGES and records each URL asked for; anything else fails as SEC's 404 would."""

    def __init__(self, pages=PAGES):
        self.pages = pages
        self.asked: list[str] = []

    def __call__(self, url, **_):
        self.asked.append(url)
        if url not in self.pages:
            raise LinkgraphError(f"HTTP 404 for {url}")
        return self.pages[url]


def direct_narrative(pairs, form):
    identity = FilingId(CIK, ACCESSION)
    documents = [extract(Document.of(f"{BASE}/{name}", name, raw, identity), role=role) for name, raw, role in pairs]
    return extract_narrative(documents, form=form)


class Case(unittest.TestCase):
    def setUp(self):
        loader.clear_cache()
        self.sec = FakeSec()
        patcher = mock.patch("linkgraph.sources.sec.transport.http_get", self.sec)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(loader.clear_cache)


class FilingLoadTest(Case):
    def test_exhibit_13_names_ignore_other_exhibits(self):
        self.assertEqual(loader.exhibit_13_names(INDEX), ["ex13.htm"])

    def test_load_reads_the_primary_document_and_ex13_only(self):
        loaded = loader.load(FILING)
        self.assertEqual([d.source.name for d in loaded.documents], ["acme-20251231.htm", "ex13.htm"])
        self.assertEqual(self.sec.asked, [f"{BASE}/acme-20251231.htm", f"{BASE}/{ACCESSION}-index.htm", f"{BASE}/ex13.htm"])
        expected = direct_narrative([("acme-20251231.htm", PRIMARY, "primary_html"), ("ex13.htm", EX13, "exhibit")], "10-K")
        self.assertEqual(loaded.result.digest, expected.digest)
        self.assertEqual(set(loaded.by_id), {p.narrative_id for p in expected.blocks})


class ExhibitNamesTest(unittest.TestCase):
    def test_types_take_their_numbered_parts_in_page_order(self):
        self.assertEqual(loader.exhibit_names(INDEX, ("EX-21", "EX-10")), [
            ("EX-10.1", "ex10-1.htm"), ("EX-10.2", "ex10-2.htm"), ("EX-10.4", "ex10-4.htm"),
            ("EX-21", "ex21.htm"), ("ex-21.1", "ex21-1.htm"), ("EX-21", "ex21.htm")])

    def test_a_row_holding_a_nested_table_is_skipped_and_later_rows_still_read(self):
        # The index reader keeps only the inner table's row there, as it does for the corpus fetcher.
        self.assertEqual(loader.exhibit_names(INDEX, ("EX-99",)), [])
        self.assertEqual(loader.exhibit_names(INDEX, ("EX-21",))[-1], ("EX-21", "ex21.htm"))

    def test_no_document_table(self):
        self.assertEqual(loader.exhibit_names(b"<html><p>nothing</p></html>", ("EX-21",)), [])


class LoadExhibitsTest(Case):
    def test_default_types(self):
        loaded = loader.load_exhibits(FILING)
        self.assertEqual([(e.type, e.name) for e in loaded.exhibits],
                         [("EX-10.1", "ex10-1.htm"), ("EX-10.2", "ex10-2.htm"), ("EX-21", "ex21.htm"), ("ex-21.1", "ex21-1.htm")])
        self.assertEqual(len(loaded.notes), 1)
        self.assertIn("exhibit ex10-4.htm could not be read", loaded.notes[0])
        for exhibit in loaded.exhibits:
            result = exhibit.narrative.result
            self.assertEqual((result.status, result.form), ("unsupported_form", exhibit.type))
            self.assertEqual([(d.source.name, d.source.role) for d in exhibit.narrative.documents], [(exhibit.name, "exhibit")])
            self.assertTrue(result.blocks)
            self.assertEqual(set(exhibit.narrative.by_id), {p.narrative_id for p in result.blocks})

    def test_passages_are_those_of_the_exhibit_read_alone(self):
        ex21 = next(e for e in loader.load_exhibits(FILING, ("EX-21",)).exhibits if e.name == "ex21.htm")
        expected = direct_narrative([("ex21.htm", EX21, "exhibit")], "EX-21")
        self.assertEqual(ex21.narrative.result.digest, expected.digest)
        self.assertEqual([p.kind for p in ex21.narrative.result.blocks], ["heading", "heading", "table"])

    def test_limit_applies_to_each_type(self):
        loaded = loader.load_exhibits(FILING, ("EX-10", "EX-21"), limit=1)
        self.assertEqual([e.name for e in loaded.exhibits], ["ex10-1.htm", "ex21.htm"])
        self.assertEqual(loaded.notes, ("2 more EX-10 exhibits are listed but were not loaded, because the limit is 1 per type",
                                        "1 more EX-21 exhibits are listed but were not loaded, because the limit is 1 per type"))
        self.assertNotIn(f"{BASE}/ex10-2.htm", self.sec.asked)

    def test_one_type(self):
        self.assertEqual([e.name for e in loader.load_exhibits(FILING, ["ex-21"]).exhibits], ["ex21.htm", "ex21-1.htm"])

    def test_bad_arguments(self):
        for types in ("EX-21", (), ("21",), ("EX-21", 10), ("EX-10.1",)):
            with self.subTest(types=types), self.assertRaises(LinkgraphError):
                loader.load_exhibits(FILING, types)
        for limit in (0, -1, 1.5, True):
            with self.subTest(limit=limit), self.assertRaises(LinkgraphError):
                loader.load_exhibits(FILING, limit=limit)

    def test_unreadable_index(self):
        self.sec.pages = {k: v for k, v in PAGES.items() if not k.endswith("-index.htm")}
        loaded = loader.load_exhibits(FILING)
        self.assertEqual(loaded.exhibits, ())
        self.assertIn("the filing index could not be read", loaded.notes[0])

    def test_exhibits_are_cached_by_document(self):
        first = loader.load_exhibits(FILING, ("EX-21",))
        self.sec.asked.clear()
        again = loader.load_exhibits(FILING)
        self.assertIs(again.exhibits[2], first.exhibits[0])
        self.assertNotIn(f"{BASE}/ex21.htm", self.sec.asked)
        self.assertIs(loader.load_exhibit(FILING, "ex21-1.htm"), first.exhibits[1])

    def test_load_exhibit_by_name(self):
        self.assertEqual(loader.load_exhibit(FILING, "ex10-2.htm").type, "EX-10.2")
        for name in ("ex13.htm", "ex10-3.pdf", "nothing.htm", "outside.htm"):
            with self.subTest(name=name), self.assertRaises(LinkgraphError):
                loader.load_exhibit(FILING, name)
        with self.assertRaises(LinkgraphError):
            loader.load_exhibit(FILING, "ex10-4.htm")

    def test_filing_load_is_unchanged(self):
        before = loader.load(FILING)
        loader.clear_cache()
        loader.load_exhibits(FILING)
        after_exhibits = loader.load(FILING)
        loader.load_exhibits(FILING, limit=None)
        cached = loader.load(FILING)
        for loaded in (after_exhibits, cached):
            self.assertEqual(loaded.result.digest, before.result.digest)
            self.assertEqual(loaded.notes, before.notes)
            self.assertEqual([d.digest for d in loaded.documents], [d.digest for d in before.documents])
        self.assertIs(cached, after_exhibits)


if __name__ == "__main__":
    unittest.main()
