"""The deterministic entity check (check 3 of 4): each rule and each artefact form on its own, then how findings combine."""

import unittest
from dataclasses import replace

from linkgraph.checks import entity
from linkgraph.checks.entity import FAIL, NOT_CHECKED, PASS, Claim, Finding, NameIndex, verdict
from linkgraph.store.load import IssuerName

PUBLISHED = "2019-02-20T21:00:00+00:00"
BASE = Claim(id=1, document_id="nvidia_2019", source="business:nvidia", target="name:dell", type="supplies_to", kind="asserts",
             quote="Dell Inc. accounted for 12% of our revenue.", role="customer", source_status="current", method="text",
             raw_issuer="NVIDIA CORP", raw_counterparty="Dell Inc.", published_at=PUBLISHED,
             available_at="2019-02-20T21:30:00+00:00")
NAMES = NameIndex(
    [IssuerName("nvidia", "NVIDIA CORP"), IssuerName("broadcom", "BROADCOM CORP", None, "2017-05-01"),
     IssuerName("broadcom", "Broadcom Inc.", "2018-12-01", None), IssuerName("analog_devices", "ANALOG DEVICES INC")],
    registrants={"nvidia": [IssuerName("nvidia", "NVIDIA CORP")], "analog_devices": [IssuerName("analog_devices", "ANALOG DEVICES INC")],
                 "broadcom": [IssuerName("broadcom", "Broadcom Inc.", "2018-12-01", None)]},
    incorporated={"nvidia": "DE", "analog_devices": "MA"})


def claim(**changes) -> Claim:
    return replace(BASE, **changes)


def subsidiary(name: str, document: str = "nvidia_2019", jurisdiction: str = "", target: str | None = None) -> Claim:
    parent = "business:" + document.rsplit("_", 1)[0]
    return claim(document_id=document, source=parent, target=target or "name:x", type="owns", role="subsidiary", method="ex21",
                 raw_counterparty=name, quote=f"{name} {jurisdiction}".strip(), jurisdiction=jurisdiction)


def reason(found: Finding | None) -> tuple[str, str] | None:
    return None if found is None else (found.outcome, found.reason)


class NameInQuoteTest(unittest.TestCase):
    def test_a_name_in_the_quote_passes_whatever_its_punctuation(self):
        self.assertEqual(reason(entity.name_in_quote(claim(raw_counterparty="Dell Inc"))), (PASS, "name_in_quote"))

    def test_an_aside_or_footnote_mark_on_one_side_still_counts(self):
        unis = claim(raw_counterparty="Unissoft Group Co. Ltd", quote="a joint venture with Unissoft (Wuxi) Group Co. Ltd. (“Unis”)")
        xiamen = claim(raw_counterparty="Xiamen Photronics Mask Co., Ltd. (Xiamen, P.R.C.)",
                       quote="Xiamen Photronics Mask Co., Ltd. (1) (Xiamen, P.R.C.)")
        self.assertEqual(reason(entity.name_in_quote(unis)), (PASS, "name_in_quote_without_asides"))
        self.assertEqual(reason(entity.name_in_quote(xiamen)), (PASS, "name_in_quote_without_asides"))

    def test_only_the_first_word_in_the_quote_is_undecided(self):
        arrow = claim(raw_counterparty="Arrow Electronics", quote="Revenue from products sold to Arrow accounted for 30%.")
        self.assertEqual(reason(entity.name_in_quote(arrow)), (NOT_CHECKED, "only_first_word_of_name_in_quote"))

    def test_a_leading_article_is_not_the_first_word(self):
        boeing = claim(raw_counterparty="The Boeing Company", quote="The largest customer was the U.S. government.")
        self.assertEqual(reason(entity.name_in_quote(boeing)), (FAIL, "name_not_in_quote"))

    def test_a_name_absent_or_only_inside_a_longer_word_fails(self):
        self.assertEqual(reason(entity.name_in_quote(claim(raw_counterparty="Intel", quote="We own Intellego Pte. Ltd."))),
                         (FAIL, "name_not_in_quote"))
        self.assertEqual(reason(entity.name_in_quote(claim(raw_counterparty="Apple Inc"))), (FAIL, "name_not_in_quote"))

    def test_an_xbrl_member_says_nothing_when_it_matches_and_fails_when_it_does_not(self):
        member = claim(method="xbrl", raw_counterparty="Apple Inc", quote="crus:AppleIncMember")
        self.assertEqual(reason(entity.name_in_quote(member)), (NOT_CHECKED, "name_read_from_xbrl_member"))
        self.assertEqual(reason(entity.name_in_quote(replace(member, raw_counterparty="Dell"))), (FAIL, "name_not_in_xbrl_member"))

    def test_an_empty_quote_or_name_is_not_checked(self):
        self.assertEqual(reason(entity.name_in_quote(claim(quote=" "))), (NOT_CHECKED, "quote_has_no_words"))
        self.assertEqual(reason(entity.name_in_quote(claim(raw_counterparty=""))), (NOT_CHECKED, "no_counterparty_name"))


