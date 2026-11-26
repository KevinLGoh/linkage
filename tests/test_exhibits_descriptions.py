"""Two bare EX-99s that print no number are told apart only where the 8-K's exhibit list describes one number alone as a press
or news release and one exhibit alone says at its top that it is one; the other number then goes to the exhibit left. Nothing is
fetched: every SEC response comes from the pages below."""

import unittest
from unittest import mock

from linkgraph import filing
from linkgraph.core.refs import Document, FilingId
from linkgraph.documents import loader
from tests.test_exhibits import ENTITY, FakeSec
from tests.test_exhibits_8k import ACCESSION, BASE, CIK, FILING
from tests.test_exhibits_links import SIGNED, TABLE_LIST, result

ITEMS = ("<p><b>Item 5. Other Events.</b></p><p>The resolutions of the Committee are included as Exhibit 99.1 hereto.</p>"
         "<p><b>Item 7. Financial Statements and Exhibits.</b></p><p>(c) Exhibits.</p>"
         "<p>99.1 Resolutions dated October 16, 2003 of a Committee of the Board of Directors</p>"
         "<p>99.2 News Release disseminated on October 16, 2003 regarding the sale of the Notes</p>" + SIGNED)
BARE = [("EX-99", "res.htm"), ("EX-99", "press.htm")]


def asking(answers):
    asked = []

    def answer(name):
        asked.append(name)
        return answers.get(name, False)
    return answer, asked


class ItemLinksTest(unittest.TestCase):
    def test_the_one_release_goes_to_the_one_number_described_as_one(self):
        # The other number then goes to the one exhibit left, by elimination (tests/test_exhibits_elimination.py).
        is_release, asked = asking({"press.htm": True})
        found = loader.item_links(result(ITEMS), BARE, None, lambda name: None, is_release)
        self.assertEqual(found.bases, {"item_5": {"res.htm": loader.BASIS_ELIMINATION},
                                       "item_7": {"res.htm": loader.BASIS_ELIMINATION, "press.htm": loader.BASIS_DESCRIPTION}})
        self.assertEqual(found.notes, (
            "press.htm prints no number of its own; it is matched to Exhibit 99.2 because the 8-K's exhibit list describes only that "
            "EX-99 as a press or news release, and press.htm alone of the filing's EX-99s says at its top that it is one",
            "res.htm prints no number of its own; it is matched to Exhibit 99.1 by elimination: the index page lists 2 bare EX-99s, "
            "the filing names exactly Exhibits 99.1, 99.2, and the others are matched (press.htm to Exhibit 99.2 by its description "
            "as a press or news release), so res.htm is the one left"))
        self.assertEqual(sorted(set(asked)), ["press.htm", "res.htm"])

    def test_a_data_table_exhibit_list(self):
        rows = [["Exhibit No.", "Description"], ["99.1", "Resolutions of a Committee"], ["99.2", "Press release dated October 16, 2003"]]
        body = TABLE_LIST.replace("Item 9.01", "Item 7.").replace("(d)", "(c)")
        found = loader.item_links(result(body), BARE, lambda passage: rows if passage.kind == "table" else None, lambda name: None,
                                  asking({"press.htm": True})[0])
        self.assertEqual(found.bases, {"item_7": {"press.htm": loader.BASIS_DESCRIPTION, "res.htm": loader.BASIS_ELIMINATION}})

    def test_nothing_is_linked_without_one_clear_match(self):
        both = ITEMS.replace("99.1 Resolutions", "99.1 Press release and resolutions")
        cases = ((ITEMS, BARE, {"press.htm": True, "res.htm": True}, {}),          # both say they are releases
                 (ITEMS, BARE, {}, {}),                                             # neither does
                 (both, BARE, {"press.htm": True}, {}),                             # both numbers are described as releases
                 (ITEMS, BARE, {"press.htm": True}, {"press.htm": (99, "3")}),      # it prints a number of its own
                 (ITEMS, [("EX-99", "res.htm"), ("EX-99.3", "press.htm")], {"press.htm": True}, {}))     # listed with a part
        for body, listing, releases, numbers in cases:
            with self.subTest(releases=releases, numbers=numbers, listing=listing):
                found = loader.item_links(result(body), listing, None, numbers.get, asking(releases)[0])
                self.assertEqual(found.bases, {"item_5": {}, "item_7": {}})
        self.assertEqual(loader.item_links(result(ITEMS), BARE, None, lambda name: None).bases, {"item_5": {}, "item_7": {}})

    def test_a_number_the_index_places_is_not_asked_about(self):
        is_release, asked = asking({"press.htm": True})
        found = loader.item_links(result(ITEMS), [("EX-99.1", "res.htm"), ("EX-99.2", "press.htm")], None, lambda name: None, is_release)
        self.assertEqual(found.bases["item_7"], {"res.htm": loader.BASIS_NUMBER, "press.htm": loader.BASIS_NUMBER})
        self.assertEqual(asked, [])
        # Nor are the exhibits of a number the list does not describe as a release.
        loader.item_links(result(ITEMS.replace("News Release", "Presentation")), BARE, None, lambda name: None, is_release)
        self.assertEqual(asked, [])


