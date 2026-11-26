"""The wider rules that link an 8-K's items to its exhibits: the exhibit index after the signatures, an exhibit list laid out
as a data table, an exhibit attached without its number, an item that answers another item too, and the front matter. Nothing is
fetched: every SEC response comes from the pages below."""

import unittest
from unittest import mock

from linkgraph import filing
from linkgraph.documents import loader
from tests.test_exhibits import ENTITY, FakeSec, direct_narrative
from tests.test_exhibits_8k import ACCESSION, BASE, FILING, PAGES

COVER = "<p>UNITED STATES SECURITIES AND EXCHANGE COMMISSION</p><p>FORM 8-K</p><p>ACME CORP</p><p>270 Park Avenue, New York</p>"
SIGNED = "<p><b>SIGNATURES</b></p><p>Acme Corp</p><p>By: /s/ Jane Roe</p><p>Chief Financial Officer</p>"
INDEX = "<p><b>EXHIBIT INDEX</b></p><p><b>Exhibit No. Description</b></p><p>99.1 Press release dated April 30, 2026.</p>"
RELEASE = [("EX-99.1", "ex99-1.htm")]


def result(body, form="8-K"):
    return direct_narrative([("acme-8k.htm", f"<html><body>{COVER}{body}</body></html>".encode(), "primary_html")], form)


def links(body, listing=RELEASE, form="8-K", table_rows=None):
    return loader.item_links(result(body, form), listing, table_rows)


class ExhibitIndexTest(unittest.TestCase):
    def test_the_index_belongs_to_item_9_01(self):
        found = links("<p><b>Item 2.02 Results of Operations and Financial Condition.</b></p><p>Acme issued a press release on its results.</p>"
                      "<p><b>Item 9.01 Financial Statements and Exhibits.</b></p><p>(d) Exhibits. See the Exhibit Index below.</p>" + SIGNED + INDEX)
        self.assertEqual(found.items, {"item_2_02": (), "item_9_01": ("ex99-1.htm",)})
        self.assertEqual(found.bases["item_9_01"], {"ex99-1.htm": loader.BASIS_EXHIBIT_INDEX})
        self.assertEqual((found.outside_items, found.notes), ({}, ()))

    def test_the_index_before_2004_belongs_to_item_7(self):
        found = links("<p><b>Item 5. Other Events.</b></p><p>Acme agreed to buy Iron Works Inc. for cash.</p>"
                      "<p><b>Item 7. Financial Statements and Exhibits.</b></p><p>(c) Exhibits. See the index below.</p>" + SIGNED + INDEX)
        self.assertEqual(found.items, {"item_5": (), "item_7": ("ex99-1.htm",)})

    def test_without_a_list_item_the_index_ties_nothing(self):
        found = links("<p><b>Item 9. Regulation FD Disclosure.</b></p><p>Acme gave its results to analysts on April 30, 2026.</p>" + SIGNED + INDEX)
        self.assertEqual(found.items, {"item_9": ()})
        self.assertEqual(found.outside_items, {"ex99-1.htm": ("exhibit_index",)})
        self.assertIn("no Item 9.01", found.notes[0])
        attached = links("<p><b>Item 9. Regulation FD Disclosure.</b></p><p>Attached as an exhibit to this report is Acme's press release.</p>"
                         + SIGNED + INDEX)
        self.assertEqual((attached.items, attached.outside_items), ({"item_9": ("ex99-1.htm",)}, {"ex99-1.htm": ("exhibit_index",)}))
        self.assertEqual(len(attached.notes), 1)        # the single-exhibit note only, since the exhibit is linked
        self.assertIn("without giving its number", attached.notes[0])

    def test_rows_stop_at_the_first_passage_that_is_not_one(self):
        listing = [*RELEASE, ("EX-10.1", "ex10-1.htm")]
        found = links("<p><b>Item 9.01 Financial Statements and Exhibits.</b></p><p>(d) Exhibits. See the Exhibit Index.</p>" + SIGNED + INDEX
                      + "<p><b>EMPLOYMENT AGREEMENT</b></p><p>10.1 Duties. The Executive shall serve as Chief Financial Officer.</p>", listing)
        self.assertEqual(found.items, {"item_9_01": ("ex99-1.htm",)})

    def test_rows_as_filers_of_2005_to_2015_write_them(self):
        nine_one = "<p><b>Item 9.01 Financial Statements and Exhibits.</b></p><p>(d) Exhibits. See the Exhibit Index.</p>"
        titled = (nine_one + SIGNED + "<p><b>Exhibit Index</b></p><p><b>Exhibit Number Exhibit Title or Description</b></p>"
                  "<p>99.1 Press release dated April 30, 2026.</p>")
        self.assertEqual(links(titled).bases, {"item_9_01": {"ex99-1.htm": loader.BASIS_EXHIBIT_INDEX}})
        typed = nine_one + SIGNED + "<p><b>EXHIBIT INDEX</b></p><p><b>Exhibit No. Description</b></p><p>EX-3.1 Amended Bylaws of Acme Corp.</p>"
        self.assertEqual(links(typed, [("EX-3.1", "ex3-1.htm")]).items, {"item_9_01": ("ex3-1.htm",)})

    def test_a_row_numbered_as_an_item_is_one_only_if_the_index_writes_it_so(self):
        body = ("<p><b>Item 9.01 Financial Statements and Exhibits.</b></p><p>(d) Exhibits.</p>"
                "<p>1.01 Underwriting Agreement dated November 26, 2012.</p><p>4.01 Indenture dated November 29, 2012.</p>" + SIGNED)
        listing = [("EX-1.01", "ex101.htm"), ("EX-4.01", "ex401.htm")]
        self.assertEqual(links(body, listing).items, {"item_9_01": ("ex101.htm", "ex401.htm")})
        self.assertEqual(links(body, [("EX-1.1", "ex101.htm"), ("EX-4.1", "ex401.htm")]).items, {"item_9_01": ()})

    def test_numbers_after_the_signatures_without_an_index_title_tie_nothing(self):
        found = links("<p><b>Item 9.01 Financial Statements and Exhibits.</b></p><p>(d) Exhibits. None of note.</p>" + SIGNED
                      + "<p>99.1 Press release dated April 30, 2026.</p>")
        self.assertEqual((found.items, found.outside_items), ({"item_9_01": ()}, {}))


