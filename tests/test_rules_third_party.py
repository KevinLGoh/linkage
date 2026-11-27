"""A deal or a supply between other firms gives the issuer no partner or supplier; the issuer's own still does. Made-up
sentences in the style of 10-K filings."""

import unittest

from linkgraph.extract import rules


def links(text: str, role: str, issuer: str = "Example Corp") -> set[str]:
    return {c.counterparty for c in rules.extract(text, issuer) if c.role == role}


class AcquisitionTest(unittest.TestCase):
    def test_another_firms_acquisition_gives_no_partner(self):
        self.assertEqual(links("On August 13, 2014, we and Kestrel Systems announced the signing of a definitive agreement for "
                               "Kestrel Systems to acquire Orrin's networking business for $650 million.", "partner"), set())
        self.assertEqual(links("In 2010, we announced a definitive agreement under which Kestrel Systems agreed to acquire Orrin "
                               "Devices in an all-stock transaction.", "partner"), set())

    def test_the_issuers_own_acquisition_is_still_a_proposed_partner(self):
        self.assertEqual(links("During 2015, we entered into a definitive agreement to acquire Orrin Devices in an all-cash "
                               "transaction.", "partner"), {"Orrin Devices"})
        self.assertEqual(links("The Company entered into an agreement for us to acquire Orrin Devices.", "partner"), {"Orrin Devices"})
        # The acquirer is the issuer's own subsidiary.
        found = rules.extract("In 2016, we announced a definitive agreement under which Example River Holdings proposed to acquire "
                              "Orrin (the Purchase Agreement).", "Example Corp")
        self.assertEqual([(c.counterparty, c.role, c.status) for c in found], [("Orrin", "partner", "proposed")])

    def test_the_counterparties_the_issuer_signed_with_stay_partners(self):
        self.assertEqual(links("In February 2010, we signed a definitive agreement with Kestrel and Orrin under which Kestrel agreed "
                               "to acquire Orrin in an all-stock transaction.", "partner"), {"Kestrel", "Orrin"})


class SupplyTest(unittest.TestCase):
    def test_another_firms_supply_gives_no_supplier(self):
        self.assertEqual(links("Pursuant to the terms of the wafer supply agreement, Kestrel notified us of its election to receive "
                               "supply from Pell Labs through April 2020.", "supplier"), set())
        self.assertEqual(links("Pell Labs depends on Kestrel and Orrin for any additional cash needs.", "supplier"), set())
        self.assertEqual(links("Concurrent with this agreement, Pell Labs purchased equipment from Orrin for approximately $78 "
                               "million.", "supplier"), set())
        self.assertEqual(links("In 2009, Kestrel filed for bankruptcy and defaulted on its obligations to purchase products from "
                               "Pell Labs.", "supplier"), set())

    def test_the_issuers_own_supply_is_still_found(self):
        self.assertEqual(links("For example, while we have an agreement providing for the supply of memory from Pell Labs for a "
                               "period following the close of Kestrel's purchase of our interest, we will need other sources.",
                               "supplier"), {"Pell Labs"})
        self.assertEqual(links("For 2014, our supply from Pell Labs accounted for 38% of our aggregate DRAM production.", "supplier"),
                         {"Pell Labs"})
        self.assertEqual(links("For 2009, the Company purchased $46 million of DRAM products from Pell Labs.", "supplier"), {"Pell Labs"})
        # A firm named by the issuer itself is its own: "Example" is the issuer's name.
        self.assertEqual(links("Example agreed to place purchase orders for tools from Pell Labs.", "supplier"), {"Pell Labs"})

    def test_a_passive_agent_decides_over_a_nearer_possessive(self):
        self.assertEqual(links("Costs related to our and Kestrel's revenue are considered in determining costs for wafers purchased "
                               "by us from Pell Labs.", "supplier"), {"Pell Labs"})
        self.assertEqual(links("Costs are considered in determining the price of wafers purchased by Kestrel from Pell Labs.",
                               "supplier"), set())

    def test_a_possessive_counts_only_on_the_supply_itself(self):
        self.assertEqual(links("Kestrel's DRAM supply from Pell Labs grew in 2014.", "supplier"), set())
        self.assertEqual(links("We use Kestrel's process technology and rely on Pell Labs for assembly.", "supplier"), {"Pell Labs"})

    def test_a_supply_with_no_subject_is_the_issuers(self):
        self.assertEqual(links("Sales increased primarily due to increased DRAM supply from Pell Labs.", "supplier"), {"Pell Labs"})
        # A capitalised noun at the sentence's start, or before a participle, is not a subject.
        self.assertEqual(links("Shipments increased primarily due to increased DRAM supply from Pell Labs.", "supplier"), {"Pell Labs"})
        self.assertEqual(links("Wafers purchased from Pell Labs accounted for 30% of our production.", "supplier"), {"Pell Labs"})


if __name__ == "__main__":
    unittest.main()
