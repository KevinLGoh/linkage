"""An index page whose document table SEC builds with JavaScript lists no documents, so the exhibit path lists them from the
filing's header page instead, and so does `load` for an EX-13. Nothing is fetched: every SEC response comes from the pages below."""

import unittest
from unittest import mock

from linkgraph import filing
from linkgraph import loading as loader
from linkgraph.sources.sec import documents as listing
from tests import test_exhibits
from tests.hand_hints import in_place_of_edgartools
from tests.test_exhibits import ENTITY, FakeSec
from tests.test_exhibits_8k import ACCESSION, BASE, FILING, PRESENTATION, PRESS_RELEASE, PRIMARY

SCRIPTED_INDEX = b"""<html><head><title>EDGAR Filing Documents</title></head><body>
<noscript><div>This page uses Javascript.</div></noscript>
<div class="formGrouping"><div class="infoHead">Documents</div><div class="info">5</div></div>
<!-- START DOCUMENT DIV --></div>undefined<!-- END DOCUMENT DIV --></body></html>"""

# As SEC shows the SGML header: the tags written as entities, each file name a link.
HEADERS = f"""<html><head><title>{ACCESSION}.hdr.sgml</title></head><body><pre>
&lt;SEC-HEADER&gt;{ACCESSION}.hdr.sgml : 20260430
&lt;ACCEPTANCE-DATETIME&gt;20260430160501
CONFORMED SUBMISSION TYPE:	8-K
&lt;/SEC-HEADER&gt;
&lt;DOCUMENT&gt;
&lt;TYPE&gt;8-K
&lt;SEQUENCE&gt;1
&lt;FILENAME&gt;<a href="/Archives/x/acme-8k.htm">acme-8k.htm</a>
&lt;DESCRIPTION&gt;8-K
&lt;/DOCUMENT&gt;
&lt;DOCUMENT&gt;
&lt;TYPE&gt;EX-99.1
&lt;SEQUENCE&gt;2
&lt;FILENAME&gt;<a href="/Archives/x/ex99-1.htm">ex99-1.htm</a>
&lt;DESCRIPTION&gt;PRESS RELEASE
&lt;/DOCUMENT&gt;
&lt;DOCUMENT&gt;
&lt;TYPE&gt;EX-99.2
&lt;SEQUENCE&gt;3
&lt;FILENAME&gt;ex99-2.htm
&lt;/DOCUMENT&gt;
&lt;DOCUMENT&gt;
&lt;TYPE&gt;EX-99.3
&lt;SEQUENCE&gt;4
&lt;FILENAME&gt;ex99-3.pdf
&lt;/DOCUMENT&gt;
&lt;DOCUMENT&gt;
&lt;TYPE&gt;GRAPHIC
&lt;SEQUENCE&gt;5
&lt;FILENAME&gt;logo.jpg
&lt;/DOCUMENT&gt;
</pre></body></html>""".encode()

PAGES = {f"{BASE}/{ACCESSION}-index.htm": SCRIPTED_INDEX, f"{BASE}/{ACCESSION}-index-headers.html": HEADERS,
         f"{BASE}/acme-8k.htm": PRIMARY, f"{BASE}/ex99-1.htm": PRESS_RELEASE, f"{BASE}/ex99-2.htm": PRESENTATION}
LISTED = [("EX-99.1", "ex99-1.htm"), ("EX-99.2", "ex99-2.htm"), ("EX-99.3", "ex99-3.pdf")]


