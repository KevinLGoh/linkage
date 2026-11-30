"""The validator: what it finds in a document as the pipeline read it, with hand-made hints."""

import unittest
from datetime import date

from linkgraph import pipeline, validate
from linkgraph.parsing import build_index
from linkgraph.structured import edgartools, schema
from linkgraph.structured.edgartools import SectionHint, SectionHints, TableHint, TableHints

from .test_pipeline import CUSTOMERS, hints_for, raw_filing
from .test_section_join import ITEMS, LONG, opening


def codes(report) -> list[str]:
    return sorted(finding.code for finding in report.findings)


class Accepted(unittest.TestCase):
    def test_a_filing_with_its_sections_and_tables_found_is_accepted(self):
        raw = raw_filing()
        report = validate.validate(pipeline.read_document(raw, "a10k.htm", "10-K", hints=hints_for(raw)), "10-K", date(2026, 2, 1))
        self.assertEqual((report.status, codes(report), report.recovery_targets), (validate.ACCEPTED, [], ()))
        self.assertEqual((report.validator, report.filed, report.counts["sections_placed"]), ("document_checks_v1", "2026-02-01", 4))
        self.assertGreater(report.section_characters["item_7"], 500)

    def test_a_report_is_plain_data(self):
        raw = raw_filing()
        mapping = validate.validate(pipeline.read_document(raw, "a10k.htm", "10-K", hints=hints_for(raw)), "10-K").to_mapping()
        self.assertEqual((mapping["status"], mapping["findings"], mapping["filed"]), ("accepted", [], None))


class Sections(unittest.TestCase):
    def setUp(self):
        self.raw = raw_filing()
        self.index = build_index(self.raw, "a10k.htm")
        self.tables = hints_for(self.raw)[1]

    def read(self, *hints: SectionHint, form: str = "10-K"):
        return pipeline.read_document(self.raw, "a10k.htm", form, hints=(SectionHints("edgartools", "6.4.0", form, tuple(hints), ()), self.tables))

    def hint(self, number: str, anchor: str | None, method: str = "toc", name: str | None = None) -> SectionHint:
        return SectionHint(name or f"item_{number.lower()}", method, anchor, opening(self.index, f"Item {number}. "))

    def test_no_section_placed_is_unresolved(self):
        report = validate.validate(self.read(), "10-K")
        self.assertEqual((report.status, codes(report)), (validate.UNRESOLVED, ["no_section_placed"]))

    def test_an_expected_section_that_is_missing_is_a_target(self):
        report = validate.validate(self.read(self.hint("1", "i1"), self.hint("7", "i7")), "10-K")
        self.assertEqual((report.status, codes(report)), (validate.PARTIAL, ["expected_section_missing"]))
        self.assertEqual(report.recovery_targets, ({"section": "item_8", "reason": "expected in this form and not placed"},))

    def test_a_section_that_cannot_be_placed_and_one_placed_weakly_are_targets(self):
        nowhere = SectionHint("item_1a", "toc", "nowhere", "Thistextisnotinthedocumentatall")
        weak = SectionHint("item_7", "toc", "i7", "Otherwordsthantheheadinghas")
        report = validate.validate(self.read(self.hint("1", "i1"), nowhere, weak, self.hint("8", "i8")), "10-K")
        self.assertEqual(codes(report), ["section_placed_weakly", "section_unresolved"])
        self.assertEqual([target["section"] for target in report.recovery_targets], ["item_1a", "item_7"])

    def test_sections_out_of_the_forms_order_and_on_one_block_are_found(self):
        swapped = (self.hint("1", "i1"), SectionHint("item_8", "toc", "i7", opening(self.index, "Item 7. ")),
                   SectionHint("item_7", "toc", "i8", opening(self.index, "Item 8. ")))
        self.assertIn("sections_out_of_order", codes(validate.validate(self.read(*swapped), "10-K")))
        together = (self.hint("1", "i1"), self.hint("7", "i7"), SectionHint("item_8", "toc", "i7", opening(self.index, "Item 7. ")))
        self.assertIn("sections_start_together", codes(validate.validate(self.read(*together), "10-K")))

    def test_a_section_that_is_no_item_of_the_form_is_found(self):
        report = validate.validate(self.read(self.hint("1", "i1"), self.hint("7", "i7"), self.hint("8", "i8"),
                                             SectionHint("item_99", "pattern", None, opening(self.index, "Item 1A. "))), "10-K")
        self.assertEqual(codes(report), ["section_not_in_form"])

    def test_a_contents_page_edgartools_did_not_use_is_found(self):
        by_pattern = [SectionHint(f"item_{number.lower()}", "pattern", None, opening(self.index, f"Item {number}. ")) for number, _, _ in ITEMS]
        report = validate.validate(self.read(*by_pattern), "10-K")
        self.assertEqual(codes(report), ["contents_page_not_used"])

    def test_links_that_all_go_back_to_one_place_are_no_contents_page(self):
        back = self.raw.replace(b"<table>", b"<table style='x'>", 1)
        for anchor in (b"i1", b"i1a", b"i7", b"i8"):
            back = back.replace(b'href="#' + anchor + b'"', b'href="#top"')
        back = back.replace(b"<body>", b'<body><a name="top"></a>')
        index = build_index(back, "a10k.htm")
        by_pattern = SectionHints("edgartools", "6.4.0", "10-K", tuple(
            SectionHint(f"item_{number.lower()}", "pattern", None, opening(index, f"Item {number}. ")) for number, _, _ in ITEMS), ())
        report = validate.validate(pipeline.read_document(back, "a10k.htm", "10-K", hints=(by_pattern, self.tables)), "10-K")
        self.assertNotIn("contents_page_not_used", codes(report))

    def test_a_form_the_schema_does_not_hold_is_not_accepted_with_no_section(self):
        none = validate.validate(self.read(form="20-F"), "20-F")
        self.assertEqual((none.status, codes(none)), (validate.UNRESOLVED, ["form_has_no_schema", "no_section_placed"]))
        some = validate.validate(self.read(SectionHint("item_5", "pattern", None, opening(self.index, "Item 7. ")), form="20-F"), "20-F")
        self.assertEqual((some.status, codes(some)), (validate.ACCEPTED, ["form_has_no_schema"]))

    def test_an_8k_with_no_date_is_not_held_against_the_form(self):
        report = validate.validate(self.read(self.hint("1", "i1"), form="8-K"), "8-K")
        self.assertIn("form_numbering_unknown", codes(report))
        dated = validate.validate(self.read(self.hint("1", "i1"), form="8-K"), "8-K", date(2003, 5, 1))
        self.assertEqual(codes(dated), [])
        later = validate.validate(self.read(self.hint("1", "i1"), form="8-K"), "8-K", date(2010, 5, 1))
        self.assertEqual(codes(later), ["section_not_in_form"])


