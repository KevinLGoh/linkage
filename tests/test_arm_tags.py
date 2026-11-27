"""Code tags in run file names: a change to any file an arm depends on gives it a new tag, and only that."""

import shutil
import tempfile
import unittest
from pathlib import Path

from linkgraph.extract import arm_tags


class TagTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for name in {n for names in arm_tags.SOURCES.values() for n in names}:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(arm_tags.PACKAGE / name, self.root / name)

    def tags(self):
        return {arm: arm_tags.tag(arm, self.root) for arm in arm_tags.SOURCES}

    def test_unchanged_code_gives_the_same_tags(self):
        self.assertEqual(self.tags(), self.tags())
        self.assertEqual(self.tags(), arm_tags.current())

    def test_a_change_to_the_hybrids_routing_alone_retags_only_the_hybrid(self):
        before = self.tags()
        with (self.root / "extract/hybrid.py").open("a") as handle:
            handle.write("\n# a routing change\n")
        after = self.tags()
        self.assertNotEqual(before["hybrid"], after["hybrid"])
        self.assertEqual({k: v for k, v in before.items() if k != "hybrid"}, {k: v for k, v in after.items() if k != "hybrid"})

    def test_a_rules_change_retags_the_arms_that_use_the_rules(self):
        before = self.tags()
        with (self.root / "extract/rules.py").open("a") as handle:
            handle.write("\n# a rule fix\n")
        after = self.tags()
        self.assertEqual({arm for arm in before if before[arm] != after[arm]}, {"hybrid", "verify_rules"})

    def test_tags_are_found_in_names(self):
        tag = arm_tags.tag("llm")
        self.assertEqual(arm_tags.tags_in(f"llm_relations_v1_m_{tag}"), {tag})
        self.assertEqual(arm_tags.tags_in("llm_v1_m"), set())


if __name__ == "__main__":
    unittest.main()
