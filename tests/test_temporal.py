"""The bitemporal prototype against PLAN.md's update rules and its four-cutoff example."""

import random
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone

from linkgraph.store import Store, available_from_acceptance, next_session_open
from linkgraph.store.temporal import _VISIBLE, EASTERN, CheckOutcome, Extraction, Provenance, has_table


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


class ProposalTest(Fixture):
    def test_only_proposals_read_proposed_never_active(self):
        offer = self.store.assert_(self.link, self.filing("d1", "2022-01-15"), "proposes", "A proposes to supply B",
                                   exposure="named")
        state = self.store.state(self.link, at("2022-06-30"))
        self.assertEqual((state.status, state.evidence_count, state.last_confirmed_at, state.exposures, state.claims),
                         ("proposed", 0, None, (), (offer,)))
        self.assertEqual([s.status for s in self.store.snapshot(at("2022-06-30"))], ["proposed"])

    def test_a_later_assertion_makes_it_active_and_a_termination_ends_it(self):
        self.store.assert_(self.link, self.filing("d1", "2022-01-15"), "proposes", "A proposes to supply B")
        self.store.assert_(self.link, self.filing("d2", "2023-01-15"), "asserts", "A supplies B")
        self.store.assert_(self.link, self.filing("d3", "2024-01-15"), "terminates", "A no longer supplies B")
        self.assertEqual(self.store.state(self.link, at("2023-06-30")).evidence_count, 1)
        self.assertEqual([self.store.state(self.link, at(f"{year}-06-30")).status for year in (2022, 2023, 2024)],
                         ["proposed", "active", "ended"])

    def test_a_termination_ends_a_proposal(self):
        self.store.assert_(self.link, self.filing("d1", "2022-01-15"), "proposes", "A proposes to supply B")
        self.store.assert_(self.link, self.filing("d2", "2023-01-15"), "terminates", "the proposal lapsed")
        self.assertEqual(self.store.state(self.link, at("2023-06-30")).status, "ended")

    def test_a_later_proposal_does_not_change_an_asserted_link(self):
        self.store.assert_(self.link, self.filing("d1", "2022-01-15"), "asserts", "A supplies B")
        self.store.assert_(self.link, self.filing("d2", "2022-03-15"), "terminates", "A stopped supplying B")
        self.store.assert_(self.link, self.filing("d3", "2022-06-15"), "proposes", "A proposes to supply B again")
        state = self.store.state(self.link, at("2022-12-31"))
        self.assertEqual((state.status, state.evidence_count, len(state.claims)), ("ended", 1, 3))

    def test_a_correction_of_a_proposal_is_positive_evidence(self):
        offer = self.store.assert_(self.link, self.filing("d1", "2022-01-15"), "proposes", "A proposes to supply B")
        fix = self.store.assert_(self.link, self.filing("d2", "2022-02-15"), "corrects", "A supplies B", supersedes=offer)
        state = self.store.state(self.link, at("2022-06-30"))
        self.assertEqual((state.status, state.evidence_count, state.claims), ("active", 1, (fix,)))


class OrdinalTest(Fixture):
    def test_position_in_the_document_decides_not_insertion_order(self):
        doc = self.filing("d1", "2022-01-15")
        self.store.assert_(self.link, doc, "terminates", "A no longer supplies B", ordinal=2)
        self.store.assert_(self.link, doc, "asserts", "A supplied B", ordinal=1)
        self.assertEqual(self.store.state(self.link, at("2022-06-30")).status, "ended")
        other = self.store.relationship("C", "B", "supplies_to")
        self.store.assert_(other, doc, "asserts", "C supplies B again", ordinal=4)
        self.store.assert_(other, doc, "terminates", "C stopped supplying B", ordinal=3)
        self.assertEqual(self.store.state(other, at("2022-06-30")).status, "active")

    def test_publication_time_comes_before_position(self):
        self.store.assert_(self.link, self.filing("late", "2022-02-15"), "asserts", "A supplies B", ordinal=0)
        self.store.assert_(self.link, self.filing("early", "2022-01-15"), "terminates", "A stopped", ordinal=9)
        self.assertEqual(self.store.state(self.link, at("2022-06-30")).status, "active")


