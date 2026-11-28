"""The two readers of a filing's -index.htm page: EX-13 names for loading, and document names for the corpus fetcher."""

import unittest

from linkgraph.annotation.fetch_corpus import parse_index_page
from linkgraph.core.errors import LinkgraphError
from linkgraph.sources.sec.documents import exhibit_13_names

PAGE = b"""<html><body>
<table class="tableFile" summary="Document Format Files">
  <tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>
  <tr><td>1</td><td>10-K</td><td><a href="x">abc-20251231.htm</a> iXBRL</td><td>10-K</td><td>1 MB</td></tr>
  <tr><td>2</td><td>ANNUAL REPORT</td><td>ex13.htm</td><td>EX-13</td><td>2 MB</td></tr>
  <tr><td>3</td><td>PART OF REPORT</td><td>ex13b.HTML</td><td>EX-13.1</td><td>1 MB</td></tr>
  <tr><td>4</td><td>PDF COPY</td><td>ex13.pdf</td><td>EX-13</td><td>1 MB</td></tr>
  <tr><td>5</td><td>SUBSIDIARIES</td><td>ex21.htm</td><td>EX-21</td><td>9 KB</td></tr>
  <tr><td>6</td><td>Nested</td><td><table><tr><td>inner</td></tr></table>ex99.htm</td><td>EX-99</td><td>1 KB</td></tr>
  <tr><td colspan="5">short row</td></tr>
</table>
<table><tr><th>Document</th><th>Type</th></tr><tr><td>outside.htm</td><td>EX-13</td></tr></table>
</body></html>"""

UNSAFE = PAGE.replace(b"ex21.htm", b"../ex21.htm")


class IndexPageTest(unittest.TestCase):
    def test_exhibit_13_names(self):
        self.assertEqual(exhibit_13_names(PAGE), ["ex13.htm", "ex13b.HTML"])

    def test_parse_index_page(self):
        self.assertEqual(parse_index_page(PAGE), [
            {"name": "abc-20251231.htm", "type": "10-K"},
            {"name": "ex13.htm", "type": "EX-13"},
            {"name": "ex13b.HTML", "type": "EX-13.1"},
            {"name": "ex13.pdf", "type": "EX-13"},
            {"name": "ex21.htm", "type": "EX-21"},
        ])

    def test_unsafe_name_is_refused(self):
        with self.assertRaises(LinkgraphError):
            parse_index_page(UNSAFE)
        self.assertEqual(exhibit_13_names(UNSAFE), ["ex13.htm", "ex13b.HTML"])

    def test_no_document_table(self):
        self.assertEqual(exhibit_13_names(b"<html><p>nothing</p></html>"), [])
        self.assertEqual(parse_index_page(b""), [])


if __name__ == "__main__":
    unittest.main()
