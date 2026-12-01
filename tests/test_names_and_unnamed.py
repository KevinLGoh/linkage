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
        self.assertEqual(before_aside("(the WSA)"), "(the WSA)")
        self.assertEqual(before_aside("Apple Inc."), "Apple Inc.")


class LoadTest(unittest.TestCase):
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