def exhibit(name, raw):
    return loader.Exhibit("EX-99", name, loader.exhibit_narrative(Document.of(f"{BASE}/{name}", name, raw, FilingId(CIK, ACCESSION)), "EX-99"))


class SaysItIsAReleaseTest(unittest.TestCase):
    def test_a_title_or_a_top_line(self):
        for raw in (b"<DOCUMENT>\n<TYPE>EX-99\n<FILENAME>press.htm\n<TEXT>\n<html><head><title>Press Release</title></head><body>"
                    b"<p>Bank of America Prices Euro Offering</p></body></html>",
                    b"<html><body><p><b>NEWS RELEASE</b></p><p>3Q 2026 Earnings Release</p></body></html>",
                    b"<html><body><p>Acme Corp</p><p><b>FOR IMMEDIATE RELEASE:</b></p><p>Text.</p></body></html>"):
            with self.subTest(raw=raw):
                self.assertTrue(loader.says_it_is_a_release(exhibit("press.htm", raw), raw))

    def test_the_dates_of_a_release_marked_in_its_title_alone(self):
        titled = b"<html><head><title>Press Release</title></head><body><p>Acme Prices Notes</p><p>October 16, 2003</p></body></html>"
        self.assertEqual(loader.title_release_dates(exhibit("press.htm", titled), titled), {(2003, 10, 16)})
        topped = titled.replace(b"<p>Acme", b"<p>News Release</p><p>Acme")
        self.assertIsNone(loader.title_release_dates(exhibit("press.htm", topped), topped))
        plain = titled.replace(b"Press Release", b"Notes")
        self.assertIsNone(loader.title_release_dates(exhibit("res.htm", plain), plain))
        self.assertEqual(loader.dates_in("dated Sept. 3, 2026 and January 30 2013, not 2026 or Mayor 3, 2026"), {(2026, 9, 3), (2013, 1, 30)})

    def test_other_tops(self):
        five = b"".join(b"<p><b>Heading %d</b></p>" % n for n in range(5))
        for raw in (b"<html><head><title>WRITTEN CONSENT TO ACTION</title></head><body><p>RESOLVED, that</p></body></html>",
                    b"<html><body><p>EARNINGS RELEASE FINANCIAL SUPPLEMENT</p><p>Text.</p></body></html>",
                    b"<html><body><p>Acme issues a press release on its results.</p></body></html>",
                    b"<html><body>" + five + b"<p>Press Release</p></body></html>"):
            with self.subTest(raw=raw):
                self.assertFalse(loader.says_it_is_a_release(exhibit("res.htm", raw), raw))


