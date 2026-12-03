"""The choices of RESEARCH.md as values, and the guard on real returns.

RESEARCH.md was frozen on 3 December 2026 by its owner's sign-off. Before that `FROZEN` was False and no real returns
could be evaluated on any date. The redraft of 28 November tests 2010 to 2023 in Phase 2, so every real month before 2024 is now reserved, not only
the old test years: a result seen before the freeze would make the later test worthless. Building and testing the code on
made-up data needs no freeze. Postponing the project's gates does not change this rule."""

from __future__ import annotations

from datetime import date
from typing import Sequence

from ..core.errors import LinkgraphError
from .contracts import Panel

# Set True by the owner's sign-off of RESEARCH.md on 3 December 2026, with "not frozen" removed from its first line.
FROZEN = True

HORIZON_DAYS = 20               # primary horizon, trading days
SECONDARY_HORIZONS = (1, 5)
LOOKBACK_DAYS = 20
NEWEY_WEST_LAGS = 3
SIGNIFICANCE = 0.05
QUANTILES = 5                   # long-short quintiles in the pilot universe
MINIMUM_PRICE = 5.0
SIZE_PERCENTILE = 0.20          # at or above this percentile of market capitalisation at formation: the top 80%

# The primary test reads every month of PRIMARY_PERIOD once. A fitted model (B5 and above) trains on TRAIN and is judged on
# PHASE_2_TEST, both inside it.
PRIMARY_PERIOD = (date(2010, 1, 1), date(2023, 12, 31))
TRAIN = (date(2010, 1, 1), date(2020, 12, 31))
PHASE_2_TEST = (date(2021, 1, 1), date(2023, 12, 31))
PHASE_3_TEST = (date(2024, 1, 1), date(2025, 12, 31))

COMMISSION_BPS = 5.0            # each way, base case; the adverse case doubles the spread and this
BORROW_BPS_BASE = 50.0          # a year, on the short leg
BORROW_BPS_ADVERSE = 200.0
GO_NET_SHARPE = 0.5


def period_of(day: date) -> str:
    """train, phase_2_test or phase_3_test; outside all three, `outside`."""
    for name, (start, end) in (("train", TRAIN), ("phase_2_test", PHASE_2_TEST), ("phase_3_test", PHASE_3_TEST)):
        if start <= day <= end:
            return name
    return "outside"


def require_allowed(panel: Panel, days: tuple[date, ...], *, phase_3: bool = False) -> None:
    """Refuse an evaluation of a real panel that would look at real returns too early. See `require_days_allowed`.

    Raises:
        LinkgraphError: the panel is real and a day is still reserved.
    """
    require_days_allowed(days, synthetic=panel.synthetic, phase_3=phase_3)


def require_days_allowed(days: Sequence[date], *, synthetic: bool, phase_3: bool = False) -> None:
    """Refuse to read real returns on `days` too early.

    Before the freeze no real day may be read at all. After it, the Phase 3 period may be read only when the caller says
    this is the Phase 3 run. Made-up data is never refused.

    Raises:
        LinkgraphError: a day is still reserved.
    """
    if synthetic or not days:
        return
    if not FROZEN:
        raise LinkgraphError(f"the evaluation reads real returns from {min(days)} to {max(days)}, which stay unseen until "
                             "RESEARCH.md is frozen")
    if any(period_of(day) == "phase_3_test" for day in days) and not phase_3:
        raise LinkgraphError("the evaluation covers the Phase 3 test period, which is reserved for the Phase 3 run")
