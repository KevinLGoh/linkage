"""8-K items labelled out of their ascending order, decimal and old style, and what still cannot start an item."""

import unittest

from linkgraph.documents.passages import extract_narrative
from linkgraph.documents.passages.invariants import all_problems
from tests.test_8k_items_before_2004 import OLD_EXHIBITS
from tests.test_8k_sections import COVER, EXHIBITS, LONG, SIGNATURE, keys, narrative, passage_keys

EIGHT_BEFORE_SEVEN = f"""{COVER}
<p><b>Item 8.01 Other Events.</b></p><p>{LONG}</p>
<p><b>Item 7.01 Regulation FD Disclosure.</b></p><p>The Company will present at an investor conference. {LONG}</p>
<p><b>Item 9.01 Financial Statements and Exhibits.</b></p>{EXHIBITS}{SIGNATURE}"""
NINE_NOT_LAST = f"""{COVER}
<p><b>Item 7.01 Regulation FD Disclosure.</b></p><p>{LONG}</p>
<p><b>Item 9.01 Financial Statements and Exhibits.</b></p>{EXHIBITS}
<p><b>Item 8.01 Other Events.</b></p><p>The Company announced a dividend. {LONG}</p>{SIGNATURE}"""
CAPTION_NEXT = f"""{COVER}
<p><b>Item 8.01</b></p><p><b>Other Events.</b></p><p>{LONG}</p>
<p><b>Item 7.01</b></p><p><b>Regulation FD Disclosure.</b></p><p>The Company will present at a conference. {LONG}</p>{SIGNATURE}"""
RUN_IN = f"""{COVER}
<p><b>Item 8.01. Other Events.</b> {LONG}</p><p><b>Item 5.02. Departure of Directors.</b> The director resigned. {LONG}</p>
{SIGNATURE}"""
# A list of the items reported, in another order than the labels, repeats every item and starts nothing.
LISTED_FIRST = f"""{COVER}
<p><b>Item 8.01 Other Events</b></p><p><b>Item 7.01 Regulation FD Disclosure</b></p>
<p><b>Item 7.01 Regulation FD Disclosure.</b></p><p>{LONG}</p>
<p><b>Item 8.01 Other Events.</b></p><p>The Company announced a dividend. {LONG}</p>{SIGNATURE}"""
# A list of items, then a label whose only text points to the next item: one label of each item stays.
LISTED_THEN_POINTING = f"""{COVER}
<p><b>Item 1.01 Entry into a Material Definitive Agreement</b></p><p><b>Item 2.01 Completion of Acquisition</b></p>
<p><b>Item 1.01 Entry into a Material Definitive Agreement.</b></p><p>See Item 2.01.</p>
<p><b>Item 2.01 Completion of Acquisition or Disposition of Assets.</b></p><p>{LONG}</p>{SIGNATURE}"""
# Labels with nothing of their own: a caption alone, an exhibit list, and a label straight after another.
NOTHING_OF_THEIR_OWN = f"""{COVER}
<p><b>Item 9.01 Financial Statements and Exhibits.</b></p>{EXHIBITS}
<p><b>Item 2.02 Results of Operations and Financial Condition.</b></p><p>{LONG}</p>
<p><b>Item 7.01 Regulation FD Disclosure.</b></p><p>{LONG}</p>
<p><b>Item 5.02 Departure of Directors.</b></p><p><b>Item 1.01 Entry into a Material Definitive Agreement.</b></p>
<p>{LONG}</p>{SIGNATURE}"""
# A press release after the signatures, in the primary document, names an item with prose below it.
AFTER_SIGNATURES = f"""{COVER}
<p><b>Item 8.01 Other Events.</b></p><p>{LONG}</p>{SIGNATURE}
<p><b>Item 2.02 Results of Operations and Financial Condition</b></p><p>{LONG}</p>"""
OLD_SEVEN_BEFORE_FIVE = f"""{COVER}
<p><b>Item 7. Financial Statements and Exhibits.</b></p>{OLD_EXHIBITS}
<p><b>Item 5. Other Events.</b></p><p>{LONG}</p>{SIGNATURE}"""
OLD_TWELVE_FIRST = f"""{COVER}
<p><b>Item 12. Results of Operations and Financial Condition.</b></p><p>{LONG}</p>
<p><b>Item 5. Other Events and Regulation FD Disclosure.</b></p><p>The Company also announced a buyback. {LONG}</p>
<p><b>Item 7. Financial Statements and Exhibits.</b></p>{OLD_EXHIBITS}{SIGNATURE}
<p><b>QuickLinks</b></p><p><b>Item 12. Results of Operations and Financial Condition</b></p>
<p><b>Item 5. Other Events and Regulation FD Disclosure</b></p><p><b>Item 7. Financial Statements and Exhibits</b></p>
<p><b>SIGNATURE</b></p>"""
# "Item 9 of the earlier report" is a mention, and "Item 5." has no caption naming its item.
OLD_MENTIONS = f"""{COVER}
<p><b>Item 12. Results of Operations and Financial Condition.</b></p><p>{LONG}</p>
<p>Item 9 of the earlier report described the conference call. {LONG}</p>
<p><b>Item 5.</b></p><p>{LONG}</p>{SIGNATURE}"""
SHAPES = {"eight_before_seven": EIGHT_BEFORE_SEVEN, "nine_not_last": NINE_NOT_LAST, "caption_next": CAPTION_NEXT,
          "run_in": RUN_IN, "listed_first": LISTED_FIRST, "listed_then_pointing": LISTED_THEN_POINTING,
          "nothing_of_their_own": NOTHING_OF_THEIR_OWN, "after_signatures": AFTER_SIGNATURES,
          "old_seven_before_five": OLD_SEVEN_BEFORE_FIVE, "old_twelve_first": OLD_TWELVE_FIRST, "old_mentions": OLD_MENTIONS}


