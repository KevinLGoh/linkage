"""An 8-K's exhibits that the index page's types cannot tell apart, as two bare EX-99s, or that it numbers otherwise than the 8-K
does, are linked by the number each prints at its top. Nothing is fetched: every SEC response comes from the pages below."""

import unittest
from unittest import mock

from linkgraph import filing
from linkgraph.core.refs import Document, FilingId
from linkgraph.documents import loader
from tests.test_exhibits import ENTITY, FakeSec
from tests.test_exhibits_8k import ACCESSION, BASE, CIK, FILING
from tests.test_exhibits_links import SIGNED, result

OLD_ITEMS = ("<p><b>Item 5. Other Events.</b></p><p>Attached as Exhibit 99.1 and Exhibit 99.2 are Acme's press release and its "
             "statement of clarification.</p><p><b>Item 7. Financial Statements and Exhibits.</b></p><p>(c) Exhibits.</p>"
             "<p>99.1 Press release dated November 4, 1999.</p><p>99.2 Statement of clarification dated November 4, 1999.</p>" + SIGNED)
BARE = [("EX-99", "d2.htm"), ("EX-99", "d3.htm")]


def printing(numbers):
    asked = []

    def own_number(name):
        asked.append(name)
        return numbers.get(name)
    return own_number, asked


class ItemLinksTest(unittest.TestCase):
    def test_two_bare_ex99s_are_told_apart_by_their_own_numbers(self):
        own_number, asked = printing({"d2.htm": (99, "1"), "d3.htm": (99, "2")})
        found = loader.item_links(result(OLD_ITEMS), BARE, None, own_number)
        self.assertEqual(found.items, {"item_5": ("d2.htm", "d3.htm"), "item_7": ("d2.htm", "d3.htm")})
        self.assertEqual(set(found.bases["item_5"].values()) | set(found.bases["item_7"].values()), {loader.BASIS_EXHIBIT_HEADING})
        self.assertEqual(found.notes, ())       # EX-99 does not say otherwise than 99.1
        self.assertEqual(sorted(set(asked)), ["d2.htm", "d3.htm"])
        self.assertEqual(len(asked), 2)         # each exhibit is asked once

    def test_without_own_numbers_nothing_is_linked(self):
        for numbers in ({}, {"d2.htm": (99, "1"), "d3.htm": (99, "1")}, {"d2.htm": (99, None), "d3.htm": (99, None)}):
            with self.subTest(numbers=numbers):
                found = loader.item_links(result(OLD_ITEMS), BARE, None, printing(numbers)[0])
                self.assertEqual(found.items, {"item_5": (), "item_7": ()})
        self.assertEqual(loader.item_links(result(OLD_ITEMS), BARE).items, {"item_5": (), "item_7": ()})

    def test_an_exhibit_the_index_numbers_otherwise(self):
        body = ("<p><b>Item 12. Results of Operations and Financial Condition.</b></p><p>Attached as Exhibit 99.2 is the Company's "
                "press release of February 9, 2004.</p>" + SIGNED)
        listing = [("EX-99.1", "dex991.htm")]
        found = loader.item_links(result(body, "8-K/A"), listing, None, printing({"dex991.htm": (99, "2")})[0])
        self.assertEqual(found.bases, {"item_12": {"dex991.htm": loader.BASIS_EXHIBIT_HEADING}})
        self.assertEqual(found.notes, ("dex991.htm prints its own number, Exhibit 99.2, where the index page lists it as EX-99.1; it is "
                                       "matched by the number it prints",))
        same = loader.item_links(result(body, "8-K/A"), listing, None, printing({"dex991.htm": (99, "1")})[0])
        self.assertEqual(same.items, {"item_12": ()})

    def test_numbers_the_index_places_are_not_asked_about(self):
        own_number, asked = printing({"ex99-1.htm": (99, "2")})
        body = "<p><b>Item 8.01 Other Events.</b></p><p>Acme's release is furnished as Exhibit 99.1.</p>" + SIGNED
        found = loader.item_links(result(body), [("EX-99.1", "ex99-1.htm"), ("EX-10.1", "ex10-1.htm")], None, own_number)
        self.assertEqual(found.bases, {"item_8_01": {"ex99-1.htm": loader.BASIS_NUMBER}})
        self.assertEqual(asked, [])


def exhibit(exhibit_type, name, body):
    raw = f"<html><body>{body}</body></html>".encode()
    return loader.Exhibit(exhibit_type, name, loader.exhibit_narrative(Document.of(f"{BASE}/{name}", name, raw, FilingId(CIK, ACCESSION)), exhibit_type))


