"""Deterministic community detection for the Gephi export and the interactive view: Leiden (Traag et al., 2019) when its
packages are installed, else Louvain (Blondel et al., 2008) in pure Python. `supply_communities` decides what is clustered:
present supply links, each pair once, on the 2-core.

Louvain can return a community that is internally disconnected; Leiden refines communities so each is connected. Leiden
needs `igraph` and `leidenalg` (`linkgraph/requirements-communities.txt`); without them `detect` falls back to Louvain and
says so. Results depend only on the graph: nodes are taken in sorted order, Leiden runs from a fixed seed to convergence,
and communities are numbered by size, never by hash order."""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from typing import Any, Iterable, Mapping, Protocol

# Smallest modularity gain, as a fraction of (2m)², that counts as a move; it stops float rounding from cycling.
MIN_GAIN = 1e-12


def louvain(nodes: Iterable[str], edges: Iterable[tuple[str, str, float]], resolution: float = 1.0) -> dict[str, int]:
    """Communities that locally maximise modularity on the undirected graph: parallel and reverse edges add their weights,
    and a node in `edges` need not be in `nodes`. A node moves only for a strictly positive gain, to the smallest-numbered
    community on ties. Communities are numbered from 0 by size, largest first, then by their smallest member; an isolated
    node is its own community."""
    edges = list(edges)
    names = sorted(set(nodes) | {n for a, b, _ in edges for n in (a, b)})
    index = {name: i for i, name in enumerate(names)}
    adjacency: list[dict[int, float]] = [defaultdict(float) for _ in names]
    inner = [0.0] * len(names)          # weight inside each node, counted from both ends, as it adds to the degree
    for a, b, weight in edges:
        i, j = index[a], index[b]
        if i == j:
            inner[i] += 2 * weight
        else:
            adjacency[i][j] += weight
            adjacency[j][i] += weight
    membership = list(range(len(names)))
    while True:
        community = _one_level(adjacency, inner, resolution)
        if community is None:
            break
        # Number the new nodes by first appearance, so their order follows the sorted original names.
        renumber: dict[int, int] = {}
        for label in community:
            renumber.setdefault(label, len(renumber))
        community = [renumber[label] for label in community]
        merged: list[dict[int, float]] = [defaultdict(float) for _ in renumber]
        merged_inner = [0.0] * len(renumber)
        for i, neighbours in enumerate(adjacency):
            merged_inner[community[i]] += inner[i]
            for j in sorted(neighbours):
                if community[i] == community[j]:
                    merged_inner[community[i]] += neighbours[j]
                else:
                    merged[community[i]][community[j]] += neighbours[j]
        adjacency, inner = merged, merged_inner
        membership = [community[node] for node in membership]
    groups: dict[int, list[str]] = defaultdict(list)
    for name, label in zip(names, membership):
        groups[label].append(name)
    return _ranked(groups.values())


def _one_level(adjacency: list[dict[int, float]], inner: list[float], resolution: float) -> list[int] | None:
    """Louvain's first phase: move single nodes between communities until no move gains. None when nothing moved."""
    degree = [sum(neighbours[j] for j in sorted(neighbours)) + inner[i] for i, neighbours in enumerate(adjacency)]
    total = sum(degree)                 # twice the total edge weight
    if total == 0:
        return None
    threshold = MIN_GAIN * total * total
    community = list(range(len(adjacency)))
    community_degree = degree[:]
    moved_any = False
    moved = True
    while moved:
        moved = False
        for i, neighbours in enumerate(adjacency):
            own = community[i]
            towards: dict[int, float] = defaultdict(float)
            for j in sorted(neighbours):
                towards[community[j]] += neighbours[j]
            community_degree[own] -= degree[i]
            # Gain of joining c, scaled by (2m)²/2 so that integer weights give exact comparisons.
            best, best_gain = own, towards.get(own, 0) * total - resolution * community_degree[own] * degree[i]
            for candidate in sorted(towards):
                gain = towards[candidate] * total - resolution * community_degree[candidate] * degree[i]
                if gain - best_gain > threshold:
                    best, best_gain = candidate, gain
            community_degree[best] += degree[i]
            if best != own:
                community[i] = best
                moved = moved_any = True
    return community if moved_any else None


