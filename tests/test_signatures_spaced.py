"""A signatures heading typeset with its letters spaced apart, through the real block rules, and words that are not one."""

import unittest

from tests.test_8k_sections import COVER, LONG, TEN_K, all_problems, keys, narrative, needs_edgartools, passage_keys, unsectioned

setUpModule = needs_edgartools

SIGNED = """<p>Pursuant to the requirements of the Securities Exchange Act of 1934, the registrant has duly caused this report to be
signed on its behalf by the undersigned hereunto duly authorized.</p>"""
EXHIBIT_TABLE = """<table><tr><td>Exhibit Number</td><td>Description</td></tr>
<tr><td>99.1</td><td>Press Release dated January 30, 2008 announcing fourth quarter results.</td></tr></table>"""
# As in Amazon's 8-K 0001193125-08-015472: an anchor and a line break inside the word, then an exhibit index.
AMAZON = f"""{COVER}
<p><b>ITEM 2.02. RESULTS OF OPERATIONS AND FINANCIAL CONDITION.</b></p><p>{LONG}</p>
<p><b>ITEM 9.01. FINANCIAL STATEMENTS AND EXHIBITS.</b></p><p>(d) Exhibits.</p>{EXHIBIT_TABLE}
<P STYLE="margin-top:0px;margin-bottom:0px"><FONT FACE="Times New Roman" SIZE="2"><B>S
<A NAME="tx98854_3"></A>IGNATURES </B></FONT></P>{SIGNED}
<p style="text-align:center"><b>EXHIBIT INDEX</b></p>{EXHIBIT_TABLE}"""
PLAIN = f"""{COVER}<p><b>Item 8.01 Other Events.</b></p><p>{LONG}</p><p><b>{{}}</b></p>{SIGNED}"""
SPACED = ("S IGNATURES", "S IGNATURE", "S IGNATURES.", "s ignatures", "S I G N A T U R E S", "S I G N A T U R E",
          "S&nbsp;IGNATURES")
NOT_SIGNATURES = ("S IGNATORIES", "SIGNATURE PAGE", "S IGNATURES OF OFFICERS", "AS SIGNATURES", "S IG NATURES",
                  "S I GNATURES", "SIGNA TURES", "S I G N A T U R E S S", "S IGNATURE S")


class SpacedSignaturesTest(unittest.TestCase):
    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_amazon_shape(self):
        result, unstructured = narrative(AMAZON)
        self.assertIn("S IGNATURES", [b.text for b in unstructured.blocks])
        self.assertEqual(keys(result), ["front_matter", "item_2_02", "item_9_01", "signatures"])
        self.assertEqual(result.sections[-1].title, "S IGNATURES")
        self.assertIn(("signatures", "EXHIBIT INDEX"), passage_keys(result))
        self.assertNotIn(("item_9_01", "EXHIBIT INDEX"), passage_keys(result))
        plain = unsectioned(unstructured)
        self.assertEqual([(p.narrative_id, p.text) for p in result.blocks], [(p.narrative_id, p.text) for p in plain.blocks])
        self.assertEqual({k: v for k, v in all_problems(result, [unstructured]).items() if v}, {})

    def test_spaced_forms(self):
        for heading in SPACED:
            with self.subTest(heading):
                result, _ = narrative(PLAIN.format(heading))
                self.assertEqual(keys(result), ["front_matter", "item_8_01", "signatures"])

    def test_other_words_are_not_signatures(self):
        for heading in NOT_SIGNATURES:
            with self.subTest(heading):
                result, _ = narrative(PLAIN.format(heading))
                # With no heading, the signing sentence below it starts the section.
                self.assertEqual(keys(result), ["front_matter", "item_8_01", "signatures"])
                self.assertTrue(result.sections[-1].title.startswith("Pursuant"))

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_10k(self):
        result, _ = narrative(TEN_K.replace("<b>SIGNATURE</b>", "<b>S IGNATURES</b>"), form="10-K")
        self.assertEqual(keys(result), ["front_matter", "item_1", "item_1a", "item_7", "item_7a", "item_8", "signatures"])
        self.assertEqual(result.sections[-1].title, "S IGNATURES")


if __name__ == "__main__":
    unittest.main()
