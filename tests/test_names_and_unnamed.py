"""Short forms a filing defines, read as the firm they stand for, and unnamed counterparties kept as a record of their filer
instead of a node."""

import unittest
from datetime import datetime, timezone

from linkgraph.annotation.short_forms import expanded
from linkgraph.store import Store
from linkgraph.store.export import edges
from linkgraph.store.load import load
from linkgraph.store.temporal import read_unnamed
from tests.test_semantic_graph import RUN, run_file
from tests.test_store_load import INGESTED, link

CUTOFF = datetime(2025, 1, 1, tzinfo=timezone.utc)
AMD = {("gf",): {"GLOBALFOUNDRIES Inc.", "GLOBALFOUNDRIES, Inc."}, ("wsa",): {"Wafer Supply Agreement"}}
ICHOR = {("afgm",): {"Ajax Foresight Global Manufacturing Sdn. Bhd."}}
CIRRUS = {("globalfoundries",): {"GLOBALFOUNDRIES Singapore Pte. Ltd."}}


class ExpandedTest(unittest.TestCase):
    def test_a_short_form_reads_as_its_long_form(self):
        self.assertEqual(expanded("GF", AMD), "GLOBALFOUNDRIES Inc.")
        self.assertEqual(expanded("AFGM", ICHOR), "Ajax Foresight Global Manufacturing Sdn. Bhd.")

    def test_a_name_cut_short_inside_a_long_form_reads_as_it(self):
        # The test list of legal forms holds Singapore's "Pte. Ltd." and not Malaysia's "Sdn. Bhd.", so the case is put in
        # Singapore: a mention cut at "Pte." as at the end of a sentence.
        defined = {("afgm",): {"Ajax Foresight Global Manufacturing Pte. Ltd."}}
        self.assertEqual(expanded("Ajax Foresight Global Manufacturing Pte", defined), "Ajax Foresight Global Manufacturing Pte. Ltd.")
        self.assertEqual(expanded("Ajax", defined), "Ajax")

    def test_a_short_form_that_begins_its_long_form_stays(self):
        self.assertEqual(expanded("GlobalFoundries", CIRRUS), "GlobalFoundries")
        self.assertEqual(expanded("Apple", AMD), "Apple")


class BeforeAsideTest(unittest.TestCase):
    def test_a_name_is_what_comes_before_its_parenthesis(self):
        from linkgraph.annotation.short_forms import before_aside
        self.assertEqual(before_aside("Taiwan Semiconductor Manufacturing Company Limited (“TSMC”)"),
                         "Taiwan Semiconductor Manufacturing Company Limited")
        self.assertEqual(before_aside("Hon Hai Precision Industry Co., Ltd. (“Foxconn”), its affiliates"),
                         "Hon Hai Precision Industry Co., Ltd.")
        self.assertEqual(before_aside("our largest end customer (Apple)"), "Apple")
        self.assertEqual(before_aside("(the WSA)"), "the WSA")
        self.assertEqual(before_aside("Apple Inc."), "Apple Inc.")


class ShortenedTest(unittest.TestCase):
    def test_a_long_form_whose_short_form_begins_it_takes_the_short_form(self):
        from linkgraph.annotation.short_forms import described, shortened
        self.assertEqual(shortened("ASML Holding N.V.", {("asml",): {"ASML Holding N.V."}}), "asml")
        self.assertEqual(shortened("Apple Inc.", {("asml",): {"ASML Holding N.V."}}), "Apple Inc.")
        self.assertTrue(described("third-party foundries"))
        self.assertFalse(described("eBay"))


