"""Joining the name nodes of one legal entity at load, by the LEI each business name matched in GLEIF's register."""

import unittest
from datetime import datetime, timezone

from linkgraph.reference.gleif import AMBIGUOUS, MATCHED, NONE
from linkgraph.reference.names import first_word, words
from linkgraph.store import Store
from linkgraph.store.export import names
from linkgraph.store.load import load
from linkgraph.store.temporal import has_table
from tests.test_store_load import INGESTED, ISSUERS, link

HP = "WHKXQACZ14C5XRO8LW03"
OTHER = "549300OTHER000000000"
OLD_HP = "name:" + "-".join(words("Hewlett-Packard Company"))


def matched(lei: str, legal_name: str = "") -> dict:
    return {"basis": MATCHED, "lei": lei, "candidates": [lei], "legal_name": legal_name}


class Joined(unittest.TestCase):
    def build(self, named: list[tuple[dict, str | None]], matches: dict | None, parents: dict | None = None,
              shared: frozenset[str] = frozenset()) -> None:
        """`named` pairs each link with the business a name_entities run gave it; None leaves the link unanswered."""
        slots: dict[str, dict] = {}
        entities: dict[str, dict] = {}
        for item, entity in named:
            ordinals = slots.setdefault(item["slot"], {"links": []})["links"]
            if entity is not None:
                entities.setdefault(item["slot"], {})[str(len(ordinals))] = {"kind": "company", "entity": entity}
            ordinals.append(item)
        for anchor in ISSUERS:
            for year in ("2014", "2024"):
                slots.setdefault(f"{anchor}_{year}", {"links": [link(f"{anchor}_{year}", f"{anchor} sub one", "subsidiary")]})
        acceptance = {slot: f"{slot[-4:]}-02-20T21:00:00.000Z" for slot in slots}
        self.store = Store()
        self.counts = load(self.store, slots, acceptance, INGESTED, entities=entities, matches=matches, parents=parents,
                           shared=shared)

    def targets(self) -> set[str]:
        return {row[0] for row in self.store.db.execute("SELECT target FROM relationships WHERE type = 'supplies_to'")}

    def dated(self) -> set[str]:
        return {row[0] for row in self.store.db.execute("SELECT name FROM assertion_names")}

    RENAMED = [(link("nvidia_2014", "Hewlett-Packard"), "Hewlett-Packard Company"),
               (link("nvidia_2024", "HP"), "HP Inc."), (link("amd_2024", "HP"), None)]

    def test_the_names_of_one_lei_are_one_node_and_each_keeps_its_dated_name(self):
        self.build(self.RENAMED, {"Hewlett-Packard Company": matched(HP), "HP Inc.": matched(HP)})
        self.assertEqual(self.targets(), {f"lei:{HP}"})
        self.assertEqual(self.dated(), {OLD_HP, "name:hp"})
        self.assertEqual((self.counts["assertions joined by LEI"], self.counts["LEI nodes"]), (3, 1))

    def test_an_ambiguous_or_unmatched_name_keeps_its_name_key(self):
        ambiguous = {"basis": AMBIGUOUS, "lei": None, "candidates": [HP, OTHER]}
        self.build(self.RENAMED, {"Hewlett-Packard Company": ambiguous, "HP Inc.": matched(HP)})
        self.assertEqual(self.targets(), {OLD_HP, "name:hp"})
        self.assertFalse(has_table(self.store.db, "assertion_names"))

    def test_a_node_whose_names_matched_two_leis_joins_nothing(self):
        self.build([*self.RENAMED, (link("qualcomm_2024", "HP Enterprise"), "HP Corporation")],
                   {"Hewlett-Packard Company": matched(HP), "HP Inc.": matched(HP), "HP Corporation": matched(OTHER)})
        self.assertEqual(self.targets(), {OLD_HP, "name:hp"})

    def test_without_saved_lookups_the_graph_is_as_before(self):
        self.build(self.RENAMED, None)
        before = self.targets()
        self.build(self.RENAMED, {"Hewlett-Packard Company": {"basis": NONE, "lei": None, "candidates": []}})
        self.assertEqual((before, self.targets()), ({OLD_HP, "name:hp"},) * 2)

    def test_a_corpus_business_is_resolved_before_any_join(self):
        self.build([(link("nvidia_2014", "Xilinx"), "Xilinx, Inc."), (link("nvidia_2024", "XLNX Holdings"), "XLNX Corp.")],
                   {"Xilinx, Inc.": matched(OTHER), "XLNX Corp.": matched(OTHER)})
        self.assertEqual(self.targets(), {"business:xilinx", "name:xlnx"})

    def label(self, year: int) -> str:
        node = f"lei:{HP}"
        return names(self.store, datetime(year, 1, 1, tzinfo=timezone.utc), {node})[0][node]

    def test_a_renamed_firm_is_labelled_by_its_name_today_once_filings_use_it(self):
        old = [(link("nvidia_2014", written), "Hewlett-Packard Company") for written in ("Hewlett-Packard", "Hewlett-Packard", "HP")]
        new = [(link("nvidia_2024", "Hewlett-Packard"), "HP Inc."), (link("nvidia_2024", "HP Inc."), "HP Inc.")]
        matches = {name: matched(HP, "HP INC.") for name in ("Hewlett-Packard Company", "HP Inc.")}
        self.build([*old, *new], matches)
        self.assertEqual((self.label(2015), self.label(2025)), ("Hewlett-Packard", "HP"))
        self.build([*old, *new], {name: matched(HP, "HP Global Inc.") for name in matches})
        self.assertEqual(self.label(2025), "Hewlett-Packard")

    def labelled(self, *named: tuple[str, str], shared=frozenset()) -> tuple[str, str]:
        """The label and full name of the one node the names, each written and read as a firm, make."""
        self.build([(link("nvidia_2014", written), firm) for written, firm in named], None, shared=shared)
        node, = self.targets()
        label, _, full = names(self.store, datetime(2025, 1, 1, tzinfo=timezone.utc), {node})
        return label[node], full.get(node, "")

    def test_a_label_is_the_firms_own_spelling_without_what_only_means_inc(self):
        for named, expected in (((("Abbot Labs", "Abbott Laboratories"),), "Abbott Laboratories"),
                                ((("IbidenCo", "Ibiden Co., Ltd."),), "Ibiden"),
                                ((("VIVA", "viva Mobile Co., Ltd."),), "viva"),
                                ((("Gadget Incorporated", "Gadget Incorporated"),), "Gadget"),
                                ((("Deutsche Bank", "Deutsche Bank AG"),), "Deutsche Bank"),
                                ((("LSC", "Lite-On Semiconductor Corp."),), "Lite-On Semiconductor")):
            with self.subTest(named=named):
                self.assertEqual(self.labelled(*named)[0], expected)

    def test_a_first_word_several_firms_share_is_no_label(self):
        named = ("Atlas", "Atlas Technology Group, Inc.")
        self.assertEqual(self.labelled(named)[0], "Atlas")
        self.assertEqual(self.labelled(named, shared={first_word("Atlas")}), ("Atlas Technology Group", "Atlas Technology Group, Inc."))

    def test_each_node_keeps_the_leis_its_names_matched(self):
        self.build([*self.RENAMED, (link("nvidia_2014", "Xilinx"), "Xilinx, Inc.")],
                   {"Hewlett-Packard Company": matched(HP), "HP Inc.": matched(HP), "Xilinx, Inc.": matched(OTHER)})
        self.assertEqual(self.store.leis(), {f"lei:{HP}": {HP}, "business:xilinx": {OTHER}})
        self.build(self.RENAMED, None)
        self.assertEqual(self.store.leis(), {})

    def test_a_parents_exact_legal_name_gives_its_lei_where_no_lookup_did(self):
        parents = {HP: {"direct": {"lei": "P", "name": "PARENT CORP."}, "ultimate": {"lei": "Q", "name": "AMD Inc."}}}
        self.build([(link("nvidia_2014", "Parent"), "Parent Corp."), (link("nvidia_2024", "Parent Europe"), "Parent GmbH")], {}, parents)
        self.assertEqual({node for node, leis in self.store.leis().items() if "P" in leis}, {"name:parent"})

    def test_a_cutoff_before_the_rename_shows_only_the_name_filed_by_then(self):
        self.build(self.RENAMED, {"Hewlett-Packard Company": matched(HP), "HP Inc.": matched(HP)})
        node = f"lei:{HP}"
        label, spelled, _ = names(self.store, datetime(2015, 1, 1, tzinfo=timezone.utc), {node})
        self.assertEqual((label[node], spelled[node]), ("Hewlett-Packard", []))
        label, spelled, _ = names(self.store, datetime(2025, 1, 1, tzinfo=timezone.utc), {node})
        self.assertEqual({label[node], *spelled[node]}, {"Hewlett-Packard", "HP"})


if __name__ == "__main__":
    unittest.main()
