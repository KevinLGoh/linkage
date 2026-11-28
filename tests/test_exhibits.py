"""Exhibits 21 and 10, loaded on request from a filing's own index, and the filing load they must leave unchanged. Nothing is fetched:
every SEC response comes from the pages below."""

import unittest
from unittest import mock

from linkgraph import filing
from linkgraph import loading as loader
from linkgraph import pipeline
from linkgraph.core.errors import LinkgraphError
from linkgraph.parsing.passages import RULESET
from linkgraph.parsing.text_index import TEXT_INDEX, build_text_index
from linkgraph.sources.sec import documents as listing

from .hand_hints import document_hints, in_place_of_edgartools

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

# Names and places with a spacer column and no figures: the block rules read this as a layout table, so its rows are text passages.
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

TYPED = b"                    SUBSIDIARIES OF THE REGISTRANT\n\n  Acme Holdings LLC          Delaware\n\n  Acme Europe B.V.           Netherlands\n"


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
    """The narrative of documents read straight through the pipeline, with the tests' stand-in for edgartools."""
    reads = [pipeline.read_document(raw, name, form, hints=document_hints(raw.decode(), form), sections=position == 0 and lead_section is None)
             for position, (name, raw) in enumerate(pairs)]
    return pipeline.read_filing(reads, form, lead_section=lead_section).narrative


class Case(unittest.TestCase):
    def setUp(self):
        loader.clear_cache()
        self.sec = FakeSec()
        for patcher in (mock.patch("linkgraph.sources.sec.transport.http_get", self.sec), in_place_of_edgartools()):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(loader.clear_cache)


class FilingLoadTest(Case):
    def test_exhibit_13_names_ignore_other_exhibits(self):
        self.assertEqual(listing.exhibit_13_names(INDEX), ["ex13.htm"])

    def test_load_reads_the_primary_document_and_ex13_only(self):
        loaded = loader.load(FILING)
        self.assertEqual([(d.source.name, d.source.role) for d in loaded.documents], [("acme-20251231.htm", "primary_html"), ("ex13.htm", "exhibit")])
        self.assertEqual(self.sec.asked, [f"{BASE}/acme-20251231.htm", f"{BASE}/{ACCESSION}-index.htm", f"{BASE}/ex13.htm"])
        expected = direct_narrative([("acme-20251231.htm", PRIMARY), ("ex13.htm", EX13)], "10-K")
        self.assertEqual(loaded.result.digest, expected.digest)
        self.assertEqual(set(loaded.by_id), {p.narrative_id for p in expected.blocks})

    def test_the_items_are_sections_and_the_ex13_has_none_of_its_own(self):
        loaded = loader.load(FILING)
        self.assertEqual(loaded.result.status, "ok")
        self.assertEqual([(s.key, s.document) for s in loaded.result.sections],
                         [("front_matter", "acme-20251231.htm"), ("item_1", "acme-20251231.htm"), ("item_7", "acme-20251231.htm"),
                          ("exhibit_other", "ex13.htm")])
        self.assertEqual({p.section_key for p in loaded.result.blocks if p.document == "ex13.htm"}, {"exhibit_other"})

    def test_a_filing_with_too_little_under_an_expected_item_says_so(self):
        self.assertTrue(any("no content was found for" in note and "item_8" in note for note in loader.load(FILING).notes))

    def test_a_filing_with_no_primary_document_is_refused(self):
        with self.assertRaisesRegex(LinkgraphError, "no primary document"):
            loader.load({**FILING, "primary_document": None})