class HeaderPageNamesTest(unittest.TestCase):
    def test_escaped_tags(self):
        self.assertEqual(listing.header_page_names(HEADERS), LISTED)

    def test_raw_tags(self):
        raw = b"<DOCUMENT>\n<TYPE>EX-10.1\n<SEQUENCE>2\n<FILENAME>ex10-1.htm\n</DOCUMENT>\n<DOCUMENT>\n<TYPE>EX-101.SCH\n<FILENAME>acme.xsd\n"
        self.assertEqual(listing.header_page_names(raw), [("EX-10.1", "ex10-1.htm"), ("EX-101.SCH", "acme.xsd")])

    def test_documents_without_a_type_or_a_plain_name_are_left_out(self):
        raw = b"<DOCUMENT>\n<TYPE>EX-99.1\n</DOCUMENT>\n<DOCUMENT>\n<FILENAME>ex99-2.htm\n</DOCUMENT>\n<DOCUMENT>\n<TYPE>EX-99.3\n<FILENAME>../x.htm\n"
        self.assertEqual(listing.header_page_names(raw), [])
        self.assertEqual(listing.header_page_names(b"<html><body>nothing</body></html>"), [])


class Case(unittest.TestCase):
    def setUp(self):
        loader.clear_cache()
        self.sec = FakeSec(dict(PAGES))
        hints = in_place_of_edgartools()
        hints.start()
        self.addCleanup(hints.stop)
        for target, value in (("linkgraph.sources.sec.transport.http_get", self.sec), ("linkgraph.filing.resolve_entity", mock.Mock(return_value=ENTITY)),
                              ("linkgraph.filing._filing", mock.Mock(return_value=dict(FILING)))):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(loader.clear_cache)


class ListingFallbackTest(Case):
    def test_exhibits_are_listed_from_the_header_page_with_a_note(self):
        loaded = loader.load_exhibits(FILING, ("EX-99",))
        self.assertEqual([(e.type, e.name) for e in loaded.exhibits], LISTED[:2])
        self.assertEqual(loaded.notes[0], loader.HEADERS_NOTE)
        self.assertIn("ex99-3.pdf is a PDF document", loaded.notes[1])
        again = loader.load_exhibits(FILING, ("EX-99",))         # from the cache, with its note
        self.assertEqual(again.notes, loaded.notes)
        self.assertEqual(self.sec.asked.count(f"{BASE}/{ACCESSION}-index-headers.html"), 1)

    def test_filing_exhibits_carry_the_note(self):
        out = filing.exhibits(ACCESSION, "ACME", None, types=("EX-99",))
        self.assertIn(loader.HEADERS_NOTE, out["notes"])
        page = filing.exhibits(ACCESSION, "ACME", None, exhibit="ex99-2.htm")
        self.assertIn(loader.HEADERS_NOTE, page["notes"])
        self.assertEqual([e["name"] for e in page["exhibits"]], ["ex99-2.htm"])

    def test_an_unreadable_header_page(self):
        del self.sec.pages[f"{BASE}/{ACCESSION}-index-headers.html"]
        loaded = loader.load_exhibits(FILING, ("EX-99",))
        self.assertEqual(loaded.exhibits, ())
        self.assertIn("header page could not be read", loaded.notes[0])
        self.sec.pages[f"{BASE}/{ACCESSION}-index-headers.html"] = HEADERS     # not kept, so the next call tries again
        self.assertEqual(len(loader.load_exhibits(FILING, ("EX-99",)).exhibits), 2)

    def test_an_index_page_with_a_document_table_is_not_replaced(self):
        self.sec.pages[f"{BASE}/{ACCESSION}-index.htm"] = b"""<table class="tableFile"><tr><th>Document</th><th>Type</th></tr>
            <tr><td>acme-8k.htm</td><td>8-K</td></tr></table>"""
        loaded = loader.load_exhibits(FILING, ("EX-99",))
        self.assertEqual((loaded.exhibits, loaded.notes), ((), ()))
        self.assertNotIn(f"{BASE}/{ACCESSION}-index-headers.html", self.sec.asked)

    def test_load_lists_documents_from_the_header_page_with_a_note(self):
        loaded = loader.load(FILING)
        self.assertEqual([d.source.name for d in loaded.documents], ["acme-8k.htm"])      # an 8-K's EX-99s are not read by load
        self.assertEqual(loaded.notes[0], loader.HEADERS_NOTE)
        self.assertIn(f"{BASE}/{ACCESSION}-index-headers.html", self.sec.asked)
        self.assertEqual(listing.exhibit_13_names(SCRIPTED_INDEX), [])


