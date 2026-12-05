"""Sorting supply pairs into current, stopped, respelled and silent, on a small synthetic graph."""

import unittest
from datetime import datetime, timezone

from linkgraph.annotation.stale_links import classify
from linkgraph.store import Store
from linkgraph.store.load import load
from linkgraph.store.temporal import Provenance


def link(slot: str, counterparty: str, role: str = "customer", status: str = "current") -> dict:
    anchor, year = slot.rsplit("_", 1)
    return {"slot": slot, "anchor": anchor, "business": anchor, "issuer": anchor.upper(), "issuer_cik": "1",
            "filing_date": f"{year}-02-20", "available_at": f"{year}-02-20T21:30:00+00:00", "counterparty": counterparty,
            "role": role, "status": status, "exposure": "", "quote": "q", "narrative_id": "n", "source": "text",
            "source_check": True}


class ClassifyTest(unittest.TestCase):
    def setUp(self):
        slots = {f"nvidia_{year}": {"links": []} for year in range(2014, 2018)} | {"amkor_2014": {"links": []}}
        for slot, name in (("nvidia_2014", "Dell"), ("nvidia_2016", "Dell"), ("nvidia_2017", "Dell"),
                           ("nvidia_2014", "Foo Corp"), ("nvidia_2014", "Bar"), ("nvidia_2015", "Bar"),
                           ("nvidia_2014", "Apple"), ("nvidia_2017", "Apple Computer"), ("amkor_2014", "Baz")):
            slots[slot]["links"].append(link(slot, name))
        slots["nvidia_2016"]["links"].append(link("nvidia_2016", "Bar", "competitor"))
        slots["nvidia_2017"]["links"].append(link("nvidia_2017", "Past Co", status="past"))
        store = Store()
        load(store, slots, {slot: f"{slot[-4:]}-02-20T21:00:00.000Z" for slot in slots}, datetime(2026, 1, 1, tzinfo=timezone.utc))
        texts = {"nvidia_2015": "dell", "nvidia_2016": "bar", "nvidia_2017": ""}
        self.counts = classify(store.db, lambda slot: f" {texts.get(slot, '')} ")

    def test_pairs_are_sorted_by_what_follows_their_last_assertion(self):
        self.assertEqual(self.counts["pairs"], 6)
        self.assertEqual(self.counts["in the latest 10-K"], 2)            # Dell, Apple Computer
        self.assertEqual(self.counts["issuer stopped filing"], 1)         # Amkor's Baz
        self.assertEqual(self.counts["named under another spelling"], 1)  # Apple, later Apple Computer
        self.assertEqual(self.counts["silent"], 2)                        # Foo, Bar

    def test_silent_pairs_are_split_by_whether_the_next_10k_names_them(self):
        self.assertEqual(self.counts["silent, named in the next 10-K"], 1)       # Bar, named in 2016
        self.assertEqual(self.counts["silent, not named in the next 10-K"], 1)   # Foo
        self.assertEqual(self.counts["silent, seen in one 10-K only"], 1)
        self.assertEqual(self.counts["silent, named in the next 10-K, there as a rival or partner"], 1)   # Bar, 2016

    def test_a_gap_year_is_tested_for_the_name(self):
        self.assertEqual(self.counts["pairs with a gap"], 1)
        self.assertEqual(self.counts["gap years, counterparty named"], 1)

    def test_past_claims_are_not_sightings(self):
        self.assertEqual(self.counts["pairs"], 6)


class LeiNodeTest(unittest.TestCase):
    def test_an_lei_node_is_compared_by_the_names_its_filings_gave(self):
        store = Store()
        for year in (2014, 2015):
            moment = datetime(year, 2, 20, 21, 30, tzinfo=timezone.utc)
            store.document(f"nvidia_{year}", moment, moment, moment, False)
        for slot, node, raw, name in (("nvidia_2014", "lei:L", "Old Flex", "name:old-flex"),
                                      ("nvidia_2015", "name:old-flex-ltd", "Old Flex Ltd", None)):
            assertion = store.assert_(store.relationship("business:nvidia", node, "supplies_to"), slot, "asserts", "q",
                                      provenance=Provenance(role="customer", source_status="current", raw_counterparty=raw))
            if name:
                store.record_name(assertion, name)
        counts = classify(store.db, lambda slot: " ")
        self.assertEqual(counts["named under another spelling"], 1)     # the LEI node's 2014 name, respelled in 2015
        self.assertEqual(counts["silent"], 0)

    def test_an_lei_node_is_looked_up_in_the_next_10k_under_any_of_its_names(self):
        store = Store()
        for year in (2014, 2015, 2016, 2017):
            moment = datetime(year, 2, 20, 21, 30, tzinfo=timezone.utc)
            store.document(f"nvidia_{year}", moment, moment, moment, False)
        for slot, raw, name in (("nvidia_2014", "Cree", "name:cree"), ("nvidia_2015", "Cree", "name:cree"),
                                ("nvidia_2016", "Wolfspeed", "name:wolfspeed")):
            assertion = store.assert_(store.relationship("business:nvidia", "lei:L", "supplies_to"), slot, "asserts", "q",
                                      provenance=Provenance(role="customer", source_status="current", raw_counterparty=raw))
            store.record_name(assertion, name)
        counts = classify(store.db, lambda slot: " wolfspeed " if slot == "nvidia_2017" else " ")
        self.assertEqual(counts["silent, named in the next 10-K"], 1)    # under its later name, not its commoner one


if __name__ == "__main__":
    unittest.main()
