"""The join of edgartools' section names to local blocks, with hand-made hints, so it runs without edgartools."""

import unittest
from unittest import mock

from linkgraph.core.errors import LinkgraphError
from linkgraph.core.refs import Document, FilingId
from linkgraph.documents import loader
from linkgraph.documents.blocks import extract
from linkgraph.documents.passages import extract_narrative
from linkgraph.structured import sections
from linkgraph.structured.edgartools import SectionHint, SectionHints

FILING = FilingId("0000000001", "0000000001-26-000001")
LONG = ("The Company designs and sells widgets to customers in many markets, and it describes its products, its customers and its "
        "competition in the paragraphs that follow this one. ") * 4
ITEMS = (("1", "Business", "i1"), ("1A", "Risk Factors", "i1a"),
         ("7", "Management's Discussion and Analysis of Financial Condition and Results of Operations", "i7"),
         ("8", "Financial Statements and Supplementary Data", "i8"))
OPENINGS = {"1": "Item1BusinessTheCompanydesignsandsellswidgetstoc", "1A": "Item1ARiskFactorsTheCompanydesignsandsellswidget",
            "7": "Item7ManagementsDiscussionandAnalysisofFinancial", "8": "Item8FinancialStatementsandSupplementaryDataTheC"}


def filing_html() -> bytes:
    contents = "".join(f'<tr><td><a href="#{anchor}">Item {number}.</a></td><td><a href="#{anchor}">{title}</a></td><td>{page}</td></tr>'
                       for page, (number, title, anchor) in enumerate(ITEMS, 3))
    body = "".join(f'<div id="{anchor}"></div><p style="font-weight:bold">Item {number}. {title}</p><p>{LONG}</p><p>{LONG}</p>'
                   for number, title, anchor in ITEMS)
    return (f'<html><body><p style="text-align:center"><b>FORM 10-K</b></p><p style="text-align:center"><b>TABLE OF CONTENTS</b></p>'
            f'<table>{contents}</table><p style="text-align:center"><b>PART I</b></p>{body}</body></html>').encode()


def hint(name: str, number: str, anchor: str | None, method: str = "toc", opening: str | None = None) -> SectionHint:
    return SectionHint(name, method, anchor, OPENINGS[number] if opening is None else opening)


ALL = (hint("part_i_item_1", "1", "i1"), hint("part_i_item_1a", "1A", "i1a"), hint("part_ii_item_7", "7", "i7"),
       hint("part_ii_item_8", "8", "i8"))


def with_decoy(anchor: str) -> bytes:
    """The filing with a cover page ahead of it whose first paragraph carries `anchor` too, far from any item's text."""
    cover = f'<p id="{anchor}">Cover page</p>' + "".join(f"<p>Cover paragraph {n} of the filing, which says nothing of any item.</p>"
                                                         for n in range(30))
    return filing_html().replace(b"<body>", f"<body>{cover}".encode(), 1)


def joined(hints, version: str = "6.4.0", form: str = "10-K", raw: bytes | None = None, dependencies=()):
    raw = filing_html() if raw is None else raw
    document = extract(Document.of("https://www.sec.gov/Archives/edgar/data/1/x.htm", "x.htm", raw, FILING), role="primary_html")
    narrative = extract_narrative([document], form=form)
    result = sections.join(content=raw, document=document, sections=narrative.sections, texts=sections.block_texts(raw),
                           hints=SectionHints("edgartools", version, form, tuple(hints), dependencies))
    return result, document, narrative


def codes(result) -> list[str]:
    return [warning["code"] for warning in result.warnings]


