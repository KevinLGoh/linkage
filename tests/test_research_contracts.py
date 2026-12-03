"""The seams of the research code: point-in-time links, the panel's shape, the security map and the reserved periods."""

import unittest
from datetime import date, datetime, timezone
from unittest import mock

try:
    import numpy as np
except ImportError:      # the research code needs numpy; the rest of the suite does not
    np = None

from linkgraph.core.errors import LinkgraphError
from linkgraph.store.temporal import Provenance, Store

if np is not None:
    from linkgraph.research import spec
    from linkgraph.research.contracts import Link, Panel, SecurityInterval, TableSecurityMap, links_as_of


def at(year: int, month: int = 1, day: int = 1) -> datetime:
    return datetime(year, month, day, tzinfo=timezone.utc)


def store() -> Store:
    built = Store()
    for name, when in (("f2019", at(2019, 2)), ("f2020", at(2020, 2)), ("f2021", at(2021, 2))):
        built.document(name, when, when, at(2026), False)
    supply = built.relationship("name:tsmc", "business:acme", "supplies_to")
    built.assert_(supply, "f2019", "asserts", "TSMC makes our wafers", exposure="named", provenance=Provenance(source_status="current"))
    built.assert_(supply, "f2020", "asserts", "TSMC makes our wafers", exposure="major", provenance=Provenance(source_status="current"))
    ended = built.relationship("business:acme", "name:oldco", "supplies_to")
    built.assert_(ended, "f2019", "asserts", "OldCo is a customer", provenance=Provenance(source_status="current"))
    built.assert_(ended, "f2021", "terminates", "our agreement with OldCo ended", valid_to="2020-06-30")
    owned = built.relationship("business:acme", "name:acme-gmbh", "owns")
    built.assert_(owned, "f2019", "asserts", "Acme GmbH", provenance=Provenance(source_status="current"))
    return built


def panel(days=None, **changes):
    days = days or (date(2019, 1, 2), date(2019, 1, 3), date(2019, 1, 4))
    shape = (len(days), 2)
    fields = dict(dates=days, securities=("A", "B"), total_return=np.zeros(shape), open=np.ones(shape), close=np.ones(shape),
                  high=np.ones(shape), low=np.ones(shape), volume=np.ones(shape), market_cap=np.ones(shape),
                  industry=np.zeros(shape, dtype=int), industry_return=np.zeros((len(days), 1)), market_return=np.zeros(len(days)),
                  source="made up", survivorship_free=True, synthetic=True)
    return Panel(**{**fields, **changes})


@unittest.skipIf(np is None, "needs numpy")
class Links(unittest.TestCase):
    def test_a_cutoff_sees_only_what_was_available_by_then(self):
        built = store()
        self.assertEqual(links_as_of(built, at(2019, 1)), ())
        early = links_as_of(built, at(2019, 6))
        self.assertEqual([(link.source, link.target, link.status, link.exposure) for link in early],
                         [("name:tsmc", "business:acme", "active", "named"), ("business:acme", "name:oldco", "active", None)])
        later = links_as_of(built, at(2020, 6))
        self.assertEqual([(link.target, link.evidence_count, link.exposure) for link in later],
                         [("business:acme", 2, "major"), ("name:oldco", 1, None)])

    def test_an_ended_link_leaves_and_an_unconfirmed_one_goes_stale(self):
        late = links_as_of(store(), at(2022, 6))
        self.assertEqual([(link.source, link.status) for link in late], [("name:tsmc", "stale")])
        self.assertEqual(links_as_of(store(), at(2022, 6), statuses=("active",)), ())

    def test_other_types_come_only_when_asked(self):
        owned = links_as_of(store(), at(2019, 6), types=("owns",))
        self.assertEqual([(link.type, link.target) for link in owned], [("owns", "name:acme-gmbh")])
        self.assertIsInstance(owned[0], Link)

    def test_a_cutoff_without_a_time_zone_is_refused(self):
        with self.assertRaises(ValueError):
            links_as_of(store(), datetime(2019, 6, 1))


