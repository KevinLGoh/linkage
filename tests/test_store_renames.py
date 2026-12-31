"""Reading a rename from the filers' own switch between two names."""

import unittest
from datetime import date, datetime, timezone

from linkgraph.store.export import names
from linkgraph.store.renames import Mention, renames
from tests.test_store_lei import OTHER, Joined, matched
from tests.test_store_load import link

OLD, NEW = "name:acme-semiconductor", "name:zed-acme"


def mention(node: str, filer: str, year: int, spelling: str = "acme") -> Mention:
    return Mention(node, filer, (spelling,), date(year, 2, 20))


SWITCH = [mention(OLD, "one", 2012), mention(NEW, "one", 2013), mention(OLD, "two", 2012, "full"), mention(NEW, "two", 2013, "new")]


class Renames(unittest.TestCase):
    def test_two_filers_switching_names_is_a_rename(self):
        self.assertEqual(renames(SWITCH, {}), {OLD: NEW})

    def test_weaker_evidence_joins_nothing(self):
        cases = {
            "one filer": SWITCH[:2],
            "no words in common": [mention(m.node, m.filer, m.filed.year, m.node) for m in SWITCH],
            "a filer goes back": [*SWITCH, mention(NEW, "three", 2013), mention(OLD, "three", 2014)],
            "the old name lives on": [*SWITCH, mention(OLD, "three", 2016), mention(NEW, "three", 2017)],
            "a long gap": [m if m.node == OLD else mention(m.node, m.filer, 2016, *m.spelling) for m in SWITCH],
            "two successors": [*SWITCH, *(mention("name:acme-mobility", m.filer, 2013) for m in SWITCH if m.node == NEW)],
        }
        for why, mentions in cases.items():
            with self.subTest(why):
                self.assertEqual(renames(mentions, {}), {})

    def test_different_leis_are_different_firms(self):
        self.assertEqual(renames(SWITCH, {OLD: {"A"}, NEW: {"B"}}), {})
        self.assertEqual(renames(SWITCH, {OLD: {"A"}, NEW: {"A", "B"}}), {OLD: NEW})


class RenamedAtLoad(Joined):
    NAMED = [(link("nvidia_2014", "Acme"), "Acme Semiconductor Inc."), (link("nvidia_2015", "Acme"), "Zed Acme Inc."),
             (link("amd_2014", "Acme Semiconductor"), "Acme Semiconductor Inc."), (link("amd_2015", "Zed Acme"), "Zed Acme Inc.")]

    def test_a_renamed_firm_is_one_node_labelled_by_the_name_of_the_day(self):
        self.build(self.NAMED, None)
        self.assertEqual((self.targets(), self.dated()), ({OLD}, {OLD, NEW}))
        self.assertEqual(self.counts["assertions joined by a rename"], 4)
        shown = [names(self.store, datetime(year, 1, 1, tzinfo=timezone.utc), {OLD})[0][OLD] for year in (2015, 2016)]
        self.assertEqual(shown, ["Acme Semiconductor", "Zed Acme"])

    def test_a_rename_joins_the_lei_node_of_its_new_name(self):
        self.build([*self.NAMED, (link("qualcomm_2015", "ZA"), "ZA Corp.")],
                   {"Zed Acme Inc.": matched(OTHER, "Zed Acme Inc."), "ZA Corp.": matched(OTHER, "Zed Acme Inc.")})
        self.assertEqual(self.targets(), {f"lei:{OTHER}"})


del Joined

if __name__ == "__main__":
    unittest.main()
