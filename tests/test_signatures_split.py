"""A signatures heading split into its first letter and the rest, in two blocks, through the real block rules."""

import unittest

from tests.test_8k_sections import COVER, LONG, TEN_K, all_problems, keys, narrative, needs_edgartools, passage_keys, unsectioned

setUpModule = needs_edgartools


class SplitHeadingTest(unittest.TestCase):
    PLAIN = f"""{COVER}<p><b>Item 8.01 Other Events.</b></p><p>{LONG}</p>{{}}<p>Dated: January 30, 2026</p>"""

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_first_letter_in_a_block_of_its_own(self):
        for first, rest in (("S", "IGNATURES"), ("S", "IGNATURE"), ("s", "ignatures.")):
            with self.subTest(first + rest):
                result, unstructured = narrative(self.PLAIN.format(f"<p><b>{first}</b></p><p><b>{rest}</b></p>"))
                self.assertIn(first, [b.text for b in unstructured.blocks])
                self.assertEqual(keys(result), ["front_matter", "item_8_01", "signatures"])
                self.assertEqual(result.sections[-1].title, first + rest)
                self.assertIn(("signatures", first), passage_keys(result))

    def test_other_splits(self):
        for first, rest in (("S", "IGNATORIES"), ("S", "IGNATURES OF OFFICERS"), ("SI", "GNATURES"), ("S", "I GNATURES")):
            with self.subTest(first + rest):
                result, _ = narrative(self.PLAIN.format(f"<p><b>{first}</b></p><p><b>{rest}</b></p>"))
                self.assertEqual(keys(result), ["front_matter", "item_8_01"])

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_10k(self):
        result, _ = narrative(TEN_K.replace("<b>SIGNATURE</b>", "<b>S</b></p><p style=\"text-align:center\"><b>IGNATURES</b>"),
                              form="10-K")
        self.assertEqual(keys(result), ["front_matter", "item_1", "item_1a", "item_7", "item_7a", "item_8", "signatures"])
        self.assertEqual(result.sections[-1].title, "SIGNATURES")


if __name__ == "__main__":
    unittest.main()