def item_of(result, start: str) -> str:
    return next(key for key, text in passage_keys(result) if text.startswith(start))


class DecimalOutOfOrderTest(unittest.TestCase):
    def test_item_after_a_higher_one(self):
        result, _ = narrative(EIGHT_BEFORE_SEVEN)
        self.assertEqual(keys(result), ["front_matter", "item_8_01", "item_7_01", "item_9_01", "signatures"])
        self.assertEqual(result.sections[2].title, "Regulation FD Disclosure.")
        self.assertEqual(item_of(result, "The Company will present"), "item_7_01")
        self.assertEqual(result.notes, ())

    def test_9_01_not_last(self):
        result, _ = narrative(NINE_NOT_LAST)
        self.assertEqual(keys(result), ["front_matter", "item_7_01", "item_9_01", "item_8_01", "signatures"])
        self.assertEqual(item_of(result, "The Company announced"), "item_8_01")
        self.assertEqual(item_of(result, "(d) Exhibits."), "item_9_01")

    def test_caption_in_next_block(self):
        result, _ = narrative(CAPTION_NEXT)
        self.assertEqual(keys(result), ["front_matter", "item_8_01", "item_7_01", "signatures"])
        self.assertEqual(result.sections[2].title, "Regulation FD Disclosure.")

    def test_labels_run_into_their_paragraphs(self):
        result, _ = narrative(RUN_IN)
        self.assertEqual(keys(result), ["front_matter", "item_8_01", "item_5_02", "signatures"])
        self.assertEqual(result.sections[2].title, "Departure of Directors.")

    def test_a_list_of_items_in_another_order_starts_nothing(self):
        result, _ = narrative(LISTED_FIRST)
        self.assertEqual(keys(result), ["front_matter", "item_7_01", "item_8_01", "signatures"])
        self.assertEqual(item_of(result, "Item 8.01 Other Events"), "front_matter")
        self.assertEqual(item_of(result, "The Company announced"), "item_8_01")
        self.assertEqual(result.notes, ())

    def test_a_label_with_little_prose_after_a_list_of_items_stays(self):
        result, _ = narrative(LISTED_THEN_POINTING)
        self.assertEqual(keys(result), ["front_matter", "item_1_01", "item_2_01", "signatures"])
        self.assertEqual(item_of(result, "See Item 2.01."), "item_1_01")

    def test_labels_with_nothing_of_their_own_are_noted(self):
        result, _ = narrative(NOTHING_OF_THEIR_OWN)
        self.assertEqual(keys(result), ["front_matter", "item_2_02", "item_7_01", "signatures"])
        self.assertEqual(item_of(result, "(d) Exhibits."), "front_matter")
        self.assertEqual(item_of(result, "Item 1.01 Entry"), "item_7_01")
        self.assertEqual([note.split(":")[0] for note in result.notes], ["item_9_01", "item_5_02", "item_1_01"])

    def test_nothing_after_the_signatures_starts_an_item(self):
        result, _ = narrative(AFTER_SIGNATURES)
        self.assertEqual(keys(result), ["front_matter", "item_8_01", "signatures"])
        self.assertEqual(passage_keys(result)[-1][0], "signatures")
        self.assertEqual(result.notes, ())

    def test_amendment(self):
        result, _ = narrative(EIGHT_BEFORE_SEVEN, form="8-K/A")
        self.assertEqual(keys(result), ["front_matter", "item_8_01", "item_7_01", "item_9_01", "signatures"])


class OldOutOfOrderTest(unittest.TestCase):
    def test_item_7_before_item_5(self):
        result, _ = narrative(OLD_SEVEN_BEFORE_FIVE)
        self.assertEqual(keys(result), ["front_matter", "item_7", "item_5", "signatures"])
        self.assertEqual(item_of(result, "(c) Exhibits."), "item_7")
        self.assertEqual(result.notes, ())

    def test_item_12_first_and_links_after_the_signatures(self):
        result, _ = narrative(OLD_TWELVE_FIRST)
        self.assertEqual(keys(result), ["front_matter", "item_12", "item_5", "item_7", "signatures"])
        self.assertEqual(item_of(result, "The Company also announced"), "item_5")
        self.assertEqual(passage_keys(result)[-1][0], "signatures")

    def test_mentions_and_labels_without_a_caption(self):
        result, _ = narrative(OLD_MENTIONS)
        self.assertEqual(keys(result), ["front_matter", "item_12", "signatures"])
        self.assertEqual(item_of(result, "Item 9 of the earlier"), "item_12")
        self.assertEqual(result.notes, ())

    def test_amendment(self):
        result, _ = narrative(OLD_SEVEN_BEFORE_FIVE, form="8-K/A")
        self.assertEqual(keys(result), ["front_matter", "item_7", "item_5", "signatures"])


class OutOfOrderPassagesTest(unittest.TestCase):
    def test_passages_and_their_ids_match_the_unsupported_reading(self):
        for name, body in SHAPES.items():
            with self.subTest(name):
                result, unstructured = narrative(body)
                plain = extract_narrative([unstructured], form="unsupported")
                self.assertEqual([(p.narrative_id, p.source_block_ids, p.text) for p in result.blocks],
                                 [(p.narrative_id, p.source_block_ids, p.text) for p in plain.blocks])
                self.assertEqual({k: v for k, v in all_problems(result, [unstructured]).items() if v}, {})
                starts = [s.start_order for s in result.sections]
                self.assertEqual(starts, sorted(starts))


if __name__ == "__main__":
    unittest.main()
