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

    def test_a_change_to_the_hybrids_routing_retags_only_the_arms_that_import_it(self):
        before = self.tags()
        with (self.root / "extract/hybrid.py").open("a") as handle:
            handle.write("\n# a routing change\n")
        after = self.tags()
        using = {arm for arm, names in arm_tags.SOURCES.items() if "extract/hybrid.py" in names}
        self.assertEqual({arm for arm in before if before[arm] != after[arm]}, using)
        self.assertNotIn("llm", using)

    def test_a_rules_change_retags_the_arms_that_import_the_rules(self):
        before = self.tags()
        with (self.root / "extract/rules.py").open("a") as handle:
            handle.write("\n# a rule fix\n")
        after = self.tags()
        using = {arm for arm, names in arm_tags.SOURCES.items() if "extract/rules.py" in names}
        self.assertEqual({arm for arm in before if before[arm] != after[arm]}, using)
        self.assertIn("hybrid", using)

    def test_the_sources_follow_imports_beyond_the_entry_module(self):
        # llm_arm imports Candidate from the rules, which a hand-kept list had missed.
        self.assertIn("extract/rules.py", arm_tags.SOURCES["llm"])
        self.assertIn("annotation/check_truth.py", arm_tags.SOURCES["llm"])
        self.assertIn("annotation/verify_corpus.py", arm_tags.SOURCES["verify_corpus"])
        self.assertNotIn("annotation/verify_corpus.py", arm_tags.SOURCES["verify"])

    def test_a_file_the_arm_never_imports_does_not_retag_it(self):
        before = self.tags()
        stray = self.root / "annotation" / "stray.py"
        stray.write_text("X = 1\n")
        self.assertEqual(self.tags(), before)

    def test_tags_are_found_in_names(self):
        tag = arm_tags.tag("llm")
        self.assertEqual(arm_tags.tags_in(f"llm_relations_v1_m_{tag}"), {tag})
        self.assertEqual(arm_tags.tags_in("llm_v1_m"), set())


if __name__ == "__main__":
    unittest.main()
