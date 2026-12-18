"""The passage filter: known names written with capitals, or a figure in words like an unnamed counterparty's."""

from __future__ import annotations

import math
import sqlite3
import unittest

from linkgraph.extract import passage_filter as pf

EXAMPLES = ["One customer accounted for 14% of our net revenue in 2024.",
            "Our largest customer accounted for 22% of revenue in 2023.",
            "Two customers together accounted for 31% of net revenue."]
OTHERS = ["We lease our headquarters in San Jose.", "Research and development expenses rose in 2024.",
          "The board met four times during the year."]


def names(listed=(), graph=None) -> pf.KnownNames:
    return pf.KnownNames({pf.words(n) for n in listed}, graph or {})


class NamesTest(unittest.TestCase):
    def test_a_name_matches_only_where_written_with_capitals(self) -> None:
        self.assertIn(("apple",), pf.capitalised_names("Apple Inc. accounted for 14% of revenue."))
        self.assertIn(("taiwan", "semiconductor", "manufacturing"), pf.capitalised_names("sold to Taiwan Semiconductor Manufacturing"))
        self.assertNotIn(("customers",), pf.capitalised_names("our customers may delay orders"))
        self.assertIn(("customers",), pf.capitalised_names("Customers may delay orders"), "a sentence's first word is written with a capital")

    def test_graph_names_count_only_once_public(self) -> None:
        known = names(["Apple Inc."], {("groq",): "2025-03-01T00:00:00Z"})
        self.assertNotIn(("groq",), known.before("2025-03-01"))
        self.assertIn(("groq",), known.before("2025-03-02"))
        self.assertIn(("apple",), known.before("2000-01-01"))

    def test_graph_names_read_from_a_store(self) -> None:
        db = sqlite3.connect(":memory:")
        db.executescript("""CREATE TABLE documents (id TEXT, available_at TEXT);
            CREATE TABLE relationships (id INTEGER, type TEXT);
            CREATE TABLE assertions (relationship_id INTEGER, document_id TEXT, raw_counterparty TEXT);
            INSERT INTO documents VALUES ('a', '2020-02-01'), ('b', '2019-02-01');
            INSERT INTO relationships VALUES (1, 'supplies_to'), (2, 'owns');
            INSERT INTO assertions VALUES (1, 'a', 'Groq, Inc.'), (1, 'b', 'Groq Inc'), (2, 'b', 'Subsidiary Ltd');""")
        self.assertEqual(pf.graph_names(db), {("groq",): "2019-02-01"})


class FilterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.similarity = pf.Similarity.fit(EXAMPLES + OTHERS, [True] * 3 + [False] * 3)

    def test_unnamed_customer_text_scores_above_other_text(self) -> None:
        self.assertGreater(self.similarity.score("A single customer accounted for 18% of net revenue."),
                           self.similarity.score("Research expenses rose in 2025."))

    def test_reasons(self) -> None:
        keep = pf.PassageFilter(names(["Apple Inc."]), self.similarity, 0.3)
        self.assertEqual(keep.reason("Sales to Apple rose.", "2025-01-01"), "name")
        self.assertEqual(keep.reason("A single customer accounted for 18% of net revenue.", "2025-01-01"), "similar")
        self.assertIsNone(keep.reason("A single customer accounted for most of net revenue.", "2025-01-01"), "no figure")
        self.assertIsNone(keep.reason("We lease offices in 3 cities.", "2025-01-01"))

    def test_the_cutoff_keeps_the_asked_coverage(self) -> None:
        reads = [pf.Read(("x", "2025-01-01"), text, 10, (("unnamed", "customer", f"{i}% of revenue"),))
                 for i, text in enumerate(EXAMPLES)]
        cutoff = pf.choose_cutoff(reads, names(), self.similarity, coverage=1.0)
        self.assertEqual(cutoff, min(self.similarity.score(t) for t in EXAMPLES))
        keep = pf.PassageFilter(names(), self.similarity, cutoff)
        self.assertEqual(pf.measure(reads, keep)["unnamed_links_with_a_figure"]["share"], 1.0)
        self.assertEqual(pf.choose_cutoff([], names(), self.similarity), math.inf)

    def test_a_link_counts_as_kept_when_any_passage_of_its_filing_is_kept(self) -> None:
        keep = pf.PassageFilter(names(["Samsung Electronics"]), self.similarity, 0.99)
        link = (("Samsung Electronics Co., Ltd.", "customer", "named"),)
        reads = [pf.Read(("kla", "2012-08-06"), "The following customers each accounted for more than 10%:", 20, link),
                 pf.Read(("kla", "2012-08-06"), "Samsung Electronics 18% 15%", 5, link),
                 pf.Read(("kla", "2012-08-06"), "We lease offices.", 5, ((("customers", "customer", "named")),))]
        result = pf.measure(reads, keep)
        self.assertEqual(result["named_links"], {"kept": 1, "of": 1, "share": 1.0})
        self.assertEqual(result["tokens_kept_share"], round(5 / 30, 4))

    def test_samples_are_disjoint_and_repeatable(self) -> None:
        anchors = [f"c{i}" for i in range(30)]
        first = pf.draw(anchors, 8, 1)
        second = pf.draw(anchors, 8, 2, exclude=first)
        self.assertEqual(first, pf.draw(anchors, 8, 1))
        self.assertFalse(set(first) & set(second))


if __name__ == "__main__":
    unittest.main()
