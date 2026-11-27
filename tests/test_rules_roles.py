"""The rules arm's exposure reading and its competitor and partner patterns, on made-up sentences in the style of 10-K filings."""

import unittest

from linkgraph.extract import hybrid, rules


def found(text: str, issuer: str = "Example Corp") -> dict[tuple[str, str], rules.Candidate]:
    return {(c.counterparty, c.role): c for c in rules.extract(text, issuer)}


def exposures(text: str, role: str = "customer") -> dict[str, str]:
    return {c.counterparty: c.exposure for c in rules.extract(text) if c.role == role}


class ExposureTest(unittest.TestCase):
    def test_figures_listed_against_names_go_one_to_each(self):
        self.assertEqual(exposures("Revenue generated through Arbor Components Inc. and Kestrel Trading Co., two of our distributors, "
                                   "accounted for 15% and 12%, respectively, of our net revenue for fiscal 2022."),
                         {"Arbor Components Inc": "15% revenue", "Kestrel Trading Co": "12% revenue"})
        self.assertEqual(exposures("Halden Systems, Orrin Devices and Pell Labs represented 21 percent, 17 percent and 11 percent, "
                                   "respectively, of our gross trade accounts receivable."),
                         {"Halden Systems": "21% receivables", "Orrin Devices": "17% receivables", "Pell Labs": "11% receivables"})

    def test_a_firm_left_out_of_the_list_of_figures_gets_none(self):
        found = exposures("In 2021, our top three customers were Norwood Tools, Quill Instruments and Tarn Optics, with Norwood Tools "
                          "and Quill Instruments accounting for approximately 40% and 22% of sales, respectively.")
        self.assertEqual(found, {"Norwood Tools": "approximately 40% revenue", "Quill Instruments": "approximately 22% revenue",
                                 "Tarn Optics": "major"})

    def test_figures_listed_against_years_give_the_latest(self):
        self.assertEqual(exposures("Sales to Vexa Corporation accounted for 18%, 14% and 12% of net revenue in fiscal years 2022, "
                                   "2021 and 2020, respectively."), {"Vexa Corporation": "18% revenue"})

    def test_the_latest_period_then_the_larger_figure_wins_across_bases(self):
        self.assertEqual(exposures("Sales to Vexa Corporation accounted for 16% and 12% of net revenue in fiscal years 2022 and 2021, "
                                   "respectively, and 29% and 20% of accounts receivable as of June 30, 2022 and 2021, respectively."),
                         {"Vexa Corporation": "29% receivables"})
        self.assertEqual(exposures("Sales to Vexa Corporation accounted for 11% of net revenue in fiscal year 2020 and 5% of accounts "
                                   "receivable as of June 30, 2022."), {"Vexa Corporation": "5% receivables"})

    def test_a_later_sentence_with_a_figure_beats_an_earlier_mention(self):
        text = ("Our primary distributor is Lumen Supply. As of March 31, 2022, Lumen Supply accounted for 14% of our accounts "
                "receivable. Lumen Supply's revenue accounted for 38% of our net revenues in fiscal 2022.")
        [lumen] = rules.extract(text)
        self.assertEqual((lumen.exposure, lumen.quote), ("38% revenue", "Lumen Supply's revenue accounted for 38% of our net revenues in fiscal 2022."))

    def test_a_possessive_share_never_names_a_customer_alone(self):
        self.assertEqual(rules.extract("Data Center's revenue accounted for 40% of total revenue."), [])

    def test_a_figure_must_be_a_share_of_business_after_the_name(self):
        self.assertEqual(exposures("Revenue from all other products (excluding sales to Corvid Inc. at cost) increased 13% from 2021."),
                         {"Corvid Inc": "named"})
        self.assertEqual(exposures("In fiscal 2022, 40% of our revenue came from distributors, which include distribution sales to "
                                   "Corvid Inc."), {"Corvid Inc": "named"})
        self.assertEqual(exposures("We issued shares in connection with sales to Corvid Inc., representing about 9% of our common "
                                   "shares outstanding."), {"Corvid Inc": "named"})

    def test_a_second_subject_takes_its_own_figure(self):
        self.assertEqual(exposures("In fiscal 2022, Marlow Electronics accounted for 21% of our net revenue and our top five customers "
                                   "collectively accounted for 52% of our net revenue."), {"Marlow Electronics": "21% revenue"})
        self.assertEqual(exposures("In fiscal 2022, 30% of our revenues were generated from distributors including sales to Marlow "
                                   "Electronics, and 15% of our revenues were generated from Pike Supply."),
                         {"Marlow Electronics": "named"})

    def test_qualifiers_and_ranges(self):
        self.assertEqual(exposures("We believe our aggregate sales to Ostrava Inc., through all channels, accounted for more than 10% "
                                   "of our net revenue for fiscal 2022."), {"Ostrava Inc": "more than 10% revenue"})
        self.assertEqual(exposures("Sales to Ostrava Inc. accounted for between 10% and 15% of our net revenue in fiscal 2022."),
                         {"Ostrava Inc": "10-15% revenue"})
        self.assertEqual(exposures("Sales to Ostrava Inc. represented 7% to 9% of our net revenue in fiscal 2022."),
                         {"Ostrava Inc": "7-9% revenue"})
        self.assertEqual(exposures("Sales to Ostrava Inc. were 12% of revenue."), {"Ostrava Inc": "12% revenue"})
        self.assertEqual(exposures("Customer concentrations included net sales to Ostrava of 11% for 2022."), {"Ostrava": "11% revenue"})

    def test_one_figure_for_several_names_is_shared_unless_each_has_it(self):
        self.assertEqual(exposures("Five customers, including Brenn Computer, accounted for approximately 60% of segment revenue."),
                         {"Brenn Computer": "named"})
        self.assertEqual(exposures("In 2022, Brenn Computer, Calder Systems and Dunmore Inc. together accounted for 45% of net revenue."),
                         {"Brenn Computer": "named", "Calder Systems": "named", "Dunmore Inc": "named"})
        self.assertEqual(exposures("In 2022, Brenn Computer, Calder Systems and Dunmore Inc. each accounted for more than ten percent "
                                   "of our net revenue."),
                         {"Brenn Computer": "more than 10% revenue", "Calder Systems": "more than 10% revenue",
                          "Dunmore Inc": "more than 10% revenue"})

    def test_the_rest_of_a_list_does_not_cut_off_its_first_name(self):
        self.assertEqual(exposures("Three customers' receivable balances: Sable, Tamsin and Ulrich Instruments, were individually "
                                   "greater than 10% of accounts receivable as of December 31, 2022 and, together, represented "
                                   "approximately 75% of accounts receivable."),
                         {"Sable": "more than 10% receivables", "Tamsin": "more than 10% receivables",
                          "Ulrich Instruments": "more than 10% receivables"})

    def test_a_name_is_never_read_from_inside_a_word(self):
        self.assertNotIn("SM Holdings", exposures("Sales to VASM Holdings, through its regional distributors in Europe and Asia, "
                                                  "accounted for 12% of net revenue."))

    def test_a_threshold_before_a_list_holds_for_each(self):
        self.assertEqual(exposures("Customers accounting for greater than 10% of total revenues in fiscal 2022 included Fenwick "
                                   "Memory Inc.; Garrow Electronics Co., Ltd.; and Hollis Ltd."),
                         {"Fenwick Memory Inc": "more than 10% revenue", "Garrow Electronics Co": "more than 10% revenue",
                          "Hollis Ltd": "more than 10% revenue"})

    def test_qualitative_importance_is_major(self):
        self.assertEqual(exposures("In 2022 and 2021, our two largest customers by revenue were Iver Tools and Jessop Systems."),
                         {"Iver Tools": "major", "Jessop Systems": "major"})
        self.assertEqual(exposures("The downstream respondents, which are customers of the respondents, are Iver Tools, Inc."),
                         {"Iver Tools": "named"})

    def test_a_supplier_share_keeps_its_base(self):
        self.assertEqual(exposures("For 2022, we purchased $1.2 billion of wafers from Keel Foundry and our supply from Keel Foundry "
                                   "accounted for 41% of our wafer production.", "supplier"), {"Keel Foundry": "41% production"})


