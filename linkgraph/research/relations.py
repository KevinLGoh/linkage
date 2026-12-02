"""The relationship data as a switch (PLAN.md, What does extraction add?): the same model, universe, dates and costs,
with only the neighbour sets changed.

- E0: no relationships.
- E1: industry membership. Every pair of securities in one industry at formation is linked both ways, so a firm's
  customers and suppliers are both its industry peers. A security of unknown industry has none.
- E2: the conventional links, a Store the caller supplies; the owner has not chosen its source.
- E3: the extracted links, a Store the caller supplies.
- E5: E2 and E3 combined. A security pair linked in both counts once, with the larger weight, as `neighbour_signal`
  counts a neighbour reached by several links.

E4 (links found only through text extraction) is not built.

Links reach a formation only through `links_as_of` at its cutoff, and nodes become securities only through the
SecurityMap on the formation date, in the same order and with the same rules as `features.neighbour_signal`. For E3
alone `neighbour_signals` returns exactly what `neighbour_signal` returns.

The ablations and negative controls of PLAN.md that change the neighbour sets are transforms of the edges here; the
execution delay changes the holding periods instead (`periods.delayed`), and dropping exposure weights is equal
weights. Dropping each relationship type in turn is not built: only `supplies_to` links are read."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import NamedTuple, Sequence

import numpy as np

from ..core.errors import LinkgraphError
from ..store.temporal import Store
from .calendar import formation_cutoff
from .contracts import INDUSTRY_UNKNOWN, LINK_STATUSES, Panel, SecurityMap, links_as_of
from .features import LinkWeight, NeighbourSignal, lookback_returns
from .spec import LOOKBACK_DAYS

EXPERIMENTS = ("E0", "E1", "E2", "E3", "E5")
ABLATIONS = ("none", "no_edges", "random_edges", "industry_edges", "reversed", "equal_weights", "drop_hubs",
             "older_graph", "execution_delay")
DEFAULT_PARAMETERS = {"random_edges": 0, "drop_hubs": 0.05, "older_graph": 365, "execution_delay": 1}
SHUFFLE_ATTEMPTS = 100


@dataclass(frozen=True)
class Study:
    """The inputs every experiment shares. `conventional` holds E2's links and `extracted` E3's. `semantic` names the
    semantic check run to filter by where a store holds several (`links_as_of`)."""
    panel: Panel
    securities: SecurityMap
    conventional: Store | None = None
    extracted: Store | None = None
    semantic: str | None = None


class Edge(NamedTuple):
    """A supplier-to-customer link between two panel columns, with its weight."""
    supplier: int
    customer: int
    weight: float


def stores_of(study: Study, experiment: str) -> tuple[Store, ...]:
    """The stores an experiment reads links from, conventional first.

    Raises:
        LinkgraphError: the experiment is unknown, or needs a store the study lacks.
    """
    wanted = {"E0": (), "E1": (), "E2": ("conventional",), "E3": ("extracted",), "E5": ("conventional", "extracted")}
    if experiment not in wanted:
        raise LinkgraphError(f"relations: experiment must be one of {EXPERIMENTS}, not {experiment!r}")
    stores = []
    for name in wanted[experiment]:
        store = getattr(study, name)
        if store is None:
            raise LinkgraphError(f"relations: {experiment} needs the {name} store")
        stores.append(store)
    return tuple(stores)


def resolved_parameter(ablation: str, parameter: float | None) -> float | None:
    """The ablation's parameter, or its default: the shuffle's seed, the share of securities dropped as hubs, the
    snapshot's age in days, the delay in trading days. None for an ablation without one.

    Raises:
        LinkgraphError: the ablation is unknown, takes no parameter, or the parameter is out of range.
    """
    if ablation not in ABLATIONS:
        raise LinkgraphError(f"relations: ablation must be one of {ABLATIONS}, not {ablation!r}")
    if ablation not in DEFAULT_PARAMETERS:
        if parameter is not None:
            raise LinkgraphError(f"relations: {ablation} takes no parameter")
        return None
    value = DEFAULT_PARAMETERS[ablation] if parameter is None else parameter
    if ablation == "drop_hubs" and not 0 < value < 1:
        raise LinkgraphError(f"relations: the share of hubs dropped must be between 0 and 1, not {value}")
    if ablation in ("older_graph", "execution_delay", "random_edges") and (value < 0 or value != int(value)):
        raise LinkgraphError(f"relations: {ablation} needs a whole number of at least 0, not {value}")
    return value


def store_edges(panel: Panel, stores: Sequence[Store], securities: SecurityMap, formation: int, *,
                cutoff: datetime | None = None, weight: LinkWeight | None = None,
                statuses: Sequence[str] = LINK_STATUSES, semantic: str | None = None) -> tuple[Edge, ...]:
    """The `supplies_to` links of each store at the cutoff (the formation's, unless an earlier one is given) as panel
    columns, store by store in link order. A link the weight gives None, or whose ends have no distinct securities in
    the panel on the formation date, is left out.

    Raises:
        LinkgraphError: a weight is negative or not finite.
    """
    day = panel.dates[formation]
    column = {security: j for j, security in enumerate(panel.securities)}
    found = []
    for store in stores:
        for link in links_as_of(store, cutoff or formation_cutoff(day), types=("supplies_to",), statuses=statuses,
                                semantic=semantic):
            value = 1.0 if weight is None else weight(link)
            if value is None:
                continue
            if not math.isfinite(value) or value < 0:
                raise LinkgraphError(f"relations: link {link.relationship_id} has weight {value}")
            supplier = column.get(securities.security_of(link.source, day))
            customer = column.get(securities.security_of(link.target, day))
            if supplier is None or customer is None or supplier == customer:
                continue
            found.append(Edge(supplier, customer, float(value)))
    return tuple(found)


def industry_edges(panel: Panel, formation: int) -> tuple[Edge, ...]:
    """E1: every ordered pair of distinct securities sharing an industry at formation, equally weighted."""
    codes = panel.industry[formation]
    found = []
    for code in np.unique(codes[codes != INDUSTRY_UNKNOWN]):
        members = np.flatnonzero(codes == code).tolist()
        found.extend(Edge(a, b, 1.0) for a in members for b in members if a != b)
    return tuple(found)


def merged(edges: Sequence[Edge]) -> tuple[Edge, ...]:
    """One edge per security pair, in order of first appearance, with the largest weight."""
    best: dict[tuple[int, int], float] = {}
    for edge in edges:
        pair = (edge.supplier, edge.customer)
        best[pair] = max(best.get(pair, 0.0), edge.weight)
    return tuple(Edge(s, c, w) for (s, c), w in best.items())


def reversed_edges(edges: Sequence[Edge]) -> tuple[Edge, ...]:
    """Every link turned around: the supplier becomes the customer."""
    return tuple(Edge(edge.customer, edge.supplier, edge.weight) for edge in edges)


def shuffled_edges(edges: Sequence[Edge], industry: np.ndarray,
                   seed: int | Sequence[int]) -> tuple[tuple[Edge, ...], int]:
    """A seeded randomisation of the links, and the number it had to drop.

    The links are first merged to one per security pair. Then, among the links whose customer is in one industry at
    formation (unknown industry counting as one more industry), the customers are permuted. So every link keeps its
    supplier, its weight, its type and direction, and the industries of both its ends; every security keeps its number
    of customers and of suppliers. A permuted link is not allowed to be a self-link, to repeat another, or to be one of
    the original links, since a negative control that keeps true links is not one. Each such link is swapped with
    others of its industry until none of these holds, and after SHUFFLE_ATTEMPTS failed swaps it is dropped, which is
    the only way a degree changes. What the shuffle cannot remove is the industry pairing itself: a random customer in
    a true customer's industry still shares that industry's moves."""
    edges = list(merged(edges))
    original = {(edge.supplier, edge.customer) for edge in edges}
    rng = np.random.default_rng(seed)
    customers = [edge.customer for edge in edges]
    blocks: dict[int, list[int]] = {}
    for position, edge in enumerate(edges):
        blocks.setdefault(int(industry[edge.customer]), []).append(position)
    for positions in blocks.values():
        for position, chosen in zip(positions, rng.permutation(positions)):
            customers[position] = edges[chosen].customer
    pairs = Counter((edge.supplier, customer) for edge, customer in zip(edges, customers))

    def allowed(pair: tuple[int, int]) -> bool:
        return pair[0] != pair[1] and pair not in original

    for positions in blocks.values():
        for p in positions:
            here = (edges[p].supplier, customers[p])
            for _ in range(0 if allowed(here) and pairs[here] == 1 else SHUFFLE_ATTEMPTS):
                q = positions[int(rng.integers(len(positions)))]
                sp, sq, cp, cq = edges[p].supplier, edges[q].supplier, customers[p], customers[q]
                if q == p or not allowed((sp, cq)) or not allowed((sq, cp)) or (sp, cq) == (sq, cp):
                    continue
                if pairs[(sp, cq)] == 0 and pairs[(sq, cp)] == 0:
                    customers[p], customers[q] = cq, cp
                    for old, new in (((sp, cp), (sp, cq)), ((sq, cq), (sq, cp))):
                        pairs[old] -= 1
                        pairs[new] += 1
                    break
    kept, seen = [], set()
    for edge, customer in zip(edges, customers):
        pair = (edge.supplier, customer)
        if allowed(pair) and pair not in seen:
            seen.add(pair)
            kept.append(Edge(edge.supplier, customer, edge.weight))
    return tuple(kept), len(edges) - len(kept)


def without_hubs(edges: Sequence[Edge], share: float) -> tuple[Edge, ...]:
    """The links that touch no hub. Hubs are the `share` of linked securities with the most distinct neighbours, either
    way, rounded up; a security tied with the last hub is a hub too."""
    neighbours: dict[int, set[int]] = {}
    for edge in edges:
        neighbours.setdefault(edge.supplier, set()).add(edge.customer)
        neighbours.setdefault(edge.customer, set()).add(edge.supplier)
    if not neighbours:
        return ()
    degrees = sorted((len(found) for found in neighbours.values()), reverse=True)
    cut = degrees[math.ceil(share * len(degrees)) - 1]
    hubs = {firm for firm, found in neighbours.items() if len(found) >= cut}
    return tuple(edge for edge in edges if edge.supplier not in hubs and edge.customer not in hubs)


def signals_from_edges(returns: np.ndarray, edges: Sequence[Edge]) -> NeighbourSignal:
    """S(i, t) over each firm's customers and suppliers, by the rules and in the arithmetic of `neighbour_signal`."""
    customers: dict[int, dict[int, float]] = {}
    suppliers: dict[int, dict[int, float]] = {}
    for edge in edges:
        for firm, neighbour, into in ((edge.supplier, edge.customer, customers),
                                      (edge.customer, edge.supplier, suppliers)):
            known = into.setdefault(firm, {})
            known[neighbour] = max(known.get(neighbour, 0.0), edge.weight)

    def mean(neighbours: dict[int, dict[int, float]]) -> tuple[np.ndarray, np.ndarray]:
        signal, count = np.full(len(returns), np.nan), np.zeros(len(returns), dtype=int)
        for firm, weights in neighbours.items():
            used = [(w, returns[n]) for n, w in weights.items() if w > 0 and not np.isnan(returns[n])]
            total = sum(w for w, _ in used)
            if total > 0:
                signal[firm] = sum(w * r for w, r in used) / total
                count[firm] = len(used)
        return signal, count

    (customer_signal, customer_count), (supplier_signal, supplier_count) = mean(customers), mean(suppliers)
    return NeighbourSignal(customer_signal, supplier_signal, customer_count, supplier_count)


@dataclass(frozen=True)
class Neighbours:
    """The signal at one formation under one experiment and ablation, with the edges it came from."""
    signal: NeighbourSignal
    edges: tuple[Edge, ...]
    dropped: int                    # links the edge shuffle could not place


def neighbour_signals(study: Study, experiment: str, formation: int, *, lookback: int = LOOKBACK_DAYS,
                      adjust: str = "market", weight: LinkWeight | None = None, ablation: str = "none",
                      parameter: float | None = None, statuses: Sequence[str] = LINK_STATUSES) -> Neighbours:
    """The customer and supplier signals at a formation from the experiment's relationship data, after the ablation.

    `older_graph` reads the stores at a cutoff `parameter` days before the formation's, with securities still mapped
    on the formation date; E1's industries are always those at formation. `industry_edges` replaces whatever edges
    the experiment has with E1's. The random shuffle is seeded by the parameter and the formation row together.

    Raises:
        LinkgraphError: the experiment or ablation is unknown, a store is missing, a weight is given to E1 or is
            invalid.
    """
    panel = study.panel
    stores = stores_of(study, experiment)
    value = resolved_parameter(ablation, parameter)
    if ablation == "equal_weights":
        weight = None
    if experiment == "E1" and weight is not None:
        raise LinkgraphError("relations: industry membership carries no exposure, so E1 takes no weight")
    cutoff = formation_cutoff(panel.dates[formation])
    if ablation == "older_graph":
        cutoff -= timedelta(days=int(value))
    if experiment == "E1" or ablation == "industry_edges":
        edges = industry_edges(panel, formation)
    else:
        edges = store_edges(panel, stores, study.securities, formation, cutoff=cutoff, weight=weight, statuses=statuses,
                            semantic=study.semantic)
    dropped = 0
    if ablation == "no_edges":
        edges = ()
    elif ablation == "reversed":
        edges = reversed_edges(edges)
    elif ablation == "random_edges":
        edges, dropped = shuffled_edges(edges, panel.industry[formation], (int(value), formation))
    elif ablation == "drop_hubs":
        edges = without_hubs(edges, value)
    returns = lookback_returns(panel, formation, lookback=lookback, adjust=adjust)
    return Neighbours(signals_from_edges(returns, edges), edges, dropped)