class ProvenanceTest(Fixture):
    def test_provenance_is_stored_with_the_assertion_and_written_once(self):
        source = Provenance(method="text", role="customer", source_status="unclear", raw_issuer="A CORP /DE/",
                            raw_counterparty="B, Inc.", narrative_id="n1", jurisdiction=None, source_check=True)
        claim = self.store.assert_(self.link, self.filing("d1", "2022-01-15"), "asserts", "A supplies B", confidence=0.8,
                                   provenance=source)
        row = self.store.db.execute("SELECT * FROM assertions WHERE id = ?", (claim,)).fetchone()
        self.assertEqual(tuple(row[k] for k in ("method", "role", "source_status", "raw_issuer", "raw_counterparty",
                                                "narrative_id", "jurisdiction", "source_check", "confidence")),
                         ("text", "customer", "unclear", "A CORP /DE/", "B, Inc.", "n1", None, 1, 0.8))
        with self.assertRaisesRegex(sqlite3.DatabaseError, "written once"):
            self.store.db.execute("UPDATE assertions SET confidence = 0.9, method = 'llm' WHERE id = ?", (claim,))

    def test_unknown_methods_and_confidences_outside_0_to_1_are_refused(self):
        doc = self.filing("d1", "2022-01-15")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.assert_(self.link, doc, "asserts", "A supplies B", provenance=Provenance(method="guess"))
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.assert_(self.link, doc, "asserts", "A supplies B", confidence=1.5)


class CheckOutcomeTest(Fixture):
    def setUp(self):
        super().setUp()
        self.early = self.store.assert_(self.link, self.filing("d2022", "2022-01-15"), "asserts", "A supplies B")
        self.late = self.store.assert_(self.link, self.filing("d2024", "2024-01-15"), "asserts", "A supplies B")

    def outcome(self, assertion: int, check: str = "entity", ruleset: str = "entity_v1", outcome: str = "pass",
                **extra) -> CheckOutcome:
        return CheckOutcome(assertion, check, ruleset, outcome, ("name_in_quote",), checked_at="2026-11-28T00:00:00+00:00",
                            **extra)

    def test_a_graph_without_the_table_reads_as_no_outcomes_and_is_not_changed_by_reading(self):
        self.assertEqual(self.store.check_outcomes(at("2030-01-01"), relationship_id=self.link), [])
        self.assertFalse(has_table(self.store.db, "check_outcomes"))

    def test_an_outcome_is_seen_only_once_its_assertion_is(self):
        self.store.record_check_outcomes([self.outcome(self.early), self.outcome(self.late, outcome="fail")])
        self.assertEqual([o.assertion_id for o in self.store.check_outcomes(at("2023-01-01"), relationship_id=self.link)],
                         [self.early])
        found = self.store.check_outcomes(at("2025-01-01"), assertion_id=self.late)
        self.assertEqual([(o.outcome, o.reasons, o.document_id, o.available_at) for o in found],
                         [("fail", ("name_in_quote",), "d2024", "2024-01-15T00:00:00+00:00")])
        self.assertEqual(self.store.check_outcomes(at("2023-01-01"), assertion_id=self.late), [])
        with self.assertRaises(ValueError):
            self.store.check_outcomes(at("2025-01-01"))

    def test_outcomes_are_written_once_and_a_new_ruleset_adds_beside_the_old(self):
        self.store.record_check_outcomes([self.outcome(self.early)])
        with self.assertRaisesRegex(ValueError, "already stored"):
            self.store.record_check_outcomes([self.outcome(self.late)])
        with self.assertRaisesRegex(sqlite3.DatabaseError, "written once"):
            self.store.db.execute("UPDATE check_outcomes SET outcome = 'fail'")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "written once"):
            self.store.db.execute("DELETE FROM check_outcomes")
        self.store.record_check_outcomes([self.outcome(self.early, ruleset="entity_v2", outcome="fail")])
        found = self.store.check_outcomes(at("2025-01-01"), assertion_id=self.early)
        self.assertEqual([(o.ruleset, o.outcome) for o in found], [("entity_v1", "pass"), ("entity_v2", "fail")])
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.record_check_outcomes([self.outcome(self.early, "temporal", "t1"), self.outcome(self.early, "temporal", "t1")])

    def test_only_a_semantic_outcome_has_a_model_and_it_needs_its_prompt_version(self):
        self.store.record_check_outcomes([self.outcome(self.early, "semantic", "code-ec04f5aff621", model="m1",
                                                       prompt_version="verify_v1")])
        self.store.record_check_outcomes([self.outcome(self.early, "semantic", "code-ec04f5aff621", model="m2",
                                                       prompt_version="verify_v1")])
        self.assertEqual(len(self.store.check_outcomes(at("2025-01-01"), assertion_id=self.early)), 2)
        for bad in (self.outcome(self.late, "semantic", "s", model="m1"), self.outcome(self.late, model="m1"),
                    self.outcome(self.late, outcome="maybe"), self.outcome(self.late, "llm_check", "x")):
            with self.assertRaises(sqlite3.IntegrityError):
                self.store.record_check_outcomes([bad])