class NodesTest(unittest.TestCase):
    def test_the_filer_must_be_a_party(self):
        self.assertEqual(reason(entity.filer_is_party(BASE)), (PASS, "filer_in_relationship"))
        stray = claim(source="business:amd", target="name:dell")
        self.assertEqual(reason(entity.filer_is_party(stray)), (FAIL, "filer_not_in_relationship"))
        self.assertIsNone(entity.counterparty_is_other_node(stray))

    def test_a_self_link_fails(self):
        self_link = claim(target="business:nvidia")
        self.assertEqual(reason(entity.counterparty_is_other_node(self_link)), (FAIL, "counterparty_node_is_filer"))
        self.assertEqual(reason(entity.counterparty_is_other_node(BASE)), (PASS, "counterparty_node_differs"))


class ArtefactFormsTest(unittest.TestCase):
    CASES = {
        entity.is_bare_year: (["2019", "(2020)"], ["Fab 2019 Inc"]),
        entity.has_no_letters: (["6", "27.4 %", "-126-"], ["3Com"]),
        entity.is_legal_form_only: (["Inc.", "Co., Ltd.", "S.A.", "N.V.", "Pte. Ltd."], ["Bhd Holdings Corp", "Total"]),
        entity.starts_with_legal_form: (["Ltd. (Samsung)", "Inc.'s", "Inc. (and affiliates)"], ["NV Computing Mexico S de R L de CV"]),
        entity.is_descriptor_phrase: (["China-based", "(wholly-owned by Foo Ltd.)"], ["Silicon Labs"]),
        entity.has_unbalanced_parenthesis: (["Asia (primarily in Korea", "France)"], ["He Jian Technology (Suzhou) Co., Ltd."]),
        entity.starts_lowercase: (["compensation", "c/o Visma", "(as of February 21, 2020)"], ["eSilicon Corporation", "innoCOMM wireless"]),
        entity.is_placeholder: (["Distributor A", "C (distributor)", "Other Customer", "Other", "U.S. OEMs", "OSATs"],
                                ["Other World Computing"]),
        entity.is_region: (["USA", "North America", "Asia-Other", "Thailand", "Delaware"], ["Taiwan Semiconductor Manufacturing"]),
        entity.is_market_segment: (["Industrial", "Semiconductor Products"], ["Industrial Light Corp"]),
        entity.is_line_item: (["Gain on divestitures", "Percentage of total revenue"], ["Total S.A.", "Netlogic"]),
        entity.has_descriptor_clause: (["High Temperature Engineering Corporation, a Delaware corporation",
                                        "60% ownership of Amkor Technology Philippines"], ["Sealweld Corporation (2003), Inc"]),
        entity.has_footnote_digit: (["Arris1", "Cisco2"], ["F5 Networks", "Area 51 Inc"]),
        entity.is_column_header: (["LIST OF REGISTRANT'S SUBSIDIARIES", "Subsidiary Jurisdiction of Organization", "Zentri, Inc. State of"],
                                  ["Dash Acquisition Subsidiary, LLC", "Forever Eagle Incorporation"]),
        entity.is_sentence: (["The following are the subsidiaries of Atmel Corporation:", "We do not have any significant subsidiaries"],
                             ["IS Holdings"]),
        entity.is_possessive: (["LFoundry's", "Inc.’s"], ["Moody's Corp"]),
        entity.is_page_furniture: (["QuickLinks -- Click here to rapidly navigate through this document"], ["Quick Logic Corp"]),
    }

    def test_each_form_on_its_own(self):
        for test, (artefacts, names) in self.CASES.items():
            for name in artefacts:
                self.assertTrue(test(name), f"{test.__name__} should catch {name!r}")
            for name in names:
                self.assertFalse(test(name), f"{test.__name__} should keep {name!r}")

    def test_every_form_is_listed_and_named(self):
        self.assertEqual({test for _, test in entity.ARTEFACTS}, set(self.CASES))

    def test_short_names_are_firms(self):
        for name in ("GF", "ZTE", "NXP", "SK hynix Inc.", "Dell Inc."):
            self.assertEqual(reason(entity.name_not_artefact(claim(raw_counterparty=name))), (PASS, "name_has_no_artefact_form"))

    def test_the_first_form_found_is_the_reason(self):
        self.assertEqual(reason(entity.name_not_artefact(claim(raw_counterparty="2019"))), (FAIL, "name_is_bare_year"))
        self.assertEqual(reason(entity.name_not_artefact(claim(raw_counterparty="China-based"))), (FAIL, "name_is_descriptor_phrase"))


