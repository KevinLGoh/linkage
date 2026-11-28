"""The cache of edgartools' readings: what a key names, the round trip, and that the pipeline asks once."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linkgraph import pipeline
from linkgraph.structured import edgartools, hints_cache

from .test_pipeline import hints_for, raw_filing


class HintsCache(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        patch = mock.patch.object(hints_cache, "directory", return_value=self.directory / "hints")
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_key_names_the_text_the_form_the_sections_flag_and_the_versions(self):
        key = hints_cache.key("<p>a</p>", "10-K", True)
        self.assertEqual(key, hints_cache.key("<p>a</p>", "10-K", True))
        others = [hints_cache.key("<p>b</p>", "10-K", True), hints_cache.key("<p>a</p>", "10-Q", True), hints_cache.key("<p>a</p>", "10-K", False)]
        with mock.patch.object(edgartools, "PINNED_VERSION", "9.9.9"):
            others.append(hints_cache.key("<p>a</p>", "10-K", True))
        self.assertEqual(len({key, *others}), 5)

    def test_hints_come_back_as_they_went_in(self):
        hints = hints_for(raw_filing())
        self.assertTrue(hints_cache.save("k", hints))
        self.assertEqual(hints_cache.load("k"), hints)
        self.assertTrue(hints_cache.save("exhibit", (None, hints[1])))
        self.assertEqual(hints_cache.load("exhibit"), (None, hints[1]))
        self.assertIsNone(hints_cache.load("absent"))

    def test_a_damaged_entry_is_no_entry(self):
        (self.directory / "hints").mkdir(parents=True)
        (self.directory / "hints" / "bad.json").write_text("{not json")
        self.assertIsNone(hints_cache.load("bad"))

    def test_a_cache_that_cannot_be_written_is_no_error(self):
        with mock.patch.object(hints_cache, "directory", return_value=Path("/dev/null/nowhere")):
            self.assertFalse(hints_cache.save("k", hints_for(raw_filing())))

    def test_the_pipeline_asks_edgartools_once_for_a_document_and_never_keeps_a_failure(self):
        raw = raw_filing()
        with mock.patch.object(edgartools, "document_hints", return_value=hints_for(raw)) as asked:
            first = pipeline.read_document(raw, "a10k.htm", "10-K", cache=True)
            second = pipeline.read_document(raw, "a10k.htm", "10-K", cache=True)
            pipeline.read_document(raw, "a10k.htm", "10-K")
        self.assertEqual(asked.call_count, 2)       # once for the two cached reads, once for the read that asked for no cache
        self.assertEqual(first.sections.digest, second.sections.digest)
        other = raw.replace(b"FORM 10-K", b"FORM 10-K405")
        with mock.patch.object(edgartools, "document_hints", side_effect=ValueError("no tree")) as failed:
            pipeline.read_document(other, "a10k.htm", "10-K", cache=True)
            pipeline.read_document(other, "a10k.htm", "10-K", cache=True)
        self.assertEqual(failed.call_count, 2)


if __name__ == "__main__":
    unittest.main()
