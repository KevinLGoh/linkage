"""Joining the names of one firm by what filings, GLEIF and SEC show, with no list of names."""

import unittest
from datetime import date

from linkgraph.store.joins import Join, joins, merged
from linkgraph.store.renames import Mention


def said(name: str, filer: str, year: int, written: str) -> Mention:
    return Mention(f"name:{name}", filer, tuple(written.lower().split()), date(year, 2, 20), written)


def pairs(*mentions: Mention, leis=None, parents=None, **known) -> set[frozenset[str]]:
    return {frozenset(node.removeprefix("name:") for node in (join.a, join.b))
            for join in joins(mentions, leis or {}, parents or {}, **known)}


class JoinsTest(unittest.TestCase):
    def test_a_group_takes_the_company_that_carries_its_name_but_not_a_subsidiary(self):
        mentions = [said("acme", "a", 2020, "Acme"), said("acme-holdings", "a", 2020, "Acme Holdings"),
                    said("acme-robot-arms", "a", 2020, "Acme Robot Arms")]
        leis = {"name:acme": {"A"}, "name:acme-holdings": {"H"}, "name:acme-robot-arms": {"R"}}
        self.assertEqual(pairs(*mentions, leis=leis, parents={"A": {"H"}, "R": {"H"}}), {frozenset({"acme", "acme-holdings"})})

    def test_one_slip_of_the_pen_joins_but_a_different_firm_does_not(self):
        self.assertEqual(pairs(said("bucklingbean-solutions", "a", 2014, "BucklingBean Solutions"),
                               said("bucklingbeam-solutions", "a", 2015, "BucklingBeam Solutions")),
                         {frozenset({"bucklingbean-solutions", "bucklingbeam-solutions"})})
        self.assertEqual(pairs(said("micron-japan", "a", 2014, "Micron Japan"),
                               said("micronics-japan", "a", 2014, "Micronics Japan")), set())

    def test_an_ampersand_or_a_first_word_cut_short_is_no_other_firm(self):
        self.assertEqual(pairs(said("acme-&-bolt-works", "a", 2014, "x"), said("acme-bolt-works", "a", 2015, "x")),
                         {frozenset({"acme-&-bolt-works", "acme-bolt-works"})})
        cut = [said("copper-tube-works", "a", 2014, "x"), said("copperware-tube-works", "b", 2015, "x")]
        self.assertEqual(pairs(*cut, leis={"name:copperware-tube-works": {"C"}}), {frozenset({"copper-tube-works", "copperware-tube-works"})})
        self.assertEqual(pairs(*cut), set())

    def test_a_firms_current_name_is_the_latest_that_filings_use(self):
        known = {("old", "soft"): {"1": "2019-11-04"}, ("newsoft",): {"1": "2022-11-04"}, ("unused",): {"1": "9999"}}
        found = joins([said("old-soft", "a", 2019, "Old Soft"), said("newsoft", "a", 2020, "Newsoft")], {}, {}, registrants=known)
        self.assertEqual({join.current for join in found}, {"name:newsoft"})

    def test_a_filer_that_leaves_a_word_for_a_shorter_one_shows_the_current_name(self):
        def found(*uses):
            return joins([said(name, "a", year, "x") for name, year in uses], {}, {})

        old, new = "nordic-high-technologies", "nordic-high-tech"
        self.assertEqual([join.current for join in found((old, 2024), (new, 2026))], [f"name:{new}"])
        self.assertEqual([join.current for join in found((old, 2024), (new, 2025), (old, 2026))], [None])

    def test_names_gleif_gives_different_leis_stay_apart(self):
        self.assertEqual(pairs(said("nordic-high-tech", "a", 2014, "Nordic High-Tech"), said("nordic-high-technologies", "a", 2014, "x"),
                               leis={"name:nordic-high-tech": {"A"}, "name:nordic-high-technologies": {"B"}}), set())

    def test_a_name_read_as_the_one_in_its_parenthesis_is_that_firm_however_it_is_worded(self):
        other = said("old-memory", "b", 2018, "Old Memory Corporation")
        for wording in ("presently known as", "which has since become", "renommée"):
            self.assertEqual(pairs(other, said("newname", "a", 2020, f"Old Memory Corporation ({wording} Newname Corporation)")),
                             {frozenset({"old-memory", "newname"})})
        self.assertEqual(pairs(other, said("old-memory", "a", 2020, "Old Memory Corporation (a subsidiary of Newname Corporation)"),
                               said("newname", "a", 2020, "Newname")), set())

    def test_one_registrants_names_join_unless_the_older_was_given_up_long_before(self):
        mentions = [said("pear", "a", 2010, "Pear"), said("pear-computer", "b", 2010, "Pear Computer")]
        known = {("pear",): {"1": "9999"}, ("pear", "computer"): {"1": "2009-01-09"}}
        self.assertEqual(pairs(*mentions, registrants=known), {frozenset({"pear", "pear-computer"})})
        self.assertEqual(pairs(*mentions, registrants={**known, ("pear", "computer"): {"1": "2001-01-09"}}), set())

    def test_a_filer_that_keeps_its_short_name_for_a_firm_names_one_firm(self):
        mentions = [said(name, "a", year, written) for name, year, full in (
            ("richard-parts", 2014, "Richard Parts"), ("richard-rf", 2020, "Richard RF")) for written in ("Richard", full, full)]
        self.assertEqual(pairs(*mentions), {frozenset({"richard-parts", "richard-rf"})})
        self.assertEqual(pairs(*mentions, shared={"richard"}), set())

    def test_a_joined_node_keeps_the_name_used_first(self):
        first = {"name:new": date(2020, 1, 1), "name:old": date(2010, 1, 1), "name:older": date(2009, 1, 1)}.__getitem__
        kept, current = merged([Join("name:new", "name:old", "name:new"), Join("name:old", "name:older")], first)
        self.assertEqual(set(kept.values()), {"name:older"})
        self.assertEqual(current, {"name:older": "name:new"})


if __name__ == "__main__":
    unittest.main()
