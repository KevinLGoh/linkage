"""Name faults the first holdout showed (FEASIBILITY.md), written as made-up sentences and rows: a name cut at "Sdn. Bhd.",
a "-based" descriptor read as a firm or kept in a name, a business segment read as a customer, a short form in quotes kept
in a name, and anonymous "Customer/licensee" rows read as firms."""

import unittest

from linkgraph.extract import rules

INTRO = "The following customers accounted for 10% or more of revenue:"


def names(text: str, role: str = "customer") -> dict[str, str]:
    return {c.counterparty: c.exposure for c in rules.extract(text, "Example Corp", 2019) if c.role == role}


def row_names(rows: list[str]) -> set[str]:
    return {c.counterparty for c in rules.extract_table(rows, INTRO, "Example Corp")}


class MalaysianLegalFormTest(unittest.TestCase):
    def test_a_name_ending_in_sdn_bhd_is_kept_whole(self):
        self.assertEqual(names("Sales to Orly Electronics Sdn. Bhd. accounted for 12% of our revenue in 2019."),
                         {"Orly Electronics Sdn. Bhd": "12% revenue"})
        self.assertEqual(set(names("Our customers include Orly Electronics Sdn. Bhd. and Bexa Systems Pte. Ltd.")),
                         {"Orly Electronics Sdn. Bhd", "Bexa Systems Pte. Ltd"})
        self.assertEqual(set(names("We rely on Orly Assembly Sdn. Bhd. for most of our assembly.", "supplier")),
                         {"Orly Assembly Sdn. Bhd"})

    def test_a_sentence_still_ends_after_the_legal_form(self):
        [link] = rules.extract("Sales to Orly Sdn. Bhd. accounted for 12% of revenue. Bexa Inc. is our foundry.", "Example Corp")
        self.assertEqual(link.quote, "Sales to Orly Sdn. Bhd. accounted for 12% of revenue.")

    def test_a_transposed_table_splits_its_cells_after_sdn_bhd(self):
        found = rules.extract_table(["2019 2018 2017", "Orly Sdn. Bhd. Bexa Inc. Bexa Inc."], INTRO, "Example Corp")
        self.assertEqual({c.counterparty: c.status for c in found}, {"Orly Sdn. Bhd.": "current", "Bexa Inc.": "past"})


class BasedDescriptorTest(unittest.TestCase):
    def test_a_based_descriptor_is_not_a_firm(self):
        self.assertEqual(names("Sales to China-based OEMs accounted for 40% of revenue."), {})
        self.assertEqual(row_names(["China-based OEM 12 % 11 %", "Bexa Inc. 10 % 9 %"]), {"Bexa Inc"})

    def test_a_based_descriptor_is_not_kept_in_a_name(self):
        self.assertEqual(set(names("Our customers include China-based Orly Mobile and Bexa Inc.")), {"Orly Mobile", "Bexa Inc"})
        self.assertEqual(set(names("Our competitors include China-based Orly Semiconductor.", "competitor")), {"Orly Semiconductor"})


class SegmentTest(unittest.TestCase):
    def test_business_segments_given_a_share_of_revenue_are_not_customers(self):
        self.assertEqual(names("In 2017, Analog and Embedded Processing represented 90 percent of revenue."), {})
        self.assertEqual(names("Non-U.S. sales, as reflected in Part 1 Item 1. Business, accounted for approximately 92% of revenue."), {})

    def test_a_firm_named_with_a_segment_word_is_still_a_customer(self):
        self.assertEqual(names("Analog Devices accounted for 12% of revenue."), {"Analog Devices": "12% revenue"})


class ShortFormTest(unittest.TestCase):
    def test_a_short_form_in_quotes_is_not_kept_in_a_row_name(self):
        self.assertEqual(row_names(['Orly Inc. ("Orly") 12 % 11 %', "Bexa Inc. (“Bexa”) 10 % 9 %"]), {"Orly Inc", "Bexa Inc"})

    def test_a_short_form_in_quotes_is_not_kept_in_a_transposed_cell(self):
        found = rules.extract_table(["2019 2018 2017", 'Orly Inc. ("Orly") Orly Inc. ("Orly") Orly Inc. ("Orly")'], INTRO,
                                    "Example Corp")
        self.assertEqual([c.counterparty for c in found], ["Orly Inc."])
        self.assertEqual(found[0].quote, 'Orly Inc. ("Orly") Orly Inc. ("Orly") Orly Inc. ("Orly")')

    def test_a_short_form_after_a_name_in_a_sentence_stays_out(self):
        self.assertEqual(names('Our largest end customer, Orly Inc. ("Orly"), through sales to multiple distributors, in the '
                               "aggregate accounted for 51% of revenue."), {"Orly Inc": "51% revenue"})


class AnonymousRowTest(unittest.TestCase):
    def test_customer_licensee_rows_are_anonymous(self):
        rows = ["Customer/licensee (x) 10 % *", "Customer/licensee 12 % 11 %", "Customer/licensee(a) 12 %",
                "Customer/licensee (aa) 11 %", "Bexa Inc. 10 % 9 %"]
        self.assertEqual(row_names(rows), {"Bexa Inc"})

    def test_a_customer_licensee_sentence_names_no_firm(self):
        self.assertEqual(names("Customer/licensee accounted for 12% of revenue."), {})


if __name__ == "__main__":
    unittest.main()
