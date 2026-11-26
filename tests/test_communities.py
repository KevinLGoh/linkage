"""Deterministic Louvain communities for the Gephi export."""

import itertools
import os
import random
import subprocess
import sys
import unittest
from pathlib import Path

from linkgraph.store.communities import louvain, modularity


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


if __name__ == "__main__":
    unittest.main()