class FilersOwnNameTest(unittest.TestCase):
    def test_a_counterparty_named_as_the_filer_fails(self):
        rival = claim(type="competes_with", role="competitor", raw_counterparty="NVIDIA", quote="We compete with NVIDIA.")
        self.assertEqual(reason(entity.not_filers_own_name(rival, NAMES)), (FAIL, "name_is_filers_own_name"))
        self.assertEqual(reason(entity.not_filers_own_name(BASE, NAMES)), (PASS, "name_differs_from_filers_names"))

    def test_only_names_held_on_the_date_count(self):
        gap = claim(document_id="broadcom_2018", source="business:broadcom", published_at="2018-02-01T21:00:00+00:00",
                    raw_counterparty="Broadcom")
        self.assertEqual(reason(entity.not_filers_own_name(gap, NAMES)), (NOT_CHECKED, "filer_has_no_dated_names"))

    def test_a_subsidiary_with_the_filers_name_fails_only_in_the_filers_jurisdiction(self):
        parent = "analog_devices_2023"
        self.assertEqual(reason(entity.not_filers_own_name(subsidiary("Analog Devices, Inc", parent, "United States"), NAMES)),
                         (FAIL, "subsidiary_is_the_filer"))
        self.assertEqual(reason(entity.not_filers_own_name(subsidiary("Analog Devices, Inc", parent, "Massachusetts, USA"), NAMES)),
                         (FAIL, "subsidiary_is_the_filer"))
        self.assertEqual(reason(entity.not_filers_own_name(subsidiary("Analog Devices, Inc", parent, "Ireland"), NAMES)),
                         (PASS, "subsidiary_is_namesake_elsewhere"))
        self.assertEqual(reason(entity.not_filers_own_name(subsidiary("Analog Devices, Inc", parent), NAMES)),
                         (NOT_CHECKED, "subsidiary_has_filers_name"))

    def test_a_subsidiary_bearing_the_filers_name_with_another_form_is_a_subsidiary(self):
        self.assertEqual(reason(entity.not_filers_own_name(subsidiary("NVIDIA Ltd", jurisdiction="United Kingdom"), NAMES)),
                         (PASS, "subsidiary_differs_from_filer"))

    def test_a_foreign_filer_matches_its_place_by_name(self):
        self.assertTrue(entity.same_jurisdiction("Cayman Islands", "Cayman Islands"))
        self.assertFalse(entity.same_jurisdiction("Scotland", "Cayman Islands"))
        self.assertIsNone(entity.same_jurisdiction("Scotland", None))

    def test_without_names_it_is_not_checked(self):
        self.assertEqual(reason(entity.not_filers_own_name(BASE, None)), (NOT_CHECKED, "no_dated_names"))