class TableExposureTest(unittest.TestCase):
    INTRO = "Net revenue from significant customers as a percentage of net revenue, 10% or greater, is presented in the following table:"

    def table(self, rows: list[str], intro: str = INTRO) -> dict[str, str]:
        return {c.counterparty: c.exposure for c in rules.extract_table(rows, intro)}

    def test_a_star_column_is_less_than_the_footnote_threshold(self):
        rows = ["Customer:", "Lark Storage * * 14 %", "Mira Drives ** * * 12 %", "Distributor:", "Nolan Trading 13 % 11 % *",
                "* Less than 10% of net revenue ** Figures for Mira Drives exclude a divested unit."]
        self.assertEqual(self.table(rows), {"Lark Storage": "less than 10% revenue", "Mira Drives": "less than 10% revenue",
                                            "Nolan Trading": "13% revenue"})

    def test_a_footnote_mark_on_the_name_is_not_a_column(self):
        self.assertEqual(self.table(["Mira Drives * 11 % 14 % 15 %", "Lark Storage 12 % 20 % 21 %", "Nolan Trading ** 10 % 10 %",
                                     "** Less than 10% of net revenue"]),
                         {"Mira Drives": "11% revenue", "Lark Storage": "12% revenue", "Nolan Trading": "less than 10% revenue"})

    def test_bare_numbers_in_a_table_of_percentages(self):
        self.assertEqual(self.table(["Orly Mobile 15.2 % 20.1 % 18.0 %", "Penn Devices 13.0 12.5 14.1", "Total 28.2 32.6 32.1"]),
                         {"Orly Mobile": "15.2% revenue", "Penn Devices": "13.0% revenue"})

    def test_dollar_amounts_in_a_table_of_major_customers(self):
        intro = "The following table sets forth our major customers with 10% or more of sales:"
        self.assertEqual(self.table(["Quarry Tools $ 201,550 $ 310,240", "Rowan Systems (1) $ 75,010 --"], intro),
                         {"Quarry Tools": "major", "Rowan Systems": "major"})


