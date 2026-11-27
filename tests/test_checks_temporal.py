"""The deterministic temporal check (check 4 of 4): the guards, the cue rules, and what is left not_checked."""

import unittest
from dataclasses import replace

from linkgraph.checks import temporal
from linkgraph.checks.entity import FAIL, NOT_CHECKED, PASS, Claim, Finding

BASE = Claim(id=1, document_id="nvidia_2019", source="business:nvidia", target="name:dell", type="supplies_to", kind="asserts",
             quote="Dell Inc. accounted for 12% of our revenue.", role="customer", source_status="current", method="text",
             raw_issuer="NVIDIA CORP", raw_counterparty="Dell Inc.", published_at="2019-02-20T21:00:00+00:00",
             available_at="2019-02-20T21:30:00+00:00")


def claim(**changes) -> Claim:
    return replace(BASE, **changes)


def reason(found: Finding | None) -> tuple[str, str] | None:
    return None if found is None else (found.outcome, found.reason)


class GuardsTest(unittest.TestCase):
    def test_direction_follows_the_role(self):
        self.assertEqual(reason(temporal.direction_matches_role(BASE)), (PASS, "direction_matches_role"))
        supplier = claim(role="supplier")
        self.assertEqual(reason(temporal.direction_matches_role(supplier)), (FAIL, "direction_reversed"))
        self.assertEqual(reason(temporal.direction_matches_role(replace(supplier, source="name:dell", target="business:nvidia"))),
                         (PASS, "direction_matches_role"))
        self.assertEqual(reason(temporal.direction_matches_role(claim(type="owns"))), (FAIL, "type_does_not_match_role"))
        self.assertEqual(reason(temporal.direction_matches_role(claim(role="lender"))), (FAIL, "unknown_role"))
        self.assertEqual(reason(temporal.direction_matches_role(claim(source="business:amd"))), (NOT_CHECKED, "filer_not_a_party"))
        self.assertEqual(reason(temporal.direction_matches_role(claim(role=None))), (NOT_CHECKED, "no_role"))

    def test_a_document_is_not_available_before_it_is_published(self):
        self.assertEqual(reason(temporal.available_not_before_published(BASE)), (PASS, "available_after_published"))
        early = claim(available_at="2019-02-20T20:00:00+00:00")
        self.assertEqual(reason(temporal.available_not_before_published(early)), (FAIL, "available_before_published"))
        self.assertEqual(reason(temporal.available_not_before_published(claim(available_at=""))), (NOT_CHECKED, "document_time_missing"))

    def test_stated_dates_are_ordered_and_not_after_publication(self):
        self.assertIsNone(temporal.valid_dates_supported(BASE))
        self.assertEqual(reason(temporal.valid_dates_supported(claim(valid_to="2023-06-30"))), (FAIL, "valid_to_after_publication"))
        self.assertEqual(reason(temporal.valid_dates_supported(claim(valid_from="2018-06-01", valid_to="2018-01-01"))),
                         (FAIL, "valid_from_after_valid_to"))
        self.assertEqual(reason(temporal.valid_dates_supported(claim(valid_from="2020-01-01"))), (FAIL, "valid_from_after_publication"))
        self.assertEqual(reason(temporal.valid_dates_supported(claim(kind="proposes", valid_from="2020-01-01"))),
                         (PASS, "valid_dates_not_after_publication"))
        self.assertEqual(reason(temporal.valid_dates_supported(claim(kind="terminates", valid_to="2018-12-31"))),
                         (PASS, "valid_dates_not_after_publication"))

    def test_the_kind_is_the_one_load_maps_the_status_to(self):
        self.assertEqual(reason(temporal.kind_matches_status(BASE)), (PASS, "kind_matches_status"))
        self.assertEqual(reason(temporal.kind_matches_status(claim(source_status="terminated"))), (FAIL, "kind_does_not_match_status"))
        self.assertEqual(reason(temporal.kind_matches_status(claim(source_status="maybe"))), (NOT_CHECKED, "status_not_mapped"))
        self.assertIsNone(temporal.kind_matches_status(claim(kind="corrects")))


class CurrentClaimTest(unittest.TestCase):
    def test_the_plans_example_fails(self):
        plan = claim(raw_counterparty="Company B", target="name:company-b", role="supplier", source="name:company-b",
                     quote="We previously purchased components from Company B but terminated the agreement in 2023.")
        self.assertEqual(reason(temporal.current_without_end_cue(plan)), (FAIL, "current_but_end_cue_near_name"))

    def test_a_former_partner_fails(self):
        imft = claim(raw_counterparty="Intel", quote="•risks associated with our former IMFT joint venture with Intel;")
        self.assertEqual(reason(temporal.current_without_end_cue(imft)), (FAIL, "current_but_end_cue_near_name"))

    def test_a_cue_about_another_firm_far_away_passes(self):
        lam = claim(raw_counterparty="Lam Research Corporation",
                    quote="For example, one of our former largest customers, Novellus Systems, Inc., was acquired by another one "
                          "of our largest customers, Lam Research Corporation, in June 2012.")
        self.assertEqual(reason(temporal.current_without_end_cue(lam)), (PASS, "end_cue_not_near_name"))

    def test_words_that_end_nothing_pass(self):
        for quote in ("Dell Inc. accounted for 12% of revenue for the year ended January 27, 2019.",
                      "Dell Inc. (formerly known as Dell Computer) is our largest customer.",
                      "Dell Inc. may terminate its purchase orders at any time.",
                      "Revenue from products sold to Dell Inc. grew."):
            self.assertEqual(reason(temporal.current_without_end_cue(claim(quote=quote))), (PASS, "no_end_cue"), quote)

    def test_a_cue_with_the_name_not_found_is_undecided(self):
        lost = claim(raw_counterparty="Dell Computer", quote="Our agreement with Dell terminated in 2018.")
        self.assertEqual(reason(temporal.current_without_end_cue(lost)), (NOT_CHECKED, "end_cue_but_name_not_located"))

    def test_other_statuses_are_not_this_rules(self):
        self.assertIsNone(temporal.current_without_end_cue(claim(source_status="past")))
        self.assertIsNone(temporal.current_without_end_cue(claim(kind="terminates", source_status="terminated")))