class BusinessNameTest(unittest.TestCase):
    def broadcom(self, mention: str, on: str) -> Claim:
        return claim(document_id="nvidia_2019", target="business:broadcom", type="supplies_to", raw_counterparty=mention,
                     quote=f"{mention} accounted for 10% of revenue.", published_at=f"{on}T21:00:00+00:00")

    def test_the_matched_name_must_hold_on_the_filing_date(self):
        self.assertEqual(reason(entity.business_name_held_on_date(self.broadcom("Broadcom", "2016-02-01"), NAMES)),
                         (PASS, "matched_name_held_on_date"))
        self.assertEqual(reason(entity.business_name_held_on_date(self.broadcom("Broadcom", "2018-02-01"), NAMES)),
                         (FAIL, "matched_name_not_held_on_date"))
        self.assertEqual(reason(entity.business_name_held_on_date(self.broadcom("Avago", "2016-02-01"), NAMES)),
                         (FAIL, "no_business_name_matches"))

    def test_a_subsidiary_matches_its_full_name_on_any_date(self):
        xilinx = NameIndex([IssuerName("xilinx", "XILINX INC", None, "2022-08-01")])
        sub = subsidiary("Xilinx, Inc", "amd_2024", "Delaware", target="business:xilinx")
        self.assertEqual(reason(entity.business_name_held_on_date(sub, xilinx)), (PASS, "subsidiary_name_is_business_name"))
        self.assertEqual(reason(entity.business_name_held_on_date(replace(sub, raw_counterparty="Xilinx Ireland"), xilinx)),
                         (FAIL, "subsidiary_name_not_business_name"))

    def test_a_name_node_is_not_this_rules_business(self):
        self.assertIsNone(entity.business_name_held_on_date(BASE, NAMES))
        self.assertIsNone(entity.legal_form_agrees(BASE, NAMES))

    def test_a_legal_form_of_the_other_family_fails(self):
        self.assertEqual(reason(entity.legal_form_agrees(self.broadcom("Broadcom Ltd", "2016-02-01"), NAMES)),
                         (FAIL, "legal_form_of_other_family"))
        self.assertEqual(reason(entity.legal_form_agrees(self.broadcom("Broadcom Corporation", "2016-02-01"), NAMES)),
                         (PASS, "legal_form_not_contradicted"))
        self.assertEqual(reason(entity.legal_form_agrees(self.broadcom("Broadcom", "2016-02-01"), NAMES)),
                         (PASS, "mention_has_no_legal_form"))

    def test_resolution_is_reproduced_or_not(self):
        self.assertEqual(reason(entity.resolution_reproduces(BASE, NAMES)), (PASS, "stored_node_reproduced"))
        self.assertEqual(reason(entity.resolution_reproduces(claim(target="name:dell-computer"), NAMES)),
                         (FAIL, "stored_node_differs"))
        self.assertEqual(reason(entity.resolution_reproduces(self.broadcom("Broadcom", "2016-02-01"), NAMES)),
                         (PASS, "stored_node_reproduced"))


class VerdictTest(unittest.TestCase):
    def test_findings_combine(self):
        ok, unsure, bad = Finding("a", PASS, "a_ok"), Finding("b", NOT_CHECKED, "b_unsure"), Finding("c", FAIL, "c_bad")
        self.assertEqual(verdict("x", [ok, unsure, bad]).outcome, FAIL)
        self.assertEqual(verdict("x", [ok, unsure, bad]).reasons, ("c_bad",))
        self.assertEqual(verdict("x", [ok, None, unsure]).outcome, NOT_CHECKED)
        self.assertEqual(verdict("x", [ok, None]).outcome, PASS)
        self.assertEqual(verdict("x", [None]).outcome, NOT_CHECKED)

    def test_a_clean_link_passes_with_names_and_is_not_checked_without(self):
        self.assertEqual(entity.check(BASE, NAMES).outcome, PASS)
        self.assertEqual(entity.check(BASE).outcome, NOT_CHECKED)
        line = claim(target="name:gain-on-divestitures", raw_counterparty="Gain on divestitures", quote="Gain on divestitures 78,632")
        self.assertEqual(entity.check(line, NAMES).reasons, ("name_is_line_item",))

    def test_a_claim_reads_from_a_row(self):
        row = {name: getattr(BASE, name) for name in Claim.__dataclass_fields__}
        self.assertEqual(Claim.from_row(row), BASE)


if __name__ == "__main__":
    unittest.main()
