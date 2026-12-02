"""The target, the neighbour signal, the controls and the universe at one formation (PLAN.md, Research method;
RESEARCH.md). Every array is one value per security, in the order of `panel.securities`; NaN means no value, never zero.

Nothing at a formation reads a market value dated after the formation day, except the target, which reads only its
holding period. Links come only through `links_as_of` at the formation day's close, and nodes become securities only
through the SecurityMap on the formation date. No function here calls `spec.require_allowed`; whatever evaluates these
values on a real panel must."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Sequence

import numpy as np

from ..core.errors import LinkgraphError
from ..store.temporal import Store
from .calendar import HoldingPeriod, formation_cutoff, month_ends
from .contracts import INDUSTRY_UNKNOWN, LINK_STATUSES, Link, Panel, SecurityMap, links_as_of
from .spec import LOOKBACK_DAYS, MINIMUM_PRICE, SIZE_PERCENTILE

ADJUSTMENTS = ("market", "industry", "none")
VOLATILITY_DAYS = 60
AMIHUD_DAYS = 60
AMIHUD_MINIMUM_SHARE = 0.5      # of the window's days with a return and positive dollar volume
MOMENTUM_MONTHS = 12


def window_return(returns: np.ndarray, first: int, last: int) -> np.ndarray:
    """The compounded return over rows `first` to `last`, inclusive, along the first axis. NaN where any row in the
    window is NaN or the window starts before the first row: a gap is never read as a zero return."""
    if first < 0 or last < first:
        return np.full(returns.shape[1:], np.nan)
    return np.prod(1 + returns[first:last + 1], axis=0) - 1


def lookback_returns(panel: Panel, formation: int, *, lookback: int = LOOKBACK_DAYS, adjust: str = "market") -> np.ndarray:
    """Each security's return over the `lookback` trading days ending at the formation close, net of the market's
    (`market`), of its own industry's at formation (`industry`), or raw (`none`).

    Raises:
        LinkgraphError: `adjust` is not one of ADJUSTMENTS.
    """
    first = formation - lookback + 1
    own = window_return(panel.total_return, first, formation)
    if adjust == "none":
        return own
    if adjust == "market":
        return own - window_return(panel.market_return, first, formation)
    if adjust == "industry":
        code = panel.industry[formation]
        known = code != INDUSTRY_UNKNOWN
        industry = window_return(panel.industry_return, first, formation)
        return np.where(known, own - industry[np.where(known, code, 0)], np.nan)
    raise LinkgraphError(f"features: adjust must be one of {ADJUSTMENTS}, not {adjust!r}")


@dataclass(frozen=True)
class NeighbourSignal:
    """S(i, t) for each security, from its customers and from its suppliers, with the number of neighbours used."""
    customers: np.ndarray           # mean over the firm's customers; NaN where none is usable
    suppliers: np.ndarray
    customer_count: np.ndarray      # int
    supplier_count: np.ndarray


LinkWeight = Callable[[Link], "float | None"]


def neighbour_signal(panel: Panel, store: Store, securities: SecurityMap, formation: int, *,
                     lookback: int = LOOKBACK_DAYS, adjust: str = "market", weight: LinkWeight | None = None,
                     statuses: Sequence[str] = LINK_STATUSES, semantic: str | None = None) -> NeighbourSignal:
    """S(i, t): the weighted mean of linked firms' lookback returns (`lookback_returns`), separately over a firm's
    customers and its suppliers. A `supplies_to` link makes its source a supplier of its target.

    Equal weights unless `weight` gives one per link; a link it weighs None is left out. A neighbour is left out when
    it has no security on the formation date, is not in the panel, is the firm's own security, or lacks a return on any
    day of the window. A neighbour reached by several links counts once, with the largest of their weights. A firm with
    no usable neighbour has NaN.

    Raises:
        LinkgraphError: a weight is negative or not finite.
    """
    day = panel.dates[formation]
    links = links_as_of(store, formation_cutoff(day), types=("supplies_to",), statuses=statuses, semantic=semantic)
    returns = lookback_returns(panel, formation, lookback=lookback, adjust=adjust)
    column = {security: j for j, security in enumerate(panel.securities)}
    customers: dict[int, dict[int, float]] = {}
    suppliers: dict[int, dict[int, float]] = {}
    for link in links:
        value = 1.0 if weight is None else weight(link)
        if value is None:
            continue
        if not math.isfinite(value) or value < 0:
            raise LinkgraphError(f"features: link {link.relationship_id} has weight {value}")
        supplier = column.get(securities.security_of(link.source, day))
        customer = column.get(securities.security_of(link.target, day))
        if supplier is None or customer is None or supplier == customer:
            continue
        for firm, neighbour, into in ((supplier, customer, customers), (customer, supplier, suppliers)):
            known = into.setdefault(firm, {})
            known[neighbour] = max(known.get(neighbour, 0.0), value)

    def mean(neighbours: dict[int, dict[int, float]]) -> tuple[np.ndarray, np.ndarray]:
        signal, count = np.full(len(panel.securities), np.nan), np.zeros(len(panel.securities), dtype=int)
        for firm, weights in neighbours.items():
            used = [(w, returns[n]) for n, w in weights.items() if w > 0 and not np.isnan(returns[n])]
            total = sum(w for w, _ in used)
            if total > 0:
                signal[firm] = sum(w * r for w, r in used) / total
                count[firm] = len(used)
        return signal, count

    (customer_signal, customer_count), (supplier_signal, supplier_count) = mean(customers), mean(suppliers)
    return NeighbourSignal(customer_signal, supplier_signal, customer_count, supplier_count)


def stock_return(panel: Panel, period: HoldingPeriod) -> np.ndarray:
    """Each security's raw return from the entry day's open to the exit day's close, the stock leg of `target`.

    The entry day contributes close over open, which neither credits a distribution going ex that day nor breaks on a
    split, and later days their total returns. The entry day's `total_return` is not read. A missing return is skipped,
    since the next row's return spans the gap; after a security's last row its proceeds earn nothing.

    A security bought at the open with no close that day, halted or delisted during it, is held at its entry price
    for that day: the missing close is skipped like any missing return. So whether a security has a return depends
    only on its entry open. Two consequences: when it trades again, that row's return runs from its last close and so
    credits the move from that close to the entry open, which the position did not earn; and a security whose last
    row is the entry day loses its delisting return. NaN where the security has no entry open."""
    entry, exit = period.entry, period.exit
    opened, closed = panel.open[entry], panel.close[entry]
    entry_day = np.where(np.isnan(closed) & ~np.isnan(opened), 0.0, closed / opened - 1)
    later = panel.total_return[entry + 1:exit + 1]
    return (1 + entry_day) * np.prod(np.where(np.isnan(later), 1.0, 1 + later), axis=0) - 1


def target(panel: Panel, period: HoldingPeriod) -> np.ndarray:
    """The holding-period return net of the value-weighted return of the industry in force at formation.

    The stock's return is `stock_return`: bought at the entry day's open and sold at the exit day's close. NaN where
    the security has no entry open, its industry is unknown, or the industry return is missing.

    The industry's return is close to close over the entry through exit days, as daily industry data allows, so it
    includes the overnight move into the entry open that the stock's return leaves out."""
    entry, exit = period.entry, period.exit
    stock = stock_return(panel, period)
    code = panel.industry[period.formation]
    known = code != INDUSTRY_UNKNOWN
    industry = window_return(panel.industry_return, entry, exit)
    return np.where(known, stock - industry[np.where(known, code, 0)], np.nan)