class LoadTest(unittest.TestCase):
    def test_spacings_meet_long_forms_shorten_and_descriptions_make_no_node(self):
        slots = {"amd_2014": {"links": [link("amd_2014", "ASML Holding N.V.", "supplier"),
                                          link("amd_2014", "STATS ChipPAC Ltd.", "supplier"),
                                          link("amd_2014", "third-party foundries", "supplier")]},
                 "nvidia_2015": {"links": [link("nvidia_2015", "ASML", "supplier"), link("nvidia_2015", "STATSChipPAC", "supplier")]}}
        accepted = {"amd_2014": "2014-02-18T21:00:00.000Z", "nvidia_2015": "2015-02-20T21:00:00.000Z"}
        defined = {"amd_2014": {("asml",): {"ASML Holding N.V."}}}
        store = Store()
        counts = load(store, slots, accepted, INGESTED, definitions=lambda slot: defined.get(slot, {}))
        self.assertEqual({e.source for e in edges(store, CUTOFF)}, {"name:asml", "name:stats-chippac"})
        self.assertEqual(counts["skipped as described, not named"], 1)

    def test_names_are_dated_by_the_registrant_s_filings_in_every_manifest(self):
        from linkgraph.store.load import issuer_names
        slots = {"broadcom_2014": {"links": [link("broadcom_2014", "x")]}, "nvidia_2024": {"links": [link("nvidia_2024", "x")]}}
        accepted = {"broadcom_2014": "2014-02-20T21:00:00.000Z", "nvidia_2024": "2024-02-20T21:00:00.000Z"}
        ends = lambda elsewhere: {n.valid_to for n in issuer_names(slots, accepted, None, elsewhere) if n.business == "broadcom"}
        # Alone, the sample's one Broadcom 10-K ends its name in 2015; a later 10-K another manifest pins keeps it held.
        self.assertEqual(ends(None), {"2015-05-22"})
        self.assertEqual(ends({"broadcom": ["2024-01-30T00:00:00Z"]}), {None})

    def test_short_forms_and_long_forms_meet_on_one_node(self):
        slots = {"amd_2014": {"links": [link("amd_2014", "GF", "supplier")]},
                 "nvidia_2014": {"links": [link("nvidia_2014", "GLOBALFOUNDRIES Inc.", "supplier")]}}
        store = Store()
        defined = {"amd_2014": AMD}
        load(store, slots, {s: "2014-02-20T21:00:00.000Z" for s in slots}, INGESTED, definitions=lambda slot: defined.get(slot, {}))
        sources = {e.source for e in edges(store, CUTOFF)}
        self.assertEqual(sources, {"name:globalfoundries"})
        self.assertEqual(sorted(r[0] for r in store.db.execute("SELECT raw_counterparty FROM assertions")),
                         ["GF", "GLOBALFOUNDRIES Inc."])

    def test_a_short_form_takes_the_meaning_earlier_filings_agree_on_and_never_a_later_one(self):
        slots = {"amd_2014": {"links": [link("amd_2014", "GLOBALFOUNDRIES Inc.", "supplier")]},
                 "nvidia_2014": {"links": [link("nvidia_2014", "GF", "supplier")]},
                 "diodes_2014": {"links": [link("diodes_2014", "ZX", "supplier")]}}
        accepted = {"amd_2014": "2014-02-18T21:00:00.000Z", "nvidia_2014": "2014-02-20T21:00:00.000Z",
                    "diodes_2014": "2014-02-19T21:00:00.000Z"}
        defined = {"amd_2014": AMD, "xilinx_2014": {}, "nvidia_2014": {("zx",): {"Zetex Semiconductors plc"}}}
        store = Store()
        load(store, slots, accepted, INGESTED, definitions=lambda slot: defined.get(slot, {}))
        nodes = {e.source for e in edges(store, CUTOFF)}
        # NVIDIA's "GF" takes AMD's earlier definition; Diodes' "ZX" may not take NVIDIA's, filed a day later.
        self.assertEqual(nodes, {"name:globalfoundries", "name:zx"})

    def test_unnamed_counterparties_are_a_record_and_never_a_node(self):
        tagged = {**link("nvidia_2024", "x"), "label": "Distributor A", "quote": "nvda:DistributorAMember", "source": "xbrl",
                  "exposure": "% SalesRevenue"}
        for key in ("counterparty", "status", "narrative_id", "source_check"):
            tagged.pop(key)
        slots = {"nvidia_2024": {"links": [link("nvidia_2024", "Dell"), link("nvidia_2024", "Customer B", exposure="15% revenue"),
                                           {**link("nvidia_2024", "unnamed"), "quote": "one distributor accounted for 12%",
                                            "exposure": "12% revenue"},
                                           {**link("nvidia_2024", "unnamed", "supplier"), "quote": "our suppliers"}],
                                 "unnamed": [tagged]}}
        unnamed_firm = {"verdict": "supported", "kind": "unnamed_company", "reason": "r"}
        run = {**run_file(slots, {0: {"verdict": "supported", "kind": "company", "reason": "r"}, 1: unnamed_firm, 2: unnamed_firm,
                                  3: unnamed_firm}), "sha256": "f" * 64}
        store = Store()
        load(store, slots, {"nvidia_2024": "2024-02-20T21:00:00.000Z"}, INGESTED, verdicts=[run])
        # Without a check run only the filing's own XBRL tags are kept; "our suppliers" has no figure and never is.
        self.assertEqual([(u.issuer, u.label, u.method) for u in read_unnamed(store.db)],
                         [("business:nvidia", "Distributor A", "xbrl")])
        self.assertEqual([u.label for u in read_unnamed(store.db, RUN)],
                         ["Distributor A", "Customer B", "one distributor accounted for 12%"])
        self.assertEqual({e.target for e in edges(store, CUTOFF, semantic=RUN) if e.type == "supplies_to"}, {"name:dell"})


