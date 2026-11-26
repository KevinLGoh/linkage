"""An index page whose document table SEC builds with JavaScript lists no documents, so the exhibit path lists them from the
filing's header page instead. Nothing is fetched: every SEC response comes from the pages below."""

import unittest
from unittest import mock

from linkgraph import filing
from linkgraph.documents import loader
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
        self.assertEqual(loader.header_page_names(HEADERS), LISTED)

    def test_raw_tags(self):
        raw = b"<DOCUMENT>\n<TYPE>EX-10.1\n<SEQUENCE>2\n<FILENAME>ex10-1.htm\n</DOCUMENT>\n<DOCUMENT>\n<TYPE>EX-101.SCH\n<FILENAME>acme.xsd\n"
        self.assertEqual(loader.header_page_names(raw), [("EX-10.1", "ex10-1.htm"), ("EX-101.SCH", "acme.xsd")])

    def test_documents_without_a_type_or_a_plain_name_are_left_out(self):
        raw = b"<DOCUMENT>\n<TYPE>EX-99.1\n</DOCUMENT>\n<DOCUMENT>\n<FILENAME>ex99-2.htm\n</DOCUMENT>\n<DOCUMENT>\n<TYPE>EX-99.3\n<FILENAME>../x.htm\n"
        self.assertEqual(loader.header_page_names(raw), [])
        self.assertEqual(loader.header_page_names(b"<html><body>nothing</body></html>"), [])


class Case(unittest.TestCase):
    def setUp(self):
        loader.clear_cache()
        self.sec = FakeSec(dict(PAGES))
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

    def test_filing_exhibits_and_item_links(self):
        out = filing.exhibits(ACCESSION, "ACME", None, types=("EX-99",))
        self.assertIn(loader.HEADERS_NOTE, out["notes"])
        self.assertEqual(out["item_exhibits"], {"item_2_02": ["ex99-1.htm"], "item_9_01": ["ex99-1.htm", "ex99-2.htm"]})
        page = filing.exhibits(ACCESSION, "ACME", None, exhibit="ex99-2.htm")
        self.assertIn(loader.HEADERS_NOTE, page["notes"])
        self.assertEqual(page["exhibits"][0]["cited_by_items"], ["item_9_01"])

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

    def test_load_does_not_read_the_header_page(self):
        loaded = loader.load(FILING)
        self.assertEqual([d.source.name for d in loaded.documents], ["acme-8k.htm"])
        self.assertNotIn(f"{BASE}/{ACCESSION}-index-headers.html", self.sec.asked)
        self.assertEqual(loader.exhibit_13_names(SCRIPTED_INDEX), [])


if __name__ == "__main__":
    unittest.main()
