"""The freeze manifest: made for a synthetic study and marked so, refused for a real one while RESEARCH.md is not frozen,
and failing verification once a pinned file, the graph database, the variant log or an installed version changes. The
pinned package is a small made-up tree in a temporary folder; the real package is only read."""

import json
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

try:
    import numpy as np
except ImportError:      # the research code needs numpy; the rest of the suite does not
    np = None

from linkgraph.core.errors import LinkgraphError

if np is not None:
    from linkgraph.research import spec
    from linkgraph.research.evaluate import Variant, evaluate
    from linkgraph.research.relations import Study
    from linkgraph.research.synthetic import synthetic_market
    from linkgraph.store.temporal import Extraction, Store
    from linkgraph.validation.records import digest_of
    from linkgraph.validation import manifest as manifests
    from linkgraph.validation.manifest import (create_manifest, extraction_declarations, manifest_problems,
                                               pipeline_sources, read_manifest, verify_manifest)
    from linkgraph.validation.selection import Criteria, save_criteria, select
    from tests.test_validation_support import Phase3Folder, market_study, small_tree


def file_study(market, path: Path) -> "Study":
    """The market's graph as a committed database file, opened as a store."""
    market.store.db.commit()
    target = sqlite3.connect(path)
    market.store.db.backup(target)
    target.close()
    return Study(market.panel, market.securities, extracted=Store(str(path)))


