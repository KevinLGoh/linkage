"""Deterministic Louvain and Leiden communities for the Gephi export. Leiden's tests run only where igraph and leidenalg
are installed (linkgraph/requirements-communities.txt)."""

import itertools
import os
import random
import subprocess
import sys
import unittest
from pathlib import Path

from dataclasses import dataclass

from linkgraph.store.communities import describe, detect, leiden, louvain, modularity, present_supply_pairs, supply_communities

try:
    import igraph  # noqa: F401
    import leidenalg  # noqa: F401
    HAVE_LEIDEN = True
except ImportError:
    HAVE_LEIDEN = False


def clique(prefix: str, size: int) -> list[tuple[str, str, float]]:
    return [(f"{prefix}{a}", f"{prefix}{b}", 1) for a, b in itertools.combinations(range(size), 2)]


class LouvainTest(unittest.TestCase):
    def test_two_cliques_joined_by_one_edge_are_two_communities(self):
        edges = clique("a", 5) + clique("b", 4) + [("a0", "b0", 1)]
        found = louvain([], edges)
        self.assertEqual({found[f"a{i}"] for i in range(5)}, {0})
        self.assertEqual({found[f"b{i}"] for i in range(4)}, {1})
        self.assertGreater(modularity(found, edges), 0.4)

    def test_an_empty_graph_and_isolated_nodes(self):
        self.assertEqual(louvain([], []), {})
        self.assertEqual(louvain(["c", "a", "b"], []), {"a": 0, "b": 1, "c": 2})
        found = louvain(["lonely"], [("x", "y", 1), ("y", "z", 1)])
        self.assertEqual(found["lonely"], 1)
        self.assertEqual({found[n] for n in "xyz"}, {0})

    def test_weights_and_both_directions_add_up(self):
        # b leans to a only once a->b and b->a are summed: 2 + 2 against 3 to c.
        found = louvain([], [("a", "b", 2), ("b", "a", 2), ("b", "c", 3), ("a", "x", 5), ("c", "y", 5)])
        self.assertEqual(found["a"], found["b"])
        self.assertNotEqual(found["b"], found["c"])

    def test_results_do_not_depend_on_input_order(self):
        rng = random.Random(3)
        nodes = [f"n{i:02d}" for i in range(60)]
        edges = [(a, b, rng.randint(1, 4)) for a, b in itertools.combinations(nodes, 2) if rng.random() < 0.08]
        first = louvain(nodes, edges)
        for seed in range(5):
            shuffled = edges[:]
            random.Random(seed).shuffle(shuffled)
            flipped = [(b, a, w) if random.Random(seed + len(a)).random() < 0.5 else (a, b, w) for a, b, w in shuffled]
            self.assertEqual(louvain(reversed(nodes), flipped), first)
        self.assertGreater(len(set(first.values())), 1)

    def test_results_do_not_depend_on_the_hash_seed(self):
        script = ("import random, itertools; from linkgraph.store.communities import louvain; r = random.Random(3); "
                  "nodes = [f'n{i}' for i in range(60)]; "
                  "edges = [(a, b, r.randint(1, 4)) for a, b in itertools.combinations(nodes, 2) if r.random() < 0.08]; "
                  "print(sorted(louvain(set(nodes), edges).items()))")
        root = Path(__file__).resolve().parent.parent
        outputs = {subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True, cwd=root,
                                  env={**os.environ, "PYTHONHASHSEED": seed}).stdout for seed in ("1", "2", "3")}
        self.assertEqual(len(outputs), 1)

    def test_communities_are_numbered_by_size(self):
        found = louvain([], clique("small", 3) + clique("big", 6))
        self.assertEqual(found["big0"], 0)
        self.assertEqual(found["small0"], 1)



