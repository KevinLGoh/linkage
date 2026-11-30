"""Facts through edgartools, with its reading of a document made by hand, so this runs without the library."""

import unittest
from unittest import mock

from linkgraph.core.errors import LinkgraphError
from linkgraph.core.evidence_ids import fact_id
from linkgraph.sources.sec.delivery import content_sha256
from linkgraph.structured import edgartools, facts

# The namespace declarations of Qorvo's 10-K for fiscal 2025 (rfmd-20250329.htm), which tags rfmd:AppleMember.
RAW = (b'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:ix="http://www.xbrl.org/2013/inlineXBRL" '
       b'xmlns:us-gaap="http://fasb.org/us-gaap/2025" xmlns:srt="http://fasb.org/srt/2025" xmlns:rfmd="http://www.rfmd.com/20250329">'
       b"<body><p>Revenue from one customer was 46% of the total.</p></body></html>")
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

    def test_names_are_matched_by_namespace_whatever_prefix_the_filer_binds(self):
        raw = (b'<html xmlns:gaap="http://fasb.org/us-gaap/2019" xmlns:fasbsrt="http://fasb.org/srt/2018" '
               b'xmlns:srt="http://www.example.com/20190330"><body></body></html>')
        rebound = {"gaap:ConcentrationRiskByBenchmarkAxis": "gaap:SalesRevenueNetMember", "fasbsrt:MajorCustomersAxis": "x:AppleMember"}
        extension = {"srt:MajorCustomersAxis": "x:SamsungMember"}
        with reading(fact("gaap:ConcentrationRiskPercentage1", "0.46", dimensions=rebound),
                     fact("gaap:ConcentrationRiskPercentage1", "0.2", dimensions=extension)):
            self.assertEqual(facts.customer_members(raw, "a10k.htm"), {"customer_members": {"x:AppleMember": ["SalesRevenueNet"]}})

    def test_an_undeclared_prefix_matches_nothing(self):
        with reading(fact("us-gaap:ConcentrationRiskPercentage1", "0.46", dimensions=DIMENSIONS)):
            self.assertEqual(facts.customer_members(b"<html><body></body></html>", "a10k.htm"), {"customer_members": {}})

    def test_an_ifrs_filer_s_share_of_revenue_is_read_with_revenue_as_its_benchmark(self):
        # The shape of TSMC's 2025 20-F: a share of revenue on the IFRS major-customers axis, with no benchmark axis.
        raw = (b'<html xmlns:ifrs-full="https://xbrl.ifrs.org/taxonomy/2025-03-27/ifrs-full" xmlns:tsm="http://www.tsmc.com/20251231">'
               b"<body></body></html>")
        customer = {"ifrs-full:MajorCustomersAxis": "tsm:CustomerAMember"}
        with reading(fact("ifrs-full:PercentageOfEntitysRevenue", "0.22", dimensions=customer),
                     fact("ifrs-full:Revenue", "800000000", dimensions=customer)):
            self.assertEqual(facts.customer_members(raw, "a10k.htm"), {"customer_members": {"tsm:CustomerAMember": ["Revenue"]}})

    def test_a_taxonomy_family_is_its_host_and_first_path_segment(self):
        self.assertEqual({facts.family("http://fasb.org/us-gaap/2019"), facts.family("http://fasb.org/us-gaap/2024")}, {facts.US_GAAP})
        self.assertEqual(facts.family("https://xbrl.ifrs.org/taxonomy/2019-03-27/ifrs-full"), facts.IFRS)
        self.assertEqual(facts.namespaces('<a xmlns:x="u1"><b xmlns:x="u2" xmlns:y=\'u3\'/></a>'), {"y": "u3"})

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
