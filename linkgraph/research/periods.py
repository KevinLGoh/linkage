"""The trading days a holding period reads, the reserved-period guard applied to them, and which periods a model may be
fitted on.

A formation reads prices up to its exit: a December 2020 formation reads January 2021. So the guard is given every day
from each formation through its exit, never the formation days alone."""

from __future__ import annotations

from datetime import date
from typing import Sequence

from ..core.errors import LinkgraphError
from . import spec
from .calendar import HoldingPeriod
from .contracts import Panel


def days_read(panel: Panel, periods: Sequence[HoldingPeriod]) -> tuple[date, ...]:
    """Every trading day from each period's formation through its exit, ascending, each once."""
    rows = sorted({row for period in periods for row in range(period.formation, period.exit + 1)})
    return tuple(panel.dates[row] for row in rows)


def require_periods_allowed(panel: Panel, periods: Sequence[HoldingPeriod], *, phase_3: bool = False) -> None:
    """`spec.require_allowed` on every day the periods read.

    Raises:
        LinkgraphError: a day falls in a period that is still reserved.
    """
    spec.require_allowed(panel, days_read(panel, periods), phase_3=phase_3)


def in_training(panel: Panel, period: HoldingPeriod) -> bool:
    """Whether the period, from formation through exit, lies wholly inside `spec.TRAIN`. A period formed in training
    whose exit falls after it is not: its label overlaps the test period, so it is purged."""
    start, end = spec.TRAIN
    return start <= panel.dates[period.formation] and panel.dates[period.exit] <= end


def require_training(panel: Panel, periods: Sequence[HoldingPeriod]) -> None:
    """Refuse to fit on any period outside `spec.TRAIN`, synthetic panels included.

    Raises:
        LinkgraphError: a period reads a day outside the training period.
    """
    outside = [panel.dates[period.formation].isoformat() for period in periods if not in_training(panel, period)]
    if outside:
        raise LinkgraphError(f"a model is fitted on spec.TRAIN periods only; the periods formed on "
                             f"{', '.join(outside)} read days outside it")


def delayed(periods: Sequence[HoldingPeriod], delay: int, days: int) -> tuple[HoldingPeriod, ...]:
    """Each period with its entry and exit moved `delay` trading days later, the formation unchanged. Periods keep their
    length and still never overlap. A period whose exit would pass the last of `days` rows is left out.

    Raises:
        LinkgraphError: `delay` is negative.
    """
    if delay < 0:
        raise LinkgraphError(f"an execution delay cannot be negative: {delay}")
    return tuple(HoldingPeriod(p.formation, p.entry + delay, p.exit + delay) for p in periods if p.exit + delay < days)
