"""Sections on the source index: edgartools' sections placed on blocks, with hand-made hints, and the document they make."""

import unittest

from linkgraph.parsing import build_index
from linkgraph.parsing.document import narrative
from linkgraph.structured import section_join
from linkgraph.structured.edgartools import SectionHint, SectionHints

LONG = ("The Company designs and sells widgets to customers in many markets, and it describes its products, its customers and its "
        "competition in the paragraphs that follow this one. ") * 3
ITEMS = (("1", "Business", "i1"), ("1A", "Risk Factors", "i1a"),
         ("7", "Management's Discussion and Analysis of Financial Condition and Results of Operations", "i7"),
         ("8", "Financial Statements and Supplementary Data", "i8"))


def filing_html(signatures: bool = True) -> bytes:
    contents = "".join(f'<tr><td><a href="#{anchor}">Item {number}.</a></td><td><a href="#{anchor}">{title}</a></td><td>{page}</td></tr>'
                       for page, (number, title, anchor) in enumerate(ITEMS, 3))
    body = "".join(f'<div id="{anchor}"></div><p style="font-weight:bold">Item {number}. {title}</p><p>{LONG}</p>'
                   f'<p style="font-weight:bold;font-style:italic">A heading under item {number}</p><p>{LONG}</p>'
                   for number, title, anchor in ITEMS)
    end = '<p style="font-weight:bold">SIGNATURES</p><p>Pursuant to the requirements of the Act, the registrant has signed.</p>' if signatures else ""
    return (f'<html><body><p style="text-align:center"><b>FORM 10-K</b></p><table>{contents}</table>{body}{end}</body></html>').encode()


def hints(*found: SectionHint, form: str = "10-K") -> SectionHints:
    return SectionHints("edgartools", "6.4.0", form, tuple(found), (("lxml", "6.2.0"),))


def opening(index, text: str) -> str:
    at = next(i for i, block in enumerate(index.blocks) if block.text.startswith(text))
    return section_join.alnum("".join(block.text for block in index.blocks[at:at + 3]))[:48]


class Placing(unittest.TestCase):
    def setUp(self):
        self.index = build_index(filing_html(), "a10k.htm")
        self.found = hints(*(SectionHint(f"part_i_item_{number.lower()}", "toc", anchor, opening(self.index, f"Item {number}. "))
                             for number, _, anchor in ITEMS),
                           SectionHint("signatures", "pattern", None, opening(self.index, "SIGNATURES")),
                           SectionHint("exhibit_index", "pattern", None, ""))

    def test_each_item_is_placed_on_its_heading_by_its_anchor_and_text(self):
        joined = section_join.join(self.index, self.found)
        self.assertEqual([(s.key, s.item, s.method) for s in joined.sections],
                         [("item_1", "1", "anchor_text_confirmed"), ("item_1a", "1A", "anchor_text_confirmed"),
                          ("item_7", "7", "anchor_text_confirmed"), ("item_8", "8", "anchor_text_confirmed"),
                          ("signatures", None, "text_unique")])
        self.assertEqual([self.index.blocks[s.start_order].text[:8] for s in joined.sections[:4]], [f"Item {n}. "[:8] for n, _, _ in ITEMS])
        self.assertEqual([row.mapping_method for row in joined.rows][-1], "not_an_item")
        self.assertEqual(joined.warnings, ())

    def test_the_passages_take_their_sections_and_heading_paths(self):
        joined = section_join.join(self.index, self.found)
        document = narrative([self.index], form="10-K", sections=joined.sections)
        self.assertEqual(document.status, "ok")
        self.assertEqual(document.blocks[0].section_key, "front_matter")
        under = [p for p in document.blocks if p.section_key == "item_7"]
        self.assertEqual(under[0].heading_path, (ITEMS[2][1].join(("Item 7. ", "")),))
        self.assertEqual(under[-1].heading_path, ("Item 7. " + ITEMS[2][1], "A heading under item 7"))
        self.assertEqual(document.blocks[-1].section_key, "signatures")
        self.assertEqual(sorted({p.section_key for p in document.blocks}), ["front_matter", "item_1", "item_1a", "item_7", "item_8", "signatures"])

    def test_a_section_that_cannot_be_found_is_listed_and_its_passages_stay_with_the_one_before(self):
        lost = hints(SectionHint("part_i_item_1", "toc", "i1", opening(self.index, "Item 1. ")),
                     SectionHint("part_ii_item_7", "toc", "nowhere", "Thistextisnotinthedocumentatall"))
        joined = section_join.join(self.index, lost)
        self.assertEqual([s.key for s in joined.sections], ["item_1"])
        self.assertEqual([w["code"] for w in joined.warnings], ["section_unresolved"])
        document = narrative([self.index], form="10-K", sections=joined.sections)
        self.assertNotIn("item_7", {p.section_key for p in document.blocks})
        self.assertEqual(len(document.blocks), len(narrative([self.index], form="10-K").blocks))

    def test_no_sections_keeps_every_passage_under_front_matter(self):
        document = narrative([self.index], form="10-K")
        self.assertEqual((document.status, {p.section_key for p in document.blocks}), ("no_sections", {"front_matter"}))

    def test_passage_ids_do_not_depend_on_the_sections(self):
        joined = section_join.join(self.index, self.found)
        with_sections = narrative([self.index], form="10-K", sections=joined.sections)
        without = narrative([self.index], form="10-K")
        self.assertEqual([p.narrative_id for p in with_sections.blocks], [p.narrative_id for p in without.blocks])

    def test_a_second_weaker_naming_of_an_item_is_passed_over(self):
        twice = hints(SectionHint("part_i_item_1", "toc", "i1", opening(self.index, "Item 1. ")),
                      SectionHint("business", "pattern", None, opening(self.index, "Item 1A. ")))
        joined = section_join.join(self.index, twice)
        self.assertEqual([(row.mapping_method) for row in joined.rows], ["anchor_text_confirmed", "repeated"])


class Keys(unittest.TestCase):
    def test_item_names_take_the_projects_spelling(self):
        for name, form, key in (("part_ii_item_7a", "10-K", "item_7a"), ("part_ii_item_1a", "10-Q", "part_ii_item_1a"),
                                ("item_502", "8-K", "item_5_02"), ("mda", "10-K", "item_7"), ("item_5", "20-F", "item_5")):
            self.assertEqual(section_join.section_key(section_join.item_of(name, form), form)[0], key)
        self.assertIsNone(section_join.item_of("exhibit_index", "10-K"))

    def test_an_exhibit_read_on_its_own_takes_its_lead_section(self):
        index = build_index(f"<html><body><p><b>Subsidiaries</b></p><p>{LONG}</p></body></html>".encode(), "ex21.htm")
        document = narrative([index], form="10-K", lead_section=("exhibit_21", "EX-21"))
        self.assertEqual({p.section_key for p in document.blocks}, {"exhibit_21"})


if __name__ == "__main__":
    unittest.main()