class Agreement(unittest.TestCase):
    def test_each_section_maps_to_the_local_sections_first_block(self):
        result, document, narrative = joined(ALL)
        starts = {section.key: section for section in narrative.sections}
        self.assertEqual([row.agreement for row in result.rows], ["same_block"] * 4)
        self.assertEqual([row.mapping_method for row in result.rows], ["anchor_text_confirmed"] * 4)
        self.assertEqual([row.local_section for row in result.rows], ["item_1", "item_1a", "item_7", "item_8"])
        for row in result.rows:
            block = document.blocks[row.block_order]
            self.assertEqual((row.block_id, row.byte_start, row.byte_end), (block.block_id, block.span.start, block.span.end))
            self.assertEqual(row.block_id, starts[row.local_section].start_block_id)
        self.assertEqual((result.warnings, result.local_only, result.notes), ((), (), ()))

    def test_the_location_is_a_span_of_the_original_bytes(self):
        result, _, _ = joined(ALL)
        raw = filing_html()
        for row, (number, _, _) in zip(result.rows, ITEMS):
            self.assertIn(f"Item {number}.".encode(), raw[row.byte_start:row.byte_end])

    def test_text_alone_locates_a_section_with_no_anchor(self):
        result, _, _ = joined([hint("mda", "7", None, "pattern")])
        row = result.rows[0]
        self.assertEqual((row.item, row.mapping_method, row.agreement, row.anchor_matches), ("7", "text_unique", "same_block", None))

    def test_an_anchor_whose_text_is_not_found_keeps_the_anchors_block(self):
        result, _, _ = joined([hint("part_ii_item_7", "7", "i7", opening="Nothingthatappearsinthefiling")])
        self.assertEqual(result.rows[0].mapping_method, "anchor_only")
        self.assertEqual(result.rows[0].anchor_tag, 0)

    def test_of_several_tags_with_the_anchor_the_first_the_text_confirms_is_used(self):
        result, document, narrative = joined([hint("part_ii_item_7", "7", "i7")], raw=with_decoy("i7"))
        row = result.rows[0]
        self.assertEqual((row.anchor_matches, row.anchor_tag, row.mapping_method), (2, 1, "duplicate_anchor_text_confirmed"))
        self.assertEqual((row.agreement, row.anchor_to_block), ("same_block", 0))
        self.assertEqual(row.block_id, next(s.start_block_id for s in narrative.sections if s.key == "item_7"))

    def test_of_several_tags_none_confirmed_the_first_is_kept(self):
        result, _, _ = joined([hint("part_ii_item_7", "7", "i7", opening="Nothingthatappearsinthefiling")], raw=with_decoy("i7"))
        row = result.rows[0]
        self.assertEqual((row.anchor_matches, row.anchor_tag, row.mapping_method, row.block_order), (2, 0, "duplicate_anchor_only", 0))

    def test_text_as_near_before_the_anchor_as_after_it_is_taken_after(self):
        # The same paragraph closes Item 7 and opens Item 8, one block either side of Item 8's heading.
        result, document, narrative = joined([hint("part_ii_item_8", "8", "i8", opening=sections.alnum(LONG)[:48])])
        row = result.rows[0]
        start = next(s.start_order for s in narrative.sections if s.key == "item_8")
        self.assertEqual((row.block_order, row.anchor_to_block, row.delta_blocks, row.local_section_there), (start + 1, 1, 1, "item_8"))


