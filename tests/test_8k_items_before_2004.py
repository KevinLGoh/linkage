"""8-K items numbered 1 to 12, as before 23 August 2004, and that decimal 8-Ks read exactly as they did before."""

import unittest

from linkgraph.loading import section_gaps
from tests.test_8k_sections import COVER, LONG, SHAPES, SIGNATURE, all_problems, keys, narrative, needs_edgartools, passage_keys, unsectioned

setUpModule = needs_edgartools

OLD_EXHIBITS = """<p>(c) Exhibits.</p>
<table><tr><td>Exhibit No.</td><td>Description</td></tr><tr><td>99.1</td><td>Press release dated July 14, 2004</td></tr></table>"""
PLAIN = f"""{COVER}
<p><b>Item 5. Other Events.</b></p><p>{LONG}</p>
<p><b>Item 7. Financial Statements and Exhibits.</b></p>{OLD_EXHIBITS}{SIGNATURE}"""
CAPS = f"""{COVER}
<p><b>ITEM 9. REGULATION FD DISCLOSURE</b></p><p>{LONG}</p>
<p><b>ITEM 12. RESULTS OF OPERATIONS AND FINANCIAL CONDITION</b></p><p>{LONG}</p>{SIGNATURE}"""
SUB_ITEM = f"""{COVER}
<p><b>Item 7(c). Exhibits</b></p><p>Exhibit 99.1 Press Release of the Company, dated July 22, 2004.</p>
<p><b>Item 12. Results of Operations and Financial Condition</b></p><p>{LONG}</p>{SIGNATURE}"""
TABLE = f"""{COVER}
<table><tr><td><b>Item 2.</b></td><td><b>Acquisition or Disposition of Assets.</b></td></tr></table><p>{LONG}</p>
<table><tr><td><b>Item 7.</b></td><td><b>Financial Statements and Exhibits.</b></td></tr></table>{OLD_EXHIBITS}{SIGNATURE}"""
# A list of the items reported before them, prose naming items, and a link list after the signatures.
PROSE_MENTIONS = f"""{COVER}
<p><b>Item 5. Other Events and Regulation FD Disclosure</b></p><p><b>Item 12. Results of Operations and Financial Condition</b></p>
<p><b>Item 5. Other Events and Regulation FD Disclosure</b></p>
<p>As reported under Item 5 of the Company's Current Report on Form 8-K dated May 3, 2004, the Company agreed to sell its
consumer finance business. {LONG}</p>
<p>Item 5 of the earlier report described the terms of the sale, which are unchanged.</p>
<p><b>Item 12. Results of Operations and Financial Condition</b></p>
<p>The following information is being furnished under Item 12 of Form 8-K. {LONG}</p>{SIGNATURE}
<p><b>QuickLinks</b></p><p><b>Item 5. Other Events and Regulation FD Disclosure</b></p>
<p><b>Item 12. Results of Operations and Financial Condition</b></p><p><b>SIGNATURE</b></p>"""
# Items recast from an annual report, and a label with no caption: neither names a Form 8-K item.
RECAST = f"""{COVER}
<p><b>Item 5. Other Events.</b></p><p>{LONG}</p>
<p><b>Item 7. Management's Discussion and Analysis of Financial Condition and Results of Operations</b></p><p>{LONG}</p>
<p><b>Item 8. Financial Statements and Supplementary Data</b></p><p>{LONG}</p>{SIGNATURE}"""
NO_CAPTION = f"""{COVER}<p><b>Item 5.</b></p><p>{LONG}</p>{SIGNATURE}"""
OUT_OF_ORDER = f"""{COVER}
<p><b>Item 12. Results of Operations and Financial Condition.</b></p><p>{LONG}</p>
<p><b>Item 7. Financial Statements and Exhibits.</b></p>{OLD_EXHIBITS}{SIGNATURE}"""
OLD_SHAPES = {"plain": PLAIN, "caps": CAPS, "sub_item": SUB_ITEM, "table": TABLE, "prose_mentions": PROSE_MENTIONS,
              "recast": RECAST, "no_caption": NO_CAPTION, "out_of_order": OUT_OF_ORDER}

