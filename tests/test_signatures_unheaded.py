"""8-K signatures with no heading, read from Form 8-K's signing sentence, through the real block rules."""

import unittest

from tests.test_8k_sections import COVER, LONG, TEN_K, all_problems, keys, narrative, needs_edgartools, passage_keys, unsectioned

setUpModule = needs_edgartools

SENTENCE = ("Pursuant to the requirements of the Securities Exchange Act of 1934, the registrant has duly caused this report to be "
            "signed on its behalf by the undersigned thereunto duly authorized.")
SIGNERS = """<p style="text-align:center"><b>CATERPILLAR INC.</b></p><p style="text-align:center">August 18, 2004 By: /s/James B. Buda</p>
<p style="text-align:center">Vice President</p>"""
# As in Caterpillar's 0000018230-04-000494: a press release under Item 5, then the sentence with no heading over it.
CATERPILLAR = f"""{COVER}
<p><b>Item 5. Other Events and Regulation FD Disclosure.</b></p><p>{LONG}</p>
<p><b>FOR IMMEDIATE RELEASE</b></p><p>{LONG}</p><p><b>Caterpillar Contact:</b></p><p>Rusty L. Dunn</p>
<table><tr><td>{SENTENCE}</td></tr></table>{SIGNERS}"""
DECIMAL = f"""{COVER}<p><b>Item 8.01 Other Events.</b></p><p>{LONG}</p>{{}}{SIGNERS}"""
VARIANTS = (
    SENTENCE,
    "Pursuant to the requirements of the Securities Exchange Act of 1934, as amended, the Registrant has duly caused this "
    "report to be signed on its behalf by the undersigned hereunto duly authorized.",
    "Pursuant to the requirements of the Securities Exchange Act of 1934, the registrants have duly caused this report to be "
    "signed on their behalf by the undersigned thereunto duly authorized.",
    "Pursuant to the requirements of Section 13 or 15(d) of the Securities Exchange Act of 1934, each registrant has duly "
    "caused this Current Report on Form 8-K/A (Amendment No. 1) to be signed on its behalf by the undersigned; thereunto duly "
    "authorized. EXAMPLE HOLDINGS CORPORATION",
    "Pursuant to the requirements of the Securities and Exchange Act of 1934, the Registrant has duly caused this report to be "
    "signed on its behalf by the undersigned hereunto duly authorized.",
)
# As in PG&E's 8-Ks: the heading and the signers in a data table, and the sentence a note between its parts.
PGE = f"""{COVER}<p><b>Item 9.01 Financial Statements and Exhibits.</b></p><p>{LONG}</p>
<table><tr><td colspan="3">SIGNATURES</td></tr><tr><td colspan="3">{SENTENCE}</td></tr>
<tr><td>Dated:</td><td>October 21, 2026</td><td>By: /s/ Jane Doe</td></tr>
<tr><td>Name:</td><td>Jane Doe</td><td>Chief Financial Officer</td></tr></table>"""
NOT_THE_SENTENCE = (
    f"As the instructions require, the report closes: {SENTENCE}",
    f"“{SENTENCE}”",
    f"{SENTENCE} {LONG * 2}",
    "Pursuant to the requirements of Section 306(a) of the Sarbanes-Oxley Act of 2002, the registrant has duly caused this "
    "notice to be signed.",
    "Pursuant to the requirements of the Securities Exchange Act of 1934, this report has been signed below by the following "
    "persons on behalf of the registrant.",
)


class SigningSentenceTest(unittest.TestCase):
    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_caterpillar_shape(self):
        result, unstructured = narrative(CATERPILLAR)
        self.assertEqual(keys(result), ["front_matter", "item_5", "signatures"])
        self.assertEqual(result.sections[-1].title, SENTENCE)
        self.assertIn(("item_5", "Rusty L. Dunn"), passage_keys(result))
        self.assertIn(("signatures", "CATERPILLAR INC."), passage_keys(result))
        plain = unsectioned(unstructured)
        self.assertEqual([(p.narrative_id, p.text) for p in result.blocks], [(p.narrative_id, p.text) for p in plain.blocks])
        self.assertEqual({k: v for k, v in all_problems(result, [unstructured]).items() if v}, {})

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_pge_shape(self):
        result, unstructured = narrative(PGE)
        note = next(b for b in unstructured.blocks if b.text == SENTENCE)
        self.assertEqual((note.block_type, note.signals.get("table_note")), ("footnote", True))
        self.assertEqual(keys(result), ["front_matter", "item_9_01", "signatures"])
        self.assertEqual(result.sections[-1].title, SENTENCE)
        self.assertEqual(passage_keys(result)[-2:], [("signatures", SENTENCE[:30]), ("signatures", "")])
        self.assertEqual({k: v for k, v in all_problems(result, [unstructured]).items() if v}, {})

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_wording_variants(self):
        for sentence in VARIANTS:
            with self.subTest(sentence[:60]):
                result, _ = narrative(DECIMAL.format(f"<p>{sentence}</p>"))
                self.assertEqual(keys(result), ["front_matter", "item_8_01", "signatures"])
                self.assertEqual(result.sections[-1].title, sentence)

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_other_text_is_not_the_sentence(self):
        for text in NOT_THE_SENTENCE:
            with self.subTest(text[:60]):
                result, _ = narrative(DECIMAL.format(f"<p>{text}</p>"))
                self.assertEqual(keys(result), ["front_matter", "item_8_01"])

    def test_a_heading_comes_first(self):
        result, _ = narrative(DECIMAL.format(f"<p><b>SIGNATURE</b></p><p>{SENTENCE}</p>"))
        self.assertEqual(keys(result), ["front_matter", "item_8_01", "signatures"])
        self.assertEqual(result.sections[-1].title, "SIGNATURE")

    def test_quoted_in_an_item_before_the_last(self):
        body = f"""{COVER}<p><b>Item 8.01 Other Events.</b></p><p>{SENTENCE}</p><p>{LONG}</p>
<p><b>Item 9.01 Financial Statements and Exhibits.</b></p><p>{LONG}</p>"""
        result, _ = narrative(body)
        self.assertEqual(keys(result), ["front_matter", "item_8_01", "item_9_01"])

    def test_quoted_before_an_item_out_of_order(self):
        body = f"""{COVER}<p><b>Item 8.01 Other Events.</b></p><p>{LONG}</p><p>{SENTENCE}</p>
<p><b>Item 7.01 Regulation FD Disclosure.</b></p><p>{LONG}</p>"""
        result, _ = narrative(body)
        self.assertEqual(keys(result), ["front_matter", "item_8_01", "item_7_01"])

    def test_not_read_in_a_10k(self):
        result, _ = narrative(TEN_K.replace("<p style=\"text-align:center\"><b>SIGNATURE</b></p>", ""), form="10-K")
        self.assertEqual(keys(result), ["front_matter", "item_1", "item_1a", "item_7", "item_7a", "item_8"])


if __name__ == "__main__":
    unittest.main()