if __name__ == "__main__":
    unittest.main()


class ParentTest(unittest.TestCase):
    def test_a_parent_owns_the_issuer(self):
        from linkgraph.store.load import edge
        self.assertEqual(edge({"role": "parent"}, "business:nvidia", "name:holdco"), ("name:holdco", "business:nvidia", "owns"))


class NameKindTest(unittest.TestCase):
    def test_a_lone_company_verdict_against_a_name_s_other_claims_is_overruled(self):
        slots = {"nvidia_2024": {"links": [link("nvidia_2024", "Customer A", exposure="12% revenue"),
                                           link("nvidia_2024", "Customer A", exposure="12% revenue"),
                                           link("nvidia_2024", "Customer A", exposure="12% revenue"),
                                           link("nvidia_2024", "Dell")]}}
        firm, unnamed = ({"verdict": "supported", "kind": kind, "reason": "r"} for kind in ("company", "unnamed_company"))
        run = {**run_file(slots, {0: firm, 1: unnamed, 2: unnamed, 3: firm}), "sha256": "f" * 64}
        store = Store()
        load(store, slots, {"nvidia_2024": "2024-02-20T21:00:00.000Z"}, INGESTED, verdicts=[run])
        self.assertEqual({e.target for e in edges(store, CUTOFF, semantic=RUN) if e.type == "supplies_to"}, {"name:dell"})

    def test_a_possessive_before_a_lower_case_word_describes(self):
        from linkgraph.annotation.short_forms import described
        self.assertTrue(described("Apple’s contract manufacturers"))
        self.assertFalse(described("Dick's Sporting Goods"))

    def test_a_kind_of_firm_written_with_capitals_is_a_description(self):
        from linkgraph.annotation.short_forms import described
        for name in ("certain OEMs", "various U.S. ODMs", "other Tier 1 suppliers"):
            self.assertTrue(described(name), name)
        for name in ("ams AG", "vivo Communication Technology", "new Clearwire Corporation", "Plumbing Distributors"):
            self.assertFalse(described(name), name)

    def test_an_aside_that_gives_a_kind_of_firm_is_not_the_name(self):
        from linkgraph.annotation.short_forms import before_aside, described
        for name in ("certain Chinese original equipment manufacturers (OEMs)",
                     "our OEM and original design manufacturers (“ODM”) customers"):
            self.assertTrue(described(before_aside(name)), name)


class AffiliatesTest(unittest.TestCase):
    def test_a_name_that_counts_its_affiliates_names_the_firm(self):
        from linkgraph.annotation.short_forms import without_affiliates
        for ending in (" including its affiliates", " and affiliates", ", and its affiliates", " or its affiliates",
                       " and its subsidiaries and affiliates", " and/or its wholly-owned subsidiaries",
                       " and over 100 of its affiliates", " and certain of its subsidiaries", " and its non-U.S. affiliates"):
            self.assertEqual(without_affiliates("Arrow Electronics, Inc." + ending), "Arrow Electronics, Inc.", ending)
        for name in ("Toshiba and Panasonic affiliates", "OPPO and vivo, and their respective affiliates", "Ford affiliates",
                     "and its subsidiaries", "Intega, a subsidiary of Air Liquide"):
            self.assertEqual(without_affiliates(name), name)

    def test_a_short_form_is_defined_for_the_firm_not_its_affiliates(self):
        from linkgraph.annotation.short_forms import defined
        self.assertEqual(defined("sold to Arrow Electronics, Inc. including its affiliates (“Arrow”), our distributor"),
                         {("arrow",): {"Arrow Electronics, Inc."}})
        self.assertEqual(defined("Analog Devices, Inc. and its subsidiaries (“ADI”)"), {("adi",): {"Analog Devices, Inc."}})


