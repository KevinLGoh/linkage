"""The join of edgartools' tables to the tables of the source index, with hand-made hints, so it runs without edgartools."""

import unittest

from linkgraph.parsing import build_index
from linkgraph.parsing.model import Cell, SourceTable
from linkgraph.structured import tables
from linkgraph.structured.edgartools import TableHint, TableHints

PROSE = "The Company designs and sells widgets to customers in many markets, and it describes them in the paragraphs below."


def table(*rows: tuple[str, ...]) -> str:
    return "<table>" + "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows) + "</table>"


def index_of(*tables_html: str):
    return build_index(f"<html><body><p>{PROSE}</p>{''.join(tables_html)}</body></html>".encode(), "document.htm")


def hint(order: int, header=(), body=(), footer=(), caption=None, table_type="GENERAL") -> TableHint:
    return TableHint(order, tuple(header), tuple(body), tuple(footer), caption, table_type)


def hints(*found: TableHint) -> TableHints:
    return TableHints("edgartools", "6.4.0", tuple(found), (("lxml", "6.2.0"),))


CUSTOMERS = table(("Customer", "2025", "2024"), ("Acme Ltd.", "12%", "11%"), ("Bolt Inc.", "10%", "9%"))
SUBSIDIARIES = table(("Name", "Jurisdiction"), ("Acme Holdings Ltd.", "Delaware"))
REPEATED = table(("Total", "100%"))


class PairingTables(unittest.TestCase):
    def test_a_table_is_paired_by_its_text_and_its_rows_take_edgartools_roles(self):
        joined = tables.join(index_of(CUSTOMERS), hints(hint(0, header=[("Customer", "2025", "2024")],
                                                            body=[("Acme Ltd.", "12 %", "11 %"), ("Bolt Inc.", "10 %", "9 %")],
                                                            table_type="FINANCIAL")))
        only = joined.tables[0]
        self.assertEqual((only.method, only.hints, only.row_roles, only.table_type),
                         (tables.TEXT_UNIQUE, (0,), ("header", "body", "body"), "FINANCIAL"))
        self.assertEqual((joined.hints_unpaired, joined.warnings), ((), ()))

    def test_repeated_tables_are_paired_in_order_between_tables_that_are_unique(self):
        index = index_of(REPEATED, CUSTOMERS, REPEATED, SUBSIDIARIES, REPEATED)
        total = hint(0, body=[("Total", "100%")])
        found = hints(total, hint(1, body=[("Customer", "2025", "2024"), ("Acme Ltd.", "12%", "11%"), ("Bolt Inc.", "10%", "9%")]),
                      hint(2, body=[("Total", "100%")]), hint(3, header=[("Name", "Jurisdiction")], body=[("Acme Holdings Ltd.", "Delaware")]),
                      hint(4, body=[("Total", "100%")]))
        joined = tables.join(index, found)
        self.assertEqual([(t.hints, t.method) for t in joined.tables],
                         [((0,), tables.TEXT_IN_ORDER), ((1,), tables.TEXT_UNIQUE), ((2,), tables.TEXT_IN_ORDER), ((3,), tables.TEXT_UNIQUE),
                          ((4,), tables.TEXT_IN_ORDER)])

    def test_a_table_edgartools_drops_does_not_shift_the_repeated_ones_after_it(self):
        index = index_of(REPEATED, CUSTOMERS, REPEATED, REPEATED)
        found = hints(hint(0, body=[("Customer", "2025", "2024"), ("Acme Ltd.", "12%", "11%"), ("Bolt Inc.", "10%", "9%")]),
                      hint(1, body=[("Total", "100%")]), hint(2, body=[("Total", "100%")]))
        joined = tables.join(index, found)
        self.assertEqual([(t.hints, t.method) for t in joined.tables],
                         [((), tables.UNRESOLVED), ((0,), tables.TEXT_UNIQUE), ((1,), tables.TEXT_IN_ORDER), ((2,), tables.TEXT_IN_ORDER)])
        self.assertEqual([w["code"] for w in joined.warnings], ["table_not_in_edgartools"])

    def test_a_table_only_edgartools_has_is_listed(self):
        joined = tables.join(index_of(CUSTOMERS), hints(hint(0, body=[("Hidden", "table")]),
                                                        hint(1, body=[("Customer", "2025", "2024"), ("Acme Ltd.", "12%", "11%"),
                                                                      ("Bolt Inc.", "10%", "9%")])))
        self.assertEqual((joined.tables[0].hints, joined.hints_unpaired), ((1,), (0,)))
        self.assertEqual([w["code"] for w in joined.warnings], ["table_only_in_edgartools"])

    def test_a_table_with_no_text_is_not_paired(self):
        joined = tables.join(index_of(table(("&nbsp;", "")), CUSTOMERS),
                             hints(hint(0, body=[("Customer", "2025", "2024"), ("Acme Ltd.", "12%", "11%"), ("Bolt Inc.", "10%", "9%")])))
        self.assertEqual([(t.method, t.row_roles) for t in joined.tables][0], (tables.NO_TEXT, ("empty",)))

    def test_other_text_in_the_same_place_names_no_row(self):
        index = index_of(CUSTOMERS, table(("Left", "1"), ("Right", "2")), SUBSIDIARIES)
        found = hints(hint(0, body=[("Customer", "2025", "2024"), ("Acme Ltd.", "12%", "11%"), ("Bolt Inc.", "10%", "9%")]),
                      hint(1, header=[("Something", "else")], body=[("entirely", "9")]),
                      hint(2, body=[("Name", "Jurisdiction"), ("Acme Holdings Ltd.", "Delaware")]))
        middle = tables.join(index, found).tables[1]
        self.assertEqual((middle.method, middle.row_roles), (tables.ORDER_ONLY, ("unmatched", "unmatched")))