class CustomerListTest(unittest.TestCase):
    def customers(self, text: str) -> set[str]:
        return {c.counterparty for c in rules.extract(text) if c.role == "customer"}

    def test_and_after_a_legal_form_starts_the_next_firm(self):
        self.assertEqual(self.customers("Our foundry customers include: Strand Logic Company Limited and Talon Micro Manufacturing "
                                        "Company Limited."), {"Strand Logic Company Limited", "Talon Micro Manufacturing Company Limited"})

    def test_revenues_from_firms_with_a_legal_form(self):
        self.assertEqual(self.customers("In fiscal 2014, revenues from Orly Mobile and Penn Devices Co., Ltd., its affiliates and "
                                        "other suppliers constituted more than 10% of revenues."), {"Orly Mobile", "Penn Devices Co"})
        self.assertEqual(self.customers("Revenues from Data Center accounted for 52% of revenue."), set())

    def test_an_existing_customer(self):
        self.assertEqual(self.customers("We expect a new revenue stream from our existing customer, Orly Mobile, after the deal."),
                         {"Orly Mobile"})


class PeriodStatusTest(unittest.TestCase):
    def statuses(self, text: str, fiscal_year: int | None = 2019) -> dict[str, str]:
        return {c.counterparty: c.status for c in rules.extract(text, "Example Corp", fiscal_year) if c.role == "customer"}

    def test_a_share_for_an_earlier_year_only_is_past(self):
        self.assertEqual(self.statuses("In fiscal 2017, Orly Mobile and Penn Devices accounted for 12% and 10% of our net revenue, "
                                       "respectively."), {"Orly Mobile": "past", "Penn Devices": "past"})
        self.assertEqual(self.statuses("Customer concentrations included net sales to Orly Mobile of 10% for 2019, net sales to "
                                       "Penn Devices of 10% and 12% for 2018 and 2017, respectively, and net sales to Vire Labs of "
                                       "10% for 2018."), {"Orly Mobile": "current", "Penn Devices": "past", "Vire Labs": "past"})

    def test_a_years_clause_ends_at_its_semicolon(self):
        self.assertEqual(self.statuses("In fiscal 2019 and 2018, revenues from suppliers to Orly Mobile Inc. constituted more than "
                                       "10% of revenues; and in fiscal 2017, revenues from Penn Devices Inc. constituted more than "
                                       "10% of revenues."), {"Orly Mobile Inc": "current", "Penn Devices Inc": "past"})

    def test_a_comparison_or_no_known_year_keeps_current(self):
        self.assertEqual(self.statuses("Orly Mobile accounted for 20% of revenue, compared with 18% in fiscal 2018."),
                         {"Orly Mobile": "current"})
        self.assertEqual(self.statuses("In fiscal 2017, Orly Mobile accounted for 12% of revenue.", None), {"Orly Mobile": "current"})

    def test_a_current_share_wins_and_a_past_share_beats_a_mention(self):
        self.assertEqual(self.statuses("Orly Mobile accounted for 19% of revenue for fiscal 2019. Orly Mobile accounted for 24% of "
                                       "revenue for fiscal 2018."), {"Orly Mobile": "current"})
        [link] = [c for c in rules.extract("Net sales to Orly Mobile were 10% for 2018. Substantially all of our sales to Orly "
                                           "Mobile are in our storage segment.", "Example Corp", 2019) if c.role == "customer"]
        self.assertEqual((link.status, link.exposure), ("past", "10% revenue"))

    def test_the_fiscal_year_of_a_period_of_report(self):
        self.assertEqual([rules.fiscal_year_of(d) for d in ("2019-09-27", "2020-01-26", "2011-01-02", "", None)],
                         [2019, 2020, 2010, None, None])


