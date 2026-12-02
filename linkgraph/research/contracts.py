"""The seams of the signal research code: point-in-time links, the market data panel, and the node-to-security map.

Every feature, baseline and backtest reads the graph through `links_as_of`, market data through a `Panel`, and identity
through a `SecurityMap`. So the point-in-time rule is enforced in one place, and a price source can be replaced without
touching the research code."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterable, Protocol, Sequence

import numpy as np

from ..core.errors import LinkgraphError
from ..store.temporal import Store, chosen_run

LINK_STATUSES = ("active", "stale")     # RESEARCH.md, Links used: active or stale, not ended
INDUSTRY_UNKNOWN = -1


@dataclass(frozen=True)
class Link:
    """One relationship as it was knowable at a cutoff. Direction is the store's: `supplies_to` runs supplier to customer."""
    relationship_id: int
    source: str                     # graph node id
    target: str
    type: str
    status: str
    last_confirmed_at: str | None
    evidence_count: int
    exposure: str | None            # the latest exposure a visible, present-state claim disclosed, as the filing wrote it


def links_as_of(store: Store, cutoff: datetime, *, types: Sequence[str] = ("supplies_to",),
                statuses: Sequence[str] = LINK_STATUSES, semantic: str | None = None) -> tuple[Link, ...]:
    """The links of `types` whose status at `cutoff` is one of `statuses`, from documents available by then and no later.

    This is the only way research code reads the graph, and links the stored semantic check denies are always left out.
    `semantic` names the run, as MODEL or MODEL@PROMPT, and is needed only if the graph stores several. `cutoff` must
    carry a time zone; the store refuses one that does not.

    Raises:
        LinkgraphError: the graph holds links the check covers, but no stored run, or more than one, matches."""
    wanted = set(types)
    ends = {row["id"]: (row["source"], row["target"], row["type"])
            for row in store.db.execute("SELECT id, source, target, type FROM relationships")}
    links = []
    for state in store.snapshot(cutoff, chosen_run(store.db, semantic)):
        source, target, kind = ends[state.relationship_id]
        if kind in wanted and state.status in statuses:
            links.append(Link(state.relationship_id, source, target, kind, state.status, state.last_confirmed_at,
                              state.evidence_count, state.exposures[-1][1] if state.exposures else None))
    return tuple(sorted(links, key=lambda link: link.relationship_id))


@dataclass(frozen=True)
class Panel:
    """Daily market data, one row per trading day and one column per security. Arrays are [days, securities] unless noted.

    A value is NaN where the security did not trade that day. `total_return` is the simple return from the previous
    close to this close with distributions, and a delisting return, where the source has one, sits in the security's
    last row. Prices are as traded, unadjusted, since the price filter and the cost model need them."""
    dates: tuple[date, ...]             # ascending trading days
    securities: tuple[str, ...]         # security ids, as a SecurityMap gives them
    total_return: np.ndarray
    open: np.ndarray
    close: np.ndarray
    high: np.ndarray
    low: np.ndarray
    volume: np.ndarray                  # shares
    market_cap: np.ndarray              # dollars at the close
    industry: np.ndarray                # integer code of the industry in force that day, INDUSTRY_UNKNOWN where not known
    industry_return: np.ndarray         # [days, industries]: value-weighted return of each industry code, by column
    market_return: np.ndarray           # [days]
    source: str                         # where the data came from, reported with every result
    survivorship_free: bool             # False when delisted securities are missing; every result must then say so
    synthetic: bool = False             # made-up data for tests; never a research result

    def __post_init__(self) -> None:
        days, columns = len(self.dates), len(self.securities)
        if list(self.dates) != sorted(set(self.dates)):
            raise LinkgraphError("panel: dates must be ascending and distinct")
        if len(set(self.securities)) != columns:
            raise LinkgraphError("panel: security ids must be distinct")
        for name in ("total_return", "open", "close", "high", "low", "volume", "market_cap", "industry"):
            if getattr(self, name).shape != (days, columns):
                raise LinkgraphError(f"panel: {name} has shape {getattr(self, name).shape}, not {(days, columns)}")
        if self.industry_return.ndim != 2 or self.industry_return.shape[0] != days:
            raise LinkgraphError(f"panel: industry_return has shape {self.industry_return.shape}, not ({days}, industries)")
        if self.market_return.shape != (days,):
            raise LinkgraphError(f"panel: market_return has shape {self.market_return.shape}, not ({days},)")
        known = self.industry[self.industry != INDUSTRY_UNKNOWN]
        if known.size and (known.min() < 0 or known.max() >= self.industry_return.shape[1]):
            raise LinkgraphError("panel: an industry code has no column in industry_return")

    def column(self, security: str) -> int:
        try:
            return self.securities.index(security)
        except ValueError:
            raise LinkgraphError(f"panel: no security {security!r}") from None

    def day(self, on: date) -> int:
        """The row of the last trading day on or before `on`.

        Raises:
            LinkgraphError: `on` is before the panel's first day.
        """
        row = int(np.searchsorted(np.array(self.dates, dtype="datetime64[D]"), np.datetime64(on), side="right")) - 1
        if row < 0:
            raise LinkgraphError(f"panel: {on} is before its first day, {self.dates[0]}")
        return row


class MarketSource(Protocol):
    """A price source. An implementation reads files the owner has put on disk; it never fetches."""

    def load(self, start: date, end: date) -> Panel: ...


class SecurityMap(Protocol):
    """From a graph node to the security that carried its equity on a date."""

    def security_of(self, node: str, on: date) -> str | None:
        """The security id, or None. A private, foreign or unresolved firm has none, and none is ever guessed."""
        ...


@dataclass(frozen=True)
class SecurityInterval:
    node: str
    security: str
    valid_from: date | None     # inclusive; None is an unknown bound, read as open
    valid_to: date | None


class TableSecurityMap:
    """A SecurityMap from dated rows. Two securities for one node on one date is an error, never a choice."""

    def __init__(self, intervals: Iterable[SecurityInterval]) -> None:
        self._by_node: dict[str, list[SecurityInterval]] = {}
        for interval in intervals:
            self._by_node.setdefault(interval.node, []).append(interval)

    def security_of(self, node: str, on: date) -> str | None:
        found = {i.security for i in self._by_node.get(node, ())
                 if (i.valid_from is None or i.valid_from <= on) and (i.valid_to is None or on <= i.valid_to)}
        if len(found) > 1:
            raise LinkgraphError(f"security map: {node} has securities {sorted(found)} on {on}")
        return next(iter(found), None)
