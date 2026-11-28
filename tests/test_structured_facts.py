"""Facts through edgartools, with its reading of a document made by hand, so this runs without the library."""

import unittest
from unittest import mock

from linkgraph.core.errors import LinkgraphError
from linkgraph.core.evidence_ids import fact_id
from linkgraph.sources.sec.delivery import content_sha256
from linkgraph.structured import edgartools, facts

RAW = b"<html><body><p>Revenue from one customer was 46% of the total.</p></body></html>"
DIMENSIONS = {"us-gaap:ConcentrationRiskByBenchmarkAxis": "us-gaap:SalesRevenueNetMember", "srt:MajorCustomersAxis": "rfmd:AppleMember"}


def fact(concept, value, element_id="", dimensions=None, numeric=True, **more):
    return {"element_id": element_id, "concept": concept, "context_ref": "c-1", "value": value, "numeric_value": None, "unit": "pure",
            "decimals": "2", "scale": None, "sign": None, "is_nil": False, "is_numeric": numeric, "hidden": False,
            "context": {"start_date": "2023-04-02", "end_date": "2024-03-30", "dimensions": dimensions or {}}, **more}


def reading(*found):
    return mock.patch.object(edgartools, "inline_facts",
                             return_value={"source": "edgartools", "version": "6.4.0", "dependencies": {}, "facts": {"a10k.htm": list(found)}})


class Facts(unittest.TestCase):
    def setUp(self):
        facts.clear_cache()

    def test_a_row_has_the_number_its_period_and_where_it_came_from(self):
        with reading(fact("us-gaap:Revenues", "1234000000", "f-1"), fact("dei:EntityRegistrantName", "Acme", numeric=False)):
            first, second = facts.rows(RAW, "a10k.htm")
        self.assertEqual((first["normalized_value"], first["period_start"], first["period_end"], first["source_element_id"], first["source_order"]),
                         ("1234000000", "2023-04-02", "2024-03-30", "f-1", 0))
        self.assertEqual((second["normalized_value"], second["source_order"]), (None, 1))

    def test_customers_are_the_members_of_the_major_customers_axis(self):
        other = {**DIMENSIONS, "us-gaap:ConcentrationRiskByBenchmarkAxis": "us-gaap:AccountsReceivableMember"}
        with reading(fact("us-gaap:ConcentrationRiskPercentage1", "0.46", dimensions=DIMENSIONS),
                     fact("us-gaap:ConcentrationRiskPercentage1", "0.31", dimensions=other),
                     fact("us-gaap:ConcentrationRiskPercentage1", "0.9", dimensions={"srt:ProductOrServiceAxis": "x:WidgetsMember"}),
                     fact("us-gaap:Revenues", "5", dimensions=DIMENSIONS)):
            self.assertEqual(facts.customer_members(RAW, "a10k.htm"),
                             {"customer_members": {"rfmd:AppleMember": ["AccountsReceivable", "SalesRevenueNet"]}})

    def test_a_document_with_no_facts_has_no_customers_to_report(self):
        with reading():
            self.assertIsNone(facts.customer_members(RAW, "a10k.htm"))

    def test_a_filing_s_facts_are_under_the_ids_they_always_had(self):
        filing = {"cik": "0000000001", "accession": "0000000001-24-000001", "primary_document": "a10k.htm",
                  "primary_document_url": "https://www.sec.gov/Archives/edgar/data/1/x/a10k.htm"}
        with reading(fact("us-gaap:Revenues", "1234000000", "f-1")), mock.patch.object(facts._transport, "http_get", return_value=RAW) as fetched:
            loaded = facts.load(filing, {})
            again = facts.load(filing, {})
        self.assertIs(loaded, again)
        fetched.assert_called_once()
        expected = fact_id(content_sha256(RAW), {"source_element_id": "f-1", "source_order": 0})
        self.assertEqual(list(loaded.by_id), [expected])
        self.assertEqual(loaded.by_id[expected]["concept"], "us-gaap:Revenues")

    def test_a_filing_with_no_inline_facts_says_so(self):
        filing = {"cik": "0000000001", "accession": "0000000001-12-000001", "primary_document": "a10k.htm",
                  "primary_document_url": "https://www.sec.gov/Archives/edgar/data/1/x/a10k.htm"}
        with reading(), mock.patch.object(facts._transport, "http_get", return_value=RAW), self.assertRaisesRegex(LinkgraphError, "instance document"):
            facts.load(filing, {})


if __name__ == "__main__":
    unittest.main()
