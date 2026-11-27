"""A superscript footnote mark is shown where the filing puts it: before a cell's text when it comes first, after it otherwise.
The parser's `text` and `footnote` of a cell, which its figures are read from, stay as they were."""

import unittest

from linkgraph.annotation.check_truth import document_text, squeeze
from linkgraph.tables import parser, reader

KEYS = {"text", "footnote", "class", "header", "bold", "colspan", "rowspan", "origin", "ix"}


def table(*cells: str) -> bytes:
    return ("<html><body><table>" + "".join(f"<tr><td>{cell}</td><td>Luxembourg</td></tr>" for cell in cells)
            + "</table></body></html>").encode()


def first_cells(content: bytes) -> list[dict]:
    [parsed] = parser.extract_tables(content.decode(), None, min_numeric_cells=0)
    return [row[0] for row in parsed.matrix]


def lines(content: bytes) -> list[str]:
    [(start, end)] = reader.table_intervals(content)
    view = reader.read_table(content, start, end, find_header=False)
    return [reader.row_text(row) for row in view.rows]


class Case(unittest.TestCase):
    def test_mark_before_text_is_shown_before_it(self):
        content = table('<font><sup style="vertical-align:top">i </sup></font><font>Applied Materials 2 LLC Luxembourg S.C.S. 3 S.C.S</font>')
        [cell] = first_cells(content)
        self.assertEqual((cell["text"], cell["footnote"], cell["footnote_before"]),
                         ("Applied Materials 2 LLC Luxembourg S.C.S. 3 S.C.S", "i", "i"))
        [line] = lines(content)
        self.assertEqual(line, "i Applied Materials 2 LLC Luxembourg S.C.S. 3 S.C.S Luxembourg")
        self.assertIn(squeeze(line), document_text(content))

    def test_mark_after_space_or_raised_span_still_comes_first(self):
        content = table("&#160;<sup>(1)</sup>Stock-based compensation", '<span style="vertical-align:super">*</span> Acme GmbH')
        self.assertEqual(lines(content), ["(1) Stock-based compensation Luxembourg", "* Acme GmbH Luxembourg"])

    def test_mark_after_text_is_shown_after_it_as_before(self):
        content = table("Acme Holdings B.V.<sup>(2)</sup>")
        [cell] = first_cells(content)
        self.assertEqual(set(cell), KEYS)
        self.assertEqual((cell["text"], cell["footnote"]), ("Acme Holdings B.V.", "(2)"))
        self.assertEqual(lines(content), ["Acme Holdings B.V.(2) Luxembourg"])

    def test_marks_on_both_sides_keep_their_sides(self):
        content = table("<sup>1</sup> Acme S.A.<sup>2</sup>")
        [cell] = first_cells(content)
        self.assertEqual((cell["text"], cell["footnote"], cell["footnote_before"]), ("Acme S.A.", "12", "1"))
        self.assertEqual(lines(content), ["1 Acme S.A.2 Luxembourg"])

    def test_cell_with_only_a_mark_is_unchanged(self):
        content = table("<sup>(3)</sup>")
        [cell] = first_cells(content)
        self.assertEqual(set(cell), KEYS)
        self.assertEqual((cell["text"], cell["footnote"]), ("", "(3)"))
        self.assertEqual(lines(content), ["(3) Luxembourg"])

    def test_side_of_the_mark_does_not_change_cell_facts(self):
        def facts(figure: str) -> list[dict]:
            content = f"<table><tr><td>Revenue</td><td>2025</td></tr><tr><td>Net sales</td><td>{figure}</td></tr></table>"
            [parsed] = parser.extract_tables(content, None, min_numeric_cells=0)
            return parsed.cell_facts()

        before, after = facts("<sup>(a)</sup>1,234"), facts("1,234<sup>(a)</sup>")
        self.assertEqual(before, after)
        self.assertEqual([(f["raw_text"], f["footnote"]) for f in before], [("2025", ""), ("1,234", "(a)")])


if __name__ == "__main__":
    unittest.main()
