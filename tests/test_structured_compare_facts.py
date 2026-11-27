"""The comparison of the two XBRL fact readers, on hand-made facts, so it runs without edgartools."""

import unittest
from decimal import Decimal

from linkgraph.structured.compare_facts import compare, totals


def ours(element_id="f-1", **changes):
    row = {"source_element_id": element_id, "qname": "us-gaap:Revenues", "context_id": "c-1", "period_type": "duration",
           "period_start": "2025-01-01", "period_end": "2025-12-31", "dimensions": "", "unit": "USD", "decimals": "-6",
           "xsi_nil": False, "is_hidden": False, "normalized_value": Decimal("355533000000")}
    return {**row, **changes}


def theirs(element_id="f-1", context=None, **changes):
    fact = {"element_id": element_id, "concept": "us-gaap:Revenues", "context_ref": "c-1", "value": "355533000000",
            "numeric_value": 355533000000.0, "unit": "USD", "decimals": "-6", "is_nil": False, "is_numeric": True, "hidden": False,
            "context": {"period_type": "duration", "start_date": "2025-01-01", "end_date": "2025-12-31", **(context or {})}}
    return {**fact, **changes}


def differing(report) -> dict[str, int]:
    return {field: count for field, count in report["differences"].items() if count}


class Pairing(unittest.TestCase):
    def test_the_same_fact_from_both_readers_differs_nowhere(self):
        report = compare([ours()], [theirs()])
        self.assertEqual((report["paired"], report["only_local"], report["only_edgartools"]), (1, 0, 0))
        self.assertEqual((differing(report), report["examples"], report["edgartools_inexact_floats"]), ({}, {}, 0))

    def test_a_fact_only_one_reader_has_is_counted_on_its_side(self):
        report = compare([ours("f-1"), ours("f-2")], [theirs("f-1"), theirs("f-3")])
        self.assertEqual((report["paired"], report["only_local"], report["only_edgartools"]), (1, 1, 1))

    def test_facts_the_element_id_cannot_tell_apart_are_not_paired(self):
        report = compare([ours(""), ours("f-2"), ours("f-2"), ours("f-3")], [theirs(None), theirs("f-2"), theirs("f-3"), theirs("f-3")])
        self.assertEqual((report["local_without_element_id"], report["edgartools_without_element_id"]), (1, 1))
        self.assertEqual((report["local_repeated_element_ids"], report["edgartools_repeated_element_ids"]), (1, 1))
        self.assertEqual(report["paired"], 0)


class Fields(unittest.TestCase):
    def test_an_instant_and_dimensions_are_compared_in_one_form(self):
        mine = ours(period_type="instant", period_start="", period_end="2025-12-31",
                    dimensions="srt:ProductOrServiceAxis=us-gaap:ProductMember;us-gaap:StatementBusinessSegmentsAxis=x:AMember")
        other = theirs(context={"period_type": "instant", "instant": "2025-12-31", "start_date": None, "end_date": None,
                                "dimensions": {"us-gaap:StatementBusinessSegmentsAxis": "x:AMember",
                                               "srt:ProductOrServiceAxis": "us-gaap:ProductMember"}})
        self.assertEqual(differing(compare([mine], [other])), {})

    def test_each_differing_field_is_counted_with_an_example(self):
        report = compare([ours(unit="trv:claims", xsi_nil=False, decimals="0")], [theirs(unit="claims", is_nil=True, decimals="-3")])
        self.assertEqual(differing(report), {"unit": 1, "decimals": 1, "nil": 1})
        self.assertEqual(report["examples"]["unit"], [{"element_id": "f-1", "concept": "us-gaap:Revenues", "local": "trv:claims", "edgartools": "claims"}])

    def test_a_figure_only_one_reader_could_read_is_a_numeric_difference_not_a_value_one(self):
        report = compare([ours(normalized_value="")], [theirs(value="2", numeric_value=2.0)])
        self.assertEqual(differing(report), {"numeric": 1})

    def test_figures_are_compared_as_digits(self):
        self.assertEqual(differing(compare([ours(normalized_value=Decimal("1.10"))], [theirs(value="1.1", numeric_value=1.1)])), {})
        self.assertEqual(differing(compare([ours(normalized_value=Decimal("1.11"))], [theirs(value="1.1", numeric_value=1.1)])), {"value": 1})

    def test_text_values_are_not_compared(self):
        report = compare([ours(normalized_value="", unit="", decimals="")],
                         [theirs(value="10-K", numeric_value=None, is_numeric=False, unit=None, decimals=None)])
        self.assertEqual(differing(report), {})

    def test_a_float_that_is_not_the_figures_digits_is_counted(self):
        digits = "12345678901234567890.12"
        report = compare([ours(normalized_value=Decimal(digits))], [theirs(value=digits, numeric_value=float(digits))])
        self.assertEqual((differing(report), report["edgartools_inexact_floats"]), ({}, 1))


class Totals(unittest.TestCase):
    def test_documents_are_summed(self):
        one = compare([ours()], [theirs(unit="usd")])
        summed = totals({"a": one, "b": one})
        self.assertEqual((summed["documents"], summed["paired"], summed["differences"]["unit"]), (2, 2, 2))


if __name__ == "__main__":
    unittest.main()
