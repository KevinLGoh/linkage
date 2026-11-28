"""The map from source_index_v1 passage ids to the current ones."""

import unittest

from linkgraph.benchmarks.parsing.passage_map import map_document
from linkgraph.parsing import build_index
from linkgraph.parsing.passages import passages

PROSE = "The Company designs and sells widgets to customers in many markets, and it describes them in the paragraphs below."
DOCUMENT = f"<html><body><p>Item 7. Management's discussion and analysis of the results of the year, set out below</p><p>{PROSE}</p></body></html>".encode()
ENVELOPED = b"<DOCUMENT>\n<TYPE>10-K\n<SEQUENCE>1\n<FILENAME>a.htm\n<DESCRIPTION>ANNUAL REPORT\n<TEXT>\n" + DOCUMENT + b"\n</TEXT>\n</DOCUMENT>\n"


class PassageMap(unittest.TestCase):
    def test_each_v1_passage_goes_to_the_passage_at_its_offsets(self):
        mapped = map_document(DOCUMENT, "a.htm")
        old = passages(build_index(DOCUMENT, "a.htm", index="source_index_v1"))
        new = passages(build_index(DOCUMENT, "a.htm"))
        self.assertEqual([mapped["map"][p.passage_id] for p in old], [p.passage_id for p in new])
        self.assertEqual((mapped["methods"], mapped["unjoined"]), ({"same_offsets": 2}, []))
        self.assertEqual((old[0].kind, new[0].kind), ("heading", "paragraph"))

    def test_the_envelope_s_lines_have_no_current_passage_and_are_listed(self):
        mapped = map_document(ENVELOPED, "a.htm")
        old = passages(build_index(ENVELOPED, "a.htm", index="source_index_v1"))
        self.assertEqual((mapped["old_passages"], mapped["new_passages"], mapped["methods"]), (len(old), 2, {"same_offsets": 2}))
        self.assertEqual(len(mapped["unjoined"]), len(old) - 2)
        self.assertTrue(set(mapped["unjoined"]).issubset({p.passage_id for p in old if p.text in {"10-K", "1", "a.htm", "ANNUAL REPORT", "10-K 1"}}))


if __name__ == "__main__":
    unittest.main()