@unittest.skipIf(np is None, "needs numpy")
class Panels(unittest.TestCase):
    def test_a_well_formed_panel_finds_its_rows_and_columns(self):
        made = panel()
        self.assertEqual((made.column("B"), made.day(date(2019, 1, 3)), made.day(date(2019, 1, 6))), (1, 1, 2))
        with self.assertRaises(LinkgraphError):
            made.day(date(2019, 1, 1))
        with self.assertRaises(LinkgraphError):
            made.column("C")

    def test_a_malformed_panel_is_refused(self):
        for changes in ({"close": np.ones((3, 3))}, {"dates": (date(2019, 1, 3), date(2019, 1, 2), date(2019, 1, 4))},
                        {"securities": ("A", "A")}, {"market_return": np.zeros(2)}, {"industry_return": np.zeros((2, 1))},
                        {"industry": np.full((3, 2), 4)}):
            with self.assertRaises(LinkgraphError, msg=str(changes)):
                panel(**changes)


@unittest.skipIf(np is None, "needs numpy")
class Securities(unittest.TestCase):
    def test_a_node_has_a_security_only_inside_its_dates(self):
        mapped = TableSecurityMap([SecurityInterval("business:broadcom", "AVGO-1", date(2009, 8, 6), date(2016, 1, 31)),
                                   SecurityInterval("business:broadcom", "AVGO-2", date(2016, 2, 1), None)])
        self.assertEqual(mapped.security_of("business:broadcom", date(2015, 1, 1)), "AVGO-1")
        self.assertEqual(mapped.security_of("business:broadcom", date(2020, 1, 1)), "AVGO-2")
        self.assertIsNone(mapped.security_of("business:broadcom", date(2009, 1, 1)))
        self.assertIsNone(mapped.security_of("name:hon-hai", date(2020, 1, 1)))

    def test_two_securities_on_one_date_is_an_error(self):
        mapped = TableSecurityMap([SecurityInterval("n", "X", None, None), SecurityInterval("n", "Y", date(2020, 1, 1), None)])
        self.assertEqual(mapped.security_of("n", date(2019, 1, 1)), "X")
        with self.assertRaises(LinkgraphError):
            mapped.security_of("n", date(2020, 6, 1))


@unittest.skipIf(np is None, "needs numpy")
class ReservedPeriods(unittest.TestCase):
    TEST_DAYS = (date(2021, 6, 1), date(2021, 6, 2), date(2021, 6, 3))
    FINAL_DAYS = (date(2024, 6, 3), date(2024, 6, 4), date(2024, 6, 5))

    def test_the_specification_is_frozen(self):
        self.assertTrue(spec.FROZEN)
        self.assertEqual([spec.period_of(day) for day in (date(2009, 12, 31), date(2010, 1, 1), date(2021, 1, 1), date(2025, 12, 31))],
                         ["outside", "train", "phase_2_test", "phase_3_test"])

    @mock.patch.object(spec, "FROZEN", False)      # the draft state, before the sign-off of 3 December 2026
    def test_no_real_day_can_be_evaluated_before_the_freeze(self):
        real = panel(self.TEST_DAYS, synthetic=False)
        with self.assertRaisesRegex(LinkgraphError, "until RESEARCH.md is frozen"):
            spec.require_allowed(real, real.dates)
        for days in ((date(2009, 6, 1),), (date(2017, 6, 1),), (date(2026, 6, 1),)):
            with self.assertRaisesRegex(LinkgraphError, "until RESEARCH.md is frozen"):
                spec.require_days_allowed(days, synthetic=False)
        spec.require_allowed(panel(self.TEST_DAYS), self.TEST_DAYS)
        spec.require_days_allowed((date(2017, 6, 1),), synthetic=True)

    def test_after_the_freeze_the_final_period_still_needs_the_phase_3_run(self):
        final = panel(self.FINAL_DAYS, synthetic=False)
        with mock.patch.object(spec, "FROZEN", True):
            spec.require_allowed(panel(self.TEST_DAYS, synthetic=False), self.TEST_DAYS)
            with self.assertRaisesRegex(LinkgraphError, "Phase 3"):
                spec.require_allowed(final, self.FINAL_DAYS)
            spec.require_allowed(final, self.FINAL_DAYS, phase_3=True)


if __name__ == "__main__":
    unittest.main()