@unittest.skipUnless(HAVE_LEIDEN, "igraph and leidenalg are not installed")
class LeidenTest(unittest.TestCase):
    def test_two_cliques_joined_by_one_edge_are_two_communities(self):
        edges = clique("a", 5) + clique("b", 4) + [("a0", "b0", 1)]
        found = leiden([], edges)
        self.assertEqual({found[f"a{i}"] for i in range(5)}, {0})
        self.assertEqual({found[f"b{i}"] for i in range(4)}, {1})

    def test_results_do_not_depend_on_input_order_or_direction(self):
        rng = random.Random(3)
        nodes = [f"n{i:02d}" for i in range(60)]
        edges = [(a, b, rng.randint(1, 4)) for a, b in itertools.combinations(nodes, 2) if rng.random() < 0.08]
        first = leiden(nodes, edges)
        flipped = [(b, a, w) for a, b, w in reversed(edges)]
        self.assertEqual(leiden(reversed(nodes), flipped), first)
        self.assertGreaterEqual(modularity(first, edges), modularity(louvain(nodes, edges), edges) - 0.02)

    def test_results_do_not_depend_on_the_hash_seed(self):
        script = ("import random, itertools; from linkgraph.store.communities import leiden; r = random.Random(3); "
                  "nodes = [f'n{i}' for i in range(60)]; "
                  "edges = [(a, b, r.randint(1, 4)) for a, b in itertools.combinations(nodes, 2) if r.random() < 0.08]; "
                  "print(sorted(leiden(set(nodes), edges).items()))")
        root = Path(__file__).resolve().parent.parent
        outputs = {subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True, cwd=root,
                                  env={**os.environ, "PYTHONHASHSEED": seed}).stdout for seed in ("1", "2", "3")}
        self.assertEqual(len(outputs), 1)

    def test_every_community_is_connected(self):
        rng = random.Random(7)
        nodes = [f"n{i:03d}" for i in range(150)]
        edges = [(a, b, 1) for a, b in itertools.combinations(nodes, 2) if rng.random() < 0.03]
        found = leiden(nodes, edges)
        neighbours = {n: set() for n in nodes}
        for a, b, _ in edges:
            neighbours[a].add(b)
            neighbours[b].add(a)
        for label in set(found.values()):
            members = {n for n, c in found.items() if c == label}
            reached, stack = {min(members)}, [min(members)]
            while stack:
                for m in neighbours[stack.pop()] & members - reached:
                    reached.add(m)
                    stack.append(m)
            self.assertEqual(reached, members)


class DetectTest(unittest.TestCase):
    def test_the_method_is_named_and_louvain_can_be_forced(self):
        edges = clique("a", 4) + clique("b", 4) + [("a0", "b0", 1)]
        found, method = detect([], edges, "louvain")
        self.assertEqual((found, method), (louvain([], edges), "Louvain (pure Python)"))
        found, method = detect([], edges)
        self.assertTrue(method.startswith("Leiden" if HAVE_LEIDEN else "Louvain"))

    @unittest.skipIf(HAVE_LEIDEN, "igraph and leidenalg are installed")
    def test_requiring_leiden_without_its_packages_fails(self):
        with self.assertRaises(ImportError):
            detect([], clique("a", 3), "leiden")


@dataclass(frozen=True)
class Link:
    source: str
    target: str
    type: str = "supplies_to"
    status: str = "active"
    evidence_count: int = 1


def supply(pairs: list[tuple[str, str, float]], **fields) -> list[Link]:
    return [Link(a, b, **fields) for a, b, _ in pairs]


