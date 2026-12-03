"""The days a holding period reads, the guard on them, the training periods and the execution delay."""

import unittest
from unittest import mock
from dataclasses import replace
from datetime import date

try:
    import numpy as np
except ImportError:      # the research code needs numpy; the rest of the suite does not
    np = None

from linkgraph.core.errors import LinkgraphError

if np is not None:
    from linkgraph.research import spec
    from linkgraph.research.calendar import HoldingPeriod, holding_periods
    from linkgraph.research.periods import (days_read, delayed, in_training, require_periods_allowed,
                                            require_training)
    from linkgraph.research.synthetic import synthetic_market


@unittest.skipIf(np is None, "needs numpy")
class Periods(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Weekdays from 1 January 2020 to 29 January 2021; the last formation is 31 December 2020.
        cls.panel = synthetic_market(firms=10, links=10, days=283, seed=1, start=date(2020, 1, 1)).panel
        cls.periods = holding_periods(cls.panel.dates)
        cls.december = cls.periods[-1]

    def test_days_read_run_from_each_formation_through_its_exit_once(self):
        first, second = HoldingPeriod(2, 3, 6), HoldingPeriod(5, 6, 8)
        self.assertEqual(days_read(self.panel, (second, first)), self.panel.dates[2:9])
        self.assertEqual(days_read(self.panel, (self.december,))[-1].year, 2021)

    @mock.patch.object(spec, "FROZEN", False)      # the draft state, before the sign-off of 3 December 2026
    def test_the_guard_sees_the_exit_days(self):
        real = replace(self.panel, synthetic=False)
        with self.assertRaisesRegex(LinkgraphError, "to 2021-01-"):
            require_periods_allowed(real, (self.december,))
        with self.assertRaisesRegex(LinkgraphError, "to 2020-12-"):
            require_periods_allowed(real, self.periods[:-1])
        require_periods_allowed(self.panel, self.periods)

    def test_the_december_period_is_not_training(self):
        self.assertEqual(self.panel.dates[self.december.formation], date(2020, 12, 31))
        self.assertFalse(in_training(self.panel, self.december))
        self.assertTrue(all(in_training(self.panel, p) for p in self.periods[:-1]))
        require_training(self.panel, self.periods[:-1])
        with self.assertRaisesRegex(LinkgraphError, "2020-12-31"):
            require_training(self.panel, self.periods)

    def test_a_delay_shifts_entry_and_exit_and_drops_what_runs_off_the_end(self):
        days = len(self.panel.dates)
        self.assertEqual(self.december.exit, days - 2)
        later = delayed(self.periods, 1, days)
        self.assertEqual(later[0], HoldingPeriod(self.periods[0].formation, self.periods[0].entry + 1,
                                                 self.periods[0].exit + 1))
        self.assertEqual(len(later), len(self.periods))
        self.assertEqual(delayed(self.periods, 2, days),
                         tuple(HoldingPeriod(p.formation, p.entry + 2, p.exit + 2) for p in self.periods[:-1]))
        for earlier, after in zip(later, later[1:]):
            self.assertLess(earlier.exit, after.entry)
        self.assertEqual(delayed(self.periods, 0, len(self.panel.dates)), self.periods)
        with self.assertRaises(LinkgraphError):
            delayed(self.periods, -1, len(self.panel.dates))


if __name__ == "__main__":
    unittest.main()
