"""What the source index holds beside its blocks, anchors, links and table cells, and the passages built on its blocks."""

import bisect
import unittest

from linkgraph.parsing import build_index, invariants
from linkgraph.parsing.passages import RULESET, passage_id, passages
from linkgraph.parsing.tree import build_tree, text_stream

PROSE = "The Company designs and sells widgets to customers in many markets, and it describes them in the paragraphs below."


def page(body: str) -> bytes:
    return f"<html><body>{body}</body></html>".encode()


class AnchorsAndLinks(unittest.TestCase):
    RAW = page(f'<p><a href="#i7">Item 7</a> and <a href="https://example.com/x">elsewhere</a></p><p>{PROSE}</p>'
               f'<div id="i7"></div><p><b>Item 7. Discussion</b></p><p><a name="top"></a>{PROSE} More.</p>'
               '<form><input name="q"></form><ix:header><ix:nonnumeric id="f1">hidden fact</ix:nonnumeric></ix:header>')

    def setUp(self):
        self.index = build_index(self.RAW, "document.htm")

    def test_an_id_and_a_name_on_an_a_are_anchors_and_a_field_name_is_not(self):
        self.assertEqual([(a.name, a.attribute, a.hidden) for a in self.index.anchors],
                         [("i7", "id", False), ("top", "name", False), ("f1", "id", True)])

    def test_an_empty_anchor_lands_on_the_block_after_it(self):
        ends = [block.end for block in self.index.blocks]
        at = {a.name: bisect.bisect_right(ends, a.position) for a in self.index.anchors}
        self.assertEqual(self.index.blocks[at["i7"]].text, "Item 7. Discussion")
        self.assertEqual(self.index.blocks[at["top"]].text, f"{PROSE} More.")

    def test_a_link_covers_its_own_text(self):
        first, second = self.index.links
        self.assertEqual((first.target, second.target), ("#i7", "https://example.com/x"))
        block = self.index.blocks[0]
        self.assertEqual(block.text[first.start - block.start:first.end - block.start], "Item 7")


class Cells(unittest.TestCase):
    def test_cells_keep_their_text_spans_and_header_mark(self):
        rows = ('<tr><th colspan="2">Customer</th><th>Share</th></tr>'
                '<tr><td rowspan="2">Acme<sup>(1)</sup> Ltd.</td><td>2025</td><td>12%</td></tr><tr><td>2024</td><td>11%</td></tr>')
        index = build_index(page(f"<p>{PROSE}</p><table>{rows}</table>"), "document.htm")
        table = index.tables[0]
        self.assertEqual([[cell.text for cell in row] for row in table.rows],
                         [["Customer", "Share"], ["Acme(1) Ltd.", "2025", "12%"], ["2024", "11%"]])
        self.assertEqual([(c.colspan, c.rowspan, c.header) for c in table.rows[0]], [(2, 1, True), (1, 1, True)])
        self.assertEqual(table.rows[1][0].rowspan, 2)

    def test_a_data_table_block_names_its_table(self):
        rows = "".join(f"<tr><td>Customer {name}</td><td>{share}%</td><td>{share + 1}%</td></tr>" for name, share in (("A", 12), ("B", 11)))
        index = build_index(page(f"<p>{PROSE}</p><table>{rows}</table>"), "document.htm")
        block = next(block for block in index.blocks if block.kind == "table")
        table = next(table for table in index.tables if table.path == block.path)
        self.assertEqual((table.start, table.end), (block.start, block.end))

    def test_text_the_filing_hides_in_a_cell_is_left_out_and_counted(self):
        row = '<tr><td><span style="display:none">Total assets</span></td><td>$</td><td>1,372</td></tr>'
        cells = build_index(page(f"<table>{row}{row}</table>"), "document.htm").tables[0].rows[0]
        self.assertEqual([(cell.text, cell.hidden_characters) for cell in cells], [("", len("Totalassets")), ("$", 0), ("1,372", 0)])

    def test_the_cells_reproduce_from_their_offsets_and_a_moved_one_is_reported(self):
        row = '<tr><td>Acme<sup>(1)</sup> <span style="display:none">hidden</span>Ltd.</td><td>12%</td><td>13%</td></tr>'
        raw = page(f"<p>{PROSE}</p><table>{row}{row}</table>")
        index = build_index(raw, "document.htm")
        self.assertEqual(invariants.all_problems(index, raw)["cells"], [])
        table = index.tables[0]
        cell = table.rows[0][0]
        moved = table.__class__(**{**table.__dict__, "rows": ((cell.__class__(**{**cell.__dict__, "end": cell.end - 2}), *table.rows[0][1:]), table.rows[1])})
        broken = index.__class__(**{**index.__dict__, "tables": (moved,)})
        self.assertTrue(invariants.all_problems(broken, raw)["cells"])

    def test_a_table_inside_a_cell_is_a_table_of_its_own(self):
        inner = "<table><tr><td>Inner</td><td>cell</td></tr></table>"
        index = build_index(page(f"<table><tr><td>Outer</td><td>{inner}</td></tr></table>"), "document.htm")
        self.assertEqual([(t.depth, [[c.text for c in row] for row in t.rows]) for t in index.tables],
                         [(0, [["Outer", "Inner cell"]]), (1, [["Inner", "cell"]])])

    def test_a_cell_is_the_stream_between_its_offsets(self):
        raw = page(f"<p>{PROSE}</p><table><tr><td>Acme Holdings Ltd.</td><td>Delaware</td></tr></table>")
        stream = text_stream(build_tree(raw))
        for cell in build_index(raw, "document.htm").tables[0].rows[0]:
            self.assertEqual(stream[cell.start:cell.end], cell.text)


class Passages(unittest.TestCase):
    def test_a_sentence_split_by_a_page_is_one_passage(self):
        furniture = "".join(f"<p>{n}</p>" for n in (3, 4))
        raw = page(f'<p>{PROSE[:-1]} and that</p><p style="text-align:center">7</p><hr><p>continue on the next page of the report.</p>{furniture}')
        index = build_index(raw, "document.htm")
        found = passages(index)
        self.assertEqual(found[0].text, f"{PROSE[:-1]} and that continue on the next page of the report.")
        self.assertEqual(len(found[0].block_ids), 2)
        self.assertNotIn("7", [passage.text for passage in found])

    def test_a_heading_broken_over_two_lines_is_one_passage(self):
        raw = page(f"<p><b>MANAGEMENT'S DISCUSSION AND ANALYSIS OF</b></p><p><b>FINANCIAL CONDITION</b></p><p>{PROSE}</p>")
        found = passages(build_index(raw, "document.htm"))
        self.assertEqual([(p.kind, p.text) for p in found][0], ("heading", "MANAGEMENT'S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION"))

    def test_an_id_comes_from_the_blocks_alone(self):
        index = build_index(page(f"<p><b>Item 1. Business</b></p><p>{PROSE}</p>"), "document.htm")
        found = passages(index)
        self.assertEqual([p.passage_id for p in found], [passage_id(RULESET, [block.block_id]) for block in index.blocks])
        self.assertEqual([(p.start, p.end, p.index) for p in found], [(b.start, b.end, b.order) for b in index.blocks])


if __name__ == "__main__":
    unittest.main()
