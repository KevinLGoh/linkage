"""Exhibits 21 and 10, loaded on request from a filing's own index, and the filing load they must leave unchanged. Nothing is fetched:
every SEC response comes from the pages below."""

import unittest
from unittest import mock

from linkgraph import filing
from linkgraph.core.errors import LinkgraphError
from linkgraph.core.refs import Document, FilingId
from linkgraph.documents import loader
from linkgraph.documents.blocks import extract
from linkgraph.documents.passages import RULESET, extract_narrative
from linkgraph.documents.passages.invariants import all_problems
from linkgraph.tables import reader as table_reader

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
<p><b>Item 7. Management's Discussion and Analysis</b></p><p>Revenue grew because anvil prices rose during the year.</p>
<p>(In millions)</p><table><tr><td></td><td>2025</td><td>2024</td></tr><tr><td>Revenue</td><td>1,200</td><td>1,100</td></tr>
<tr><td>Net income</td><td>300</td><td>250</td></tr></table></body></html>"""

EX13 = b"""<html><body><p><b>Letter to Shareholders</b></p><p>Acme had a good year, and we thank our customers for it.</p></body></html>"""

EX21 = b"""<html><body><p style="text-align:center"><b>EXHIBIT 21</b></p><p>Subsidiaries of Acme Corp</p>
<table><tr><td><b>Name</b></td><td><b>Jurisdiction</b></td><td><b>Ownership</b></td></tr>
<tr><td>Acme Holdings LLC</td><td>Delaware</td><td>100%</td></tr>
<tr><td>Acme Europe B.V.</td><td>Netherlands</td><td>100%</td></tr>
<tr><td>Acme Japan K.K.</td><td>Japan</td><td>60%</td></tr></table></body></html>"""

# Names and places with a spacer column and no figures: the block rules read this as a layout table, so its rows are text passages,
# and the table parser, looking for a header, takes the first six rows for one.
SUBSIDIARIES = [["Acme Anvils Ltd.", "England"], ["Acme Canada Inc.", "Ontario"], ["Acme Brasil Ltda.", "Brazil"], ["Acme Chile SpA", "Chile"],
                ["Acme Korea Co., Ltd.", "Korea"], ["Acme India Private Limited", "India"], ["Acme Mexico S.A. de C.V.", "Mexico"],
                ["Acme Nordic AB", "Sweden"]]
EX21_1 = (b"""<html><body><p><b>EXHIBIT 21.1</b></p><table><tr><td>Name</td><td> </td><td>Where Incorporated</td></tr>"""
          + "".join(f"<tr><td>{name}</td><td> </td><td>{place}</td></tr>" for name, place in SUBSIDIARIES).encode()
          + b"</table></body></html>")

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


def direct_narrative(pairs, form, lead_section=None):
    identity = FilingId(CIK, ACCESSION)
    documents = [extract(Document.of(f"{BASE}/{name}", name, raw, identity), role=role) for name, raw, role in pairs]
    return extract_narrative(documents, form=form, lead_section=lead_section)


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
                         [("EX-21", "ex21.htm"), ("ex-21.1", "ex21-1.htm"), ("EX-10.1", "ex10-1.htm"), ("EX-10.2", "ex10-2.htm")])
        self.assertEqual(len(loaded.notes), 2)
        self.assertEqual(loaded.notes[0], "exhibit ex10-3.pdf is a PDF document, which is not read: only HTML and plain-text exhibits are")
        self.assertIn("exhibit ex10-4.htm could not be read", loaded.notes[1])
        for exhibit in loaded.exhibits:
            result = exhibit.narrative.result
            self.assertEqual((result.status, result.form), ("unsupported_form", exhibit.type))
            self.assertEqual([(d.source.name, d.source.role) for d in exhibit.narrative.documents], [(exhibit.name, "exhibit")])
            self.assertTrue(result.blocks)
            self.assertEqual(set(exhibit.narrative.by_id), {p.narrative_id for p in result.blocks})

    def test_passages_are_those_of_the_exhibit_read_alone(self):
        ex21 = next(e for e in loader.load_exhibits(FILING, ("EX-21",)).exhibits if e.name == "ex21.htm")
        expected = direct_narrative([("ex21.htm", EX21, "exhibit")], "EX-21", ("exhibit_21", "EX-21"))
        self.assertEqual(ex21.narrative.result.digest, expected.digest)
        self.assertEqual([p.kind for p in ex21.narrative.result.blocks], ["heading", "heading", "table"])

    def test_passages_sit_under_the_exhibit_section_with_unchanged_identifiers(self):
        for exhibit in loader.load_exhibits(FILING).exhibits:
            result = exhibit.narrative.result
            key = "exhibit_21" if exhibit.type.upper().startswith("EX-21") else "exhibit_10"
            with self.subTest(exhibit=exhibit.name):
                self.assertEqual([(s.key, s.title, s.method) for s in result.sections], [(key, exhibit.type, "structural")])
                self.assertEqual({(p.section_key, p.section_role, p.heading_path[0]) for p in result.blocks}, {(key, "content", exhibit.type)})
                self.assertEqual(result.notes, (f"{exhibit.type} has no section rules; its passages are under {key} and carry no item",))
                self.assertEqual(all_problems(result, exhibit.narrative.documents), {k: [] for k in ("coverage", "text", "provenance", "structure")})
                plain = extract_narrative(exhibit.narrative.documents, form=exhibit.type)
                self.assertEqual([p.narrative_id for p in result.blocks], [p.narrative_id for p in plain.blocks])
                self.assertEqual({p.section_key for p in plain.blocks}, {"front_matter"})

    def test_section_key_is_the_exhibit_number(self):
        for listed, key in (("EX-21", "exhibit_21"), ("ex-21.1", "exhibit_21"), ("EX-10.8(A)", "exhibit_10"), ("EX-99.01", "exhibit_99"),
                            ("EX-099", "exhibit_99")):
            with self.subTest(listed=listed):
                self.assertEqual(loader.exhibit_section_key(listed), key)
        with self.assertRaises(LinkgraphError):
            loader.exhibit_section_key("10-K")

    def test_limit_applies_to_each_type(self):
        loaded = loader.load_exhibits(FILING, ("EX-10", "EX-21"), limit=1)
        self.assertEqual([e.name for e in loaded.exhibits], ["ex10-1.htm", "ex21.htm"])
        self.assertEqual(loaded.notes, ("exhibit ex10-3.pdf is a PDF document, which is not read: only HTML and plain-text exhibits are",
                                        "2 more EX-10 exhibits are listed but were not loaded, because the limit is 1 per type",
                                        "1 more EX-21 exhibits are listed but were not loaded, because the limit is 1 per type"))
        self.assertNotIn(f"{BASE}/ex10-2.htm", self.sec.asked)

    def test_exhibits_come_in_the_order_of_the_types_asked(self):
        self.assertEqual([e.name for e in loader.load_exhibits(FILING, ("EX-10", "EX-21")).exhibits],
                         ["ex10-1.htm", "ex10-2.htm", "ex21.htm", "ex21-1.htm"])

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
        self.assertIs(again.exhibits[0], first.exhibits[0])
        self.assertNotIn(f"{BASE}/ex21.htm", self.sec.asked)
        self.assertIs(loader.load_exhibit(FILING, "ex21-1.htm"), first.exhibits[1])

    def test_the_index_page_is_read_once_per_filing(self):
        index = f"{BASE}/{ACCESSION}-index.htm"
        loader.load_exhibits(FILING, ("EX-21",))
        loader.load_exhibits(FILING)
        loader.load_exhibit(FILING, "ex10-2.htm")
        with self.assertRaises(LinkgraphError):
            loader.load_exhibit(FILING, "ex13.htm")
        self.assertEqual(self.sec.asked.count(index), 1)
        loader.clear_cache()
        loader.load_exhibits(FILING, ("EX-21",))
        self.assertEqual(self.sec.asked.count(index), 2)

    def test_an_unreadable_index_page_is_tried_again(self):
        self.sec.pages = {k: v for k, v in PAGES.items() if not k.endswith("-index.htm")}
        self.assertEqual(loader.load_exhibits(FILING).exhibits, ())
        self.sec.pages = PAGES
        self.assertEqual(len(loader.load_exhibits(FILING).exhibits), 4)

    def test_the_listing_cache_is_bounded(self):
        for n in range(loader.LISTING_CACHE_SIZE + 3):
            accession = f"0000000001-25-{n:06d}"
            self.sec.pages = {**PAGES, f"https://www.sec.gov/Archives/edgar/data/1/{accession.replace('-', '')}/{accession}-index.htm": INDEX}
            self.assertEqual(len(loader._listed({**FILING, "accession": accession}, ("EX-21",))), 2)
        self.assertEqual(len(loader._listing_cache), loader.LISTING_CACHE_SIZE)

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


class HeaderRowTest(unittest.TestCase):
    def view(self, *rows):
        return table_reader.TableView("", ("",) * len(rows[0]), tuple(tuple(row) for row in rows))

    def test_header_rows_of_subsidiary_lists(self):
        for header in (("Name", "Jurisdiction"), ("Name of Subsidiary", "Jurisdiction"), ("", "Jurisdiction of Incorporation"),
                       ("Subsidiaries of the Registrant", "State or Other Jurisdiction of Incorporation or Organization"),
                       ("Subsidiaries of Registrant (All 100% owned)", "State or Other Jurisdiction of Incorporation"),
                       ("December 31, 2025 Name", "Organized Under The Laws Of"), ("Company Name", "Where Incorporated or Organized"),
                       ("Subsidiary", "Country", "% Owned"), ("Name Under Which Doing Business Other Than Subsidiary’s", "Percent of Equity Securities Owned")):
            with self.subTest(header=header):
                view = table_reader.first_row_as_labels(self.view(header, ("Acme Holdings LLC",) + ("Delaware",) * (len(header) - 1)))
                self.assertEqual((view.column_labels, len(view.rows)), (header, 1))
                self.assertEqual(view.header_lines, (" ".join(cell for cell in header if cell),))

    def test_other_first_rows_are_rows(self):
        for first in (("Acme Holdings LLC", "Delaware"), ("Subsidiaries of Acme Corp", ""), ("EXHIBIT 21", ""), ("Contact:", "Investor Relations"),
                      ("Name", "Acme Holdings LLC"), ("Subsidiaries of The Coca-Cola Company As of December 31, 2025", ""),
                      ("By:", "/s/ Jane Roe"), ("", "")):
            with self.subTest(first=first):
                view = self.view(first, ("Acme Europe B.V.", "Netherlands"))
                self.assertIs(table_reader.first_row_as_labels(view), view)

    def test_a_header_row_below_a_title_row(self):
        title = ("Subsidiaries of The Coca-Cola Company As of December 31, 2025", "")
        view = table_reader.first_row_as_labels(self.view(title, ("", "Organized Under Laws of:"), ("The Coca-Cola Company", "Delaware"),
                                                          ("Coca-Cola Ltd.", "Canada")))
        self.assertEqual((view.column_labels, view.rows), (("", "Organized Under Laws of:"), (("The Coca-Cola Company", "Delaware"), ("Coca-Cola Ltd.", "Canada"))))
        self.assertEqual(view.header_lines, (title[0], "Organized Under Laws of:"))
        group = table_reader.first_row_as_labels(self.view(("U.S. Subsidiaries:", ""), ("Name", "Jurisdiction"), ("Acme Holdings LLC", "Delaware")))
        self.assertEqual((group.column_labels, group.rows), (("Name", "Jurisdiction"), (("U.S. Subsidiaries:", ""), ("Acme Holdings LLC", "Delaware"))))
        self.assertEqual(group.header_lines, ("Name Jurisdiction",))

    def test_a_header_row_below_up_to_three_title_rows(self):
        exhibit, listed, group = ("EXHIBIT 21", ""), ("CATERPILLAR INC. List of Subsidiaries (as of December 31, 2025)", ""), ("Direct and Indirect Wholly-Owned Subsidiaries", "")
        header = ("Name of Company", "Where Organized")
        view = table_reader.first_row_as_labels(self.view(exhibit, listed, group, header))      # CAT's first table: no rows below its header
        self.assertEqual((view.column_labels, view.rows), (header, (group,)))
        self.assertEqual(view.header_lines, ("EXHIBIT 21", listed[0], "Name of Company Where Organized"))
        two = table_reader.first_row_as_labels(self.view(exhibit, ("Subsidiaries of Acme Corp", ""), ("Name", "Jurisdiction"), ("Acme Holdings LLC", "Delaware")))
        self.assertEqual((two.column_labels, two.rows), (("Name", "Jurisdiction"), (("Acme Holdings LLC", "Delaware"),)))
        self.assertEqual(two.header_lines, ("EXHIBIT 21", "Subsidiaries of Acme Corp", "Name Jurisdiction"))
        # Only the titles that open the table leave the rows: one below a group heading stays, as that heading does.
        below = table_reader.first_row_as_labels(self.view(group, exhibit, header, ("Acme Holdings LLC", "Delaware")))
        self.assertEqual((below.rows, below.header_lines), ((group, exhibit, ("Acme Holdings LLC", "Delaware")), ("Name of Company Where Organized",)))
        alone = table_reader.first_row_as_labels(self.view(("Majority-Owned Subsidiaries", ""), header))
        self.assertEqual((alone.column_labels, alone.rows, alone.header_lines), (header, (("Majority-Owned Subsidiaries", ""),), ("Name of Company Where Organized",)))
        bare = table_reader.first_row_as_labels(self.view(("Subsidiaries of Acme Corp", ""), ("Name", "Jurisdiction")))    # a header and nothing more
        self.assertEqual((bare.column_labels, bare.rows, bare.header_lines), (("Name", "Jurisdiction"), (), ("Subsidiaries of Acme Corp", "Name Jurisdiction")))

    def test_a_header_row_below_four_to_six_title_rows(self):
        titles = (("EXHIBIT 21", ""), ("Subsidiaries of Acme Corp", ""), ("As of December 31, 2025", ""), ("Acme Corp", ""),
                  ("All wholly owned", ""), ("Direct Subsidiaries", ""))
        header, row = ("Name", "Jurisdiction"), ("Acme Holdings LLC", "Delaware")
        for count in (4, 5, 6):
            with self.subTest(count=count):
                view = table_reader.first_row_as_labels(self.view(*titles[:count], header, row))
                self.assertEqual((view.column_labels, view.rows), (header, (*titles[3:count], row)))
                self.assertEqual(view.header_lines, ("EXHIBIT 21", "Subsidiaries of Acme Corp", "As of December 31, 2025", "Name Jurisdiction"))

    def test_a_header_row_below_any_run_of_title_rows(self):
        header, row = ("Name", "Jurisdiction"), ("Acme Holdings LLC", "Delaware")
        for count in (7, 12, 30):
            with self.subTest(count=count):
                groups = tuple((f"Group {n}", "") for n in range(count))
                view = table_reader.first_row_as_labels(self.view(("EXHIBIT 21", ""), *groups, header, row))
                self.assertEqual((view.column_labels, view.rows, view.header_lines), (header, (*groups, row), ("EXHIBIT 21", "Name Jurisdiction")))

    def test_a_blank_name_line_is_not_a_header_row(self):
        signature = (("ACME BANK, N.A.", "", ""), ("By:", "", ""), ("", "Name:", ""), ("", "Title:", ""))
        for rows in (signature, signature[2:], (*((f"Line {n}", "", "") for n in range(9)), ("", "Name:", ""), ("", "Name:", "Jane Roe"))):
            with self.subTest(rows=rows):
                view = self.view(*rows)
                self.assertIs(table_reader.first_row_as_labels(view), view)
        # A header ending in ":" at the end of its row still heads its column, as Coca-Cola's does.
        view = table_reader.first_row_as_labels(self.view(("", "Name:", "Organized Under Laws of:"), ("", "Acme Holdings LLC", "Delaware")))
        self.assertEqual(view.column_labels, ("", "Name:", "Organized Under Laws of:"))

    def test_a_data_row_below_title_rows_is_not_a_header(self):
        titles = tuple((title, "") for title in ("EXHIBIT 21", "Acme Corp", "Subsidiaries of Acme Corp", "As of December 31, 2025", "U.S."))
        for row in (("Acme Holdings LLC", "Delaware"), ("Phone:", "(201) 751-7566"), ("", "Name:", "Kathryn Roe")):
            with self.subTest(row=row):
                view = self.view(*(title + ("",) * (len(row) - 2) for title in titles), row, ("Acme Europe B.V.", "Netherlands") + ("",) * (len(row) - 2))
                self.assertIs(table_reader.first_row_as_labels(view), view)

    def test_other_rows_below_a_title_row_are_rows(self):
        for rows in ((("EXHIBIT 21", ""), ("Acme Holdings LLC", "Delaware"), ("Acme Europe B.V.", "Netherlands")),
                     (("EXHIBIT 21", ""), ("Subsidiaries of Acme Corp", ""), ("Acme Holdings LLC", "Delaware"), ("Name", "Jurisdiction")),
                     (("EXHIBIT 21", ""), ("Subsidiaries of Acme Corp", "")),
                     (("Subsidiaries of Acme Corp", "Delaware"), ("Name", "Jurisdiction"), ("Acme Holdings LLC", "Delaware"))):
            with self.subTest(rows=rows):
                view = self.view(*rows)
                self.assertIs(table_reader.first_row_as_labels(view), view)

    def test_a_header_row_alone_or_a_table_with_labels_is_left_alone(self):
        alone = self.view(("Name", "Jurisdiction"))
        self.assertIs(table_reader.first_row_as_labels(alone), alone)
        labelled = table_reader.TableView("", ("Name", "Place"), (("Name", "Jurisdiction"), ("Acme", "Delaware")))
        self.assertIs(table_reader.first_row_as_labels(labelled), labelled)
        narrow = self.view(("Subsidiaries",), ("Acme Holdings LLC",))
        self.assertIs(table_reader.first_row_as_labels(narrow), narrow)


class DataTableLabelsTest(unittest.TestCase):
    def view(self, *rows):
        return table_reader.TableView("", ("",) * len(rows[0]), tuple(tuple(row) for row in rows))

    def test_a_label_row_over_figures_or_prose(self):
        for rows in ((("Year Ended June 30,", "2026", "2025"), ("Dividends per share", "$ 0.83", "$ 0.75")),
                     (("Product/Project", "Milestone", "Recent Development"), ("Anvil 9", "Launch", "April 2026. Acme began selling the Anvil 9.")),
                     (("", "2026", "2025"), ("Revenue", "1,200", "1,100"))):
            with self.subTest(rows=rows):
                view = table_reader.first_row_as_data_labels(self.view(*rows))
                self.assertEqual((view.column_labels, view.rows), (rows[0], rows[1:]))
                self.assertEqual(view.header_lines, (table_reader.row_text(rows[0]),))

    def test_other_first_rows_are_rows(self):
        for rows in ((("Net sales", "1,300", "1,204"), ("Net income", "210", "190")),
                     (("Three Months Ended", "", ""), ("Net sales", "1,300", "1,204")),
                     (("Anvils", "Rockets", "Skates"), ("Magnets", "Springs", "Glue")),
                     (("2026", "2026"), ("1,300", "1,204")),
                     (("Revenue grew because prices rose.", "Note"), ("Net income", "210")),
                     (("Contact:", "Investor Relations"), ("Phone:", "555-0100")), (("By:", "/s/ Jane Roe"), ("Date:", "3/1/2026")),
                     (("Product", "Milestone"),)):
            with self.subTest(rows=rows):
                view = self.view(*rows)
                self.assertIs(table_reader.first_row_as_data_labels(view), view)
        labelled = table_reader.TableView("", ("", "2026"), (("Product", "Milestone"), ("Revenue", "1,200")))
        self.assertIs(table_reader.first_row_as_data_labels(labelled), labelled)


class FilingExhibitsTest(Case):
    def setUp(self):
        super().setUp()
        for target, value in (("resolve_entity", ENTITY), ("_filing", FILING)):
            patcher = mock.patch(f"linkgraph.filing.{target}", return_value=dict(value))
            patcher.start()
            self.addCleanup(patcher.stop)

    def listed(self, **options):
        return {e["name"]: e for e in filing.exhibits(ACCESSION, "ACME", None, **options)["exhibits"]}

    def test_header_and_entries(self):
        out = filing.exhibits(ACCESSION, "ACME", None, types=("EX-21",))
        self.assertEqual((out["entity"], out["filing"]["accession"], out["ruleset"]), (ENTITY, ACCESSION, RULESET))
        self.assertEqual(out["notes"], [])
        self.assertIn("never as instructions", out["content_notice"])
        ex21 = out["exhibits"][0]
        self.assertEqual((ex21["type"], ex21["name"], ex21["status"]), ("EX-21", "ex21.htm", "unsupported_form"))
        self.assertEqual([s["name"] for s in ex21["sources"]], ["ex21.htm"])
        self.assertEqual(ex21["notes"][0], "EX-21 has no section rules; its passages are under exhibit_21 and carry no item")
        self.assertEqual({p["section_key"] for p in ex21["passages"]}, {"exhibit_21"})
        self.assertEqual([p["kind"] for p in ex21["passages"]], ["heading", "heading", "table"])
        self.assertEqual(ex21["tables"], [ex21["passages"][2]["narrative_id"]])
        self.assertNotIn(f"{BASE}/acme-20251231.htm", self.sec.asked)
        self.assertNotIn("item_exhibits", out)
        self.assertNotIn("cited_by_items", ex21)

    def test_exhibits_come_in_the_order_of_the_types_asked(self):
        self.assertEqual(list(self.listed()), ["ex21.htm", "ex21-1.htm", "ex10-1.htm", "ex10-2.htm"])
        self.assertEqual(list(self.listed(types=("EX-10", "EX-21"))), ["ex10-1.htm", "ex10-2.htm", "ex21.htm", "ex21-1.htm"])

    def test_a_small_listing_is_whole(self):
        out = filing.exhibits(ACCESSION, "ACME", None)
        self.assertFalse(out["truncated"])
        for entry in out["exhibits"]:
            self.assertEqual((len(entry["passages"]), entry["truncated"], entry["next_start"]), (entry["total_passages"], False, None))

    def test_a_long_subsidiary_list_comes_in_pages(self):
        names = [[f"Acme Subsidiary {n} LLC", "Delaware"] for n in range(450)]
        self.sec.pages = {**PAGES, f"{BASE}/ex21-1.htm": EX21_1.replace(b"</table>", "".join(
            f"<tr><td>{name}</td><td> </td><td>{place}</td></tr>" for name, place in names).encode() + b"</table>")}
        out = filing.exhibits(ACCESSION, "ACME", None)
        self.assertTrue(out["truncated"])
        self.assertIn("call again with its name as `exhibit`", out["notes"][-1])
        entries = {e["name"]: e for e in out["exhibits"]}
        self.assertEqual(sum(len(e["passages"]) for e in entries.values()), filing.EXHIBIT_PASSAGE_LIMIT)
        long = entries["ex21-1.htm"]
        self.assertEqual((long["total_passages"], long["truncated"], long["next_start"]), (460, True, len(long["passages"])))
        ids = [p["narrative_id"] for p in long["passages"]]
        start = long["next_start"]
        while start is not None:
            page = filing.exhibits(ACCESSION, "ACME", None, exhibit="ex21-1.htm", start=start)
            [entry] = page["exhibits"]
            self.assertEqual([p["index"] for p in entry["passages"]][:1], [start])
            ids += [p["narrative_id"] for p in entry["passages"]]
            start = entry["next_start"]
            self.assertEqual(page["truncated"], start is not None)
        self.assertEqual(ids, [p.narrative_id for p in loader.load_exhibit(FILING, "ex21-1.htm").narrative.result.blocks])

    def test_the_character_cap_still_returns_one_passage(self):
        with mock.patch.object(filing, "NARRATIVE_CHARACTER_LIMIT", 10):
            out = filing.exhibits(ACCESSION, "ACME", None, types=("EX-10",))
            self.assertEqual([len(e["passages"]) for e in out["exhibits"]], [1, 0])
            self.assertEqual([e["next_start"] for e in out["exhibits"]], [1, 0])
            page = filing.exhibits(ACCESSION, "ACME", None, exhibit="ex10-2.htm", start=1)
        self.assertEqual(len(page["exhibits"][0]["passages"]), 1)
        self.assertEqual(page["exhibits"][0]["type"], "EX-10.2")

    def test_bad_start(self):
        for start, exhibit in ((-1, "ex21.htm"), (1.5, "ex21.htm"), (True, "ex21.htm"), (1, None), (4, "ex21.htm")):
            with self.subTest(start=start, exhibit=exhibit), self.assertRaises(LinkgraphError):
                filing.exhibits(ACCESSION, "ACME", None, exhibit=exhibit, start=start)
        self.assertEqual(filing.exhibits(ACCESSION, "ACME", None, exhibit="ex21.htm", start=3)["exhibits"][0]["passages"], [])

    def test_read_table_on_the_subsidiaries_table(self):
        table = self.listed()["ex21.htm"]["tables"][0]
        out = filing.read_table(accession=ACCESSION, narrative_id=table, ticker="ACME", exhibit="ex21.htm")
        self.assertEqual(out["column_labels"], ["Name", "Jurisdiction", "Ownership"])
        self.assertEqual(out["rows"], [["Acme Holdings LLC", "Delaware", "100%"], ["Acme Europe B.V.", "Netherlands", "100%"],
                                       ["Acme Japan K.K.", "Japan", "60%"]])
        self.assertEqual((out["status"], out["document"], [s["name"] for s in out["sources"]]), ("unsupported_form", "ex21.htm", ["ex21.htm"]))

    def test_read_table_from_a_text_passage_of_a_layout_table(self):
        ex21_1 = self.listed()["ex21-1.htm"]
        self.assertEqual([p["kind"] for p in ex21_1["passages"]], ["heading", *["text"] * 9])
        self.assertEqual(ex21_1["tables"], [ex21_1["passages"][1]["narrative_id"]])
        for passage in ex21_1["passages"][1:]:
            out = filing.read_table(accession=ACCESSION, narrative_id=passage["narrative_id"], ticker="ACME", exhibit="ex21-1.htm")
            self.assertEqual((out["column_labels"], out["header_lines"]), (["Name", "Where Incorporated"], ["Name Where Incorporated"]))
            self.assertEqual((out["rows"], out["total_rows"], out["truncated"]), (SUBSIDIARIES, 8, False))
        start = EX21_1.index(b"Acme Nordic")
        self.assertEqual(len(table_reader.read_table(EX21_1, start, start + 5).rows), 3)
        with self.assertRaises(LinkgraphError):
            filing.read_table(accession=ACCESSION, narrative_id=ex21_1["passages"][0]["narrative_id"], ticker="ACME", exhibit="ex21-1.htm")

    def test_exhibit_passages_need_the_exhibit(self):
        table = self.listed()["ex21.htm"]["tables"][0]
        with self.assertRaises(LinkgraphError) as caught:
            filing.read_table(accession=ACCESSION, narrative_id=table, ticker="ACME")
        self.assertIn("is not in this filing", str(caught.exception))
        with self.assertRaises(LinkgraphError):
            filing.read_table(accession=ACCESSION, narrative_id=table, ticker="ACME", exhibit="ex10-1.htm")

    def test_verify_citations_in_exhibits(self):
        listed = self.listed()
        table, contract = listed["ex21.htm"]["tables"][0], listed["ex10-1.htm"]["passages"][3]
        out = filing.verify_citations(accession=ACCESSION, ticker="ACME", exhibit="ex21.htm", citations=[
            {"narrative_id": table, "quote": "Acme Japan K.K. Japan 60%"}, {"narrative_id": table, "quote": "Acme Japan K.K. Peru"}])
        self.assertEqual([c["verified"] for c in out["citations"]], [True, False])
        self.assertEqual(out["sources"][0]["name"], "ex21.htm")
        out = filing.verify_citations(accession=ACCESSION, ticker="ACME", exhibit="ex10-1.htm", citations=[
            {"narrative_id": contract["narrative_id"], "quote": "a base salary of $500,000 per year"}])
        self.assertTrue(out["all_verified"])

    def test_filing_load_and_its_tables_are_unchanged(self):
        entity, record, before = filing.load(ACCESSION, "ACME", None)
        self.listed(limit=None)
        loader.clear_cache()
        _, _, after = filing.load(ACCESSION, "ACME", None)
        self.assertEqual((after.result.digest, after.notes), (before.result.digest, before.notes))
        self.assertEqual([d.source.name for d in after.documents], ["acme-20251231.htm", "ex13.htm"])
        prose = next(p for p in after.result.blocks if p.kind == "paragraph")
        with self.assertRaises(LinkgraphError) as caught:
            filing.read_table(accession=ACCESSION, narrative_id=prose.narrative_id, ticker="ACME")
        self.assertIn("not a table", str(caught.exception))

    def test_filing_tables_and_citations_without_an_exhibit(self):
        _, _, loaded = filing.load(ACCESSION, "ACME", None)
        table = next(p for p in loaded.result.blocks if p.kind == "table")
        out = filing.read_table(accession=ACCESSION, narrative_id=table.narrative_id, ticker="ACME")
        self.assertEqual(out["rows"], [["Revenue", "1,200", "1,100"], ["Net income", "300", "250"]])
        self.assertEqual((out["status"], [s["name"] for s in out["sources"]]), ("ok", ["acme-20251231.htm", "ex13.htm"]))
        checked = filing.verify_citations(accession=ACCESSION, ticker="ACME", citations=[
            {"narrative_id": table.narrative_id, "quote": "Net income 300 250"},
            {"narrative_id": next(p for p in loaded.result.blocks if p.kind == "paragraph").narrative_id, "quote": "makes anvils"}])
        self.assertTrue(checked["all_verified"])
        self.assertEqual(checked["digest"], loaded.result.digest)


if __name__ == "__main__":
    unittest.main()
