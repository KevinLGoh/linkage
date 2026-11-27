"""Formation dates and holding periods (RESEARCH.md, Formation): monthly at the close of the last trading day, entry at the
next open, and no overlap between holding periods. Days are rows of a panel's `dates`."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Sequence

from ..store.temporal import EASTERN
from .spec import HORIZON_DAYS

MARKET_CLOSE = time(16, 0)


@dataclass(frozen=True)
class HoldingPeriod:
    """Rows of one holding period: formed at the close of `formation`, bought at the open of `entry`, sold at the close
    of `exit`. It holds `exit - entry + 1` trading days."""
    formation: int
    entry: int
    exit: int

    @property
    def days(self) -> int:
        return self.exit - self.entry + 1


def month_ends(dates: Sequence[date]) -> tuple[int, ...]:
    """Rows of the last trading day of each month in `dates`.

    The final month is left out: the dates cannot show whether a later trading day of that month is missing."""
    return tuple(i for i in range(len(dates) - 1) if (dates[i].year, dates[i].month) != (dates[i + 1].year, dates[i + 1].month))


def holding_periods(dates: Sequence[date], horizon: int = HORIZON_DAYS) -> tuple[HoldingPeriod, ...]:
    """One holding period per formation date, each `horizon` trading days long unless cut short.

    A period ends at the close of the next formation day where that comes first, as after a 19-day February, so periods
    never overlap; such a period is shorter than `horizon`. A formation whose period would run past the last date is
    left out."""
    formations = month_ends(dates)
    periods = []
    for k, formation in enumerate(formations):
        exit = formation + horizon
        if k + 1 < len(formations):
            exit = min(exit, formations[k + 1])
        if exit < len(dates):
            periods.append(HoldingPeriod(formation, formation + 1, exit))
    return tuple(periods)


def formation_cutoff(day: date) -> datetime:
    """The graph cutoff for a formation on `day`: 4 p.m. New York time, the regular close.

    On an early-close day this is later than the close. A document available in between is still known before the
    entry at the next open, so nothing unknowable at entry is used."""
    return datetime.combine(day, MARKET_CLOSE, EASTERN)