class OtherShapes(unittest.TestCase):
    FIRST = table(("Acme Holdings Ltd.", "Delaware"), ("Bolt Holdings Inc.", "Nevada"))
    SECOND = table(("Cord Holdings GmbH", "Germany"), ("Dyne Holdings B.V.", "Netherlands"))

    def test_tables_edgartools_reads_as_one_are_each_paired_with_it(self):
        one = hint(0, header=[("Acme Holdings Ltd.", "Delaware")],
                   body=[("Bolt Holdings Inc.", "Nevada"), ("Cord Holdings GmbH", "Germany"), ("Dyne Holdings B.V.", "Netherlands")])
        joined = tables.join(index_of(self.FIRST, self.SECOND), hints(one))
        self.assertEqual([(t.hints, t.method, t.row_roles) for t in joined.tables],
                         [((0,), tables.JOINED, ("header", "body")), ((0,), tables.JOINED, ("body", "body"))])
        self.assertEqual(joined.hints_unpaired, ())

    def test_a_table_edgartools_reads_as_several_takes_all_of_them(self):
        whole = table(("Acme Holdings Ltd.", "Delaware"), ("Bolt Holdings Inc.", "Nevada"), ("Cord Holdings GmbH", "Germany"))
        parts = hints(hint(0, header=[("Acme Holdings Ltd.", "Delaware")], body=[("Bolt Holdings Inc.", "Nevada")]),
                      hint(1, body=[("Cord Holdings GmbH", "Germany")]))
        only = tables.join(index_of(whole), parts).tables[0]
        self.assertEqual((only.hints, only.method, only.row_roles), ((0, 1), tables.SPLIT, ("header", "body", "body")))

    def test_the_same_characters_in_another_order_pair_a_table_between_two_others(self):
        moved = hint(1, header=[("2025", "Customer", "2024")], body=[("Acme Ltd.", "12%", "11%"), ("Bolt Inc.", "10%", "9%")])
        joined = tables.join(index_of(SUBSIDIARIES, CUSTOMERS, REPEATED),
                             hints(hint(0, body=[("Name", "Jurisdiction"), ("Acme Holdings Ltd.", "Delaware")]), moved,
                                   hint(2, body=[("Total", "100%")])))
        middle = joined.tables[1]
        self.assertEqual((middle.method, middle.row_roles), (tables.SAME_CHARACTERS, ("unmatched", "body", "body")))

    def test_a_header_row_partway_down_is_found_though_edgartools_gives_its_headers_first(self):
        grants = table(("In thousands", "Shares"), ("Outstanding, 2013", "344"), ("Grants", ""), ("Exercises", "129"))
        found = hints(hint(0, body=[("Name", "Jurisdiction"), ("Acme Holdings Ltd.", "Delaware")]),
                      hint(1, header=[("In thousands", "Shares"), ("Grants", "")], body=[("Outstanding, 2013", "344"), ("Exercises", "129")]),
                      hint(2, body=[("Total", "100%")]))
        middle = tables.join(index_of(SUBSIDIARIES, grants, REPEATED), found).tables[1]
        self.assertEqual((middle.method, middle.row_roles), (tables.SAME_CHARACTERS, ("header", "body", "header", "body")))

    def test_more_text_than_the_filing_hides_is_not_taken_for_hidden_text(self):
        hiding = ('<table><tr><td>Assets</td><td>2025</td></tr><tr><td><span style="display:none">Total</span></td><td>1,372</td></tr>'
                  "<tr><td>Cash</td><td>82</td></tr></table>")
        far_longer = hint(1, body=[("Assets and a great deal more than was ever hidden", "2025"), ("Total", "1,372"), ("Cash", "82")])
        found = hints(hint(0, body=[("Name", "Jurisdiction"), ("Acme Holdings Ltd.", "Delaware")]), far_longer, hint(2, body=[("Total", "100%")]))
        middle = tables.join(index_of(SUBSIDIARIES, hiding, REPEATED), found).tables[1]
        self.assertEqual(middle.method, tables.ORDER_ONLY)