TABLE_LIST = ("<p><b>Item 9.01 Financial Statements and Exhibits.</b></p><p>(d) Exhibits.</p>"
              "<table><tr><td>Exhibit No.</td><td>Description</td><td>Pages</td></tr><tr><td>99.1</td><td>Press release</td><td>4</td></tr>"
              "<tr><td>99.2</td><td>Investor presentation</td><td>12</td></tr></table>" + SIGNED)
LISTING = [("EX-99.1", "ex99-1.htm"), ("EX-99.2", "ex99-2.htm")]


class DataTableTest(unittest.TestCase):
    def rows_of(self, rows):
        return lambda passage: rows if passage.kind == "table" else None

    def test_an_exhibit_list_laid_out_as_a_data_table(self):
        narrative = result(TABLE_LIST)
        self.assertIn("table", [p.kind for p in narrative.blocks if p.section_key == "item_9_01"])
        rows = [["Exhibit No.", "Description"], ["99.1", "Press release"], ["", ""], ["Exhibit 99.2", "Investor presentation"]]
        found = loader.item_links(narrative, LISTING, self.rows_of(rows))
        self.assertEqual(found.items, {"item_9_01": ("ex99-1.htm", "ex99-2.htm")})
        typed = [["Exhibit Number", "Exhibit Title or Description"], ["EX-99.1", "Press release"], ["99.2", "Investor presentation"]]
        self.assertEqual(loader.item_links(narrative, LISTING, self.rows_of(typed)).items, {"item_9_01": ("ex99-1.htm", "ex99-2.htm")})
        self.assertEqual(loader.item_links(narrative, LISTING).items, {"item_9_01": ()})       # no table reader, no rows

    def test_a_table_with_any_other_row_names_nothing(self):
        for rows in ([["99.1", "Press release"], ["Net sales", "1,300"]], [["Proposal", "For"], ["2.1", "1,000"]], [["9.01", "Exhibits"]]):
            with self.subTest(rows=rows):
                self.assertEqual(loader.item_links(result(TABLE_LIST), LISTING, self.rows_of(rows)).items, {"item_9_01": ()})

    def test_filing_exhibits_reads_the_table(self):
        sec = FakeSec({**PAGES, f"{BASE}/acme-8k.htm": f"<html><body>{COVER}{TABLE_LIST}</body></html>".encode()})
        with mock.patch("linkgraph.sources.sec.transport.http_get", sec), mock.patch("linkgraph.filing.resolve_entity", mock.Mock(return_value=ENTITY)), \
                mock.patch("linkgraph.filing._filing", mock.Mock(return_value=dict(FILING))):
            loader.clear_cache()
            self.addCleanup(loader.clear_cache)
            out = filing.exhibits(ACCESSION, "ACME", None, types=("EX-99",))
        self.assertEqual(out["item_exhibits"], {"item_9_01": ["ex99-1.htm", "ex99-2.htm"]})