class NotSupplyTest(unittest.TestCase):
    def found(self, text: str) -> set[tuple[str, str]]:
        return {(c.counterparty, c.role) for c in rules.extract(text) if c.role in ("customer", "supplier")}

    def test_securities_stakes_and_businesses_bought_are_not_supplies(self):
        self.assertEqual(self.found("Orly Bank offered to repurchase the auction rate securities we purchased from Orly Bank."), set())
        self.assertEqual(self.found("The growth came through the purchase of three test facilities from Penn Devices Limited."), set())
        self.assertEqual(self.found("In 2022, we purchased $693 million of DRAM products from Penn Devices."),
                         {("Penn Devices", "supplier")})

    def test_an_asset_purchase_agreement_buys_a_business(self):
        self.assertEqual(self.found("We executed an asset purchase agreement with Thorne Instruments of Tucson."), set())
        self.assertEqual(self.found("We have a wafer purchase agreement with Thorne Foundry."), {("Thorne Foundry", "supplier")})

    def test_a_persons_career_names_employers(self):
        self.assertEqual(self.found("Previously, he served as a vice president at foundries, including Orly Fab and Penn Fab."), set())
        self.assertEqual(self.found("We purchase wafers from foundries, including Orly Fab and Penn Fab."),
                         {("Orly Fab", "supplier"), ("Penn Fab", "supplier")})

    def test_a_country_is_not_a_firm(self):
        self.assertEqual(self.found("We do not purchase significant amounts of materials from Russia, Ukraine or Belarus."), set())

    def test_a_process_technology_is_not_a_firm(self):
        self.assertEqual(self.found("We develop technologies with key suppliers, including SOI for switches."), set())

    def test_regressions_the_corpus_comparison_found(self):
        self.assertEqual(self.found("Customers shipping devices incorporating our products include Orly Mobile, Penn Devices and "
                                    "Vire Labs."), {("Orly Mobile", "customer"), ("Penn Devices", "customer"), ("Vire Labs", "customer")})
        self.assertEqual(self.found("We purchase wafers from foundries including Orly Fab Corporation and He Jian Fab Co., Ltd."),
                         {("Orly Fab Corporation", "supplier"), ("He Jian Fab Co", "supplier")})
        self.assertEqual(self.found("We believe our aggregate sales to Orly Mobile Inc. and Penn Devices, Inc. exceeded 10%."),
                         {("Orly Mobile Inc", "customer"), ("Penn Devices", "customer")})
        self.assertEqual(self.found("Additionally, we purchase wafers from Orly Fab Corporation and Penn Fab Co., Ltd."),
                         {("Orly Fab Corporation", "supplier"), ("Penn Fab Co", "supplier")})

    def test_respective_shares_after_a_list_ending_in_a_legal_form(self):
        found = {c.counterparty: c.exposure for c in rules.extract("Two global distributors, Orly Mobile, Inc. and Penn Devices, Inc., "
                                                                   "accounted for 15% and 10%, respectively, of our total revenues.")}
        self.assertEqual(found, {"Orly Mobile": "15% revenue", "Penn Devices": "10% revenue"})
        found = {c.counterparty: c.exposure for c in rules.extract("Four customers: Orly Mobile, Inc., Penn Devices, Inc. and Vire "
                                                                   "Labs, Inc., accounted for 88% of our sales.")}
        self.assertNotIn("88% revenue", found.values())

    def test_a_list_stops_at_the_next_sentence(self):
        self.assertEqual(self.found("Our wafers are fabricated by external foundries such as Orly Fab Ltd. and Penn Fab Corp. We also "
                                    "use contract manufacturers."), {("Orly Fab Ltd", "supplier"), ("Penn Fab Corp", "supplier")})

    def test_a_firm_after_a_from_phrase_in_the_same_list(self):
        self.assertEqual(self.found("Segment revenues from Orly Mobile and HTX comprised 26% of total revenues."),
                         {("HTX", "customer")})
        self.assertEqual(self.found("In fiscal 2011, revenues from HTX constituted more than 10% of revenues."), set())
        self.assertEqual(self.found("We purchase leadframes from Orly Fab & Technology Co., Ltd. James J. Kim"),
                         {("Orly Fab & Technology Co", "supplier")})

    def test_a_product_line_is_not_a_customer(self):
        self.assertEqual(self.found("We worked with our customers to develop a class of devices that includes Ultraslate laptops."), set())
        self.assertEqual(self.found("Customers that accounted for more than 10% of revenue included Orly Mobile."),
                         {("Orly Mobile", "customer")})