class ExtractionIdentityTest(Fixture):
    def test_a_graph_without_the_tables_stores_none(self):
        self.assertIsNone(self.store.extraction_identity())

    def test_identity_is_counted_by_document_and_written_once(self):
        self.filing("d1", "2022-01-15")
        self.filing("d2", "2023-01-15")
        self.store.record_extraction("d1", Extraction("rules", "r" * 64, None, "extraction", "l" * 64), at("2026-11-28"))
        claim = self.store.assert_(self.link, "d2", "asserts", "A supplies B", provenance=Provenance(method="llm"))
        self.store.record_model(claim, "some-model", "relations_v1")
        found = self.store.extraction_identity()
        self.assertEqual((found["documents"], found["documents_without_identity"], found["llm_assertions"],
                          found["llm_assertions_without_model"]), (2, 1, 1, 0))
        self.assertEqual(found["identities"], [{"extractor": "rules", "rules_sha256": "r" * 64, "code_tag": None,
                                                "recorded": "extraction", "links_sha256": "l" * 64, "documents": 1}])
        self.assertEqual(found["models"], [{"model": "some-model", "prompt_version": "relations_v1", "assertions": 1}])
        for table in ("document_extractions", "assertion_models"):
            with self.assertRaisesRegex(sqlite3.DatabaseError, "written once"):
                self.store.db.execute(f"DELETE FROM {table}")
            with self.assertRaisesRegex(sqlite3.DatabaseError, "written once"):
                self.store.db.execute(f"UPDATE {table} SET rowid = rowid")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.record_extraction("d1", Extraction("rules"), at("2026-11-28"))
        with self.assertRaises(ValueError):
            self.store.record_extraction("d2", Extraction("rules", recorded="later"), at("2026-11-28"))
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.record_model(claim, None, None)


class SnapshotTest(unittest.TestCase):
    def test_snapshot_equals_state_for_every_relationship(self):
        store, rng = Store(), random.Random(7)
        links = [store.relationship(f"S{i}", f"T{i % 5}", "supplies_to") for i in range(40)]
        claims: list[int] = []
        for n in range(60):
            published = at("2018-01-01") + timedelta(days=rng.randrange(2500), hours=rng.randrange(24))
            store.document(f"d{n}", published, published + timedelta(hours=rng.choice((0, 1, 30))), at("2026-11-27"), False)
            for ordinal in rng.sample(range(10), rng.randrange(6)):
                kind = rng.choice(("asserts", "asserts", "asserts", "terminates", "negates", "proposes", "corrects"))
                if kind == "corrects" and not claims:
                    kind = "asserts"
                claims.append(store.assert_(rng.choice(links[:35]), f"d{n}", kind, "quote", ordinal=ordinal,
                                            exposure=rng.choice((None, "named", "12% revenue")),
                                            supersedes=rng.choice(claims) if kind == "corrects" else None))
        seen = set()
        for cutoff in ("2017-12-31", "2019-06-30", "2021-03-01", "2023-01-01", "2026-01-01"):
            expected = [s for s in (store.state(i, at(cutoff)) for i in links) if s.status != "unknown" or s.claims]
            self.assertEqual(store.snapshot(at(cutoff)), expected)
            seen |= {s.status for s in expected}
        self.assertTrue({"active", "stale", "ended", "conflicted", "proposed"} <= seen, seen)

    def test_state_reads_assertions_through_the_relationship_index(self):
        query = "EXPLAIN QUERY PLAN " + _VISIBLE.format("AND a.relationship_id = ?")
        plan = " ".join(row[3] for row in Store().db.execute(query, ("2026-01-01T00:00:00+00:00", 1)))
        self.assertIn("assertions_relationship", plan)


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
