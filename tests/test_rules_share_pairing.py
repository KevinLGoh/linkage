"""Which firms a share figure belongs to: the whole subject of its verb, a supply chain as one owner, a figure shared by
several firms as none of theirs (ANNOTATION.md, Groups), on made-up sentences in the style of 10-K filings."""

import unittest

from linkgraph.extract import rules


def links(text: str, fiscal_year: int | None = None) -> dict[str, tuple[str, str]]:
    return {c.counterparty: (c.exposure, c.status) for c in rules.extract(text, "Example Corp", fiscal_year) if c.role == "customer"}


def exposures(text: str) -> dict[str, str]:
    return {name: exposure for name, (exposure, _) in links(text).items()}


class SharedFigureTest(unittest.TestCase):
    def test_a_firm_matched_alone_still_shares_its_subjects_figure(self):
        # Only HTX is matched: Orly Mobile stands in a "from" phrase. The 26% is theirs together, and dates the link to 2011.
        self.assertEqual(links("Segment revenues from Orly Mobile and HTX comprised 26% of total revenues in fiscal 2011.", 2013),
                         {"HTX": ("", "past")})
        # The sentence is also read with its asides, which must not cut the subject.
        self.assertEqual(exposures('Segment revenues from Orly Mobile ("Orly") and HTX comprised 26% of total revenues.'), {"HTX": ""})

    def test_figures_by_year_for_several_firms_are_the_groups(self):
        found = exposures("Segment revenues related to the products of Orly Mobile Co., Ltd. and Penn Devices Co., Ltd./Pennco, "
                          "its affiliates and other suppliers to Vire Labs Inc. comprised 43% and 38% of total revenues in fiscal "
                          "2013 and 2012, respectively.")
        self.assertEqual(found["Vire Labs Inc"], "")

    def test_a_shared_figure_leaves_named_firms_blank(self):
        self.assertEqual(exposures("Four customers: Orly Mobile, Inc., Penn Devices, Inc. and Vire Labs, Inc., accounted for 88% "
                                   "of our sales."), {"Orly Mobile": "", "Penn Devices": "", "Vire Labs": ""})

    def test_qualitative_importance_beats_a_shared_figure(self):
        self.assertEqual(exposures("For 2022, our two largest customers were Orly Mobile and Penn Devices, which accounted for a "
                                   "combined 79% of sales."), {"Orly Mobile": "major", "Penn Devices": "major"})


class SubjectTest(unittest.TestCase):
    def test_a_firm_whose_figure_stands_nearer_another_still_gets_it(self):
        found = exposures("In fiscal 2015, revenues from Orly Mobile Co., Ltd. and from Penn Devices Co., Ltd./Pennco, its "
                          "affiliates and other suppliers to Vire Labs Inc. each comprised more than 10% of consolidated revenues.")
        self.assertEqual((found["Orly Mobile Co"], found["Vire Labs Inc"]), ("more than 10% revenue", "more than 10% revenue"))

    def test_a_supply_chain_and_its_end_customer_are_one_owner(self):
        self.assertEqual(exposures("In fiscal 2012, revenues from Penn Devices Co., Ltd./Pennco, its affiliates and other "
                                   "suppliers to Vire Labs Inc. constituted more than 10% of consolidated revenues."),
                         {"Penn Devices Co": "more than 10% revenue", "Vire Labs Inc": "more than 10% revenue"})

    def test_suppliers_to_a_firm_after_and_are_an_owner_of_their_own(self):
        found = exposures("In fiscal 2018, revenues from Orly Mobile Co., Ltd., Penn Devices Corporation and suppliers to Vire "
                          "Labs Inc. each comprised more than 10% of consolidated revenues.")
        self.assertEqual(found, {"Orly Mobile Co": "more than 10% revenue", "Penn Devices Corporation": "more than 10% revenue",
                                 "Vire Labs Inc": "more than 10% revenue"})

    def test_a_disclosure_threshold_holds_for_each_firm_of_the_subject(self):
        self.assertEqual(exposures("For fiscal 2022, two customers, Orly Mobile Inc. and Penn Devices Co., Ltd., accounted for more "
                                   "than 10% of our total revenues."),
                         {"Orly Mobile Inc": "more than 10% revenue", "Penn Devices Co": "more than 10% revenue"})
        self.assertEqual(exposures("In 2022, Orly Mobile Inc. and Penn Devices Inc. together accounted for more than 10% of our "
                                   "total revenues."), {"Orly Mobile Inc": "", "Penn Devices Inc": ""})
        self.assertEqual(exposures("In 2022, Orly Mobile Inc. and Penn Devices Inc. accounted for more than 40% of our total "
                                   "revenues."), {"Orly Mobile Inc": "", "Penn Devices Inc": ""})

    def test_a_threshold_for_some_of_a_list_holds_for_none(self):
        self.assertEqual(exposures("Our three largest customers in 2022 were Orly Mobile, Inc., Penn Devices Corporation and Vire "
                                   "Labs Inc., two of which accounted for more than 10% of our total sales in 2022."),
                         {"Orly Mobile": "major", "Penn Devices Corporation": "major", "Vire Labs Inc": "major"})

    def test_a_subject_stops_at_a_sentence_the_splitter_joined(self):
        found = links("Customers accounting for greater than 10% of total revenues in fiscal year 2019 included Orly Mobile, Inc.; "
                      "and Penn Devices Company, Ltd. Customers accounting for greater than 10% of total revenues in fiscal year "
                      "2018 included Vire Labs Inc.", 2019)
        self.assertEqual(found["Penn Devices Company"], ("more than 10% revenue", "current"))


class FigureBaseTest(unittest.TestCase):
    def test_a_base_named_after_the_next_firms_figure_is_shared(self):
        self.assertEqual(exposures("We had two contract manufacturers, Orly Mobile and Penn Devices, who represented 26 percent and "
                                   "15 percent, respectively, and one direct customer, Vire Labs who represented 22 percent of our "
                                   "consolidated gross trade accounts receivable."),
                         {"Orly Mobile": "26% receivables", "Penn Devices": "15% receivables", "Vire Labs": "22% receivables"})

    def test_and_was_attributable_goes_on_about_the_subject(self):
        self.assertEqual(exposures("Vire Labs represented approximately 11% of our total revenue for fiscal year 2022 and was "
                                   "attributable to the GPU business."), {"Vire Labs": "approximately 11% revenue"})


if __name__ == "__main__":
    unittest.main()