class Disagreement(unittest.TestCase):
    def test_a_different_start_is_a_warning_with_its_size_and_changes_no_passage(self):
        _, _, before = joined(ALL)
        result, document, narrative = joined([hint("part_ii_item_7", "7", "i8", opening=OPENINGS["8"])])
        row = result.rows[0]
        self.assertEqual((row.agreement, row.local_section, row.local_section_there), ("different_block", "item_7", "item_8"))
        self.assertEqual(row.delta_blocks, 3)
        self.assertEqual(row.delta_bytes, document.blocks[row.block_order].span.start - document.blocks[row.block_order - 3].span.start)
        warning = next(w for w in result.warnings if w["code"] == "section_start_differs")
        self.assertEqual((warning["item"], warning["delta_blocks"], warning["delta_bytes"]), ("7", 3, row.delta_bytes))
        self.assertEqual(narrative.digest, before.digest)
        self.assertEqual([(p.narrative_id, p.section_key) for p in narrative.blocks], [(p.narrative_id, p.section_key) for p in before.blocks])

    def test_an_item_only_one_parser_has_is_a_warning_each_way(self):
        result, _, _ = joined([*ALL[:3], hint("part_ii_item_9a", "8", None, "pattern", opening=OPENINGS["8"])])
        self.assertEqual(sorted(codes(result)), ["section_only_in_edgartools", "section_only_local"])
        self.assertEqual(result.rows[-1].agreement, "no_local_section")
        self.assertEqual(result.rows[-1].local_section_there, "item_8")
        self.assertEqual([entry["item"] for entry in result.local_only], ["8"])

    def test_a_section_that_cannot_be_found_is_unresolved_and_noted(self):
        result, _, _ = joined([hint("part_ii_item_7", "7", None, "pattern", opening="Nothingthatappearsinthefiling")])
        row = result.rows[0]
        self.assertEqual((row.mapping_method, row.agreement, row.block_id, row.delta_blocks), ("unresolved", "unresolved", None, None))
        self.assertIn("section_unresolved", codes(result))
        self.assertTrue(any("unresolved" in note for note in result.notes))

    def test_sections_that_share_an_anchor_are_flagged(self):
        result, _, _ = joined([hint("part_ii_item_7", "7", "i7"), hint("part_ii_item_8", "8", "i7")])
        self.assertEqual([row.anchor_shared_by for row in result.rows], [2, 2])
        self.assertEqual(codes(result).count("anchor_shared"), 2)

    def test_a_weaker_second_detection_of_an_item_is_left_out(self):
        result, _, _ = joined([hint("part_ii_item_7", "7", "i7"), hint("mda", "7", None, "pattern")])
        self.assertEqual([row.external_section for row in result.rows], ["part_ii_item_7"])


class Record(unittest.TestCase):
    def test_the_digest_is_the_same_on_a_rerun_and_changes_with_the_library_version(self):
        first, _, _ = joined(ALL)
        again, _, _ = joined(ALL)
        other, _, _ = joined(ALL, version="6.4.1")
        self.assertEqual(first.digest, again.digest)
        self.assertNotEqual(first.digest, other.digest)
        mapping = first.to_mapping()
        self.assertEqual((mapping["mapper"], mapping["source"], mapping["source_version"]), ("section_join_v2", "edgartools", "6.4.0"))
        self.assertEqual((mapping["block_ruleset"], mapping["narrative_ruleset"]), ("unstructured_v3", "narrative_v3"))

    def test_the_dependency_versions_are_recorded_and_enter_the_digest(self):
        first, _, _ = joined(ALL, dependencies=(("lxml", "6.2.0"), ("pandas", "3.1.1")))
        other, _, _ = joined(ALL, dependencies=(("lxml", "6.1.3"), ("pandas", "3.1.1")))
        self.assertEqual(first.to_mapping()["source_dependencies"], {"lxml": "6.2.0", "pandas": "3.1.1"})
        self.assertNotEqual(first.digest, other.digest)
        self.assertEqual(joined(ALL)[0].to_mapping()["source_dependencies"], {})

    def test_block_texts_from_another_parse_are_refused(self):
        raw = filing_html()
        document = extract(Document.of("https://www.sec.gov/Archives/edgar/data/1/x.htm", "x.htm", raw, FILING), role="primary_html")
        with self.assertRaises(LinkgraphError):
            sections.join(content=raw, document=document, sections=(), texts=["one block"], hints=SectionHints("edgartools", "6.4.0", "10-K", ()))