class TerminationTest(unittest.TestCase):
    def ended(self, quote: str) -> tuple[str, str] | None:
        return reason(temporal.termination_has_end_cue(claim(kind="terminates", source_status="terminated", quote=quote)))

    def test_a_reported_end_passes(self):
        self.assertEqual(self.ended("IM Flash, a joint venture between the Company and Intel, terminated its agreement with the Company."),
                         (PASS, "factual_end_cue"))
        self.assertEqual(self.ended("the IMFT joint venture between Micron and Intel, which ended October 31, 2019"),
                         (PASS, "factual_end_cue"))

    def test_no_longer_after_a_modal_is_still_an_end(self):
        self.assertEqual(self.ended("As a result, we can no longer purchase wafers from Inotera."), (PASS, "factual_end_cue"))

    def test_an_end_that_could_happen_fails(self):
        for quote in ("a supply agreement which will expire in July 2025 and may be terminated by Intel under certain circumstances.",
                      "Upon termination of the initial two-year term, we would purchase DRAM from Inotera.",
                      "we paid a $110 million termination fee to Magna International Inc., on behalf of Veoneer."):
            self.assertEqual(self.ended(quote), (FAIL, "end_cue_only_hypothetical"), quote)

    def test_no_end_word_fails(self):
        self.assertEqual(self.ended("Dell Inc. accounted for 12% of revenue."), (FAIL, "terminates_without_end_cue"))

    def test_the_factual_cues_leave_out_reporting_periods(self):
        self.assertEqual(temporal.factual_end_cues("for the fiscal year ended June 30, 2019"), [])


class NegationAndProposalTest(unittest.TestCase):
    def test_no_other_customer_excepts_the_named_firm(self):
        intel = claim(kind="negates", source_status="negated", raw_counterparty="Intel",
                      quote="Sales to Intel were 14% for 2016 and no other customer exceeded 10% of our total net sales.")
        self.assertEqual(reason(temporal.negation_has_cue(intel)), (FAIL, "negation_is_about_other_firms"))
        denied = replace(intel, quote="We did not have any sales to Intel in 2016.")
        self.assertEqual(reason(temporal.negation_has_cue(denied)), (PASS, "negation_cue"))
        self.assertEqual(reason(temporal.negation_has_cue(replace(intel, quote="Intel buys from us."))),
                         (FAIL, "negates_without_negation_cue"))

    def test_a_proposal_needs_its_words_and_is_never_a_rivalry(self):
        zt = claim(kind="proposes", source_status="proposed", type="partners_with", role="partner", raw_counterparty="ZT Group Int",
                   quote="On August 17, 2024, the Company entered into an agreement (the Agreement) to acquire ZT Group Int’l, Inc.")
        self.assertEqual(reason(temporal.proposal_has_cue(zt)), (PASS, "proposal_cue"))
        self.assertEqual(reason(temporal.proposal_has_cue(replace(zt, quote="We work with ZT Group Int’l, Inc."))),
                         (FAIL, "proposes_without_proposal_cue"))
        rival = replace(zt, type="competes_with", role="competitor",
                        quote="Competitors include ZT, Lattice Semiconductor (subject to a pending acquisition by Canyon Bridge).")
        self.assertEqual(reason(temporal.proposal_has_cue(rival)), (FAIL, "rivalry_cannot_be_proposed"))


class StatusAndCheckTest(unittest.TestCase):
    def test_rows_and_members_carry_no_status_words(self):
        for method in ("ex21", "table", "xbrl"):
            self.assertEqual(reason(temporal.status_supported(claim(method=method))), (NOT_CHECKED, "quote_is_not_prose"))

    def test_past_status_is_not_checked(self):
        self.assertEqual(reason(temporal.status_supported(claim(source_status="past"))), (NOT_CHECKED, "past_status_not_checked"))

    def test_the_check_combines_its_rules(self):
        self.assertEqual(temporal.check(BASE).outcome, PASS)
        self.assertEqual(temporal.check(claim(method="ex21", type="owns", role="subsidiary")).outcome, NOT_CHECKED)
        self.assertEqual(temporal.check(claim(role="supplier")).reasons, ("direction_reversed",))


if __name__ == "__main__":
    unittest.main()
