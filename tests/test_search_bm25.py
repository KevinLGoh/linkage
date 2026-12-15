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
] + [f"Filler passage number {n} about unrelated matters." for n in range(20)]


def blocks(texts: list[str] = TEXTS) -> list[NarrativeBlock]:
    return [NarrativeBlock(f"p{i}", i, "paragraph", text, "item_1a", "risk", (), "doc.htm", (), 0, len(text))
            for i, text in enumerate(texts)]


def plain(query: str, passages: list[NarrativeBlock]) -> bm25.SearchResult:
    with mock.patch.object(bm25, "query_phrases", lambda query: ()):
        return bm25.search(passages, query, limit=10)


class PhraseTest(unittest.TestCase):
    def test_pairs_come_from_adjoining_content_words(self) -> None:
        self.assertEqual(bm25.query_phrases("inventory and lead times"), ("lead times",))
        self.assertEqual(bm25.query_phrases("Who supplies lens glass?"), ("supplies lens", "lens glass?"))
        self.assertEqual(bm25.query_phrases("Lead times, lead times"), ("Lead times,", "times, lead"))
        self.assertEqual(bm25.query_phrases("margin"), ())

    def test_a_passage_with_the_phrase_ranks_above_one_with_the_words_apart(self) -> None:
        found = bm25.search(blocks(), "inventory and lead times", limit=3)
        self.assertEqual(found.phrases, ("lead times",))
        self.assertEqual([h.passage.narrative_id for h in found.hits[:2]], ["p1", "p0"])
        before = {h.passage.narrative_id: h.score for h in plain("inventory and lead times", blocks()).hits}
        after = {h.passage.narrative_id: h.score for h in found.hits}
        self.assertGreater(after["p1"], before["p1"])
        self.assertEqual(after["p0"], before["p0"], "the phrase adds nothing where its words are apart")

    def test_phrases_never_add_a_passage(self) -> None:
        found, before = bm25.search(blocks(), "gross margin", limit=10), plain("gross margin", blocks())
        self.assertEqual(found.total_matches, before.total_matches)
        self.assertEqual({h.passage.narrative_id for h in found.hits}, {h.passage.narrative_id for h in before.hits})

    def test_one_content_word_scores_as_plain_bm25(self) -> None:
        for query in ("inventory", "the inventory"):
            found, before = bm25.search(blocks(), query, limit=10), plain(query, blocks())
            self.assertEqual(found.phrases, ())
            self.assertEqual([(h.passage.narrative_id, h.score) for h in found.hits],
                             [(h.passage.narrative_id, h.score) for h in before.hits])


if __name__ == "__main__":
    unittest.main()