ATTACHED = "<p><b>Item 9. Regulation FD Disclosure.</b></p><p>{}</p>" + SIGNED


class OnlyExhibitTest(unittest.TestCase):
    def test_the_one_exhibit_listed(self):
        found = links(ATTACHED.format("Attached as an exhibit to this report are Acme's balance sheets as of March 31, 2026."),
                      [*RELEASE, ("EX-101.SCH", "acme.xsd"), ("EX-104", "cover.htm")])
        self.assertEqual(found.items, {"item_9": ("ex99-1.htm",)})
        self.assertEqual(found.bases, {"item_9": {"ex99-1.htm": loader.BASIS_ONLY_EXHIBIT}})
        self.assertEqual(found.notes, ("item_9 says an exhibit is attached without giving its number; it is linked to ex99-1.htm only "
                                       "because that is the one exhibit the filing lists",))

    def test_the_one_ex99(self):
        found = links(ATTACHED.format("A press release is furnished herewith as an exhibit."), [("EX-10.1", "ex10-1.htm"), *RELEASE])
        self.assertEqual(found.items, {"item_9": ("ex99-1.htm",)})
        self.assertIn("the one EX-99 the filing lists", found.notes[0])

    def test_no_link(self):
        for text, listing in (
                ("Attached as an exhibit to this report are Acme's balance sheets.", LISTING),
                ("A copy of the Agreement will be filed as an exhibit to the Company's Annual Report on Form 10-K.", RELEASE),
                ("The Agreement is included as an exhibit to Acme's Annual Report on Form 10-K.", RELEASE),
                ("We furnished, and included as an exhibit, a news release that we made on that date.", RELEASE),
                ("The release was furnished as an exhibit to the Original Report.", RELEASE),
                ("The release was previously furnished as an exhibit to this report.", RELEASE),
                ("Acme's agreement, Exhibit 10.1, is attached as an exhibit to this report.", [("EX-10.1", "ex10-1.htm"), *RELEASE])):
            with self.subTest(text=text):
                found = links(ATTACHED.format(text), listing)
                self.assertNotIn(loader.BASIS_ONLY_EXHIBIT, found.bases["item_9"].values())
                self.assertNotIn("ex99-1.htm", found.items["item_9"])


BOTH = ("<p><b>Item 2.02 Results of Operations and Financial Condition.</b></p>"
        "<p><b>Item 7.01 Regulation FD Disclosure.</b></p><p>The following information is furnished pursuant to both Item 2.02 and "
        "Item 7.01. Acme furnishes its news release of April 30, 2026, a copy of which is Exhibit 99.1.</p>"
        "<p>Acme also furnishes its data summary as Exhibit 99.2.</p>" + SIGNED)


