"""The share-subject pattern scans a list of names once, not once from each name in it, and finds exactly what the
earlier, quadratic pattern found."""

import random
import re
import time
import unittest
from typing import Callable, Iterator

from linkgraph.extract import rules
from linkgraph.extract.pattern_speed import FLOOR_SECONDS, GROWTH_LIMIT

# The pattern before the fix, kept as the reference its matches must equal.
REFERENCE = re.compile(rf"(?<!from )(?<![\w&.'-])({rules.LIST})(?:\s*\([^)]{{0,80}}\))?{rules.BEFORE_VERB}{rules.SHARE_VERB}")
SHORT, SCALE = 100, 8
LISTS = {
    "names": "Abc, ",
    "two-word names": "Abc Def, ",
    "names joined by &": "Abc & Def, ",
    "names joined by and": "Abc and Def, ",
    "names with a legal form": "Abc Inc.; ",
}
# Words of filings' sentences, mixed at random to look for any sentence the two patterns read differently.
TOKENS = ("Abc", "Def", "Inc.", "Ltd", "Co.", "Limited", "plc", "hynix", "of", "and", "&", "from", "revenue", "sales", "to",
          ",", ";", "(Abc)", "(the \"Abc\")", "—", "each", "who", "accounted for 12%", "represented 9%", "comprised ten",
          "approximately", "customers", "Samsung", "Electronics", "Data", "Center", "SK", "2019")


def reference_matches(text: str) -> Iterator[tuple[int, int, int]]:
    """rules._matches as it read the share subject with the reference pattern."""
    position = 0
    while (match := REFERENCE.search(text, position)) is not None:
        if rules.FROM_PHRASE.search(text[:match.start(1)]):
            position = match.start(1) + 1
            continue
        yield match.start(1), match.end(1), match.end()
        position = max(match.end(), match.start() + 1)


def share_matches(text: str) -> list[tuple[int, int, int]]:
    return [(m.start(1), m.end(1), m.end()) for m in rules._matches(rules.SHARE_SUBJECT, text)]


def slower_than_linear(short: float, long: float) -> bool:
    """pattern_speed's test: far slower on text SCALE times longer, once the longer text takes measurable time."""
    return long > FLOOR_SECONDS and long > GROWTH_LIMIT * max(short, 1e-6)


def fastest(read: Callable[[str], object], text: str) -> float:
    """The fastest of a few runs, so a pause of the machine is not read as slowness."""
    best = float("inf")
    for _ in range(3):
        started = time.perf_counter()
        read(text)
        best = min(best, time.perf_counter() - started)
    return best


class SpeedTest(unittest.TestCase):
    def assertLinear(self, read: Callable[[str], object], build: Callable[[int], str]) -> None:
        short, long = (fastest(read, build(count)) for count in (SHORT, SHORT * SCALE))
        self.assertFalse(slower_than_linear(short, long), f"{long:.3f}s against {short:.4f}s")

    def test_a_long_list_with_no_share_after_it_is_scanned_once(self):
        for shape, unit in LISTS.items():
            for ending in ("!", "and other customers accounted for 5% of revenue."):
                with self.subTest(shape=shape, ending=ending):
                    self.assertLinear(lambda text: list(rules.SHARE_SUBJECT.finditer(text)), lambda count: unit * count + ending)
                    self.assertLinear(share_matches, lambda count: unit * count + ending)

    def test_the_skip_of_a_from_phrase_stays_linear(self):
        self.assertLinear(share_matches, lambda count: "Revenue from Data " + "Abc, " * count + "Def accounted for 5% of revenue.")


class SameMatchesTest(unittest.TestCase):
    def test_sentences_read_as_before(self):
        sentences = [
            "Sales to Abc, Def and Ghi Inc. accounted for 10%, 12% and 14% of revenue.",
            "Revenues from Samsung Electronics, HTC and Apple comprised 26% of revenue.",
            "Revenues from Samsung Electronics and HTC comprised 26% of revenue.",
            "Revenue from Data Center, Apple and Samsung accounted for 10% of revenue.",
            "Revenue from Data Center Xyz, Abc accounted for 10% of revenue.",
            "In 2019, Abc, Def, ghi accounted for 5% of revenue.",
            "Abc Abc Abc Abc Abc Abc Abc, Def accounted for 5% of revenue.",
            "Abc, Def, Ghi Jkl Mno Pqr Stu Vwx Yz accounted for 5% of revenue.",
            "Avnet, Inc. and Arrow Electronics, Inc., accounted for 15% and 10% of revenue.",
            "Abc, Def (our largest distributor), and Ghi, each accounted for more than 10% of revenue.",
        ]
        for sentence in sentences:
            with self.subTest(sentence=sentence):
                self.assertEqual(share_matches(sentence), list(reference_matches(sentence)))

    def test_random_sentences_read_as_before(self):
        draw = random.Random(20261127)
        for _ in range(4000):
            sentence = " ".join(draw.choice(TOKENS) for _ in range(draw.randint(3, 30)))
            sentence = re.sub(r" ([,;])", r"\1", sentence) if draw.random() < 0.7 else sentence
            with self.subTest(sentence=sentence):
                self.assertEqual(share_matches(sentence), list(reference_matches(sentence)))


if __name__ == "__main__":
    unittest.main()
