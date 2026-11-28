"""Text-fragment links: the document text a browser searches, the selectors chosen for a quote, and the finder that checks
each selector lands on the quote's place."""

import unittest

from linkgraph.store.fragments import Selector, document_text, encode, link, locate, place, resolve


def text_of(markup: str) -> tuple[str, str]:
    text = document_text(markup)
    return text, text.lower()


class DocumentTextTest(unittest.TestCase):
    def test_blocks_are_lines_and_inline_markup_joins_words(self):
        self.assertEqual(document_text("<p>We buy <b>wa</b>fers&nbsp;from\n  <i>TSMC</i>.</p><table><tr><td>Apple</td><td>14 %</td></tr></table>"),
                         "We buy wafers from TSMC.\nApple\n14 %")

    def test_hidden_parts_and_comments_are_left_out(self):
        markup = ("<html><head><title>10-K</title><style>p{}</style></head><body><ix:header><ix:hidden>Apple Inc.</ix:hidden>"
                  "</ix:header><!-- Apple --><p>Apple is a customer.</p><script>var a = 'Apple';</script></body></html>")
        self.assertEqual(document_text(markup), "Apple is a customer.")


class SelectorTest(unittest.TestCase):
    def test_a_short_quote_in_one_block_gets_an_exact_selector(self):
        text, lowered = text_of("<p>Our largest customer is Apple Inc. It buys modems.</p>")
        placed = place("Our largest customer is Apple Inc.", text, lowered)
        self.assertTrue(placed.located)
        self.assertEqual(placed.selector, Selector("Our largest customer is Apple Inc."))

    def test_a_table_row_gets_a_start_in_its_first_cell_and_an_end_in_its_last(self):
        text, lowered = text_of("<p>Sales to customers over 10% were:</p><table><tr><td>Taiwan Semiconductor Manufacturing "
                                "Company Limited</td><td>14</td><td>%</td></tr><tr><td>Samsung</td><td>7</td><td>%</td></tr></table>")
        placed = place("Taiwan Semiconductor Manufacturing Company Limited 14 %", text, lowered)
        self.assertTrue(placed.located)
        self.assertEqual(placed.selector, Selector("Taiwan Semiconductor Manufacturing", "%"))
        self.assertEqual(resolve(placed.selector, lowered), locate("Taiwan Semiconductor Manufacturing Company Limited 14 %", lowered))

    def test_a_long_quote_gets_a_range_whose_start_is_grown_past_an_earlier_mention(self):
        sentence = ("We buy wafers from TSMC under agreements that renew each year, and in fiscal 2024 those purchases "
                    "made up most of our cost of revenue, so any disruption at its fabrication plants in Taiwan would "
                    "reduce our shipments, delay our new products and harm our results of operations for several quarters "
                    "while we qualified another foundry.")
        text, lowered = text_of(f"<p>We buy wafers from Samsung too.</p><p>{sentence}</p>")
        placed = place(sentence, text, lowered)
        self.assertTrue(placed.located)
        self.assertEqual(placed.selector.start, "We buy wafers from TSMC")
        self.assertEqual(resolve(placed.selector, lowered), locate(sentence, lowered))

    def test_a_start_repeated_in_full_is_told_apart_by_the_words_before_it(self):
        repeated = "Revenue from our largest customer fell in the year because its demand for our modems slowed"
        # Over 300 characters, so a range is needed, and its start's first ten words also open the earlier paragraph.
        quote = repeated + (" sharply, as described in the risk factors above and in the discussion of our results that "
                            "follows this section in detail, where we also set out how we expect that demand to recover "
                            "over the next two fiscal years.")
        text, lowered = text_of(f"<p>{repeated}.</p><p>In 2026, {quote}</p>")
        placed = place(quote, text, lowered)
        self.assertTrue(placed.located)
        self.assertEqual(placed.selector.prefix, "In 2026,")
        self.assertEqual(resolve(placed.selector, lowered), locate(quote, lowered))

    def test_a_quote_not_in_the_document_gets_its_first_words_and_is_marked_unchecked(self):
        placed = place("Customer A accounted for 12% of revenue in each of the last three years.", *text_of("<p>Nothing here.</p>"))
        self.assertFalse(placed.located)
        self.assertEqual(placed.selector, Selector("Customer A accounted for 12% of"))


class FinderTest(unittest.TestCase):
    def test_matching_is_by_whole_words_without_case_and_never_across_a_block(self):
        _, lowered = text_of("<p>Applesauce Apple</p><p>apple pie</p>")
        self.assertEqual(resolve(Selector("APPLE"), lowered), (11, 16))
        self.assertIsNone(resolve(Selector("Apple apple"), lowered))
        self.assertEqual(resolve(Selector("Apple", "pie"), lowered), (11, 26))

    def test_context_must_touch_the_phrase_with_only_white_space_or_a_block_boundary_between(self):
        _, lowered = text_of("<p>In 2025, sales rose.</p><p>In 2026, sales rose.</p>")
        self.assertEqual(resolve(Selector("sales rose", prefix="In 2026,"), lowered), (30, 40))
        self.assertEqual(resolve(Selector("In 2025", suffix="sales"), lowered), None)
        self.assertEqual(resolve(Selector("In 2025,", suffix="sales rose."), lowered), (0, 8))
        self.assertEqual(resolve(Selector("In 2026", prefix="sales rose."), lowered), (21, 28))
        self.assertIsNone(resolve(Selector("In 2026", prefix="rose. In"), lowered))

    def test_a_table_row_whose_first_cell_repeats_an_earlier_mention_takes_its_context_from_the_cell_before(self):
        markup = ("<p>Taiwan Semiconductor Manufacturing Company Limited makes our wafers.</p><table>"
                  "<tr><td>Wafer supplier</td><td>Taiwan Semiconductor Manufacturing Company Limited</td><td>14</td><td>%</td></tr></table>")
        text, lowered = text_of(markup)
        quote = "Taiwan Semiconductor Manufacturing Company Limited 14 %"
        placed = place(quote, text, lowered)
        self.assertTrue(placed.located)
        self.assertEqual(placed.selector.prefix, "Wafer supplier")
        self.assertEqual(resolve(placed.selector, lowered), locate(quote, lowered))


class EncodingTest(unittest.TestCase):
    def test_syntax_characters_are_escaped_and_context_is_marked(self):
        self.assertEqual(encode("Hon Hai-Foxconn, Inc. & 14%"), "Hon%20Hai%2DFoxconn%2C%20Inc.%20%26%2014%25")
        self.assertEqual(Selector("sales rose", "a-b", "In 2026,", "and").directive(),
                         "text=In%202026%2C-,sales%20rose,a%2Db,-and")
        self.assertEqual(link("https://www.sec.gov/x.htm#top", Selector("Apple")), "https://www.sec.gov/x.htm#:~:text=Apple")


if __name__ == "__main__":
    unittest.main()