class TablesAndReader(unittest.TestCase):
    def test_tables_edgartools_lacks_are_found_and_none_at_all_is_a_failure(self):
        raw = raw_filing()
        sections = hints_for(raw)[0]
        contents = hints_for(raw)[1].tables[0]
        some = pipeline.read_document(raw, "a10k.htm", "10-K", hints=(sections, TableHints("edgartools", "6.4.0", (contents,), ())))
        self.assertEqual(codes(validate.validate(some, "10-K")), ["tables_not_in_edgartools"])
        none = pipeline.read_document(raw, "a10k.htm", "10-K", hints=(sections, TableHints("edgartools", "6.4.0", (), ())))
        report = validate.validate(none, "10-K")
        self.assertEqual((codes(report), report.status), (["no_table_from_edgartools"], validate.PARTIAL))

    def test_a_document_edgartools_could_not_read_is_unresolved(self):
        read = pipeline.Read(build_index(raw_filing(), "a10k.htm"), None, None, ("edgartools could not read the document (ValueError: x)",))
        report = validate.validate(read, "10-K")
        self.assertEqual((report.status, codes(report)), (validate.UNRESOLVED, ["read_without_edgartools"]))

    def test_an_exhibit_with_no_sections_asked_for_is_not_faulted_for_having_none(self):
        raw = f"<html><body><p><b>Subsidiaries</b></p><p>{LONG}</p>{CUSTOMERS}</body></html>".encode()
        table = TableHint(0, (("Customer", "2025", "2024"),), (("Acme Ltd.", "12%", "11%"), ("Bolt Inc.", "10%", "9%")), (), None, "GENERAL")
        read = pipeline.read_document(raw, "ex21.htm", "10-K", hints=(None, TableHints("edgartools", "6.4.0", (table,), ())), sections=False)
        self.assertEqual((validate.validate(read, "10-K").status, codes(validate.validate(read, "10-K"))), (validate.ACCEPTED, []))

    def test_the_depth_edgartools_reads_to_is_checked_again_when_its_pin_moves(self):
        # The depth was found for this one release. On a new pin, check it again, then move the version here with it.
        self.assertEqual((edgartools.PINNED_VERSION, validate.EDGARTOOLS_DEPTH), ("6.4.0", 256))


class Schema(unittest.TestCase):
    def test_an_8k_is_numbered_by_its_date(self):
        self.assertIn("item_5", schema.ordered_keys("8-K", date(2004, 8, 22)))
        self.assertIn("item_5_02", schema.ordered_keys("8-K", date(2004, 8, 23)))
        self.assertIsNone(schema.ordered_keys("8-K"))
        self.assertIsNone(schema.ordered_keys("20-F"))

    def test_the_keys_are_spelt_as_the_section_join_spells_them(self):
        self.assertEqual(schema.ordered_keys("10-K")[:3], ("item_1", "item_1a", "item_1b"))
        self.assertEqual(schema.ordered_keys("10-Q")[-1], "part_ii_item_6")
        self.assertEqual((schema.expected_keys("10-K/A"), schema.expected_keys("8-K")), (("item_1", "item_7", "item_8"), ()))


if __name__ == "__main__":
    unittest.main()