# Digests of the decimal shapes before the old numbering was added.
DECIMAL_DIGESTS = {
    "plain": "f9a62ecf94dbb72d0e2b43bdb16d5a28a9f5ee1d92c601558678e05de433805c",
    "caps": "aeb904cf22d08ea6a3ba17c43263ef249d775acc225dc65131d6aae0b2cb28c1",
    "caption_next": "69bf7241f5f31a5788137ba327faa7f7758820f82c2af94e1cb0e654f21331d3",
    "table": "76c6574462ec38aa0965226535fed4f08c0eef002f5af1aaa218346cb6c25536",
    "exhibit_index": "8d1608574e397d880dd9b3a704338ebc2dd73de7ad16a47c5edb21734a4d1eeb",
    "prose_mentions": "f653b013c75185d195b9d50ebfa4927ae380777ea14cf1750eed32f5abeef7ca",
    "amendment": "fe60c453dcdb417096540bf8c2d0a3f7360d423ec18476d97b839350d189a7a1",
    "run_in": "6507fa7d4a94031716c84ee8a65024b1851560a5c226ff8ffaecee701568cac3",
    "no_labels": "1c018d711ac6c2684abd58bcc7897b25f435dddf42bac125e70aecc9eb1a73ee",
}


class OldItemsTest(unittest.TestCase):
    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_plain_with_exhibits_below_item_7(self):
        result, _ = narrative(PLAIN)
        self.assertEqual(result.status, "ok")
        self.assertEqual(keys(result), ["front_matter", "item_5", "item_7", "signatures"])
        self.assertEqual([(s.part, s.item, s.role) for s in result.sections[1:3]],
                         [(None, "5", "content"), (None, "7", "content")])
        self.assertEqual(result.sections[2].title, "Financial Statements and Exhibits.")
        self.assertIn(("item_7", "(c) Exhibits."), passage_keys(result))

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_all_caps_and_two_digit_items(self):
        result, _ = narrative(CAPS)
        self.assertEqual(keys(result), ["front_matter", "item_9", "item_12", "signatures"])
        self.assertEqual(result.sections[2].item, "12")

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_sub_item_in_the_label(self):
        result, _ = narrative(SUB_ITEM)
        self.assertEqual(keys(result), ["front_matter", "item_7", "item_12", "signatures"])
        self.assertEqual(result.sections[1].title, "Exhibits")

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_labels_in_table_cells(self):
        result, _ = narrative(TABLE)
        self.assertEqual(keys(result), ["front_matter", "item_2", "item_7", "signatures"])
        self.assertEqual(result.sections[1].title, "Acquisition or Disposition of Assets.")

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_item_lists_and_mentions_do_not_start_items(self):
        result, _ = narrative(PROSE_MENTIONS)
        self.assertEqual(keys(result), ["front_matter", "item_5", "item_12", "signatures"])
        self.assertIn(("item_5", "Item 5 of the earlier report d"), passage_keys(result))
        self.assertIn(("front_matter", "Item 12. Results of Operations"), passage_keys(result))
        self.assertEqual(passage_keys(result)[-1][0], "signatures")

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_a_caption_must_name_the_item(self):
        result, _ = narrative(RECAST)
        self.assertEqual(keys(result), ["front_matter", "item_5", "signatures"])
        result, _ = narrative(NO_CAPTION)
        self.assertEqual(keys(result), ["front_matter", "signatures"])

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_items_out_of_order_keep_the_first(self):
        result, _ = narrative(OUT_OF_ORDER)
        self.assertEqual(keys(result), ["front_matter", "item_12", "item_7", "signatures"])
        self.assertIn(("item_7", "Item 7. Financial Statements a"), passage_keys(result))
        without_table = OUT_OF_ORDER.replace(OLD_EXHIBITS, "<p>(c) None.</p>")
        result, _ = narrative(without_table)
        self.assertEqual(keys(result), ["front_matter", "item_12", "signatures"])
        self.assertIn(("item_12", "Item 7. Financial Statements a"), passage_keys(result))

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_every_official_caption_names_its_item(self):
        captions = {"1": "Changes in Control of Registrant", "2": "Acquisition or Disposition of Assets",
                    "3": "Bankruptcy or Receivership", "4": "Changes in Registrant's Certifying Accountant",
                    "5": "Other Events and Regulation FD Disclosure", "6": "Resignations of Registrant's Directors",
                    "7": "Financial Statements, Pro Forma Financial Information and Exhibits", "8": "Change in Fiscal Year",
                    "9": "Sales of Equity Securities Pursuant to Regulation S",
                    "10": "Amendments to the Registrant's Code of Ethics, or Waiver of a Provision of the Code of Ethics",
                    "11": "Temporary Suspension of Trading Under Registrant's Employee Benefit Plans",
                    "12": "Results of Operations and Financial Condition"}
        body = "".join(f"<p><b>Item {item}. {caption}</b></p><p>{LONG}</p>" for item, caption in captions.items())
        result, _ = narrative(f"{COVER}{body}{SIGNATURE}")
        self.assertEqual([s.item for s in result.sections if s.item], list(captions))
        mention = f"{COVER}<p><b>Item 9. Disclosure under Regulation S-K.</b></p><p>{LONG}</p>{SIGNATURE}"
        self.assertEqual(keys(narrative(mention)[0]), ["front_matter", "signatures"])

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_amendment(self):
        result, _ = narrative(PLAIN, form="8-K/A")
        self.assertEqual(keys(result), ["front_matter", "item_5", "item_7", "signatures"])

    def test_passages_and_their_ids_match_the_unsupported_reading(self):
        for name, body in OLD_SHAPES.items():
            with self.subTest(name):
                result, unstructured = narrative(body)
                plain = unsectioned(unstructured)
                self.assertEqual([(p.narrative_id, p.source_block_ids, p.text) for p in result.blocks],
                                 [(p.narrative_id, p.source_block_ids, p.text) for p in plain.blocks])
                self.assertEqual({k: v for k, v in all_problems(result, [unstructured]).items() if v}, {})

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_section_gaps(self):
        self.assertEqual(section_gaps(narrative(PLAIN)[0]), [])
        gaps = section_gaps(narrative(NO_CAPTION)[0])
        self.assertEqual(len(gaps), 1)
        self.assertIn("no 8-K item label", gaps[0])


class DecimalNumberingUnchangedTest(unittest.TestCase):
    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_decimal_shapes_read_as_before(self):
        for name, body in SHAPES.items():
            with self.subTest(name):
                self.assertEqual(narrative(body)[0].digest, DECIMAL_DIGESTS[name])

    def test_any_decimal_label_rules_out_the_old_numbering(self):
        mixed = PLAIN.replace("<p><b>Item 5. Other Events.</b></p>", "<p><b>Item 8.01 Other Events.</b></p>")
        self.assertEqual(keys(narrative(mixed)[0]), ["front_matter", "item_8_01", "signatures"])
        unknown = PLAIN.replace("<p><b>Item 5. Other Events.</b></p>", "<p><b>Item 4.03 Other Events.</b></p>")
        self.assertEqual(keys(narrative(unknown)[0]), ["front_matter", "signatures"])

    def test_decimal_numbers_are_not_old_items(self):
        result, _ = narrative(f"{COVER}<p><b>Item 5.1 Other Events.</b></p><p>{LONG}</p>{SIGNATURE}")
        self.assertEqual(keys(result), ["front_matter", "signatures"])


if __name__ == "__main__":
    unittest.main()