class TransposedTableTest(unittest.TestCase):
    INTRO = "The following customers each accounted for more than 10% of total revenues for the indicated periods:"

    def read(self, *rows: str) -> dict[str, tuple[str, str]]:
        return {c.counterparty: (c.status, c.exposure) for c in rules.extract_table(list(rows), self.INTRO, "Example Corp")}

    def test_firms_under_year_columns_are_split_at_their_legal_forms(self):
        self.assertEqual(self.read("Year ended June 30,", "2019 2018 2017",
                                   "Strand Logic Company Limited Talon Micro Co., Ltd. Talon Micro Co., Ltd.",
                                   "Strand Logic Company Limited"),
                         {"Strand Logic Company Limited": ("current", "more than 10% revenue"),
                          "Talon Micro Co., Ltd.": ("past", "more than 10% revenue")})

    def test_a_name_without_a_legal_form_repeated_once_per_year(self):
        self.assertEqual(self.read("2024 2023 2022", "Orly Mobile Orly Mobile Orly Mobile"),
                         {"Orly Mobile": ("current", "more than 10% revenue")})

    def test_a_row_that_cannot_be_split_gives_nothing(self):
        self.assertEqual(self.read("2019 2018 2017", "Strand Logic Company Limited", "Orly Penn Vire"), {})

    def test_footnotes_and_the_issuer_give_nothing(self):
        self.assertEqual(self.read("2024 2023 2022", "Example Corp Inc. Example Corp Inc.", "* Less than 10% of total revenues",
                                   "(1) Includes sales through distributors"), {})


