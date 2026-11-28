"""The section audit beside the loader, every SEC response coming from made-up pages and edgartools replaced by hand-made
hints, so it runs without edgartools."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linkgraph import filing as _filing
from linkgraph.core.errors import LinkgraphError
from linkgraph.documents import loader
from linkgraph.structured import audit, edgartools, sections
from linkgraph.structured.edgartools import SectionHints

from .test_structured_sections import ALL, OPENINGS, RECORD, hint, pages

ENTITY = {"cik": "0000000001", "ticker": "EX", "company_name": "Example Devices Inc"}
DIFFERING = (hint("part_ii_item_7", "7", "i8", opening=OPENINGS["8"]),)       # Item 7 named where Item 8 starts


def narrative_state(loaded) -> tuple:
    """Everything of a loaded narrative that a citation or a stored identifier rests on."""
    result = loaded.result
    return (result.digest, result.ruleset, result.status, tuple(result.notes), tuple(loaded.notes),
            tuple((d.source.name, d.content_sha256, d.digest) for d in loaded.documents),
            tuple((p.narrative_id, p.section_key, p.section_role, tuple(p.heading_path), p.document, p.start, p.end, p.kind,
                   p.text, tuple(p.source_block_ids)) for p in result.blocks),
            tuple((s.key, s.document, s.start_order, s.start_block_id, s.method) for s in result.sections))


class Audit(unittest.TestCase):
    def setUp(self):
        loader.clear_cache()
        self.addCleanup(loader.clear_cache)
        patch = mock.patch("linkgraph.sources.sec.transport.http_get", side_effect=lambda url, **_: pages()[url])
        patch.start()
        self.addCleanup(patch.stop)

    def hinted(self, hints=ALL):
        patch = mock.patch.object(sections._edgartools, "section_hints",
                                  return_value=SectionHints("edgartools", "6.4.0", "10-K", tuple(hints), (("lxml", "6.2.0"),)))
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_audit_is_the_loaders_own_fields_with_the_join_beside_them(self):
        self.hinted()
        found = audit.section_audit(RECORD)
        header = _filing._filing_header(ENTITY, RECORD, loader.load(RECORD))
        self.assertEqual({key: found[key] for key in ("filing", "ruleset", "status", "digest", "sources", "notes")},
                         {key: header[key] for key in ("filing", "ruleset", "status", "digest", "sources", "notes")})
        self.assertEqual(found["section_join"], sections.join_filing(RECORD).to_mapping())
        self.assertEqual((found["section_join"]["mapper"], found["section_join"]["document"], found["audit_notes"]),
                         (sections.MAPPER, "x.htm", []))

    def test_the_narrative_is_the_same_whether_or_not_the_audit_runs(self):
        self.hinted(DIFFERING)
        alone = narrative_state(loader.load(RECORD))
        loader.clear_cache()
        found = audit.section_audit(RECORD)
        self.assertIn("section_start_differs", [warning["code"] for warning in found["section_join"]["warnings"]])
        loaded = loader.load(RECORD)
        self.assertEqual(narrative_state(loaded), alone)
        audit.section_audit(RECORD)
        self.assertIs(loader.load(RECORD), loaded)
        self.assertEqual(narrative_state(loaded), alone)
        self.assertEqual(found["digest"], alone[0])

    def test_the_join_names_blocks_and_carries_no_passage(self):
        self.hinted()
        written = json.dumps(audit.section_audit(RECORD)["section_join"])
        join = json.loads(written)
        self.assertFalse([p.narrative_id for p in loader.load(RECORD).result.blocks if p.narrative_id in written])
        self.assertEqual({key for row in join["rows"] for key in row} & {"narrative_id", "text", "quote"}, set())

    def test_without_edgartools_the_loaders_fields_come_back_with_a_note(self):
        with mock.patch.object(sections._edgartools, "section_hints", return_value=SectionHints("edgartools", "6.4.0", "10-K", ALL)):
            joined = audit.section_audit(RECORD)
        loader.clear_cache()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = mock.patch.dict(os.environ, {"EDGAR_LOCAL_DATA_DIR": f"{folder.name}/data", "EDGAR_CACHE_DIR": f"{folder.name}/cache"})
        environment.start()
        self.addCleanup(environment.stop)
        with mock.patch.object(edgartools.importlib, "import_module", side_effect=ImportError("No module named 'edgar'")):
            found = audit.section_audit(RECORD)
        self.assertIsNone(found["section_join"])
        self.assertEqual(len(found["audit_notes"]), 1)
        self.assertIn("edgartools is not installed", found["audit_notes"][0])
        self.assertEqual({key: value for key, value in found.items() if key not in ("section_join", "audit_notes")},
                         {key: value for key, value in joined.items() if key not in ("section_join", "audit_notes")})

    def test_any_other_refusal_of_the_structured_branch_is_raised(self):
        with mock.patch.object(sections._edgartools, "section_hints", side_effect=LinkgraphError("edgartools 6.5.0 is installed")):
            with self.assertRaisesRegex(LinkgraphError, "6.5.0"):
                audit.section_audit(RECORD)

    def test_the_command_writes_the_audit_of_the_filing_it_looks_up(self):
        self.hinted()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        out = Path(folder.name) / "audit.json"
        with mock.patch.object(audit, "resolve_entity", return_value=ENTITY) as resolved, \
                mock.patch.object(audit, "lookup_filing", return_value=RECORD) as looked_up:
            self.assertEqual(audit.main(["--accession", RECORD["accession"], "--cik", "1", "--out", str(out)]), 0)
        resolved.assert_called_once_with(None, "1")
        looked_up.assert_called_once_with(ENTITY, RECORD["accession"], "10-K", None, True)
        self.assertEqual(json.loads(out.read_text()), json.loads(json.dumps({"entity": ENTITY, **audit.section_audit(RECORD)})))


if __name__ == "__main__":
    unittest.main()