class ExhibitNamesTest(unittest.TestCase):
    def test_types_take_their_numbered_parts_in_page_order(self):
        self.assertEqual(listing.exhibit_names(INDEX, ("EX-21", "EX-10")), [
            ("EX-10.1", "ex10-1.htm"), ("EX-10.2", "ex10-2.htm"), ("EX-10.4", "ex10-4.htm"),
            ("EX-21", "ex21.htm"), ("ex-21.1", "ex21-1.htm"), ("EX-21", "ex21.htm")])

    def test_a_row_holding_a_nested_table_is_skipped_and_later_rows_still_read(self):
        # The index reader keeps only the inner table's row there, as it does for the corpus fetcher.
        self.assertEqual(listing.exhibit_names(INDEX, ("EX-99",)), [])
        self.assertEqual(listing.exhibit_names(INDEX, ("EX-21",))[-1], ("EX-21", "ex21.htm"))

    def test_no_document_table(self):
        self.assertEqual(listing.exhibit_names(b"<html><p>nothing</p></html>", ("EX-21",)), [])
        self.assertFalse(listing.has_document_table(b"<html><p>nothing</p></html>"))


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
            self.assertEqual((result.status, result.form), ("no_sections", exhibit.type))
            self.assertEqual([(d.source.name, d.source.role) for d in exhibit.narrative.documents], [(exhibit.name, "exhibit")])
            self.assertTrue(result.blocks)
            self.assertEqual(set(exhibit.narrative.by_id), {p.narrative_id for p in result.blocks})

    def test_passages_are_those_of_the_exhibit_read_alone(self):
        ex21 = next(e for e in loader.load_exhibits(FILING, ("EX-21",)).exhibits if e.name == "ex21.htm")
        expected = direct_narrative([("ex21.htm", EX21)], "EX-21", ("exhibit_21", "EX-21"))
        self.assertEqual(ex21.narrative.result.digest, expected.digest)
        self.assertEqual([p.kind for p in ex21.narrative.result.blocks], ["heading", "heading", "table"])

    def test_passages_sit_under_the_exhibit_section_with_unchanged_identifiers(self):
        for exhibit in loader.load_exhibits(FILING).exhibits:
            result = exhibit.narrative.result
            key = "exhibit_21" if exhibit.type.upper().startswith("EX-21") else "exhibit_10"
            with self.subTest(exhibit=exhibit.name):
                self.assertEqual([(s.key, s.title, s.method) for s in result.sections], [(key, exhibit.type, "structural")])
                self.assertEqual({(p.section_key, p.section_role, p.heading_path[0]) for p in result.blocks}, {(key, "content", exhibit.type)})
                plain = pipeline.read_filing([exhibit.narrative.documents[0].read], exhibit.type).narrative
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
            self.assertEqual([d.read.index.digest for d in loaded.documents], [d.read.index.digest for d in before.documents])
        self.assertIs(cached, after_exhibits)