@unittest.skipIf(np is None, "needs numpy")
class Synthetic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.market, cls.study = market_study()

    def setUp(self):
        self.case = Phase3Folder(self.study)
        self.study = file_study(self.market, self.case.folder / "graph.sqlite")
        self.made = self.case.freeze(self.study)

    def tearDown(self):
        self.case.close()

    def problems(self, study=None):
        return manifest_problems(self.case.manifest, study=study)[1]

    def test_a_synthetic_study_is_frozen_and_marked_so(self):
        record = read_manifest(self.case.manifest).record
        self.assertTrue(record["synthetic"])
        self.assertIn("synthetic", record["statements"][0].lower())
        self.assertEqual(record["spec_frozen"], spec.FROZEN)
        self.assertEqual(list(record["sources"]), ["__init__.py", "a.py", "sub/__init__.py", "sub/b.py", "unused.py"])
        self.assertEqual(record["declared"], {"a.py": {"RULESET": "made_up_v1"}, "sub/b.py": {"METHOD": "made_up_method_v1"},
                                              "unused.py": {"SCHEMES": ["unused_v1"]}})
        self.assertEqual(record["selection"]["variant"], self.case.selection.variant)
        self.assertEqual(record["criteria"]["digest"], self.case.digest)
        self.assertEqual(record["graphs"]["extracted"]["file"], str((self.case.folder / "graph.sqlite").resolve()))
        self.assertIsNone(record["graphs"]["conventional"])
        self.assertEqual(record["extraction"]["model"], None)
        self.assertEqual(verify_manifest(self.case.manifest, study=self.study).digest, self.made.digest)

    def test_a_manifest_is_never_overwritten(self):
        before = self.case.manifest.read_bytes()
        with self.assertRaisesRegex(LinkgraphError, "exists"):
            self.case.freeze(self.study)
        self.assertEqual(self.case.manifest.read_bytes(), before)

    def test_a_changed_byte_in_a_pinned_source_file_fails(self):
        pinned = self.case.tree / "sub" / "b.py"
        original = pinned.read_bytes()
        pinned.write_bytes(original.replace(b"json", b"jsom"))
        self.assertIn("source file sub/b.py changed", self.problems())
        with self.assertRaisesRegex(LinkgraphError, "does not verify"):
            verify_manifest(self.case.manifest)
        pinned.write_bytes(original)
        self.assertEqual(self.problems(), [])

    def test_a_file_the_pipeline_does_not_import_is_pinned_too(self):
        unused = self.case.tree / "unused.py"
        original = unused.read_bytes()
        unused.write_text("SCHEMES = ('unused_v1',)\nX = 2\n")
        self.assertEqual(self.problems(), ["source file unused.py changed"])
        unused.write_text("SCHEMES = ('unused_v2',)\n")
        self.assertEqual(self.problems(), ["source file unused.py changed", "the declared differ from the manifest's"])
        unused.write_bytes(original)
        (self.case.tree / "sub" / "new.py").write_text("")
        self.assertEqual(self.problems(), ["source file sub/new.py is new"])

    def test_a_changed_graph_database_fails(self):
        graph = sqlite3.connect(self.case.folder / "graph.sqlite")
        when = datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat()
        graph.execute("INSERT INTO documents VALUES ('late', ?, ?, ?, 0)", (when, when, when))
        graph.commit()
        graph.close()
        self.assertIn(f"the extracted graph database {(self.case.folder / 'graph.sqlite').resolve()} changed",
                      self.problems())

    def test_another_graph_in_the_study_fails(self):
        self.assertEqual(self.problems(self.study), [])
        other = synthetic_market(firms=40, links=91, days=1020, seed=3)
        self.assertIn("the study's graph is not the one the manifest pinned",
                      self.problems(replace(self.study, extracted=other.store)))

    def test_a_log_line_the_manifest_does_not_cover_fails(self):
        evaluate(self.study, Variant(baseline="B2", lookback=5), log=self.case.log, end=datetime(2023, 6, 30).date())
        self.assertEqual(self.problems(),
                         ["the variant log has 1 line(s) after the manifest that are not this manifest's Phase 3 run"])

    def test_an_edited_log_line_fails(self):
        lines = self.case.log.read_text().splitlines()
        lines[0] = lines[0].replace('"recorded_at": "', '"recorded_at": "1')
        self.case.log.write_text("\n".join(lines) + "\n")
        self.assertTrue(any("edited or cut" in problem for problem in self.problems()))

    def test_an_installed_version_that_differs_from_its_pin_fails(self):
        with mock.patch.object(manifests, "installed_version", return_value="0.0.1"):
            found = self.problems()
            self.assertIn("installed version differs from its pin", found[0])
            with self.assertRaisesRegex(LinkgraphError, "differ from their pins"):
                self.case.freeze(self.study, name="second.json")
        self.assertEqual(self.problems(), [])

    def test_a_pin_not_installed_is_recorded_and_does_not_fail(self):
        with open(self.case.tree / "requirements-made-up.txt", "a") as handle:
            handle.write("no-such-distribution-here==1.0\n")
        self.assertEqual(self.problems(), ["the requirement pins changed"])
        made = self.case.freeze(self.study, name="second.json")
        self.assertIsNone(made.record["requirements"]["installed"]["no-such-distribution-here"])
        self.assertEqual(made.record["requirements"]["mismatches"], [])

    def test_edited_criteria_or_manifest_fail(self):
        record = json.loads(self.case.manifest.read_text())
        record["selection"]["value"] = 1.0
        edited = self.case.folder / "edited.json"
        edited.write_text(json.dumps(record))
        with self.assertRaisesRegex(LinkgraphError, "digest"):
            verify_manifest(edited)
        saved = json.loads(self.case.criteria.read_text())
        self.case.criteria.write_text(json.dumps(saved, indent=2))      # same criteria, other bytes
        self.assertIn("the selection criteria file changed", self.problems())

    def test_a_graph_that_stores_no_extraction_identity_is_reported_so(self):
        pinned = read_manifest(self.case.manifest).record["graph_extraction"]
        self.assertIsNone(pinned["conventional"])
        self.assertEqual(pinned["extracted"], {"stored": False, "statements": [manifests.NO_IDENTITY]})

    def with_identity(self, name: str) -> "Study":
        study = file_study(self.market, self.case.folder / name)
        documents = [row[0] for row in study.extracted.db.execute("SELECT id FROM documents ORDER BY id")]
        for document in documents:
            study.extracted.record_extraction(document, Extraction("rules", "0" * 64, None, "load", "1" * 64),
                                              datetime(2026, 11, 28, tzinfo=timezone.utc))
        study.extracted.db.commit()
        return study

    def test_the_stored_extraction_identity_is_pinned_and_a_change_to_it_fails(self):
        study = self.with_identity("identified.sqlite")
        made = self.case.freeze(study, name="second.json")
        pinned = made.record["graph_extraction"]["extracted"]
        self.assertTrue(pinned["stored"])
        self.assertEqual([(i["extractor"], i["rules_sha256"], i["recorded"]) for i in pinned["identities"]],
                         [("rules", "0" * 64, "load")])
        self.assertEqual(pinned["statements"], [manifests.AT_LOAD])
        self.assertEqual(manifest_problems(made.path, study=study)[1], [])
        when = datetime(2026, 1, 1, tzinfo=timezone.utc)
        study.extracted.document("late", when, when, when, availability_observed=False)
        study.extracted.record_extraction("late", Extraction("hybrid", "2" * 64, "code-000000000000", "extraction"), when)
        study.extracted.db.commit()
        found = manifest_problems(made.path, study=study)[1]
        self.assertIn("the extracted graph's stored extraction identity differs from the manifest's", found)
        self.assertIn("the study's graph extraction identity is not the one the manifest pinned", found)

    def test_another_graph_with_another_identity_in_the_study_fails(self):
        self.assertNotIn("the study's graph extraction identity is not the one the manifest pinned",
                         self.problems(self.study))
        self.assertIn("the study's graph extraction identity is not the one the manifest pinned",
                      self.problems(replace(self.study, extracted=self.with_identity("other.sqlite").extracted)))

    def test_a_manifest_from_before_graph_extraction_was_pinned_fails(self):
        record = json.loads(self.case.manifest.read_text())
        del record["digest"], record["graph_extraction"]
        older = self.case.folder / "older.json"
        older.write_text(json.dumps({**record, "digest": digest_of(record)}))
        self.assertIn("the manifest pins no graph extraction identity; it was made before graphs stored one",
                      manifest_problems(older)[1])

    def test_a_study_on_another_panel_is_refused(self):
        other = Study(replace(self.study.panel, source="another made-up source", synthetic=True), self.study.securities,
                      extracted=self.study.extracted)
        with self.assertRaisesRegex(LinkgraphError, "another panel"):
            self.case.freeze(other, name="second.json")


