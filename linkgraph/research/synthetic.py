"""A made-up market with a planted effect of known size, for testing the research code. Never a research result.

Daily returns are a market factor, an industry factor and noise. Then, one holding period at a time in date order, each
firm's daily returns over the period gain a drift: `effect` times the mean raw return of its customers over the
LOOKBACK_DAYS ending at the period's formation, spread evenly over the period's days. So a supplier's next-period return
loads on its customers' last-period return, and on nothing of its suppliers'. With `effect` zero, the graph predicts
nothing. Market and industry returns are the value-weighted means of the firms' returns."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import numpy as np

from ..core.errors import LinkgraphError
from ..store.temporal import Provenance, Store
from .calendar import holding_periods
from .contracts import Panel, SecurityInterval, TableSecurityMap
from .spec import LOOKBACK_DAYS

MARKET_VOLATILITY = 0.01        # daily
INDUSTRY_VOLATILITY = 0.008
NOISE_VOLATILITY = 0.02
OVERNIGHT_SHARE = 0.3           # of each day's log return earned before the open


@dataclass(frozen=True)
class SyntheticMarket:
    panel: Panel
    store: Store
    securities: TableSecurityMap
    nodes: tuple[str, ...]                  # graph node of each security, in panel order
    links: tuple[tuple[int, int], ...]      # (supplier, customer) columns of every supplies_to link


def synthetic_market(*, firms: int = 100, days: int = 760, links: int = 250, industries: int = 5, effect: float = 0.5,
                     seed: int = 0, start: date = date(2015, 1, 1)) -> SyntheticMarket:
    """A seeded synthetic market: the same arguments give the same arrays and the same graph.

    Every link is asserted in a document available a week before the first day and again every 365 days, so every
    formation sees all of them, active. Each node has one security over all dates. Trading days are the weekdays from `start`; there are no holidays.

    Raises:
        LinkgraphError: more links are asked for than distinct ordered pairs of firms exist, or fewer firms than
            industries.
    """
    if links > firms * (firms - 1) or industries > firms:
        raise LinkgraphError("synthetic: too many links or industries for the number of firms")
    rng = np.random.default_rng(seed)
    calendar, day = [], start
    while len(calendar) < days:
        if day.weekday() < 5:
            calendar.append(day)
        day += timedelta(days=1)

    pairs: set[tuple[int, int]] = set()
    while len(pairs) < links:
        supplier, customer = (int(x) for x in rng.integers(firms, size=2))
        if supplier != customer:
            pairs.add((supplier, customer))
    pairs_sorted = tuple(sorted(pairs))
    customers_of = [[c for s, c in pairs_sorted if s == firm] for firm in range(firms)]
    industry_of = rng.permutation(np.arange(firms) % industries)

    beta = rng.uniform(0.8, 1.2, firms)
    market_factor = rng.normal(0.0003, MARKET_VOLATILITY, days)
    industry_factor = rng.normal(0.0, INDUSTRY_VOLATILITY, (days, industries))
    returns = market_factor[:, None] * beta + industry_factor[:, industry_of] + rng.normal(0.0, NOISE_VOLATILITY, (days, firms))

    for period in holding_periods(calendar):
        first = period.formation - LOOKBACK_DAYS + 1
        if first < 0:
            continue
        past = np.prod(1 + returns[first:period.formation + 1], axis=0) - 1
        drift = np.array([past[c].mean() if c else 0.0 for c in customers_of])
        returns[period.entry:period.exit + 1] += effect * drift / period.days

    start_price = rng.uniform(10.0, 100.0, firms)
    shares = np.exp(rng.uniform(np.log(1e7), np.log(1e9), firms))
    close = start_price * np.cumprod(1 + returns, axis=0)
    previous = np.vstack([start_price, close[:-1]])
    open_ = previous * (1 + returns) ** OVERNIGHT_SHARE
    high = np.fmax(open_, close) * (1 + np.abs(rng.normal(0.0, 0.005, (days, firms))))
    low = np.fmin(open_, close) * (1 - np.abs(rng.normal(0.0, 0.005, (days, firms))))
    volume = np.round(shares * np.exp(rng.normal(np.log(0.005), 0.5, (days, firms))))
    market_cap = close * shares

    weights = previous * shares
    market_return = (weights * returns).sum(axis=1) / weights.sum(axis=1)
    industry_return = np.column_stack([(weights[:, industry_of == k] * returns[:, industry_of == k]).sum(axis=1)
                                       / weights[:, industry_of == k].sum(axis=1) for k in range(industries)])

    nodes = tuple(f"synthetic:firm-{i:03d}" for i in range(firms))
    securities = tuple(f"SYN{i:03d}" for i in range(firms))
    store = Store()
    published = datetime.combine(start - timedelta(days=7), datetime.min.time(), timezone.utc)
    year = 0
    while published.date() <= calendar[-1]:
        # A yearly confirmation, as an annual filer gives, keeps every link active rather than stale.
        document = f"synthetic-graph-{year}"
        store.document(document, published, published, published, False)
        for supplier, customer in pairs_sorted:
            relationship = store.relationship(nodes[supplier], nodes[customer], "supplies_to")
            store.assert_(relationship, document, "asserts", "synthetic link", provenance=Provenance(source_status="current"))
        published, year = published + timedelta(days=365), year + 1

    panel = Panel(tuple(calendar), securities, total_return=returns, open=open_, close=close, high=high, low=low,
                  volume=volume, market_cap=market_cap, industry=np.tile(industry_of, (days, 1)),
                  industry_return=industry_return, market_return=market_return,
                  source=f"synthetic market (seed {seed}, effect {effect}): made up, not market data",
                  survivorship_free=True, synthetic=True)
    mapping = TableSecurityMap(SecurityInterval(node, security, None, None) for node, security in zip(nodes, securities))
    return SyntheticMarket(panel, store, mapping, nodes, pairs_sorted)
