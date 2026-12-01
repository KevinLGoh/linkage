"""Superscript marks read from a filing's own markup, so a name copied with its footnote mark is read without it."""

import unittest

from linkgraph.annotation.corpus_links import unmark
from linkgraph.parsing.superscripts import marked_words, unmarked

TABLE = (b"<html><body><table>"
         b"<tr><td><font>Arris</font><font><sup>1</sup></font></td><td>28%</td></tr>"
         b"<tr><td>31%</td><td><span>Technicolor</span><span style='vertical-align: super'>2</span></td></tr>"
         b"<tr><td>Apple Inc. <sup>(3)</sup></td><td>12%</td></tr>"
         b"</table><p>1 Arris was acquired.</p></body></html>")


class MarkedWordsTest(unittest.TestCase):
    def test_a_mark_belongs_to_the_word_before_it_in_its_own_cell(self):
        marks = marked_words(TABLE)
        self.assertEqual(marks, {"Arris1": "Arris", "Technicolor2": "Technicolor"})

    def test_only_a_marked_last_word_is_changed(self):
        marks = {"Arris1": "Arris"}
        self.assertEqual(unmarked("Arris1", marks), "Arris")
        self.assertEqual(unmarked("Arris1 Group", marks), "Arris1 Group")
        self.assertEqual(unmarked("Apple Inc.", marks), "Apple Inc.")

    def test_links_keep_the_name_as_written_and_their_quote(self):
        links = [{"counterparty": "Arris1", "quote": "Arris1 28 %"}, {"counterparty": "Apple Inc.", "quote": "Apple Inc."}]
        unmark(links, TABLE)
        self.assertEqual(links[0], {"counterparty": "Arris", "counterparty_as_written": "Arris1", "quote": "Arris1 28 %"})
        self.assertEqual(links[1], {"counterparty": "Apple Inc.", "quote": "Apple Inc."})


if __name__ == "__main__":
    unittest.main()
