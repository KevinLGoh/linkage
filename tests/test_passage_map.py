"""The map from narrative_v3 passage ids to the ids of the same passages on the new index."""

import unittest

from linkgraph.benchmarks.parsing.passage_map import map_document
from linkgraph.core.refs import Document
from linkgraph.documents.blocks import extract
from linkgraph.documents.passages import extract_narrative
from linkgraph.parsing import build_index
from linkgraph.parsing.passages import passages

PROSE = "The Company designs and sells widgets to customers in many markets, and it describes them in the paragraphs below."
BODY = f"<p><b>Item 1. Business</b></p><p>{PROSE}</p><table><tr><td>A</td><td>1</td><td>2</td></tr><tr><td>B</td><td>3</td><td>4</td></tr></table><p>{PROSE}</p>"


def old_passages(raw: bytes):
    document = extract(Document.of("https://www.sec.gov/Archives/local/a.htm", "a.htm", raw), role="primary_html")
    return extract_narrative([document], form="10-K").blocks


class PassageMap(unittest.TestCase):
    def test_the_same_blocks_join_passage_to_passage(self):
        raw = f"<html><body>{BODY}</body></html>".encode()
        mapped = map_document(raw, "a.htm", "10-K")
        new = passages(build_index(raw, "a.htm"))
        self.assertTrue(mapped["same_blocks"])
        self.assertEqual(mapped["methods"], {"blocks": 4})
        self.assertEqual([mapped["map"][p.narrative_id] for p in old_passages(raw)], [p.passage_id for p in new])
        self.assertEqual(mapped["unjoined"], [])

    def test_blocks_that_differ_are_joined_by_text_and_a_repeated_text_in_order(self):
        # Formatting opened before a block: the old tokenizer keeps it open and reads a heading, libxml2 closes it.
        damaged = ("<table><tr><td><font><u><b><p align='center'>2200 Mission College Blvd., Santa Clara, California</b></u></font></td>"
                   "<td>&nbsp;</td></tr></table>")
        raw = f"<html><body>{damaged}{BODY}</body></html>".encode()
        mapped = map_document(raw, "a.htm", "10-K")
        old, new = old_passages(raw), passages(build_index(raw, "a.htm"))
        self.assertFalse(mapped["same_blocks"])
        self.assertNotEqual([p.kind for p in old], [p.kind for p in new])
        self.assertEqual(mapped["methods"], {"table_shape": 1, "text": 4})
        self.assertEqual([mapped["map"][p.narrative_id] for p in old], [p.passage_id for p in new])


if __name__ == "__main__":
    unittest.main()
