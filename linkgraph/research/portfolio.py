"""The long-short portfolio and its costs (RESEARCH.md, Portfolio and costs).

Each holding period, the top quintile of the signal within the universe is bought and the bottom quintile sold short,
$1 a leg, value-weighted within each leg by market capitalisation at the formation close. Each leg is bought at the
entry open and sold at the exit close, the convention of `features.target`. Positions are flat between one period's
exit and the next one's entry, so every period pays a full round trip: half the spread plus the commission on the
dollars traded at entry, and again on the dollars held at exit. The short leg pays borrow on its $1 for the period's
trading days over 252 a year. The adverse case doubles the spread and the commission and raises the borrow rate.

Choices where RESEARCH.md is silent:
- A quintile is the floor of a fifth of the firms with a signal, at least one. Ties share their mean rank, so a tie
  group sits wholly in or out of a leg. With fewer than two firms, or a leg left empty, the period holds nothing.
- The legs are cut and weighted on what is known at the formation close: the signal, the universe and the market
  capitalisation. A security that does not open on the entry day cannot be bought there, so it is left out and its
  leg reweighted over the securities that were bought, as the paper-trading ledger does; a leg none of whose
  securities opens is empty and the other is held alone. Nothing after the entry open changes what is held.
- A held security with no entry-day close, halted or delisted during the day, keeps its position. Its return is
  `features.stock_return`'s: the entry day earns nothing and later returns compound as usual.
- Without quoted spreads, a security's spread at a trade is the mean of the Corwin-Schultz two-day estimates over
  the LOOKBACK_DAYS ending at that day's close, or a caller's array of spreads by day. A security without one takes the
  median of that day's estimates; a NaN spread is never a zero cost.
- The net Sharpe ratio is the mean over the standard deviation (ddof=1) of the net period returns, times sqrt(12). A
  period with no position earns zero and counts.
- Turnover is reported, not charged: half the sum of absolute weight changes in a leg, against the previous period's
  drifted weights (from nothing in the first), averaged over the two legs."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np

from ..core.errors import LinkgraphError
from .calendar import HoldingPeriod
from .contracts import Panel
from .features import stock_return
from .periods import require_periods_allowed
from .sources import corwin_schultz
from .spec import BORROW_BPS_ADVERSE, BORROW_BPS_BASE, COMMISSION_BPS, LOOKBACK_DAYS, QUANTILES
from .stats import ranks

TRADING_DAYS_PER_YEAR = 252
PERIODS_PER_YEAR = 12


@dataclass(frozen=True)
class Costs:
    name: str
    spread_multiple: float          # of half the spread, at entry and at exit
    commission_bps: float           # each way
    borrow_bps: float               # a year, on the short leg


BASE = Costs("base", 1.0, COMMISSION_BPS, BORROW_BPS_BASE)
ADVERSE = Costs("adverse", 2.0, 2 * COMMISSION_BPS, BORROW_BPS_ADVERSE)


def holding_return(panel: Panel, period: HoldingPeriod, *, phase_3: bool = False) -> np.ndarray:
    """Each security's raw return from the entry open to the exit close: `features.stock_return`, the target without
    its industry leg.

    Raises:
        LinkgraphError: the reserved-period guard refuses the period.
    """
    require_periods_allowed(panel, (period,), phase_3=phase_3)
    return stock_return(panel, period)


def spread_estimate(panel: Panel, day: int, *, window: int = LOOKBACK_DAYS) -> np.ndarray:
    """The mean Corwin-Schultz spread over the two-day estimates whose second day falls in the `window` days ending at
    `day`'s close. NaN where a security has none."""
    first = max(day - window, 0)
    rows = slice(first, day + 1)
    estimates = corwin_schultz(panel.high[rows], panel.low[rows], panel.close[rows])
    found = np.isfinite(estimates)
    with np.errstate(invalid="ignore"):
        return np.where(found.any(axis=0), np.nansum(estimates, axis=0) / np.maximum(found.sum(axis=0), 1), np.nan)


def filled(spreads: np.ndarray, needed: np.ndarray) -> np.ndarray:
    """Spreads with a missing value replaced by the median of the others that day.

    Raises:
        LinkgraphError: a needed spread is missing and the day has no estimate at all.
    """
    known = np.isfinite(spreads)
    if (needed & ~known).any():
        if not known.any():
            raise LinkgraphError("portfolio: a position needs a spread and the day has no spread estimate")
        return np.where(known, spreads, float(np.median(spreads[known])))
    return spreads