LEIDEN_SEED = 20261127


def _ranked(groups: Iterable[list[str]]) -> dict[str, int]:
    ranked = sorted((sorted(group) for group in groups), key=lambda group: (-len(group), group[0]))
    return {name: rank for rank, group in enumerate(ranked) for name in group}


def leiden(nodes: Iterable[str], edges: Iterable[tuple[str, str, float]], seed: int = LEIDEN_SEED) -> dict[str, int]:
    """Leiden communities maximising modularity on the undirected graph, numbered like `louvain`'s. Parallel and reverse
    edges are summed into one weighted edge, in sorted order, and the run iterates until no node moves. Raises ImportError
    without igraph and leidenalg."""
    import igraph
    import leidenalg
    edges = list(edges)
    names = sorted(set(nodes) | {n for a, b, _ in edges for n in (a, b)})
    index = {name: i for i, name in enumerate(names)}
    weight: dict[tuple[int, int], float] = defaultdict(float)
    for a, b, w in edges:
        i, j = sorted((index[a], index[b]))
        weight[(i, j)] += w
    pairs = sorted(weight)
    graph = igraph.Graph(n=len(names), edges=pairs, directed=False)
    partition = leidenalg.find_partition(graph, leidenalg.ModularityVertexPartition, weights=[weight[p] for p in pairs],
                                         n_iterations=-1, seed=seed)
    groups: dict[int, list[str]] = defaultdict(list)
    for name, label in zip(names, partition.membership):
        groups[label].append(name)
    return _ranked(groups.values())


def detect(nodes: Iterable[str], edges: Iterable[tuple[str, str, float]], method: str = "auto") -> tuple[dict[str, int], str]:
    """Communities and the method that found them, with its package versions: Leiden when installed (or required, with
    method "leiden"), else Louvain (or forced, with "louvain")."""
    nodes, edges = list(nodes), list(edges)
    if method in ("auto", "leiden"):
        try:
            import igraph
            import leidenalg
        except ImportError:
            if method == "leiden":
                raise
        else:
            return leiden(nodes, edges), f"Leiden (leidenalg {leidenalg.version}, igraph {igraph.__version__}, seed {LEIDEN_SEED})"
    return louvain(nodes, edges), "Louvain (pure Python)"


def modularity(community: dict[str, int], edges: Iterable[tuple[str, str, float]], resolution: float = 1.0) -> float:
    """Newman's modularity of a partition of the undirected weighted graph; 0 for a graph with no edges."""
    inside: dict[int, float] = defaultdict(float)
    degree: dict[int, float] = defaultdict(float)
    total = 0.0
    for a, b, weight in edges:
        degree[community[a]] += weight
        degree[community[b]] += weight
        total += weight
        if community[a] == community[b]:
            inside[community[a]] += weight
    if total == 0:
        return 0.0
    return sum(inside[c] / total - resolution * (degree[c] / (2 * total)) ** 2 for c in sorted(degree))


# Clusters describe the supply chain as it stands, so only customer and supplier links count, and only those not ended or
# disputed at the cutoff. Ownership, rivals and partners say nothing about who trades with whom.
SUPPLY_TYPES = ("supplies_to",)
PRESENT_STATUSES = ("active", "stale")


class Link(Protocol):
    source: str
    target: str
    type: str
    status: str


def present_supply_pairs(links: Iterable[Link]) -> list[tuple[str, str]]:
    """The undirected pairs joined by a present supply link, each once whatever its evidence count or direction: repeated
    disclosure measures how often a filer mentions a link, not how strong it is."""
    return sorted({tuple(sorted((link.source, link.target))) for link in links
                   if link.type in SUPPLY_TYPES and link.status in PRESENT_STATUSES and link.source != link.target})