class OtherItemTest(unittest.TestCase):
    def test_both_items(self):
        found = links(BOTH, LISTING)
        self.assertEqual(found.items, {"item_2_02": ("ex99-1.htm",), "item_7_01": ("ex99-1.htm", "ex99-2.htm")})
        self.assertEqual(found.bases["item_2_02"], {"ex99-1.htm": loader.BASIS_OTHER_ITEM})
        self.assertEqual(found.bases["item_7_01"], {"ex99-1.htm": loader.BASIS_NUMBER, "ex99-2.htm": loader.BASIS_NUMBER})

    def test_an_item_not_in_the_filing_or_not_this_one(self):
        without = BOTH.replace("<p><b>Item 2.02 Results of Operations and Financial Condition.</b></p>", "")
        self.assertEqual(links(without, LISTING).items, {"item_7_01": ("ex99-1.htm", "ex99-2.htm")})
        elsewhere = BOTH.replace("both Item 2.02 and Item 7.01", "both Item 2.02 and Item 8.01")
        self.assertEqual(links(elsewhere, LISTING).items["item_2_02"], ())


class FrontMatterTest(unittest.TestCase):
    NOTE = ("<p>This Amendment No. 1 amends the Form 8-K filed on April 30, 2026 solely to correct a figure in Exhibit 99.1.</p>"
            "<p><b>Item 9.01 Financial Statements and Exhibits.</b></p><p>(d) Exhibits.</p><p>99.1 Press release, as corrected.</p>" + SIGNED)

    def test_an_amendment_note_ties_nothing(self):
        found = links(self.NOTE, form="8-K/A")
        self.assertEqual((found.items, found.bases), ({"item_9_01": ("ex99-1.htm",)}, {"item_9_01": {"ex99-1.htm": loader.BASIS_NUMBER}}))
        self.assertEqual((found.outside_items, found.notes), ({"ex99-1.htm": ("front_matter",)}, ()))
        alone = links(self.NOTE.replace("<p>99.1 Press release, as corrected.</p>", ""), form="8-K/A")
        self.assertEqual(alone.items, {"item_9_01": ()})
        self.assertEqual(alone.notes, ("the front matter names ex99-1.htm, but not under an item, so it ties them to no item",))

    def test_a_street_number_is_not_an_exhibit(self):
        found = links("<p><b>Item 8.01 Other Events.</b></p><p>Acme moved its offices.</p>" + SIGNED, [("EX-270", "ex270.htm")])
        self.assertEqual((found.items, found.outside_items), ({"item_8_01": ()}, {}))


class OutputTest(unittest.TestCase):
    def setUp(self):
        loader.clear_cache()
        self.addCleanup(loader.clear_cache)
        for target, value in (("linkgraph.sources.sec.transport.http_get", FakeSec(PAGES)), ("linkgraph.filing.resolve_entity", mock.Mock(return_value=ENTITY)),
                              ("linkgraph.filing._filing", mock.Mock(return_value=dict(FILING)))):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_bases_and_places_in_the_output(self):
        out = filing.exhibits(ACCESSION, "ACME", None, types=("EX-99",))
        self.assertEqual(out["item_link_bases"], {"item_2_02": {"ex99-1.htm": "number"}, "item_9_01": {"ex99-1.htm": "number", "ex99-2.htm": "number"}})
        self.assertEqual(out["named_outside_items"], {})
        self.assertEqual({e["name"]: (e["item_link_bases"], e["named_outside_items"]) for e in out["exhibits"]},
                         {"ex99-1.htm": ({"item_2_02": "number", "item_9_01": "number"}, []), "ex99-2.htm": ({"item_9_01": "number"}, [])})


if __name__ == "__main__":
    unittest.main()
