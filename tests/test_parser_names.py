"""The parser's names are fixed (README, Fixed identifiers): a rule change that moves any block or passage must come with a
new INDEX or RULESET name and a map from the old ids, never silently under the old one. This test pins what the current
names produce on one document that exercises headings, list items, a data table, a layout table, page furniture and notes,
so a change of output under an unchanged name fails here instead of re-keying stored links unnoticed."""

import hashlib
import unittest

from linkgraph.parsing.index import build_index
from linkgraph.parsing.model import INDEX
from linkgraph.parsing.passages import RULESET, passages

SAMPLE = (b"<html><body>"
          b"<p style='font-weight:bold'>Item 1. Business</p>"
          b"<p>We design semiconductors. Sales to Apple Inc. accounted for 25% of net revenue in fiscal 2024, and our foundry, "
          b"Taiwan Semiconductor Manufacturing Company Limited (\"TSMC\"), makes all of our wafers.</p>"
          b"<p>\xe2\x80\xa2 Competition from larger firms</p>"
          b"<table><tr><td>Customer</td><td>2024</td><td>2023</td></tr><tr><td>Apple Inc.</td><td>25%</td><td>22%</td></tr>"
          b"<tr><td>Dell Inc.</td><td>$ 1,200</td><td>$ 900</td></tr></table>"
          b"<table><tr><td>The quick brown fox jumps over the lazy dog, laid out in a table for spacing alone, and nothing in it is a figure "
          b"of any kind at all, so it reads as prose.</td></tr></table>"
          b"<p style='page-break-after:always'>Example Corp | 2024 Form 10-K | 12</p>"
          b"<p>Note 3 \xe2\x80\x93 Revenue</p><p>Customers accounting for more than 10% of revenue included Apple Inc.</p>"
          b"</body></html>")
# The digests the names stand for. Change them only together with the names.
PINNED = {(INDEX, RULESET): ("bfee5deb1d34f35228512cef446416cf82aa53e78c12a885db9b8f63828274e3",
                             "7071b0998b74e2a39bc2368b97027ba809e8b429d6930896a8cde54613d7e124")}


class NamesStandForTheirOutput(unittest.TestCase):
    def test_the_current_names_give_the_pinned_output(self):
        index = build_index(SAMPLE, "guard.htm")
        passage_ids = hashlib.sha256("\n".join(p.passage_id for p in passages(index)).encode()).hexdigest()
        self.assertIn((INDEX, RULESET), PINNED, "new parser names: pin their output here")
        self.assertEqual((index.digest, passage_ids), PINNED[(INDEX, RULESET)],
                         f"the parser's output changed under the names {INDEX} and {RULESET}: give the changed rules a new "
                         "name and map the old ids to the new ones (README, Fixed identifiers)")


if __name__ == "__main__":
    unittest.main()
