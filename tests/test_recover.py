"""Section proposals, with an encoder made by hand: a vector that counts a few words."""

import math
import unittest
from unittest import mock

from linkgraph import pipeline, recover, validate
from linkgraph.parsing import build_index
from linkgraph.structured.edgartools import SectionHint, SectionHints

from .test_section_join import LONG, opening

WORDS = ("business", "risk", "discussion", "statements", "market", "controls")


def encoder(texts, *, query):
    """One unit vector for each text: how often it holds each of WORDS, and one more place for everything else."""
    out = []
    for text in texts:
        counts = [text.lower().count(word) for word in WORDS] + [0.5]
        length = math.sqrt(sum(c * c for c in counts))
        out.append([c / length for c in counts])
    return out


def filing(*headings: str) -> bytes:
    body = "".join(f"<p><b>{heading}</b></p><p>{LONG}</p>" for heading in headings)
    return f"<html><body><p><b>Item 1. Business</b></p><p>{LONG}</p>{body}</body></html>".encode()


def read_with_item_1_only(raw: bytes):
    index = build_index(raw, "a10k.htm")
    hints = SectionHints("edgartools", "6.4.0", "10-K", (SectionHint("item_1", "pattern", None, opening(index, "Item 1. ")),), ())
    read = pipeline.read_document(raw, "a10k.htm", "10-K", hints=(hints, None))
    return read, validate.validate(read, "10-K")


class Proposals(unittest.TestCase):
    def test_a_heading_that_is_about_the_item_is_proposed_and_nothing_is_changed(self):
        raw = filing("Discussion and analysis of our discussion of results, a discussion", "Our consolidated statements and more statements, statements")
        read, report = read_with_item_1_only(raw)
        self.assertEqual([target["section"] for target in report.recovery_targets], ["item_7", "item_8"])
        proposals = recover.propose(read, report, encoder, model="hand-made")
        self.assertEqual([(p.section, p.outcome, p.heading[:10] if p.heading else None, p.model) for p in proposals],
                         [("item_7", "proposed", "Discussion", "hand-made"), ("item_8", "proposed", "Our consol", "hand-made")])
        self.assertEqual([section.key for section in read.sections.sections], ["item_1"])

    def test_two_headings_as_like_the_item_as_each_other_are_not_chosen_between(self):
        raw = filing("A discussion of the year", "A discussion of the quarter")
        read, report = read_with_item_1_only(raw)
        with mock.patch.object(recover, "CONTEXT_BLOCKS", 0):      # the headings alone, so the two read the same
            item_7 = next(p for p in recover.propose(read, report, encoder, model="hand-made") if p.section == "item_7")
        self.assertEqual((item_7.outcome, item_7.block_order), ("abstained", None))
        self.assertLess(item_7.margin, recover.MINIMUM_MARGIN)

    def test_a_heading_unlike_the_item_is_not_proposed(self):
        read, report = read_with_item_1_only(filing("Our people and culture"))
        self.assertEqual({p.outcome for p in recover.propose(read, report, encoder, model="hand-made")}, {"abstained"})

    def test_a_section_the_schema_says_nothing_about_gets_no_proposal(self):
        read, report = read_with_item_1_only(filing("A discussion of the year"))
        with mock.patch.object(recover, "CONTEXT_BLOCKS", 0):
            proposals = recover.propose(read, report, encoder, model="hand-made", descriptions={"item_7": "discussion"})
        self.assertEqual([(p.section, p.outcome) for p in proposals], [("item_7", "proposed"), ("item_8", "no_description")])

    def test_no_target_means_no_work_for_the_encoder(self):
        raw = filing()
        index = build_index(raw, "a10k.htm")
        read = pipeline.read_document(raw, "a10k.htm", "8-K", hints=(SectionHints("edgartools", "6.4.0", "8-K", (), ()), None), sections=False)

        def refuses(texts, *, query):
            raise AssertionError("the encoder was called")
        self.assertEqual(recover.propose(read, validate.validate(read, "8-K"), refuses, model="x"), ())
        self.assertEqual(len(index.blocks), len(read.index.blocks))


if __name__ == "__main__":
    unittest.main()