PRIMARY = f"<html><body><p>FORM 8-K</p><p>ACME CORP</p>{ITEMS}</body></html>".encode()
INDEX = b"""<table class="tableFile"><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th></tr>
<tr><td>1</td><td></td><td>acme-8k.htm</td><td>8-K</td></tr><tr><td>2</td><td></td><td>res.htm</td><td>EX-99</td></tr>
<tr><td>3</td><td></td><td>press.htm</td><td>EX-99</td></tr></table>"""
PAGES = {f"{BASE}/{ACCESSION}-index.htm": INDEX, f"{BASE}/acme-8k.htm": PRIMARY,
         f"{BASE}/res.htm": b"<html><head><title>WRITTEN CONSENT</title></head><body><p><b>WRITTEN CONSENT</b></p></body></html>",
         f"{BASE}/press.htm": b"<html><head><title>Press Release</title></head><body><p>Acme Prices Notes</p><p>October 16, 2003</p></body></html>"}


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

    def test_filing_exhibits_links_the_press_release(self):
        out = filing.exhibits(ACCESSION, "ACME", None, types=("EX-99",))
        self.assertEqual(out["item_exhibits"], {"item_5": ["res.htm"], "item_7": ["res.htm", "press.htm"]})
        self.assertEqual([e["item_link_bases"] for e in out["exhibits"]],
                         [{"item_5": "elimination", "item_7": "elimination"}, {"item_7": "description"}])
        self.assertEqual(sum("matched to none" in note for note in out["notes"]), 0)

    def test_a_pdf_beside_an_unplaced_number_is_named_as_not_read(self):
        index = INDEX.replace(b"</table>", b"<tr><td>4</td><td></td><td>slides.pdf</td><td>EX-99</td></tr></table>")
        self.sec.pages[f"{BASE}/{ACCESSION}-index.htm"] = index
        notes = loader.load_item_links(FILING).notes
        self.assertIn("lists res.htm, slides.pdf as bare EX-99s, no number of its own was read from any of them", notes[-1])
        self.assertNotIn(f"{BASE}/slides.pdf", self.sec.asked)

    def test_a_release_marked_in_its_title_alone_needs_the_date_of_the_list(self):
        for body, linked in ((b"<p>Acme Prices Notes</p><p>Oct. 16, 2003</p>", True), (b"<p>Acme Prices Notes</p>", False),
                             (b"<p>Acme Prices Notes</p><p>October 17, 2003</p>", False),
                             (b"<p><b>Press Release</b></p><p>Acme Prices Notes</p>", True)):       # a top line needs no date
            with self.subTest(body=body):
                loader.clear_cache()
                self.sec.pages[f"{BASE}/press.htm"] = b"<html><head><title>Press Release</title></head><body>" + body + b"</body></html>"
                links = loader.load_item_links(FILING)
                self.assertEqual(links.bases["item_7"], {"press.htm": loader.BASIS_DESCRIPTION, "res.htm": loader.BASIS_ELIMINATION}
                                 if linked else {})
                undated = [note for note in links.notes if "HTML title alone" in note]
                self.assertEqual(undated, [] if linked else [
                    "press.htm says it is a press or news release in its HTML title alone, and none of its first 10 passages carries "
                    "a date the 8-K's exhibit list gives Exhibit 99.2, so it is not matched to that exhibit"])
        loader.clear_cache()
        self.sec.pages[f"{BASE}/press.htm"] = PAGES[f"{BASE}/press.htm"]
        self.assertIn("press.htm alone of the filing's EX-99s says in its HTML title that it is one, and is dated October 16, 2003, "
                      "as the list says", loader.load_item_links(FILING).notes[0])

    def test_an_exhibit_that_cannot_be_read_says_nothing(self):
        del self.sec.pages[f"{BASE}/press.htm"]
        self.assertEqual(loader.load_item_links(FILING).items, {"item_5": (), "item_7": ()})


if __name__ == "__main__":
    unittest.main()