class HiddenText(unittest.TestCase):
    HIDING = ('<table><tr><td>Assets</td><td>2025</td></tr>'
              '<tr><td><span style="display:none">Total assets</span></td><td>1,372</td></tr><tr><td>Cash</td><td>82</td></tr></table>')

    def test_text_the_filing_hides_and_edgartools_shows_still_pairs_the_table_and_its_rows(self):
        joined = tables.join(index_of(CUSTOMERS, self.HIDING, SUBSIDIARIES),
                             hints(hint(0, body=[("Customer", "2025", "2024"), ("Acme Ltd.", "12%", "11%"), ("Bolt Inc.", "10%", "9%")]),
                                   hint(1, header=[("Assets", "2025")], body=[("Total assets", "1,372"), ("Cash", "82")]),
                                   hint(2, body=[("Name", "Jurisdiction"), ("Acme Holdings Ltd.", "Delaware")])))
        hiding = joined.tables[1]
        self.assertEqual((hiding.method, hiding.row_roles), (tables.HIDDEN_TEXT, ("header", "body", "body")))


class Rows(unittest.TestCase):
    def test_a_hidden_match_cannot_be_reused_by_a_later_exact_match(self):
        rows = tuple((Cell(text, None, None, 1, 1, False, hidden),)
                     for text, hidden in [("Acme", 1), ("Acme1", 0), ("Acme1", 0)])
        source = SourceTable(0, 0, 0, "", 0, rows)
        theirs = [(tables.HEADER, "Acme1"), (tables.BODY, "Acme1")]
        self.assertEqual(tables._row_roles(source, theirs, start=1), (tables.BODY, tables.HEADER, tables.UNMATCHED))

    def test_a_row_edgartools_lacks_is_unmatched_and_the_rows_after_it_keep_their_roles(self):
        joined = tables.join(index_of(CUSTOMERS), hints(hint(0, header=[("Customer", "2025", "2024")], body=[("Bolt Inc.", "10%", "9%")])))
        # The one table on each side is paired by its place, and with other text no row of it is named.
        self.assertEqual(joined.tables[0].method, tables.ORDER_ONLY)
        partial = tables._row_roles(index_of(CUSTOMERS).tables[0], tables._hint_rows(hint(0, header=[("Customer", "2025", "2024")], body=[("Bolt Inc.", "10%", "9%")])))
        self.assertEqual(partial, ("header", "unmatched", "body"))

    def test_the_same_inputs_give_the_same_digest(self):
        found = hints(hint(0, header=[("Name", "Jurisdiction")], body=[("Acme Holdings Ltd.", "Delaware")]))
        self.assertEqual(tables.join(index_of(SUBSIDIARIES), found).digest, tables.join(index_of(SUBSIDIARIES), found).digest)

    def test_a_summary_counts_methods_and_roles(self):
        found = hints(hint(0, header=[("Name", "Jurisdiction")], body=[("Acme Holdings Ltd.", "Delaware")]))
        counted = tables.summary([tables.join(index_of(SUBSIDIARIES), found)])
        self.assertEqual((counted["methods"], counted["rows_of_those"]), ({tables.TEXT_UNIQUE: 1}, {"body": 1, "header": 1}))


if __name__ == "__main__":
    unittest.main()