BASE = "https://www.sec.gov/Archives/edgar/data/1/000000000126000001"
RECORD = {"cik": "0000000001", "accession": "0000000001-26-000001", "form": "10-K", "primary_document": "x.htm"}
INDEX = b"""<html><body><table class="tableFile" summary="Document Format Files">
<tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>
<tr><td>1</td><td>10-K</td><td>x.htm</td><td>10-K</td><td>1 MB</td></tr>
<tr><td>2</td><td>ANNUAL REPORT</td><td>ex13.htm</td><td>EX-13</td><td>1 MB</td></tr></table></body></html>"""
EX13 = (f"<html><body><p><b>Item 7. Management's Discussion and Analysis of Financial Condition and Results of Operations</b></p>"
        f"<p>{LONG}</p><p>{LONG}</p></body></html>").encode()


def pages(primary: bytes | None = None) -> dict[str, bytes]:
    return {f"{BASE}/x.htm": filing_html() if primary is None else primary, f"{BASE}/0000000001-26-000001-index.htm": INDEX,
            f"{BASE}/ex13.htm": EX13}


class ThroughTheLoader(unittest.TestCase):
    """`join_filing` on a filing with an EX-13, every SEC response coming from the pages above."""

    def setUp(self):
        loader.clear_cache()
        self.addCleanup(loader.clear_cache)
        hints = mock.patch.object(sections._edgartools, "section_hints", return_value=SectionHints("edgartools", "6.4.0", "10-K", ALL))
        self.hints = hints.start()
        self.addCleanup(hints.stop)

    def served(self, responses):
        patch = mock.patch("linkgraph.sources.sec.transport.http_get", side_effect=lambda url, **_: responses[url])
        patch.start()
        self.addCleanup(patch.stop)

    def test_only_the_primary_documents_sections_are_joined(self):
        self.served(pages())
        result = sections.join_filing(RECORD)
        narrative = loader.load(RECORD).result
        self.assertEqual({section.document for section in narrative.sections}, {"x.htm", "ex13.htm"})
        self.assertEqual((result.document, result.form), ("x.htm", "10-K"))
        self.assertEqual([(row.local_section, row.agreement, row.local_candidates) for row in result.rows],
                         [("item_1", "same_block", 1), ("item_1a", "same_block", 1), ("item_7", "same_block", 1), ("item_8", "same_block", 1)])
        self.assertEqual(result.warnings, ())
        own, _, _ = joined(ALL)
        self.assertEqual([row.to_mapping() for row in result.rows], [row.to_mapping() for row in own.rows])

    def test_edgartools_is_given_the_characters_the_local_parser_read(self):
        self.served(pages())
        sections.join_filing(RECORD)
        self.hints.assert_called_once_with(filing_html().decode(), "10-K")

    def test_a_document_that_changed_between_the_two_reads_is_refused(self):
        responses = pages()
        self.served(responses)
        loader.load(RECORD)
        responses[f"{BASE}/x.htm"] = filing_html().replace(b"widgets", b"gadgets")
        with self.assertRaisesRegex(LinkgraphError, "changed while it was being read"):
            sections.join_filing(RECORD)


class Names(unittest.TestCase):
    def test_both_parsers_names_reach_one_spelling(self):
        cases = {("part_ii_item_7", "10-K"): "7", ("item_7", "10-K"): "7", ("mda", "10-K"): "7", ("item_1a", "10-K"): "1A",
                 ("part_ii_item_1a", "10-Q"): "II-1A", ("part_i_item_2", "10-Q"): "I-2", ("item_502", "8-K"): "5.02",
                 ("item_5_02", "8-K"): "5.02", ("item_5", "8-K"): "5", ("front_matter", "10-K"): None, ("signatures", "10-K"): None,
                 ("exhibit_21", "10-K"): None}
        for (name, form), item in cases.items():
            self.assertEqual(sections.item_of(name, form), item, name)

    def test_an_anchor_is_found_on_a_tag_and_never_in_text(self):
        content = b'<p>see id="i7" below</p><a name="i7"></a><div id=i7>x</div><span name="i7">y</span><div id="i77"></div>'
        self.assertEqual(sections.anchor_offsets(content, "i7"), [content.index(b"<a name"), content.index(b"<div id=i7")])


if __name__ == "__main__":
    unittest.main()