def _peel(pairs: list[tuple[str, str]]) -> tuple[set[str], list[tuple[str, str | None]]]:
    """The 2-core of the graph and the order the rest were peeled off in, each with the one neighbour it still had then.
    A component with no cycle peels away entirely; its last node has no neighbour left."""
    neighbours: dict[str, set[str]] = defaultdict(set)
    for a, b in pairs:
        neighbours[a].add(b)
        neighbours[b].add(a)
    degree = {node: len(around) for node, around in neighbours.items()}
    queue = deque(sorted(node for node, d in degree.items() if d <= 1))
    peeled: list[tuple[str, str | None]] = []
    gone: set[str] = set()
    while queue:
        node = queue.popleft()
        if node in gone:
            continue
        gone.add(node)
        anchor = min(neighbours[node] - gone, default=None)
        peeled.append((node, anchor))
        if anchor is not None:
            degree[anchor] -= 1
            if degree[anchor] == 1:
                queue.append(anchor)
    return set(neighbours) - gone, peeled


def supply_communities(links: Iterable[Link], method: str = "auto", peel: bool = True) -> tuple[dict[str, int], str]:
    """Communities of the present supply graph (`present_supply_pairs`), numbered from 0 by size, and the method that found
    them. With `peel`, communities are found on the 2-core, so counterparties named by one filer only cannot pull a cluster
    their way; each peeled node then joins the community of the neighbour it hung from, and a component with no cycle is one
    community. Without it they are found on the whole graph. A node with no present supply link has none."""
    pairs = present_supply_pairs(links)
    if not peel:
        return detect(set(), [(a, b, 1) for a, b in pairs], method)
    core, peeled = _peel(pairs)
    found, found_by = detect(core, [(a, b, 1) for a, b in pairs if a in core and b in core], method)
    community = dict(found)
    roots = len(set(found.values()))
    for node, anchor in reversed(peeled):
        if anchor is None:
            community[node], roots = roots, roots + 1
        else:
            community[node] = community[anchor]
    groups: dict[int, list[str]] = defaultdict(list)
    for node, label in community.items():
        groups[label].append(node)
    return _ranked(groups.values()), f"{found_by} on the 2-core"


def describe(community: Mapping[str, int], pairs: Iterable[tuple[str, str]], industry: Mapping[str, str],
             top: int = 3) -> dict[int, dict[str, Any]]:
    """For each community: its size, every industry among its members, commonest first (`industry` maps a node to one; most
    counterparties have none, so `with_industry` says how many the industries rest on), its `top` most connected members by links inside
    it, and its `top` links between the best-connected pairs. Industries describe a community; they never decide one."""
    inside: dict[str, int] = Counter()
    links: dict[int, list[tuple[str, str]]] = defaultdict(list)
    for a, b in pairs:
        if a in community and community.get(b) == community[a]:
            inside[a] += 1
            inside[b] += 1
            links[community[a]].append((a, b))
    members: dict[int, list[str]] = defaultdict(list)
    for node, label in community.items():
        members[label].append(node)
    out = {}
    for label, nodes in sorted(members.items()):
        sectors = Counter(industry[node] for node in nodes if industry.get(node))
        central = sorted(nodes, key=lambda n: (-inside[n], not n.startswith("business:"), n))[:top]
        key_links = sorted(links[label], key=lambda pair: (-(inside[pair[0]] + inside[pair[1]]), pair))[:top]
        out[label] = {"size": len(nodes), "with_industry": sum(sectors.values()),
                      "industries": [list(item) for item in sorted(sectors.items(), key=lambda item: (-item[1], item[0]))],
                      "central": central, "links": [list(pair) for pair in key_links]}
    return out