ANNUAL = dict(test_exhibits.FILING)
ANNUAL_BASE, ANNUAL_ACCESSION = test_exhibits.BASE, test_exhibits.ACCESSION
ANNUAL_HEADERS = ("<html><body><pre>&lt;DOCUMENT&gt;\n&lt;TYPE&gt;10-K\n&lt;FILENAME&gt;acme-20251231.htm\n&lt;/DOCUMENT&gt;\n"
                  "&lt;DOCUMENT&gt;\n&lt;TYPE&gt;EX-13\n&lt;FILENAME&gt;<a href='x'>ex13.htm</a>\n&lt;/DOCUMENT&gt;\n"
                  "&lt;DOCUMENT&gt;\n&lt;TYPE&gt;EX-13.1\n&lt;FILENAME&gt;ex13-1.txt\n&lt;/DOCUMENT&gt;\n"
                  "&lt;DOCUMENT&gt;\n&lt;TYPE&gt;EX-21\n&lt;FILENAME&gt;ex21.htm\n&lt;/DOCUMENT&gt;\n</pre></body></html>").encode()


class LoadFallbackTest(unittest.TestCase):
    """`load` on a 10-K whose index page SEC builds with JavaScript: its EX-13 is found on the header page."""

    def setUp(self):
        loader.clear_cache()
        pages = dict(test_exhibits.PAGES)
        pages[f"{ANNUAL_BASE}/{ANNUAL_ACCESSION}-index.htm"] = SCRIPTED_INDEX
        pages[f"{ANNUAL_BASE}/{ANNUAL_ACCESSION}-index-headers.html"] = ANNUAL_HEADERS
        self.sec = FakeSec(pages)
        for patcher in (mock.patch("linkgraph.sources.sec.transport.http_get", self.sec), in_place_of_edgartools()):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(loader.clear_cache)

    def from_table_index(self):
        self.sec.pages[f"{ANNUAL_BASE}/{ANNUAL_ACCESSION}-index.htm"] = test_exhibits.INDEX
        loader.clear_cache()
        return loader.load(ANNUAL)

    def test_the_ex13_is_read_from_the_header_page_listing(self):
        loaded = loader.load(ANNUAL)
        self.assertEqual([d.source.name for d in loaded.documents], ["acme-20251231.htm", "ex13.htm"])    # HTML EX-13 only
        self.assertEqual(loaded.notes[0], loader.HEADERS_NOTE)
        listed = self.from_table_index()
        self.assertEqual((loaded.result, loaded.notes[1:]), (listed.result, listed.notes))      # the same, but for the note

    def test_an_unreadable_header_page_leaves_the_primary_document(self):
        del self.sec.pages[f"{ANNUAL_BASE}/{ANNUAL_ACCESSION}-index-headers.html"]
        loaded = loader.load(ANNUAL)
        self.assertEqual([d.source.name for d in loaded.documents], ["acme-20251231.htm"])
        self.assertIn("header page could not be read, so exhibits were not searched", loaded.notes[0])
        self.assertFalse(any("header page" in note for note in loaded.notes[1:]))

    def test_an_index_page_with_a_document_table_is_read_as_before(self):
        loaded = self.from_table_index()
        self.assertEqual([d.source.name for d in loaded.documents], ["acme-20251231.htm", "ex13.htm"])
        self.assertNotIn(loader.HEADERS_NOTE, loaded.notes)
        self.assertNotIn(f"{ANNUAL_BASE}/{ANNUAL_ACCESSION}-index-headers.html", self.sec.asked)

if __name__ == "__main__":
    unittest.main()
