"""One document read end to end with hand-made hints, so it runs without edgartools."""

import unittest
from unittest import mock

from linkgraph import pipeline
from linkgraph.core.errors import LinkgraphError
from linkgraph.structured import edgartools
from linkgraph.structured.edgartools import SectionHint, SectionHints, TableHint, TableHints

from .test_section_join import ITEMS, filing_html, opening
from linkgraph.parsing import build_index

CUSTOMERS = ("<table><tr><td>Customer</td><td>2025</td><td>2024</td></tr><tr><td>Acme Ltd.</td><td>12%</td><td>11%</td></tr>"
             "<tr><td>Bolt Inc.</td><td>10%</td><td>9%</td></tr></table>")


def raw_filing() -> bytes:
    return filing_html().replace(b"<p style=\"font-weight:bold\">SIGNATURES</p>", CUSTOMERS.encode() + b"<p style=\"font-weight:bold\">SIGNATURES</p>")


def hints_for(raw: bytes):
    index = build_index(raw, "a10k.htm")
    sections = SectionHints("edgartools", "6.4.0", "10-K", tuple(
        SectionHint(f"part_i_item_{number.lower()}", "toc", anchor, opening(index, f"Item {number}. ")) for number, _, anchor in ITEMS))
    contents = tuple((f"Item {number}.", title, str(page)) for page, (number, title, _) in enumerate(ITEMS, 3))
    tables = TableHints("edgartools", "6.4.0", (TableHint(0, (), contents, (), None, "TABLE_OF_CONTENTS"),
                                                TableHint(1, (("Customer", "2025", "2024"),), (("Acme Ltd.", "12%", "11%"), ("Bolt Inc.", "10%", "9%")), (),
                                                          "Largest customers", "FINANCIAL")))
    return sections, tables


class ReadingADocument(unittest.TestCase):
    def setUp(self):
        self.raw = raw_filing()
        self.read = pipeline.read_document(self.raw, "a10k.htm", "10-K", hints=hints_for(self.raw))

    def test_the_narrative_has_edgartools_sections_and_the_index_words(self):
        filing = pipeline.read_filing([self.read], "10-K")
        self.assertEqual(filing.narrative.status, "ok")
        self.assertEqual(sorted({p.section_key for p in filing.narrative.blocks}), ["front_matter", "item_1", "item_1a", "item_7", "item_8"])
        self.assertIs(filing.read_of("a10k.htm"), self.read)

    def test_a_table_passage_is_viewed_with_the_header_edgartools_names(self):
        filing = pipeline.read_filing([self.read], "10-K")
        passage = [p for p in filing.narrative.blocks if p.kind == "table"][-1]      # the first is the contents page
        shown = self.read.view_at(passage.start, passage.end)
        self.assertEqual((shown.title, shown.header_lines, shown.rows),
                         ("Largest customers", ("Customer 2025 2024",), (("Acme Ltd.", "12%", "11%"), ("Bolt Inc.", "10%", "9%"))))
        self.assertEqual(len(self.read.view_at(passage.start, passage.end, find_header=False).rows), 3)
        self.assertEqual(len(list(self.read.views())), 2)

    def test_with_no_table_hints_every_row_is_a_row(self):
        read = pipeline.read_document(self.raw, "a10k.htm", "10-K", hints=(hints_for(self.raw)[0], None))
        self.assertEqual([len(shown.rows) for shown in read.views()], [4, 3])

    def test_an_exhibit_is_read_with_no_sections(self):
        read = pipeline.read_document(self.raw, "ex21.htm", "10-K", hints=hints_for(self.raw), sections=False)
        filing = pipeline.read_filing([read], "10-K", lead_section=("exhibit_21", "EX-21"))
        self.assertEqual(({p.section_key for p in filing.narrative.blocks}, filing.narrative.status), ({"exhibit_21"}, "no_sections"))


class AskingEdgartools(unittest.TestCase):
    def test_a_missing_library_is_an_error_and_not_a_document_without_sections(self):
        with mock.patch.object(edgartools, "document_hints", side_effect=edgartools.NotInstalled("edgartools is not installed")):
            with self.assertRaises(LinkgraphError):
                pipeline.read_document(raw_filing(), "a10k.htm", "10-K")

    def test_a_document_edgartools_cannot_read_is_read_without_it_and_says_so(self):
        with mock.patch.object(edgartools, "document_hints", side_effect=ValueError("no tree")):
            read = pipeline.read_document(raw_filing(), "a10k.htm", "10-K")
        self.assertEqual((read.sections, read.tables), (None, None))
        self.assertIn("edgartools could not read", read.notes[0])
        self.assertEqual(pipeline.read_filing([read], "10-K").narrative.status, "no_sections")


if __name__ == "__main__":
    unittest.main()
