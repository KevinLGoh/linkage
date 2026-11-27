"""The slow-pattern check: it catches exponential and quadratic patterns, and finds no new slow one in the extractors."""

import unittest

from linkgraph.extract.pattern_speed import Pattern, check, patterns

# Quadratic on a long comma list of capitalised names (about 0.08 s on 2,000 characters), through its name span; the role
# patterns hold the same pattern, which is checked once under this name. It is the only super-linear pattern even with the
# floor at 0.002 s. Left while extract/rules.py is frozen for the fresh holdout; rules.py's hash would change with any fix.
KNOWN_SLOW = {"linkgraph.extract.rules.CUSTOMER_PATTERNS"}
# Scans every following name from each start, as the name span of the customer patterns does.
QUADRATIC = r"[A-Z][a-z]*(?:,?\s+[A-Z][a-z]*)*\s+Inc\b"


class CheckTest(unittest.TestCase):
    def test_the_pattern_that_hung_the_corpus_pass_is_caught(self):
        slow = check([Pattern("old NOT_A_FIRM", r"^(?:[A-Z0-9&-]+\s*)+$", 0)], timeout=2)
        self.assertEqual(len(slow), 1)
        self.assertIsNone(slow[0].growth)

    def test_a_quadratic_pattern_is_caught_and_a_linear_one_is_not(self):
        # The floor is lowered: this stand-in is quadratic but fast, about 0.01 s on the longer text.
        slow = check([Pattern("quadratic", QUADRATIC, 0), Pattern("linear", r"\bAbc\b", 0)], timeout=5, floor=0.002)
        self.assertEqual([s.pattern.where for s in slow], ["quadratic"])
        self.assertGreater(slow[0].growth, 30)

    def test_a_hung_pattern_does_not_stop_the_ones_after_it(self):
        slow = check([Pattern("hangs", r"^(?:a+)+$", 0), Pattern("quadratic", QUADRATIC, 0)], timeout=2, floor=0.002)
        self.assertEqual([s.pattern.where for s in slow], ["hangs", "quadratic"])


class ExtractorsTest(unittest.TestCase):
    def test_patterns_are_collected_from_module_values_and_call_literals(self):
        found = patterns()
        self.assertGreater(len(found), 80)
        self.assertTrue(any(":" in p.where for p in found))     # a literal in a call, named by line

    def test_no_extraction_pattern_is_newly_slow(self):
        slow = check(patterns())
        self.assertLessEqual({s.pattern.where for s in slow}, KNOWN_SLOW, "\n".join(map(str, slow)))


if __name__ == "__main__":
    unittest.main()