def leg_weights(signal: np.ndarray, market_cap: np.ndarray, tradable: np.ndarray,
                quantiles: int = QUANTILES) -> tuple[np.ndarray, np.ndarray]:
    """Value weights of the long (top quantile) and short (bottom quantile) legs, each summing to 1, or both all zero
    where no position is taken."""
    size = len(signal)
    usable = tradable & np.isfinite(signal) & np.isfinite(market_cap) & (market_cap > 0)
    n = int(usable.sum())
    nothing = (np.zeros(size), np.zeros(size))
    if n < 2:
        return nothing
    leg = max(n // quantiles, 1)
    rank = np.full(size, np.nan)
    rank[usable] = ranks(signal[usable])
    with np.errstate(invalid="ignore"):
        long, short = usable & (rank > n - leg), usable & (rank <= leg)
    if not long.any() or not short.any():
        return nothing
    return (np.where(long, market_cap, 0.0) / market_cap[long].sum(),
            np.where(short, market_cap, 0.0) / market_cap[short].sum())


def held_weights(panel: Panel, period: HoldingPeriod, signal: np.ndarray,
                 eligible: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The long and short weights held over a period: the legs cut at the formation close, each then reweighted over
    the securities that open on the entry day."""
    opened = np.isfinite(panel.open[period.entry])
    held = []
    for leg in leg_weights(signal, panel.market_cap[period.formation], eligible):
        bought = np.where(opened, leg, 0.0)
        held.append(bought / bought.sum() if bought.sum() > 0 else bought)
    return held[0], held[1]


@dataclass(frozen=True)
class Performance:
    """The return series of the long-short portfolio under one cost case, one value per holding period."""
    costs: str
    gross: np.ndarray
    net: np.ndarray
    turnover: np.ndarray
    traded: np.ndarray              # bool: a position was held

    @property
    def net_sharpe(self) -> float:
        """Annualised; NaN with fewer than two periods or no variation."""
        if len(self.net) < 2:
            return math.nan
        deviation = float(np.std(self.net, ddof=1))
        return float(np.mean(self.net)) / deviation * math.sqrt(PERIODS_PER_YEAR) if deviation > 0 else math.nan

    @property
    def mean_net(self) -> float:
        return float(np.mean(self.net)) if len(self.net) else math.nan

    @property
    def mean_turnover(self) -> float:
        return float(np.mean(self.turnover)) if len(self.turnover) else math.nan


def performance(long: np.ndarray, short: np.ndarray, returns: np.ndarray, entry_spread: np.ndarray,
                exit_spread: np.ndarray, days: Sequence[int], costs: Costs) -> Performance:
    """Gross and net returns from leg weights. Arrays are [periods, securities]: the weights, the holding returns, and
    the spreads at each period's entry and exit; `days` is each period's number of trading days.

    Raises:
        LinkgraphError: a held security has no return or no spread.
    """
    held = (long > 0) | (short > 0)
    if (held & ~np.isfinite(returns)).any() or (held & ~(np.isfinite(entry_spread) & np.isfinite(exit_spread))).any():
        raise LinkgraphError("portfolio: a held security lacks a holding return or a spread")
    r = np.where(held, returns, 0.0)
    commission = costs.commission_bps / 1e4
    entry_cost = costs.spread_multiple * np.where(held, entry_spread, 0.0) / 2 + commission
    exit_cost = costs.spread_multiple * np.where(held, exit_spread, 0.0) / 2 + commission
    gross = (long * r).sum(axis=1) - (short * r).sum(axis=1)
    traded = held.any(axis=1)
    charged = ((long + short) * entry_cost).sum(axis=1) + ((long + short) * (1 + r) * exit_cost).sum(axis=1)
    borrow = np.where(traded, costs.borrow_bps / 1e4 * np.asarray(days, dtype=float) / TRADING_DAYS_PER_YEAR, 0.0)
    turnover = np.zeros(len(long))
    before = [np.zeros(long.shape[1]), np.zeros(long.shape[1])]
    for k in range(len(long)):
        legs = (long[k], short[k])
        turnover[k] = sum(np.abs(now - then).sum() / 2 for now, then in zip(legs, before)) / 2
        before = []
        for weights in legs:
            value = weights * (1 + r[k])
            before.append(value / value.sum() if value.sum() > 0 else np.zeros_like(value))
    return Performance(costs.name, gross, gross - charged - borrow, turnover, traded)


def backtest(panel: Panel, periods: Sequence[HoldingPeriod], signals: Sequence[np.ndarray],
             universes: Sequence[np.ndarray], *, spreads: np.ndarray | None = None,
             phase_3: bool = False) -> tuple[Performance, Performance]:
    """The portfolio on one signal per period within its universe, under base and adverse costs. `spreads`, if given,
    is [days, securities] of each security's spread as a fraction of price.

    Raises:
        LinkgraphError: the reserved-period guard refuses a period, or `spreads` has the wrong shape.
    """
    require_periods_allowed(panel, periods, phase_3=phase_3)
    if spreads is not None and spreads.shape != panel.close.shape:
        raise LinkgraphError(f"portfolio: spreads have shape {spreads.shape}, not {panel.close.shape}")
    size = len(panel.securities)
    long, short, returns = (np.zeros((len(periods), size)) for _ in range(3))
    entry_spread, exit_spread = (np.full((len(periods), size), np.nan) for _ in range(2))
    for k, (period, signal, eligible) in enumerate(zip(periods, signals, universes, strict=True)):
        long[k], short[k] = held_weights(panel, period, signal, eligible)
        returns[k] = holding_return(panel, period, phase_3=phase_3)
        held = (long[k] > 0) | (short[k] > 0)
        # The entry spread is the one known at formation; the exit spread is the one at the exit close.
        for into, day in ((entry_spread, period.formation), (exit_spread, period.exit)):
            estimate = spread_estimate(panel, day) if spreads is None else spreads[day].astype(float)
            into[k] = filled(estimate, held)
    days = [period.days for period in periods]
    return (performance(long, short, returns, entry_spread, exit_spread, days, BASE),
            performance(long, short, returns, entry_spread, exit_spread, days, ADVERSE))