@dataclass(frozen=True)
class Controls:
    """RESEARCH.md's controls at one formation, from data up to its close."""
    reversal: np.ndarray            # return over the formation month
    momentum: np.ndarray            # return over the eleven months before it: 12-1 momentum
    volatility: np.ndarray          # standard deviation of daily returns over VOLATILITY_DAYS, not annualised
    log_market_cap: np.ndarray
    amihud: np.ndarray              # mean |daily return| per million dollars traded, over AMIHUD_DAYS
    industry: np.ndarray            # int code in force at formation; INDUSTRY_UNKNOWN where not known


def controls(panel: Panel, formation: int) -> Controls:
    """The controls at a formation. Months are the panel's calendar months, so the formation must be a month end.

    Reversal, momentum and volatility need a return on every day they cover. Amihud illiquidity averages the days with
    a return and positive dollar volume, and needs AMIHUD_MINIMUM_SHARE of the window to have one.

    Raises:
        LinkgraphError: `formation` is not the last trading day of a month in the panel.
    """
    ends = month_ends(panel.dates)
    if formation not in ends:
        raise LinkgraphError(f"features: row {formation} ({panel.dates[formation]}) is not a month end of the panel")
    k = ends.index(formation)
    returns, columns = panel.total_return, len(panel.securities)
    missing = np.full(columns, np.nan)
    reversal = window_return(returns, ends[k - 1] + 1, formation) if k >= 1 else missing
    momentum = window_return(returns, ends[k - MOMENTUM_MONTHS] + 1, ends[k - 1]) if k >= MOMENTUM_MONTHS else missing

    first = formation - VOLATILITY_DAYS + 1
    volatility = np.std(returns[first:formation + 1], axis=0, ddof=1) if first >= 0 else missing

    cap = panel.market_cap[formation]
    with np.errstate(invalid="ignore", divide="ignore"):
        log_market_cap = np.where(cap > 0, np.log(np.where(cap > 0, cap, 1.0)), np.nan)

    first = formation - AMIHUD_DAYS + 1
    if first >= 0:
        window = slice(first, formation + 1)
        dollars = panel.close[window] * panel.volume[window]
        usable = ~np.isnan(returns[window]) & (dollars > 0)
        with np.errstate(invalid="ignore", divide="ignore"):
            ratio = np.where(usable, np.abs(returns[window]) / np.where(usable, dollars, 1.0) * 1e6, 0.0)
            days = usable.sum(axis=0)
            amihud = np.where(days >= AMIHUD_MINIMUM_SHARE * AMIHUD_DAYS, ratio.sum(axis=0) / np.maximum(days, 1), np.nan)
    else:
        amihud = missing
    return Controls(reversal, momentum, volatility, log_market_cap, amihud, panel.industry[formation].copy())


def universe(panel: Panel, formation: int) -> np.ndarray:
    """Securities eligible at a formation: a close of at least MINIMUM_PRICE and a market capitalisation at or above the
    SIZE_PERCENTILE of every security in the panel with one that day.

    A stated departure from RESEARCH.md, which takes the percentile from NYSE stocks only: the panel has no exchange,
    so its own securities set the cut. Including smaller Amex and Nasdaq firms lowers the cut and admits more small
    stocks than the specification would."""
    close, cap = panel.close[formation], panel.market_cap[formation]
    sized = ~np.isnan(cap) & (cap > 0)
    if not sized.any():
        return np.zeros(len(panel.securities), dtype=bool)
    cut = np.quantile(cap[sized], SIZE_PERCENTILE)
    with np.errstate(invalid="ignore"):
        return sized & (close >= MINIMUM_PRICE) & (cap >= cut)
