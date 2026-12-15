"""BM25 search with adjoining word pairs searched as phrases."""

from __future__ import annotations

import unittest
from unittest import mock

from linkgraph.parsing.document import NarrativeBlock
from linkgraph.search import bm25

TEXTS = [
    "Over time, we enlist our distributors and channel partners to lead go-to-market efforts.",
    "Due to lengthy subcontractor lead times, we must order these materials well in advance.",
    "Inventory levels rose as demand fell across our markets.",
    "Revenue grew in every segment this year.",
    "Our gross margin fell as product costs rose.",
] + [f"Filler passage number {n} about the company and its unrelated matters." for n in range(20)]


def blocks(texts: list[str] = TEXTS) -> list[NarrativeBlock]:
    return [NarrativeBlock(f"p{i}", i, "paragraph", text, "item_1a", "risk", (), "doc.htm", (), 0, len(text))
            for i, text in enumerate(texts)]


def plain(query: str, passages: list[NarrativeBlock]) -> bm25.SearchResult:
    with mock.patch.object(bm25, "query_phrases", lambda query, common=(): ()):
        return bm25.search(passages, query, limit=10)


class PhraseTest(unittest.TestCase):
    def test_pairs_come_from_adjoining_content_words(self) -> None:
        self.assertEqual(bm25.query_phrases("inventory and lead times"), ("inventory and", "and lead", "lead times"))
        self.assertEqual(bm25.query_phrases("inventory and lead times", ["and"]), ("lead times",))
        self.assertEqual(bm25.query_phrases("Who supplies lens glass?"), ("Who supplies", "supplies lens", "lens glass?"))
        self.assertEqual(bm25.query_phrases("Lead times, lead times"), ("Lead times,", "times, lead"))
        self.assertEqual(bm25.query_phrases("margin"), ())

    def test_words_in_half_the_passages_form_no_phrase(self) -> None:
        self.assertEqual(bm25.search(blocks(), "inventory and lead times", limit=3).phrases, ("lead times",))
        few = bm25.search(blocks(TEXTS[:5]), "inventory and lead times", limit=3)
        self.assertEqual(few.phrases, ("inventory and", "and lead", "lead times"), "where 'and' is rare, it pairs")

    def test_weights_come_from_the_passages_searched(self) -> None:
        weights = dict(bm25.search(blocks(), "inventory and lead times", limit=3).weights)
        self.assertLess(weights["and"], weights["inventory"])
        self.assertLess(weights["lead"], weights["lead times"])
        self.assertGreater(weights["and"], 0, "a common word still counts a little")
        few = dict(bm25.search(blocks(TEXTS[:5]), "inventory and lead times", limit=3).weights)
        self.assertGreater(few["and"], weights["and"], "where 'and' is rarer, it weighs more")

    def test_a_passage_with_the_phrase_ranks_above_one_with_the_words_apart(self) -> None:
        found = bm25.search(blocks(), "inventory and lead times", limit=3)
        self.assertEqual([h.passage.narrative_id for h in found.hits[:2]], ["p1", "p0"])
        before = {h.passage.narrative_id: h.score for h in plain("inventory and lead times", blocks()).hits}
        after = {h.passage.narrative_id: h.score for h in found.hits}
        self.assertGreater(after["p1"], before["p1"])
        self.assertEqual(after["p0"], before["p0"], "the phrase adds nothing where its words are apart")

    def test_phrases_never_add_a_passage(self) -> None:
        found, before = bm25.search(blocks(), "gross margin", limit=10), plain("gross margin", blocks())
        self.assertEqual(found.total_matches, before.total_matches)
        self.assertEqual({h.passage.narrative_id for h in found.hits}, {h.passage.narrative_id for h in before.hits})

    def test_one_word_scores_as_plain_bm25(self) -> None:
        for query in ("inventory", "Inventory inventory"):
            found, before = bm25.search(blocks(), query, limit=10), plain(query, blocks())
            self.assertEqual([(h.passage.narrative_id, h.score) for h in found.hits],
                             [(h.passage.narrative_id, h.score) for h in before.hits])


if __name__ == "__main__":
    unittest.main()
