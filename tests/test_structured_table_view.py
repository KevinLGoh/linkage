"""The table view: the index's cells laid out in columns, and header rows set apart by the roles the table join gives."""

import unittest

from linkgraph.parsing import build_index
from linkgraph.parsing.passages import passages
from linkgraph.structured import table_view

PROSE = "The Company designs and sells widgets to customers in many markets, and it describes them in the paragraphs below."


def table_of(rows_html: str, before: str = ""):
    return build_index(f"<html><body><p>{PROSE}</p>{before}<table>{rows_html}</table></body></html>".encode(), "document.htm")


def row(*cells: str) -> str:
    return "<tr>" + "".join(cell if cell.startswith("<t") else f"<td>{cell}</td>" for cell in cells) + "</tr>"


CUSTOMERS = row("Customer", "", "2025", "", "2024") + row("Acme Ltd.", "$", "12.1", "$", "11.0") + row("Bolt Inc.", "", "10.4", "", "9.9")


class Columns(unittest.TestCase):
    def test_with_no_roles_every_row_is_a_row_and_a_currency_symbol_goes_with_its_value(self):
        shown = table_view.view(table_of(CUSTOMERS).tables[0])
        self.assertEqual(shown.rows, (("Customer", "2025", "2024"), ("Acme Ltd.", "$ 12.1", "$ 11.0"), ("Bolt Inc.", "10.4", "9.9")))
        self.assertEqual((shown.header_lines, shown.column_labels, shown.headers_from), ((), ("", "", ""), "none"))

    def test_any_currency_sign_goes_with_its_value(self):
        rows = row("Customer", "", "2025") + row("Acme Ltd.", "₩", "12.1") + row("Bolt Inc.", "₹", "10.4")
        shown = table_view.view(table_of(rows).tables[0])
        self.assertEqual(shown.rows, (("Customer", "2025"), ("Acme Ltd.", "₩ 12.1"), ("Bolt Inc.", "₹ 10.4")))

    def test_a_cell_spanning_rows_is_on_each_row_it_spans(self):
        rows = row('<td rowspan="2">Acme Ltd.</td>', "Direct", "12%") + row("Indirect", "3%") + row("Bolt Inc.", "Direct", "10%")
        shown = table_view.view(table_of(rows).tables[0])
        self.assertEqual(shown.rows, (("Acme Ltd.", "Direct", "12%"), ("Acme Ltd.", "Indirect", "3%"), ("Bolt Inc.", "Direct", "10%")))

    def test_a_cell_spanning_columns_is_shown_once(self):
        rows = row('<td colspan="3">Subsidiaries of the Registrant</td>') + row("Acme Holdings Ltd.", "", "Delaware")
        shown = table_view.view(table_of(rows).tables[0])
        self.assertEqual([table_view.row_text(line) for line in shown.rows], ["Subsidiaries of the Registrant", "Acme Holdings Ltd. Delaware"])

    def test_a_table_with_no_text_has_no_view(self):
        self.assertIsNone(table_view.view(table_of(row("&nbsp;", "")).tables[0]))


class Headers(unittest.TestCase):
    def test_leading_header_rows_become_header_lines_and_column_labels(self):
        shown = table_view.view(table_of(CUSTOMERS).tables[0], ("header", "body", "body"), "Largest customers")
        self.assertEqual((shown.title, shown.header_lines, shown.column_labels), ("Largest customers", ("Customer 2025 2024",), ("Customer", "2025", "2024")))
        self.assertEqual((shown.rows, shown.headers_from), ((("Acme Ltd.", "$ 12.1", "$ 11.0"), ("Bolt Inc.", "10.4", "9.9")), "edgartools"))

    def test_a_header_named_partway_down_stays_a_row_and_is_pointed_out(self):
        rows = row("Name", "Jurisdiction") + row("Acme Holdings Ltd.", "Delaware") + row("Foreign subsidiaries", "") + row("Cord GmbH", "Germany")
        shown = table_view.view(table_of(rows).tables[0], ("header", "body", "header", "body"))
        self.assertEqual(shown.header_lines, ("Name Jurisdiction",))
        self.assertEqual([table_view.row_text(line) for line in shown.rows], ["Acme Holdings Ltd. Delaware", "Foreign subsidiaries", "Cord GmbH Germany"])
        self.assertEqual(shown.headings_in_rows, (1,))

    def test_a_table_named_all_header_keeps_every_row_as_a_row(self):
        rows = row("Acme Holdings Ltd.", "Delaware") + row("Bolt Holdings Inc.", "Nevada")
        shown = table_view.view(table_of(rows).tables[0], ("header", "header"))
        self.assertEqual((len(shown.rows), shown.header_lines, shown.headers_from), (2, (), "none"))

    def test_roles_that_name_no_header_leave_every_row_a_row(self):
        shown = table_view.view(table_of(CUSTOMERS).tables[0], ("unmatched", "unmatched", "unmatched"))
        self.assertEqual((len(shown.rows), shown.headers_from), (3, "none"))


class EveryRowOnce(unittest.TestCase):
    def test_the_view_shows_each_row_with_text_once(self):
        index = table_of(CUSTOMERS)
        for roles in (None, ("header", "body", "body"), ("header", "header", "header")):
            self.assertEqual(table_view.view_problems(index.tables[0], table_view.view(index.tables[0], roles)), [])

    def test_a_row_left_out_is_reported(self):
        index = table_of(CUSTOMERS)
        shown = table_view.view(index.tables[0])
        short = shown.__class__(**{**shown.__dict__, "rows": shown.rows[:-1]})
        self.assertTrue(table_view.view_problems(index.tables[0], short))
        self.assertTrue(table_view.view_problems(index.tables[0], None))


class FindingATable(unittest.TestCase):
    def test_a_table_passage_finds_its_table_by_its_place_in_the_stream(self):
        data = "".join(row(f"Customer {name}", f"{share}%", f"{share + 1}%") for name, share in (("A", 12), ("B", 11)))
        outer = f"<table>{row('Layout', f'<td><table>{data}</table></td>')}</table>"
        index = build_index(f"<html><body><p>{PROSE}</p>{outer}</body></html>".encode(), "document.htm")
        passage = next(p for p in passages(index) if p.kind == "table")
        found = table_view.table_at(index, passage.start, passage.end)
        self.assertEqual((found.depth, table_view.view(found).rows), (1, (("Customer A", "12%", "13%"), ("Customer B", "11%", "12%"))))

    def test_a_place_outside_every_table_finds_none(self):
        index = table_of(CUSTOMERS)
        self.assertIsNone(table_view.table_at(index, index.blocks[0].start, index.blocks[0].end))


if __name__ == "__main__":
    unittest.main()