class PlainTextExhibitTest(Case):
    """An exhibit named .txt is indexed line by line. Its lines are its passages, and no table of it is read into columns."""

    def setUp(self):
        super().setUp()
        index = INDEX.replace(b"<td>ex21.htm</td><td>EX-21</td><td>9 KB</td></tr>\n  <tr><td>8</td>",
                              b"<td>ex21.txt</td><td>EX-21</td><td>9 KB</td></tr>\n  <tr><td>8</td>")
        self.assertIn(b"ex21.txt", index)
        self.sec.pages = {**PAGES, f"{BASE}/{ACCESSION}-index.htm": index, f"{BASE}/ex21.txt": TYPED}
        for target, value in (("resolve_entity", ENTITY), ("_filing", FILING)):
            patcher = mock.patch(f"linkgraph.filing.{target}", return_value=dict(value))
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_each_line_with_text_is_a_block_at_its_exact_place(self):
        index = build_text_index(TYPED, "ex21.txt")
        text = TYPED.decode()
        self.assertEqual((index.index, index.characters, index.tables, index.anchors), (TEXT_INDEX, len(text), (), ()))
        self.assertEqual([block.text for block in index.blocks],
                         ["SUBSIDIARIES OF THE REGISTRANT", "Acme Holdings LLC Delaware", "Acme Europe B.V. Netherlands"])
        self.assertEqual([text[block.start:block.end] for block in index.blocks],
                         ["SUBSIDIARIES OF THE REGISTRANT", "Acme Holdings LLC          Delaware", "Acme Europe B.V.           Netherlands"])
        self.assertEqual(len({block.block_id for block in index.blocks}), 3)
        self.assertEqual(build_text_index(TYPED, "other.txt").digest, index.digest)

    def test_its_lines_are_passages_that_can_be_cited_and_it_has_no_tables(self):
        [typed] = [e for e in filing.exhibits(ACCESSION, "ACME", None, types=("EX-21",))["exhibits"] if e["name"] == "ex21.txt"]
        self.assertEqual(([p["text"] for p in typed["passages"]][1], typed["tables"], typed["status"]), ("Acme Holdings LLC Delaware", [], "no_sections"))
        line = typed["passages"][1]["narrative_id"]
        checked = filing.verify_citations(accession=ACCESSION, ticker="ACME", exhibit="ex21.txt", citations=[
            {"narrative_id": line, "quote": "Acme Holdings LLC Delaware"}, {"narrative_id": line, "quote": "Acme Holdings LLC Nevada"}])
        self.assertEqual([c["verified"] for c in checked["citations"]], [True, False])
        with self.assertRaisesRegex(LinkgraphError, "plain-text document, whose tables are not read into columns"):
            filing.read_table(accession=ACCESSION, narrative_id=line, ticker="ACME", exhibit="ex21.txt")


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
        self.assertEqual((ex21["type"], ex21["name"], ex21["status"]), ("EX-21", "ex21.htm", "no_sections"))
        self.assertEqual([s["name"] for s in ex21["sources"]], ["ex21.htm"])
        self.assertEqual({p["section_key"] for p in ex21["passages"]}, {"exhibit_21"})
        self.assertEqual([p["kind"] for p in ex21["passages"]], ["heading", "heading", "table"])
        self.assertEqual(ex21["tables"], [ex21["passages"][2]["narrative_id"]])
        self.assertNotIn(f"{BASE}/acme-20251231.htm", self.sec.asked)
        for dropped in ("item_exhibits", "item_link_bases", "named_outside_items"):
            self.assertNotIn(dropped, out)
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
        self.assertEqual((out["column_labels"], out["header_lines"], out["headers_from"]),
                         (["Name", "Jurisdiction", "Ownership"], ["Name Jurisdiction Ownership"], "edgartools"))
        self.assertEqual(out["rows"], [["Acme Holdings LLC", "Delaware", "100%"], ["Acme Europe B.V.", "Netherlands", "100%"],
                                       ["Acme Japan K.K.", "Japan", "60%"]])
        self.assertEqual((out["status"], out["document"], [s["name"] for s in out["sources"]]), ("no_sections", "ex21.htm", ["ex21.htm"]))
        for dropped in ("scales", "scale_source", "scale_exceptions", "currency", "label_blocks", "columns_outside_scale", "warnings",
                        "column_labels_carried_from", "mid_table_headings"):
            self.assertNotIn(dropped, out)

    def test_read_table_from_a_text_passage_of_a_layout_table(self):
        ex21_1 = self.listed()["ex21-1.htm"]
        self.assertEqual([p["kind"] for p in ex21_1["passages"]], ["heading", *["text"] * 9])
        self.assertEqual(ex21_1["tables"], [ex21_1["passages"][1]["narrative_id"]])
        for passage in ex21_1["passages"][1:]:
            out = filing.read_table(accession=ACCESSION, narrative_id=passage["narrative_id"], ticker="ACME", exhibit="ex21-1.htm")
            self.assertEqual((out["column_labels"], out["header_lines"]), (["Name", "Where Incorporated"], ["Name Where Incorporated"]))
            self.assertEqual((out["rows"], out["total_rows"], out["truncated"]), (SUBSIDIARIES, 8, False))
        with self.assertRaises(LinkgraphError):
            filing.read_table(accession=ACCESSION, narrative_id=ex21_1["passages"][0]["narrative_id"], ticker="ACME", exhibit="ex21-1.htm")

    def test_with_no_header_named_every_row_is_a_row(self):
        table = self.listed()["ex21.htm"]["tables"][0]
        loader.clear_cache()
        nothing = mock.patch("linkgraph.structured.edgartools.document_hints", lambda text, form: (None, None))
        with nothing:
            out = filing.read_table(accession=ACCESSION, narrative_id=table, ticker="ACME", exhibit="ex21.htm")
        self.assertEqual((out["headers_from"], out["header_lines"], out["column_labels"], out["total_rows"]), ("none", [], ["", "", ""], 4))
        self.assertEqual(out["rows"][0], ["Name", "Jurisdiction", "Ownership"])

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
            {"narrative_id": table, "quote": "Acme Japan K.K. Japan 60%"}, {"narrative_id": table, "quote": "Acme Japan K.K. Peru"},
            {"narrative_id": table, "quote": "Name Jurisdiction Ownership"}])
        self.assertEqual([c["verified"] for c in out["citations"]], [True, False, True])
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
