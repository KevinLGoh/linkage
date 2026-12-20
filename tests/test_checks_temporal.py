"""The deterministic temporal check (check 4 of 4): the guards, the status, and what is left not_checked."""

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


class StatusTest(unittest.TestCase):
    def status(self, *semantic: str, **changes) -> tuple[str, str] | None:
        return reason(temporal.status_supported(claim(semantic=semantic, **changes)))

    def test_the_semantic_checks_verdict_decides(self):
        self.assertEqual(self.status("verdict supported", "kind company"), (PASS, "status_in_passage"))
        self.assertEqual(self.status("verdict wrong_status", "corrected_status past"), (FAIL, "status_not_in_passage"))

    def test_one_run_that_finds_it_wrong_is_enough(self):
        self.assertEqual(self.status("verdict supported", "verdict wrong_status"), (FAIL, "status_not_in_passage"))

    def test_without_a_verdict_on_the_status_it_is_not_checked(self):
        for semantic in ((), ("no_passage",), ("verdict failed",), ("verdict not_stated",)):
            self.assertEqual(self.status(*semantic), (NOT_CHECKED, "no_verdict_on_status"), semantic)

    def test_a_rivalry_is_never_proposed(self):
        self.assertEqual(self.status("verdict supported", kind="proposes", source_status="proposed", type="competes_with",
                                     role="competitor"), (FAIL, "rivalry_cannot_be_proposed"))

    def test_a_correction_has_no_status(self):
        self.assertIsNone(self.status(kind="corrects"))

    def test_the_check_combines_its_rules(self):
        judged = claim(semantic=("verdict supported",))
        self.assertEqual(temporal.check(judged).outcome, PASS)
        self.assertEqual(temporal.check(BASE).outcome, NOT_CHECKED)
        self.assertEqual(temporal.check(replace(judged, role="supplier")).reasons, ("direction_reversed",))


if __name__ == "__main__":
    unittest.main()
