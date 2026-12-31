"""The registrant map of a built graph: dated business CIKs, name nodes resolved on their filing dates, the left-out
candidates, the read-only graph and registrant breadth."""

import json
import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

from linkgraph.annotation import resolve_semis
from linkgraph.core.errors import LinkgraphError
from linkgraph.research import securities
from linkgraph.research.securities import Mention, RegistrantMap
from linkgraph.store.master import ANNOTATION, MANIFEST_NAMES, build
from linkgraph.store.temporal import Provenance, Store

CORPUS = "0000000100"
BROADCOM = {"broadcom": [("0001441634", "2009-12-15", "2015-12-17"), ("0001649338", "2016-12-23", "2017-12-21"),
                         ("0001730168", "2018-12-21", None)]}


def at(day: str) -> datetime:
    return datetime.fromisoformat(day).replace(hour=12, tzinfo=timezone.utc)


def said(day: str, cik: str | None) -> Mention:
    return Mention(at(day), day, cik)


def history(name: str, filings: list, former: list | None = None) -> dict:
    return {"name": name, "formerNames": former or [],
            "filings": {"recent": {"form": [f for f, _ in filings], "filingDate": [d for _, d in filings]}, "files": []}}


class MapRules(unittest.TestCase):
    def test_a_business_takes_the_cik_of_its_date_and_none_between(self):
        found = RegistrantMap(BROADCOM, {}, {})
        expected = {date(2014, 6, 30): "cik:0001441634", date(2016, 6, 30): None, date(2017, 6, 30): "cik:0001649338",
                    date(2018, 6, 30): None, date(2019, 6, 30): "cik:0001730168"}
        self.assertEqual({day: found.security_of("business:broadcom", day) for day in expected}, expected)
        self.assertIsNone(found.security_of("business:unknown", date(2019, 6, 30)))
        self.assertIsNone(found.security_of("synthetic:firm-001", date(2019, 6, 30)))

    def test_the_business_intervals_ignore_the_owners_verdicts(self):
        slots = {f"{key}_{year}": {"anchor": key, "cik": cik, "filing_date": f"{year}-02-01", "accession": f"{key}{year}",
                                   "company": key.upper(), "identifier": key.upper()}
                 for key, cik in (("acme", "7"), ("beta", "8")) for year in (2014, 2016)}
        verdicts = [{"mention": "Acme", "cik": "7", "verdict": "right", "registrant": "ACME"},
                    {"mention": "Gamma", "cik": "9", "verdict": "right", "registrant": "GAMMA"}]
        plain = build([{"slots": slots}], business_of=lambda key: key)
        judged = build([{"slots": slots}], resolutions=verdicts, business_of=lambda key: key)
        self.assertIn("cik0000000009", {e.entity_id for e in judged.entities})
        self.assertEqual(securities.business_intervals(judged), securities.business_intervals(plain))
        self.assertEqual(set(securities.business_intervals(judged)), {"acme", "beta"})

    def test_two_ciks_for_a_business_on_one_date_is_an_error(self):
        overlapping = RegistrantMap({"x": [("0000000001", "2010-01-01", None), ("0000000002", "2015-01-01", None)]},
                                    {}, {})
        self.assertEqual(overlapping.security_of("business:x", date(2012, 1, 1)), "cik:0000000001")
        with self.assertRaises(LinkgraphError):
            overlapping.security_of("business:x", date(2016, 1, 1))

    def test_a_name_holds_once_its_mentions_are_available_and_while_they_agree(self):
        mentions = {"name:acme": [said("2015-03-02", "0000000007"), said("2019-03-01", "0000000007"),
                                  said("2021-03-01", "0000000008")]}
        found = RegistrantMap({}, mentions, {"0000000007": (None, None), "0000000008": (None, None)})
        self.assertIsNone(found.security_of("name:acme", date(2015, 2, 28)))
        self.assertEqual(found.security_of("name:acme", date(2015, 3, 31)), "cik:0000000007")
        self.assertEqual(found.security_of("name:acme", date(2020, 12, 31)), "cik:0000000007")
        # The 2021 filing meant another registrant: the node stops mapping then, and the past is unchanged.
        self.assertIsNone(found.security_of("name:acme", date(2021, 3, 31)))
        self.assertEqual(found.security_of("name:acme", date(2019, 3, 31)), "cik:0000000007")

    def test_a_mention_that_abstains_leaves_the_name_without_an_identity(self):
        mentions = {"name:acme": [said("2015-03-02", "0000000007"), said("2016-03-01", None)]}
        found = RegistrantMap({}, mentions, {"0000000007": (None, None)})
        self.assertEqual(found.security_of("name:acme", date(2015, 12, 31)), "cik:0000000007")
        self.assertIsNone(found.security_of("name:acme", date(2016, 12, 31)))

    def test_a_joined_name_that_never_resolves_leaves_the_firms_registrant_alone(self):
        def under(day: str, cik: str | None, name: str) -> Mention:
            return Mention(at(day), day, cik, name)

        mentions = {"name:pear": [said("2010-03-01", "0000000007"), under("2012-03-01", None, "name:pear-computer")],
                    "name:dale": [said("2010-03-01", "0000000001"), said("2015-03-01", None),
                                  under("2018-03-01", "0000000002", "name:dale-technologies")]}
        found = RegistrantMap({}, mentions, {"0000000007": (None, None), "0000000001": (None, "2014-01-01"),
                                             "0000000002": ("2016-01-01", None)})
        self.assertEqual(found.security_of("name:pear", date(2013, 1, 31)), "cik:0000000007")
        self.assertEqual(found.security_of("name:dale", date(2012, 1, 31)), "cik:0000000001")
        self.assertIsNone(found.security_of("name:dale", date(2016, 1, 31)))
        self.assertEqual(found.security_of("name:dale", date(2019, 1, 31)), "cik:0000000002")

    def test_a_mention_counts_from_its_availability_at_the_formation_cutoff(self):
        # 4 p.m. New York on 31 March 2015 is 20:00 UTC.
        found = RegistrantMap({}, {"name:acme": [Mention(datetime(2015, 3, 31, 20, 30, tzinfo=timezone.utc),
                                                         "2015-03-31", "0000000007")]}, {"0000000007": (None, None)})
        self.assertIsNone(found.security_of("name:acme", date(2015, 3, 31)))
        self.assertEqual(found.security_of("name:acme", date(2015, 4, 1)), "cik:0000000007")

    def test_a_view_cutoff_counts_a_mention_from_its_availability_itself(self):
        mention = Mention(datetime(2015, 3, 31, 20, 30, tzinfo=timezone.utc), "2015-03-31", "0000000007")
        found = RegistrantMap({}, {"name:acme": [mention]}, {"0000000007": (None, "2020-12-31")})
        self.assertEqual(found.name_nodes(), ["name:acme"])
        self.assertIsNone(found.name_security_at("name:acme", datetime(2015, 3, 31, 20, tzinfo=timezone.utc)))
        self.assertEqual(found.name_security_at("name:acme", datetime(2015, 3, 31, 21, tzinfo=timezone.utc)), "cik:0000000007")
        self.assertIsNone(found.name_security_at("name:acme", datetime(2021, 1, 1, tzinfo=timezone.utc)))
        self.assertIsNone(found.name_security_at("business:acme", datetime(2016, 1, 1, tzinfo=timezone.utc)))

    def test_an_unsaved_registrant_and_one_outside_its_filing_life_are_no_identity(self):
        mentions = {"name:new": [said("2017-05-02", "0000000007")], "name:early": [said("2014-03-01", "0000000007"),
                                                                                    said("2017-05-02", "0000000007")],
                    "name:unsaved": [said("2014-03-01", "0000000009")]}
        found = RegistrantMap({}, mentions, {"0000000007": ("2017-05-01", "2023-12-31")})
        self.assertEqual(found.security_of("name:new", date(2017, 5, 31)), "cik:0000000007")
        self.assertIsNone(found.security_of("name:new", date(2024, 1, 31)))
        # A 2014 filing cannot have meant a registrant that first filed in 2017.
        self.assertIsNone(found.security_of("name:early", date(2016, 12, 31)))
        self.assertIsNone(found.security_of("name:early", date(2017, 5, 31)))
        self.assertIsNone(found.security_of("name:unsaved", date(2019, 1, 31)))
        self.assertEqual(found.unsaved(), [("name:unsaved", "0000000009")])

    def test_a_judged_wrong_match_is_removed_only_when_asked_and_only_for_its_node(self):
        mentions = {"name:esg": [said("2014-03-01", "0000000007")],
                    "name:esg-holdings": [said("2014-03-01", "0000000007")]}
        lives = {"0000000007": (None, None)}
        day = date(2015, 1, 31)
        self.assertEqual(RegistrantMap({}, mentions, lives).security_of("name:esg", day), "cik:0000000007")
        refused = RegistrantMap({}, mentions, lives, {("name:esg", "0000000007")})
        self.assertIsNone(refused.security_of("name:esg", day))
        self.assertEqual(refused.security_of("name:esg-holdings", day), "cik:0000000007")

    def test_a_verdict_on_a_name_holds_for_the_lei_node_from_the_mention_under_that_name(self):
        def under(day: str, name: str) -> Mention:
            return Mention(at(day), day, "0000000007", name)

        mentions = {"lei:L": [under("2014-03-01", "name:old-hp"), under("2018-03-01", "name:hp")],
                    "lei:M": [under("2014-03-01", "name:other")], "name:hp": [said("2014-03-01", "0000000007")]}
        found = RegistrantMap({}, mentions, {"0000000007": (None, None)}, {("name:hp", "0000000007")})
        self.assertEqual(found.security_of("lei:L", date(2016, 1, 31)), "cik:0000000007")    # before any "hp" filing
        self.assertIsNone(found.security_of("lei:L", date(2019, 1, 31)))
        self.assertEqual(found.security_of("lei:M", date(2019, 1, 31)), "cik:0000000007")
        self.assertIsNone(found.security_of("name:hp", date(2016, 1, 31)))

    def test_a_historical_mention_that_resolves_elsewhere_still_conflicts(self):
        mentions = {"name:x": [said("2014-03-01", "0000000007"),
                               Mention(at("2019-03-01"), "2019-03-01", "0000000008", historical=True)]}
        found = RegistrantMap({}, mentions, {"0000000007": (None, None), "0000000008": (None, None)})
        self.assertEqual(found.security_of("name:x", date(2018, 1, 31)), "cik:0000000007")
        self.assertIsNone(found.security_of("name:x", date(2019, 6, 30)))

    def test_month_ends_are_calendar_month_ends(self):
        days = securities.month_ends()
        self.assertEqual((len(days), days[0], days[1], days[-1]), (144, date(2014, 1, 31), date(2014, 2, 28),
                                                                  date(2025, 12, 31)))
        self.assertIn(date(2016, 2, 29), days)


