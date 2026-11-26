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


if __name__ == "__main__":
    unittest.main()