class CompetitorTest(unittest.TestCase):
    def names(self, text: str, role: str = "competitor") -> set[str]:
        return {c.counterparty for c in rules.extract(text) if c.role == role}

    def test_we_compete_with(self):
        self.assertEqual(self.names("In the data center market, we compete primarily against Strand Logic and Talon Micro."),
                         {"Strand Logic", "Talon Micro"})
        self.assertEqual(self.names("We also compete with Strand Logic in programmable devices."), {"Strand Logic"})

    def test_our_competitors_include(self):
        self.assertEqual(self.names("Our competitors include Strand Logic, Talon Micro, Umber Semiconductor and Vire Devices, Inc."),
                         {"Strand Logic", "Talon Micro", "Umber Semiconductor", "Vire Devices"})
        self.assertEqual(self.names("In the etch market, our primary competitors are Strand Logic, Inc.; Talon Micro, Ltd.; and Vire "
                                    "Devices, Ltd."), {"Strand Logic", "Talon Micro", "Vire Devices"})
        self.assertEqual(self.names("Our principal competitors in these markets include, but are not limited to, Strand Logic and "
                                    "Talon Micro."), {"Strand Logic", "Talon Micro"})
        self.assertEqual(self.names("Companies that compete directly with our businesses include, but are not limited to, Strand "
                                    "Logic and Umber Semiconductor."), {"Strand Logic", "Umber Semiconductor"})
        self.assertEqual(self.names("We expect continued competition from our primary FPGA competitors such as Strand Logic "
                                    "Corporation and Talon Micro."), {"Strand Logic Corporation", "Talon Micro"})

    def test_a_kind_of_firm_before_the_list(self):
        self.assertEqual(self.names("We also compete with contract foundries, such as Strand Logic Limited, which offer turnkey "
                                    "services."), {"Strand Logic Limited"})
        self.assertEqual(self.names("Our competitors include, but are not limited to, companies such as Strand Logic, Talon Micro "
                                    "and Umber Semiconductor."), {"Strand Logic", "Talon Micro", "Umber Semiconductor"})

    def test_a_segments_competitors_are_the_issuers(self):
        self.assertEqual(self.names("QXT’s current competitors include, but are not limited to, companies such as Strand Logic, "
                                    "Talon Micro and Vire Devices."), {"Strand Logic", "Talon Micro", "Vire Devices"})
        self.assertEqual(self.names("Orly Mobile's competitors include Strand Logic and Talon Micro."), set())

    def test_others_rivalries_and_kinds_of_firm_give_nothing(self):
        self.assertEqual(self.names("Our customers compete with Strand Logic in consumer markets."), set())
        self.assertEqual(self.names("We compete with IDMs and fabless semiconductor companies."), set())
        self.assertEqual(self.names("Our competitors include Strand Logic, Inc. We compete on price and performance."), {"Strand Logic"})

    def test_a_rival_is_not_a_supplier(self):
        self.assertEqual({(c.counterparty, c.role) for c in rules.extract("Our competitors include Strand Logic, which relies on "
                                                                          "Wexford Foundry for its wafers.")},
                         {("Strand Logic", "competitor")})