class OwnNumberTest(unittest.TestCase):
    def test_the_number_at_the_top(self):
        for body, number in (("<p><b>Exhibit 99.2</b></p><p>PEPSICO REVISES 2003 EPS</p>", (99, "2")),
                             ("<p>EX-99.1</p><p>dex991.htm</p><p><b>EXHIBITS</b></p><p><b>EXHIBIT 99.2</b></p><p>Text.</p>", (99, "2")),
                             ("<p><b>EXHIBIT NO. 99.01:</b></p><p>Text.</p>", (99, "1"))):
            with self.subTest(body=body):
                self.assertEqual(loader.own_exhibit_number(exhibit("EX-99.1", "dex991.htm", body)), number)

    def test_no_number_of_its_own(self):
        five = "".join(f"<p><b>Heading {n}</b></p>" for n in range(5))
        for body in ("<p>EX-99</p><p>dex991.htm</p><p><b>Bank of America Prices Euro Offering</b></p><p>October 16, 2003</p>",
                     "<p><b>Exhibit 99.1 to Form 8-K</b></p><p>News release.</p>",
                     "<p><b>EX-99.2 Press release</b></p><p>News release.</p>",
                     five + "<p><b>Exhibit 99.2</b></p>", five + "<p>EX-99.2</p>"):
            with self.subTest(body=body):
                self.assertIsNone(loader.own_exhibit_number(exhibit("EX-99", "dex991.htm", body)))

    def test_a_label_written_as_a_type(self):
        # As SEC's copy shows a description the filer wrote as a type, below the type and file name, or as an exhibit prints it.
        for exhibit_type, body, number in (("EX-99", "<p>EX-99</p><p>pr.htm</p><p>EX-99.1</p><p>Walmart</p>", (99, "1")),
                                           ("EX-99", "<p><b>EX-99.2</b></p><p>News release.</p>", (99, "2")),
                                           ("EX-99.1", "<p>EX-99.1</p><p>pr.htm</p><p>Ex-99.2:</p>", (99, "2")),
                                           # The spelled-out word wins wherever it is in the first passages.
                                           ("EX-99", "<p>EX-99.1</p><p>Title</p><p><b>Exhibit 99.3</b></p>", (99, "3"))):
            with self.subTest(body=body):
                self.assertEqual(loader.own_exhibit_number(exhibit(exhibit_type, "pr.htm", body)), number)

    def test_a_label_of_the_listed_type_says_nothing(self):
        # It reads as SEC's type line, so it cannot tell an exhibit from the others of its type.
        for exhibit_type, body in (("EX-99.1", "<p>EX-99.1</p><p>pr.htm</p><p>EX-99.1</p><p>NVIDIA Announces</p>"),
                                   ("EX-99.1", "<p>EX-99.01</p><p>Text.</p>"), ("EX-99", "<p>EX-99</p><p>Text.</p>")):
            with self.subTest(body=body):
                self.assertIsNone(loader.own_exhibit_number(exhibit(exhibit_type, "pr.htm", body)))


PRIMARY = f"<html><body><p>FORM 8-K</p><p>ACME CORP</p>{OLD_ITEMS}</body></html>".encode()
INDEX = b"""<table class="tableFile"><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th></tr>
<tr><td>1</td><td>8-K</td><td>acme-8k.htm</td><td>8-K</td></tr><tr><td>2</td><td>PRESS RELEASE</td><td>d2.htm</td><td>EX-99</td></tr>
<tr><td>3</td><td>STATEMENT</td><td>d3.htm</td><td>EX-99</td></tr><tr><td>4</td><td>SLIDES</td><td>d4.pdf</td><td>EX-99</td></tr></table>"""
PAGES = {f"{BASE}/{ACCESSION}-index.htm": INDEX, f"{BASE}/acme-8k.htm": PRIMARY,
         f"{BASE}/d2.htm": b"<html><body><p><b>Exhibit 99.1</b></p><p>Acme offers to buy Iron Works Inc.</p></body></html>",
         f"{BASE}/d3.htm": b"<html><body><p><b>Exhibit 99.2</b></p><p>Acme clarifies its offer for Iron Works Inc.</p></body></html>"}


class OutputTest(unittest.TestCase):
    def setUp(self):
        loader.clear_cache()
        self.addCleanup(loader.clear_cache)
        self.sec = FakeSec(dict(PAGES))
        for target, value in (("linkgraph.sources.sec.transport.http_get", self.sec), ("linkgraph.filing.resolve_entity", mock.Mock(return_value=ENTITY)),
                              ("linkgraph.filing._filing", mock.Mock(return_value=dict(FILING)))):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_filing_exhibits_links_them(self):
        out = filing.exhibits(ACCESSION, "ACME", None, types=("EX-99",))
        self.assertEqual(out["item_exhibits"], {"item_5": ["d2.htm", "d3.htm"], "item_7": ["d2.htm", "d3.htm"]})
        self.assertEqual(out["exhibits"][1]["item_link_bases"], {"item_5": "exhibit_heading", "item_7": "exhibit_heading"})
        self.assertNotIn(f"{BASE}/d4.pdf", self.sec.asked)

    def test_descriptions_written_as_types_tell_bare_ex99s_apart(self):
        for name, number in (("d2.htm", "1"), ("d3.htm", "2")):
            self.sec.pages[f"{BASE}/{name}"] = (f"<DOCUMENT>\n<TYPE>EX-99\n<SEQUENCE>2\n<FILENAME>{name}\n<DESCRIPTION>EX-99.{number}\n<TEXT>\n"
                                                f"<html><body><p><b>Acme Corp</b></p><p>Acme news {number}.</p></body></html>").encode()
        links = loader.load_item_links(FILING)
        self.assertEqual(links.items, {"item_5": ("d2.htm", "d3.htm"), "item_7": ("d2.htm", "d3.htm")})
        self.assertEqual(links.notes, ())

    def test_an_exhibit_that_cannot_be_read_prints_no_number(self):
        del self.sec.pages[f"{BASE}/d3.htm"]
        links = loader.load_item_links(FILING)
        self.assertEqual(links.items, {"item_5": ("d2.htm",), "item_7": ("d2.htm",)})


if __name__ == "__main__":
    unittest.main()
