"""The bitemporal prototype against PLAN.md's update rules and its four-cutoff example."""

import sqlite3
import unittest
from datetime import datetime, timedelta, timezone

from linkgraph.store import Store, available_from_acceptance, next_session_open
from linkgraph.store.temporal import EASTERN


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.link = self.store.relationship("A", "B", "supplies_to")

    def filing(self, id: str, published: str, available: str | None = None) -> str:
        self.store.document(id, at(published), at(available or published), at("2026-11-27"), availability_observed=False)
        return id


class PlanExampleTest(Fixture):
    """Disclosed January 2022, confirmed January 2023, not mentioned January 2024, reported in March 2025 as ended in June 2023."""

    def setUp(self):
        super().setUp()
        self.store.assert_(self.link, self.filing("10k-2022", "2022-01-15"), "asserts", "A supplies B", valid_from="2022-01-01")
        self.store.assert_(self.link, self.filing("10k-2023", "2023-01-15"), "asserts", "A continues to supply B")
        self.filing("10k-2024", "2024-01-15")      # silent: a document with no assertion on this link
        self.store.assert_(self.link, self.filing("8k-2025", "2025-03-10"), "terminates", "the agreement ended in June 2023",
                           valid_to="2023-06-30")

    def test_december_2022_active(self):
        state = self.store.state(self.link, at("2022-12-31"))
        self.assertEqual((state.status, state.last_confirmed_at[:10]), ("active", "2022-01-15"))

    def test_december_2023_last_confirmed_january_2023(self):
        state = self.store.state(self.link, at("2023-12-31"))
        self.assertEqual((state.status, state.last_confirmed_at[:10], state.valid_to), ("active", "2023-01-15", None))

    def test_december_2024_stale_not_ended(self):
        state = self.store.state(self.link, at("2024-12-31"))
        self.assertEqual((state.status, state.valid_to), ("stale", None))

    def test_april_2025_known_ended_june_2023(self):
        state = self.store.state(self.link, at("2025-04-30"))
        self.assertEqual((state.status, state.valid_to), ("ended", "2023-06-30"))


class UpdateRulesTest(Fixture):
    def test_original_assertions_are_never_changed(self):
        first = self.store.assert_(self.link, self.filing("d1", "2022-01-15"), "asserts", "A supplies B")
        with self.assertRaises(sqlite3.DatabaseError):
            self.store.db.execute("UPDATE assertions SET exposure = '50% revenue' WHERE id = ?", (first,))
        with self.assertRaises(sqlite3.DatabaseError):
            self.store.db.execute("DELETE FROM assertions WHERE id = ?", (first,))
        with self.assertRaises(sqlite3.DatabaseError):
            self.store.db.execute("UPDATE documents SET available_at = '2000-01-01T00:00:00+00:00'")

    def test_a_correction_is_a_new_assertion_seen_only_once_available(self):
        first = self.store.assert_(self.link, self.filing("d1", "2022-01-15"), "asserts", "B was 12%", exposure="12% revenue")
        fix = self.store.assert_(self.link, self.filing("d1a", "2022-06-01"), "corrects", "B was 21%", exposure="21% revenue",
                                 supersedes=first)
        self.assertEqual(self.store.state(self.link, at("2022-05-31")).exposures, ((first, "12% revenue"),))
        self.assertEqual(self.store.state(self.link, at("2022-06-30")).exposures, ((fix, "21% revenue"),))
        count = self.store.db.execute("SELECT COUNT(*) FROM assertions").fetchone()[0]
        self.assertEqual(count, 2)

    def test_silence_does_not_end_a_relationship(self):
        self.store.assert_(self.link, self.filing("d1", "2022-01-15"), "asserts", "A supplies B")
        for year in (2023, 2024, 2025):
            self.filing(f"silent-{year}", f"{year}-01-15")
        self.assertEqual(self.store.state(self.link, at("2025-06-30")).status, "stale")

    def test_conflicting_assertions_are_all_kept(self):
        yes = self.store.assert_(self.link, self.filing("supplier-10k", "2022-01-15"), "asserts", "B is our customer")
        no = self.store.assert_(self.link, self.filing("customer-10k", "2022-02-15"), "negates", "we do not buy from A")
        state = self.store.state(self.link, at("2022-03-01"))
        self.assertEqual((state.status, state.claims), ("conflicted", (yes, no)))

    def test_a_cutoff_hides_evidence_available_later(self):
        # Published at 18:00 ET, after the 17:30 cutoff for same-day dating, and available only the next day.
        self.store.assert_(self.link, self.filing("late", "2022-01-14 23:00", "2022-01-15 13:00"), "asserts", "A supplies B")
        self.assertEqual(self.store.state(self.link, at("2022-01-15 12:00")).status, "unknown")
        self.assertEqual(self.store.state(self.link, at("2022-01-15 14:00")).status, "active")

    def test_derived_values_are_point_in_time(self):
        for year in range(2015, 2025):
            self.store.assert_(self.link, self.filing(f"10k-{year}", f"{year}-02-01"), "asserts", f"A supplied B in {year}")
        mid = self.store.state(self.link, at("2019-12-31"))
        self.assertEqual((mid.evidence_count, mid.last_confirmed_at[:10]), (5, "2019-02-01"))
        self.assertEqual(self.store.state(self.link, at("2025-01-01")).evidence_count, 10)
        self.assertEqual(len(self.store.snapshot(at("2025-01-01"))), 1, "ten confirmations are one relationship")

    def test_snapshot_leaves_out_links_not_yet_public(self):
        later = self.store.relationship("C", "B", "supplies_to")
        self.store.assert_(self.link, self.filing("d1", "2022-01-15"), "asserts", "A supplies B")
        self.store.assert_(later, self.filing("d2", "2023-01-15"), "asserts", "C supplies B")
        self.assertEqual([s.relationship_id for s in self.store.snapshot(at("2022-12-31"))], [self.link])


class AvailabilityTest(unittest.TestCase):
    def test_acceptance_time_is_utc_plus_latency(self):
        available = available_from_acceptance("2024-02-21T21:36:57.000Z")
        self.assertEqual(available.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M"), "2024-02-21 17:06")

    def test_after_the_open_waits_for_the_next_session(self):
        friday_evening = datetime(2024, 2, 23, 17, 6, tzinfo=EASTERN)
        self.assertEqual(next_session_open(friday_evening), datetime(2024, 2, 26, 9, 30, tzinfo=EASTERN))
        before_open = datetime(2024, 2, 21, 8, 0, tzinfo=EASTERN)
        self.assertEqual(next_session_open(before_open), datetime(2024, 2, 21, 9, 30, tzinfo=EASTERN))
        self.assertGreater(next_session_open(before_open + timedelta(hours=2)), before_open + timedelta(hours=2))


if __name__ == "__main__":
    unittest.main()