class GraphFixture(unittest.TestCase):
    """A graph built in a temporary file, with SEC's name lists and saved histories in a temporary directory."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.names = self.root / "names"
        (self.names / "submissions").mkdir(parents=True)
        (self.root / resolve_semis.MANIFEST_NAME).write_text(json.dumps({"slots": {"s": {"cik": CORPUS}}}))
        for target, value in (("ROOT", self.root), ("NAMES", self.names)):
            patcher = mock.patch.object(resolve_semis, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.db = self.root / "graph.sqlite"
        self.store = Store(str(self.db))
        self.addCleanup(self.store.db.close)

    def sec(self, lookup: list[tuple[str, str]], listed: list[str] = ()) -> None:
        lines = [f"CORPUS CO:{CORPUS}:", *(f"{name}:{cik}:" for name, cik in lookup)]
        (self.names / "cik-lookup-data.txt").write_text("\n".join(lines) + "\n", encoding="latin-1")
        tickers = {str(i): {"cik_str": int(cik), "ticker": f"T{i}", "title": ""} for i, cik in enumerate(listed)}
        (self.names / "company_tickers.json").write_text(json.dumps(tickers))

    def save(self, cik: str, sub: dict) -> None:
        (self.names / "submissions" / f"CIK{cik}.json").write_text(json.dumps(sub))

    def link(self, document: str, filed: str, source: str, target: str, type: str = "supplies_to") -> None:
        if not self.store.db.execute("SELECT 1 FROM documents WHERE id = ?", (document,)).fetchone():
            self.store.document(document, at(filed), at(filed), at(filed), False)
        relationship = self.store.relationship(source, target, type)
        self.store.assert_(relationship, document, "asserts", "a link", provenance=Provenance(source_status="current"))
        self.store.db.commit()

    def built(self) -> tuple[Store, RegistrantMap]:
        store = securities.open_graph(self.db)
        self.addCleanup(store.db.close)
        mentions = securities.resolved_mentions(securities.name_nodes(store))
        return store, RegistrantMap(BROADCOM, mentions, securities.filing_lives())


class Graph(GraphFixture):
    def test_the_graph_is_opened_read_only_and_never_created(self):
        self.link("a_2015", "2015-02-01", "business:broadcom", "name:acme")
        store = securities.open_graph(self.db)
        self.addCleanup(store.db.close)
        with self.assertRaises(sqlite3.OperationalError):
            store.db.execute("INSERT INTO documents VALUES ('x', 'a', 'b', 'c', 0)")
        with self.assertRaises(FileNotFoundError):
            securities.open_graph(self.root / "absent.sqlite")
        self.assertFalse((self.root / "absent.sqlite").exists())

    def test_a_name_resolves_on_its_filing_dates(self):
        self.sec([("ACME CORP", "0000000007")], listed=["0000000007"])
        self.save("0000000007", history("ACME CORP", [("S-1", "2010-01-04"), ("10-K", "2024-02-01")]))
        self.link("a_2015", "2015-02-01", "business:broadcom", "name:acme")
        self.link("a_2016", "2016-02-01", "name:acme", "business:broadcom")
        self.link("a_2016", "2016-02-01", "name:acme-holdings", "business:broadcom", "owns")
        _, found = self.built()
        self.assertEqual(found.security_of("name:acme", date(2016, 6, 30)), "cik:0000000007")
        self.assertEqual(set(securities.name_nodes(securities.open_graph(self.db))), {"name:acme"})

    def test_a_later_holder_of_a_name_does_not_stand_in_for_an_earlier_one(self):
        self.sec([("ACME CORP", "0000000007"), ("ACME INC", "0000000008")])
        self.save("0000000007", history("ACME CORP", [("10-K", "2014-02-01")]))
        self.save("0000000008", history("ACME INC", [("S-1", "2019-01-02"), ("10-K", "2020-02-01")]))
        self.link("a_2015", "2015-02-01", "business:broadcom", "name:acme")
        self.link("a_2020", "2020-03-01", "business:broadcom", "name:acme")
        _, found = self.built()
        self.assertEqual(found.security_of("name:acme", date(2015, 3, 31)), "cik:0000000007")
        self.assertIsNone(found.security_of("name:acme", date(2020, 3, 31)))

    def test_a_name_a_listed_registrant_took_later_is_not_resolved_before_it_existed(self):
        # The resolver dates a registrant listed today by its names alone; this one was born in 2019 with no former name.
        self.sec([("ACME INC", "0000000008")], listed=["0000000008"])
        self.save("0000000008", history("ACME INC", [("S-1", "2019-01-02"), ("10-K", "2020-02-01")]))
        self.link("a_2015", "2015-02-01", "business:broadcom", "name:acme")
        _, found = self.built()
        self.assertEqual(found.unsaved(), [])
        self.assertIsNone(found.security_of("name:acme", date(2015, 3, 31)))
        self.assertIsNone(found.security_of("name:acme", date(2020, 3, 31)))

    def test_an_acquired_registrant_ends_after_its_last_annual_report_even_if_listed_today(self):
        self.sec([("HITACHI LTD", "0000047710")], listed=["0000047710"])
        self.save("0000047710", history("HITACHI LTD", [("20-F", "2012-06-20")]))
        self.link("a_2013", "2013-02-01", "business:broadcom", "name:hitachi")
        self.link("a_2019", "2019-08-20", "business:broadcom", "name:hitachi")
        _, found = self.built()
        self.assertEqual(found.security_of("name:hitachi", date(2013, 6, 30)), "cik:0000047710")
        self.assertIsNone(found.security_of("name:hitachi", date(2014, 6, 30)))        # 456 days after the 20-F
        self.assertIsNone(found.name_cik("name:hitachi", date(2019, 8, 31)))          # the 2019 mention abstains

    def test_an_unsaved_candidate_is_never_the_answer_and_still_makes_a_name_ambiguous(self):
        self.sec([("SOLO CORP", "0000000009"), ("TWIN CORP", "0000000007"), ("TWIN INC", "0000000008")],
                 listed=["0000000009", "0000000007", "0000000008"])
        self.save("0000000007", history("TWIN CORP", [("10-K", "2015-02-01")]))
        self.link("a_2015", "2015-02-01", "business:broadcom", "name:solo")
        self.link("a_2015", "2015-02-01", "business:broadcom", "name:twin")
        _, found = self.built()
        day = date(2015, 6, 30)
        self.assertIsNone(found.security_of("name:solo", day))
        self.assertEqual(found.unsaved(), [("name:solo", "0000000009")])
        self.assertIsNone(found.name_cik("name:twin", day))

    def test_breadth_counts_registrants_joined_by_a_supply_link(self):
        self.sec([("ACME CORP", "0000000007"), ("AVAGO NAME", "0001441634")], listed=["0000000007", "0001441634"])
        self.save("0000000007", history("ACME CORP", [("10-K", "2015-01-05")]))
        self.save("0001441634", history("AVAGO NAME", [("10-K", "2014-12-15")]))
        self.link("a_2015", "2015-02-01", "business:broadcom", "name:acme")
        self.link("a_2015", "2015-02-01", "name:avago-name", "business:broadcom")       # one registrant: no link
        self.link("a_2015", "2015-02-01", "name:nobody", "business:broadcom")
        self.link("a_2015", "2015-02-01", "name:acme", "business:broadcom", "competes_with")
        store, found = self.built()
        rows = securities.registrant_breadth(store, found, ["0001441634"], [date(2015, 1, 31), date(2015, 3, 31)])
        self.assertEqual([(r.links, r.joined, r.corpus, r.names, r.registrants) for r in rows],
                         [(0, 0, 0, 0, 0), (3, 1, 1, 1, 2)])

    def test_each_mention_of_an_lei_node_resolves_by_the_name_its_filing_gave(self):
        self.sec([("OLD ACME CORP", "0000000007"), ("ACME INC", "0000000007")], listed=["0000000007"])
        self.save("0000000007", history("ACME INC", [("10-K", "2014-02-01"), ("10-K", "2020-02-01")],
                                        [{"name": "OLD ACME CORP", "from": "2000-01-01", "to": "2016-06-30"}]))
        for slot, filed, name in (("a_2015", "2015-02-01", "name:old-acme"), ("a_2020", "2020-02-01", "name:acme")):
            self.store.document(slot, at(filed), at(filed), at(filed), False)
            assertion = self.store.assert_(self.store.relationship("business:broadcom", "lei:L", "supplies_to"), slot,
                                           "asserts", "a link", provenance=Provenance(source_status="current"))
            self.store.record_name(assertion, name)
        self.store.db.commit()
        _, found = self.built()
        self.assertEqual([found.security_of("lei:L", day) for day in (date(2015, 6, 30), date(2020, 6, 30))],
                         ["cik:0000000007"] * 2)
        self.assertEqual([m.name for m in securities.resolved_mentions(securities.name_nodes(self.store))["lei:L"]],
                         ["name:old-acme", "name:acme"])

    def test_a_past_or_unclear_mention_that_abstains_is_passed_over(self):
        self.sec([("HEWLETT PACKARD CO", "0000000007"), ("OLDCO", "0000000008")], listed=["0000000007", "0000000008"])
        self.save("0000000007", history("HP INC", [("10-K", "2014-02-01"), ("10-K", "2020-02-01")],
                                        [{"name": "HEWLETT PACKARD CO", "from": "2000-01-01", "to": "2015-10-23"}]))
        self.save("0000000008", history("OLDCO", [("10-K", "2014-02-01"), ("10-K", "2020-02-01")]))
        self.link("a_2014", "2014-03-01", "business:broadcom", "name:hewlett-packard")
        self.link("a_2014", "2014-03-01", "business:broadcom", "name:oldco")
        for slot, node, status in (("a_2019", "name:hewlett-packard", "past"), ("b_2019", "name:hewlett-packard", "unclear"),
                                   ("a_2019", "name:oldco", "past")):
            if not self.store.db.execute("SELECT 1 FROM documents WHERE id = ?", (slot,)).fetchone():
                self.store.document(slot, at("2019-03-01"), at("2019-03-01"), at("2019-03-01"), False)
            self.store.assert_(self.store.relationship("business:broadcom", node, "supplies_to"), slot,
                               "asserts", "a director's former employer", provenance=Provenance(source_status=status))
        self.store.db.commit()
        _, found = self.built()
        self.assertEqual(found.security_of("name:hewlett-packard", date(2019, 6, 30)), "cik:0000000007")
        self.assertEqual(found.security_of("name:oldco", date(2019, 6, 30)), "cik:0000000008")
        # A current mention that abstains still leaves the node with none.
        self.link("c_2019", "2019-09-01", "business:broadcom", "name:hewlett-packard")
        _, found = self.built()
        self.assertIsNone(found.security_of("name:hewlett-packard", date(2019, 12, 31)))

    def test_judged_wrong_reads_only_the_wrong_rows(self):
        sheet = self.root / "sheet.csv"
        sheet.write_text("mention,cik,verdict\nESG,0001883835,wrong\nApple Inc.,0000320193,right\nSamsung,,should_abstain\n",
                         encoding="utf-8")
        self.assertEqual(securities.judged_wrong(sheet), frozenset({("name:esg", "0001883835")}))


@unittest.skipUnless(all((ANNOTATION / name).is_file() for name in MANIFEST_NAMES), "needs the saved manifests")
class SavedMaster(unittest.TestCase):
    def test_the_saved_master_dates_each_broadcom_registrant(self):
        from linkgraph.store.master import load
        intervals = securities.business_intervals(load())
        found = RegistrantMap(intervals, {}, {})
        self.assertEqual([found.security_of("business:broadcom", date(y, 6, 30)) for y in (2014, 2016, 2017, 2018, 2019)],
                         ["cik:0001441634", None, "cik:0001649338", None, "cik:0001730168"])
        for key in intervals:
            for year in range(2009, 2026):
                found.security_of(f"business:{key}", date(year, 6, 30))       # never two CIKs on one date


if __name__ == "__main__":
    unittest.main()