class PartnerTest(unittest.TestCase):
    def partners(self, text: str, issuer: str = "Example Corp") -> dict[str, str]:
        return {c.counterparty: c.status for c in rules.extract(text, issuer) if c.role == "partner"}

    def test_joint_ventures_the_issuer_is_party_to(self):
        self.assertEqual(self.partners("In 2021, we formed a joint venture with Yarrow Displays to manufacture panels."),
                         {"Yarrow Displays": "current"})
        self.assertEqual(self.partners("Our photomask joint venture with Zenith Imaging supplies our fabs."), {"Zenith Imaging": "current"})
        self.assertEqual(self.partners("We closed the transfer of the business to a newly formed joint venture between the Company "
                                       "and Yarrow Displays."), {"Yarrow Displays": "current"})
        self.assertEqual(self.partners("We completed the spin-off into a joint venture between Example and Yarrow Displays."),
                         {"Yarrow Displays": "current"})

    def test_joint_ventures_with_more_parties_and_investments(self):
        self.assertEqual(self.partners("Orbit Fab was formed in 2009 as a joint venture between Example, Quell Electric and Yarrow "
                                       "Displays Corporation."), {"Quell Electric": "current", "Yarrow Displays Corporation": "current"})
        self.assertEqual(self.partners("In 2009, we invested in Orbit Fab Corporation, a joint venture to provide packaging services."),
                         {"Orbit Fab Corporation": "current"})

    def test_an_agreement_to_acquire_however_worded(self):
        self.assertEqual(self.partners("We mutually agreed with Elkhorn to terminate the agreement we entered into during 2022 to "
                                       "acquire Elkhorn."), {"Elkhorn": "terminated"})
        self.assertEqual(self.partners("Elkhorn Networks signed an agreement to acquire Quell Electric."), {})

    def test_others_joint_ventures_give_nothing(self):
        self.assertEqual(self.partners("Orbit Fab was a joint venture between Quell Electric and Yarrow Displays."), {})
        self.assertEqual(self.partners("As part of the acquisition, we became party to Acme's joint venture with Zenith Imaging."), {})

    def test_partnerships_alliances_and_collaborations(self):
        self.assertEqual(self.partners("We have a strategic foundry partnership with Brightwater Semiconductor Corporation."),
                         {"Brightwater Semiconductor Corporation": "current"})
        self.assertEqual(self.partners("In automotive, we announced a partnership with Cobalt Auto to develop vehicle computers."),
                         {"Cobalt Auto": "current"})
        self.assertEqual(self.partners("We furthered our collaboration with Delmar Robotics."), {"Delmar Robotics": "current"})
        self.assertEqual(self.partners("We have partnered with Delmar Robotics to build industrial controllers."),
                         {"Delmar Robotics": "current"})
        self.assertEqual(self.partners("We have partnered with CSPs to host our software."), {})

    def test_a_signed_merger_is_a_proposed_partner(self):
        self.assertEqual(self.partners("On March 2, 2022, we entered into a merger agreement with Elkhorn Networks, Inc."),
                         {"Elkhorn Networks": "proposed"})
        self.assertEqual(self.partners("In May 2022, the Company entered into a definitive agreement to acquire Elkhorn Networks, Inc."),
                         {"Elkhorn Networks": "proposed"})
        self.assertEqual(self.partners("In 2023, we terminated the merger agreement we had signed with Elkhorn Networks."), {})


class ProseRoutingTest(unittest.TestCase):
    def test_a_rival_list_the_rules_missed_is_routed(self):
        text = "We compete with semiconductor makers of all sizes, including Strand Logic, Inc. and Talon Micro, Ltd."
        self.assertTrue(hybrid.routed(text, rules.extract(text)))

    def test_a_rival_list_read_whole_is_not_routed(self):
        text = "Our competitors include Strand Logic, Talon Micro and Umber Semiconductor."
        self.assertFalse(hybrid.routed(text, rules.extract(text)))

    def test_capitalised_titles_and_acronyms_do_not_route(self):
        for text in ("Until the Merger Agreement is terminated, the Merger Agreement restricts our ability to compete.",
                     "Our NAND and DRAM products compete on cost."):
            self.assertFalse(hybrid.routed(text, rules.extract(text)), text)

    def test_a_rival_does_not_settle_a_share_passage(self):
        text = "One customer accounted for 17% of revenue. Our competitors include Strand Logic."
        self.assertTrue(hybrid.routed(text, rules.extract(text)))


if __name__ == "__main__":
    unittest.main()