class LooseNameTest(unittest.TestCase):
    """A word that begins several listed firms' names ("United", "Taiwan", "Banks") names none of them on its own."""

    def resolver(self):
        from linkgraph.store.load import IssuerName, Resolver
        return Resolver([IssuerName("umc", "UNITED MICROELECTRONICS CORP"), IssuerName("micron", "MICRON TECHNOLOGY INC")],
                        {"united", "bank"})

    def test_a_shared_first_word_alone_stays_a_name(self):
        resolver = self.resolver()
        self.assertEqual(resolver.node("United", "supplier", "acme", "2024-01-01"), "name:united")
        self.assertEqual(resolver.node("Micron", "supplier", "acme", "2024-01-01"), "business:micron")
        self.assertEqual(resolver.node("United Microelectronics", "supplier", "acme", "2024-01-01"), "business:umc")

    def test_a_shared_word_still_names_a_business_once_registered_as_it(self):
        from linkgraph.store.load import IssuerName, Resolver
        resolver = Resolver([IssuerName("sony", "SONY CORP", None, "2021-06-30"), IssuerName("sony", "SONY GROUP CORP", "2021-07-01")],
                            {"sony"})
        self.assertEqual(resolver.node("Sony", "partner", "acme", "2024-01-01"), "business:sony")

    def test_shared_first_words_come_from_the_listed_names(self):
        import json, tempfile
        from pathlib import Path
        from linkgraph.store.load import shared_first_words
        with tempfile.TemporaryDirectory() as folder:
            tickers = Path(folder) / "company_tickers.json"
            tickers.write_text(json.dumps({str(n): {"title": title} for n, title in enumerate(
                ("United Airlines Holdings", "United Rentals", "Micron Technology", "Banks Inc", "Bank First"))}))
            self.assertEqual(shared_first_words(tickers), {"united", "bank"})
            self.assertEqual(shared_first_words(Path(folder) / "missing.json"), frozenset())

    def test_spellings_of_a_firm_with_a_shared_first_word_are_one_node(self):
        written = ("Arrow", "Arrow Electronics, Inc.", "Arrow Electronics, Inc. including its affiliates (“Arrow”)")
        arrow = {("arrow",): {"Arrow Electronics, Inc."}}
        for definitions, targets in ((arrow, {"name:arrow-electronics"}), ({}, {"name:arrow", "name:arrow-electronics"})):
            slots = {"nvidia_2024": {"links": [link("nvidia_2024", name) for name in written]}}
            store = Store()
            load(store, slots, {"nvidia_2024": "2024-02-20T21:00:00.000Z"}, INGESTED, definitions=lambda slot: definitions,
                 shared={"arrow"})
            self.assertEqual({e.target for e in edges(store, CUTOFF)}, targets)

    def test_only_a_single_word_is_read_by_its_definition(self):
        from linkgraph.annotation.short_forms import only_long_form
        defined = {("ubs",): {"UBS Bank USA"}, ("arrow",): {"Arrow Electronics, Inc.", "Arrow Central Europe GmbH"}}
        self.assertEqual(only_long_form("UBS", defined), "UBS Bank USA")
        for name in ("UBS AG", "UBS Bank", "Arrow", "Quantum"):
            self.assertEqual(only_long_form(name, defined), name)

    def test_a_short_form_looser_than_its_long_form_is_not_taken(self):
        def filed(slot, anchor, issuer, counterparty):
            return {**link("nvidia_2024", counterparty, "supplier"), "slot": slot, "anchor": anchor, "business": anchor,
                    "issuer": issuer, "issuer_cik": ""}
        umc = {"umc_2023": {"links": [filed("umc_2023", "umc", "UNITED MICROELECTRONICS CORP", "Apple")]}}
        acme = {"acme_2024": {"links": [filed("acme_2024", "acme", "ACME CORP", "United Silicon Carbide, Inc.")]}}
        accepted = {"umc_2023": "2023-02-20T21:00:00.000Z", "acme_2024": "2024-02-20T21:00:00.000Z"}
        # Acme defined "United SiC", whose words lose "SiC" as Canada's legal form "SIC" and leave "United".
        defined = {"acme_2024": {("united",): {"United Silicon Carbide, Inc."}}}
        # The short form is taken unless listed firms share its one word, with UMC in the graph or not.
        for slots, shared, node in (({**umc, **acme}, {"united"}, "name:united-silicon-carbide"),
                                    (acme, frozenset(), "name:united"), (acme, {"united"}, "name:united-silicon-carbide")):
            store = Store()
            load(store, slots, {s: accepted[s] for s in slots}, INGESTED, definitions=lambda slot: defined.get(slot, {}),
                 shared=shared)
            self.assertIn((node, "business:acme"), {(e.source, e.target) for e in edges(store, CUTOFF)})