@unittest.skipIf(np is None, "needs numpy")
class Real(unittest.TestCase):
    """A synthetic market relabelled as real, evaluated as if frozen, since the guard refuses real days before it."""

    @classmethod
    def setUpClass(cls):
        cls.market = synthetic_market(firms=40, links=90, days=560, seed=4)

    def setUp(self):
        self.held = tempfile.TemporaryDirectory()
        self.folder = Path(self.held.name)
        self.tree = small_tree(self.folder)
        made_up = file_study(self.market, self.folder / "graph.sqlite")
        self.study = replace(made_up, panel=replace(made_up.panel, synthetic=False))
        self.criteria = self.folder / "criteria.json"
        save_criteria(Criteria("E3", "rank_ic.mean", "train"), self.criteria)
        self.log = self.folder / "variants.jsonl"
        # Real returns are read only after the freeze, so the evaluation that makes the selection runs as if frozen.
        with mock.patch.object(spec, "FROZEN", True):
            self.selection = select([evaluate(self.study, Variant(), log=self.log)], self.criteria, log=self.log)

    def tearDown(self):
        self.held.cleanup()

    def create(self, study, name="manifest.json"):
        return create_manifest(self.folder / name, study, self.selection, criteria=self.criteria, root=self.tree)

    @mock.patch.object(spec, "FROZEN", False)      # the draft state, before the sign-off of 3 December 2026
    def test_refused_while_the_specification_is_not_frozen(self):
        self.assertFalse(spec.FROZEN)
        with self.assertRaisesRegex(LinkgraphError, "not frozen"):
            self.create(self.study)
        self.assertFalse((self.folder / "manifest.json").exists())

    def test_once_frozen_it_needs_a_database_file_and_fails_again_if_the_freeze_is_undone(self):
        with mock.patch.object(spec, "FROZEN", True):
            in_memory = replace(self.study, extracted=self.market.store)
            with self.assertRaisesRegex(LinkgraphError, "database file"):
                self.create(in_memory)
            made = self.create(self.study)
            self.assertFalse(made.synthetic)
            self.assertTrue(made.record["spec_frozen"])
            self.assertEqual(manifest_problems(made.path, study=self.study)[1], [])
        with mock.patch.object(spec, "FROZEN", False):
            self.assertIn("the manifest is not synthetic and RESEARCH.md is not frozen", manifest_problems(made.path)[1])


@unittest.skipIf(np is None, "needs numpy")
class RealPackage(unittest.TestCase):
    """Reads the linkgraph package; writes nothing."""

    def test_every_python_file_of_the_package_is_pinned_in_order(self):
        sources = pipeline_sources()
        package = manifests.PACKAGE
        on_disk = sorted(path.relative_to(package).as_posix() for path in package.rglob("*.py")
                         if "__pycache__" not in path.parts)
        self.assertEqual(list(sources), on_disk)
        for pinned in ("__init__.py", "annotation/verify_corpus.py", "questions/routing.py", "search/bm25.py",
                       "annotation/runbook.py", "validation/manifest.py"):
            self.assertIn(pinned, sources)
        self.assertFalse(any(name.startswith("tests/") or not name.endswith(".py") for name in sources))

    def test_the_extraction_model_is_not_declared(self):
        found = extraction_declarations()
        self.assertIsNone(found["model"])
        from linkgraph.extract import llm_arm
        self.assertEqual(found["files"]["extract/llm_arm.py"]["PROMPT_VERSION"], llm_arm.PROMPT_VERSION)
        self.assertRegex(llm_arm.PROMPT_VERSION, r"^relations-[0-9a-f]{12}$")
        self.assertEqual(found["files"]["extract/llm_arm.py"]["MAX_OUTPUT"], 1200)
        self.assertIn("--model", found["not_recorded"][0])
        self.assertIn("graph_extraction", found["not_recorded"][3])


if __name__ == "__main__":
    unittest.main()