class SupplyCommunitiesTest(unittest.TestCase):
    TWO = clique("a", 5) + clique("b", 4) + [("a0", "b0", 1)]

    def test_an_ended_or_conflicted_link_neither_joins_communities_nor_places_a_node(self):
        base, _ = supply_communities(supply(self.TWO), "louvain")
        extra = [Link(f"a{i}", f"b{i}", status="ended") for i in range(4)] + [Link("a1", "gone", status="ended"),
                                                                           Link("a2", "disputed", status="conflicted")]
        found, _ = supply_communities(supply(self.TWO) + extra, "louvain")
        self.assertEqual(found, base)
        self.assertNotIn("gone", found)

    def test_stale_links_count_and_other_types_do_not(self):
        found, _ = supply_communities(supply(clique("a", 4), status="stale") + [Link("a0", "rival", "competes_with"),
                                                                                Link("a0", "sub", "owns")], "louvain")
        self.assertEqual(set(found), {"a0", "a1", "a2", "a3"})

    def test_evidence_count_and_direction_do_not_weigh(self):
        heavy = [Link(a, b, evidence_count=40 if a == "a0" else 1) for a, b, _ in self.TWO] + [Link("b0", "a0")]
        self.assertEqual(supply_communities(heavy, "louvain")[0], supply_communities(supply(self.TWO), "louvain")[0])
        self.assertEqual(present_supply_pairs(heavy), present_supply_pairs(supply(self.TWO)))

    def test_leaves_join_the_community_they_hang_from_without_moving_the_core(self):
        core, _ = supply_communities(supply(self.TWO), "louvain")
        # Twenty counterparties named only by b1, and a chain hanging from a3.
        leaves = [Link(f"leaf{i:02d}", "b1") for i in range(20)] + [Link("chain0", "a3"), Link("chain1", "chain0")]
        found, method = supply_communities(supply(self.TWO) + leaves, "louvain")
        self.assertTrue(method.endswith("on the 2-core"))
        self.assertEqual({n: found[n] for n in core if n.startswith("a")}, {n: found["a0"] for n in core if n.startswith("a")})
        self.assertEqual({found[n] for n in core if n.startswith("b")}, {found["b0"]})
        self.assertNotEqual(found["a0"], found["b0"])
        self.assertEqual({found[f"leaf{i:02d}"] for i in range(20)}, {found["b1"]})
        self.assertEqual(found["chain1"], found["a0"])

    def test_a_component_without_a_cycle_is_one_community(self):
        star = [Link("hub", f"s{i}") for i in range(5)]
        found, _ = supply_communities(star + [Link("p", "q")] + supply(clique("c", 3)), "louvain")
        self.assertEqual(len({found[n] for n in ["hub", *(f"s{i}" for i in range(5))]}), 1)
        self.assertEqual(found["p"], found["q"])
        self.assertEqual(len(set(found.values())), 3)
        self.assertEqual(found["hub"], 0)

    def test_without_peeling_the_whole_graph_is_clustered_with_equal_weights(self):
        links = supply(self.TWO) + [Link(f"leaf{i:02d}", "b1") for i in range(20)] + [Link("x", "y", status="ended")]
        found, method = supply_communities(links, "louvain", peel=False)
        self.assertEqual(method, "Louvain (pure Python)")
        self.assertEqual(found, louvain([], [(a, b, 1) for a, b in present_supply_pairs(links)]))
        self.assertNotIn("x", found)

    def test_results_do_not_depend_on_input_order(self):
        links = supply(self.TWO) + [Link(f"leaf{i}", "b1") for i in range(6)] + [Link("x", "y")]
        self.assertEqual(supply_communities(list(reversed(links)))[0], supply_communities(links)[0])


class DescribeTest(unittest.TestCase):
    def test_industries_central_members_and_links(self):
        community = {"business:a": 0, "business:b": 0, "name:c": 0, "name:d": 0, "business:e": 1, "name:f": 1}
        pairs = [("business:a", "business:b"), ("business:a", "name:c"), ("business:a", "name:d"), ("business:b", "name:c"),
                 ("business:e", "name:f"), ("business:b", "business:e")]
        industry = {"business:a": "Semiconductors", "business:b": "Semiconductors", "business:e": "Computers"}
        found = describe(community, pairs, industry, top=2)
        self.assertEqual(found[0]["size"], 4)
        self.assertEqual((found[0]["with_industry"], found[0]["industries"]), (2, [["Semiconductors", 2]]))
        self.assertEqual(found[0]["central"], ["business:a", "business:b"])
        self.assertEqual(found[0]["links"], [["business:a", "business:b"], ["business:a", "name:c"]])
        self.assertEqual(found[1]["links"], [["business:e", "name:f"]])

    def test_keeps_every_industry_whatever_top_is(self):
        community = {f"business:{i}": 0 for i in range(5)}
        industry = {"business:0": "Banks", "business:1": "Banks", "business:2": "Oil", "business:3": "Retail", "business:4": "Steel"}
        found = describe(community, [], industry, top=1)
        self.assertEqual(found[0]["industries"], [["Banks", 2], ["Oil", 1], ["Retail", 1], ["Steel", 1]])


if __name__ == "__main__":
    unittest.main()
