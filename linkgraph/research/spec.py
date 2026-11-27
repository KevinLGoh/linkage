"""The choices of RESEARCH.md as values, and the guard on its reserved test periods.

RESEARCH.md is a draft. Until its owner signs it off, `FROZEN` stays False and no real panel may be evaluated on the
Phase 2 or Phase 3 test period: a result seen before the freeze would make the later test worthless. Building and testing
the code on made-up data needs no freeze. Postponing the project's gates does not change this rule."""

from __future__ import annotations

from datetime import date

from ..core.errors import LinkgraphError
from .contracts import Panel

# Set True only by the owner's sign-off of RESEARCH.md, in the same change that removes "not frozen" from its first line.
FROZEN = False

HORIZON_DAYS = 20               # primary horizon, trading days
SECONDARY_HORIZONS = (1, 5)
LOOKBACK_DAYS = 20
NEWEY_WEST_LAGS = 3
SIGNIFICANCE = 0.05
QUANTILES = 5                   # long-short quintiles in the pilot universe
MINIMUM_PRICE = 5.0
SIZE_PERCENTILE = 0.20          # at or above this percentile of market capitalisation at formation: the top 80%

TRAIN = (date(2014, 1, 1), date(2020, 12, 31))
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
    """Refuse an evaluation that would look at a reserved test period too early.

    A real panel may be evaluated on the Phase 2 test period only once the specification is frozen, and on the Phase 3
    period only then and only when the caller says this is the Phase 3 run. A synthetic panel is never refused.

    Raises:
        LinkgraphError: a day falls in a period that is still reserved.
    """
    if panel.synthetic:
        return
    reserved = {period_of(day) for day in days} & {"phase_2_test", "phase_3_test"}
    if reserved and not FROZEN:
        raise LinkgraphError(f"the evaluation covers {sorted(reserved)}, which stay unseen until RESEARCH.md is frozen")
    if "phase_3_test" in reserved and not phase_3:
        raise LinkgraphError("the evaluation covers the Phase 3 test period, which is reserved for the Phase 3 run")
