"""Publisher files pinned by digest: a revision is taken only on request, and a changed file is never read."""

import tempfile
import unittest
from pathlib import Path

from linkgraph.core.errors import LinkgraphError
from linkgraph.sources import pinned


class PinnedTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())

    def test_a_recorded_file_reads_back(self):
        pinned.record(self.folder, "list.csv", b"a,b\n", "https://example.test/list.csv")
        self.assertEqual(pinned.read(self.folder / "list.csv"), b"a,b\n")

    def test_the_same_bytes_again_keep_their_first_fetch_time(self):
        first = pinned.record(self.folder, "list.csv", b"a\n", "https://example.test/list.csv")
        again = pinned.record(self.folder, "list.csv", b"a\n", "https://example.test/list.csv")
        self.assertEqual(again["fetched_at"], first["fetched_at"])

    def test_a_revision_is_refused_unless_repinned(self):
        pinned.record(self.folder, "list.csv", b"a\n", "https://example.test/list.csv")
        with self.assertRaisesRegex(LinkgraphError, "changed it"):
            pinned.record(self.folder, "list.csv", b"b\n", "https://example.test/list.csv")
        self.assertEqual(pinned.read(self.folder / "list.csv"), b"a\n")
        pinned.record(self.folder, "list.csv", b"b\n", "https://example.test/list.csv", repin=True)
        self.assertEqual(pinned.read(self.folder / "list.csv"), b"b\n")

    def test_an_edited_or_unpinned_file_is_not_read(self):
        (self.folder / "loose.csv").write_bytes(b"x")
        with self.assertRaisesRegex(LinkgraphError, "not pinned"):
            pinned.read(self.folder / "loose.csv")
        pinned.record(self.folder, "list.csv", b"a\n", "https://example.test/list.csv")
        (self.folder / "list.csv").write_bytes(b"edited\n")
        with self.assertRaisesRegex(LinkgraphError, "changed after it was fetched"):
            pinned.read(self.folder / "list.csv")


if __name__ == "__main__":
    unittest.main()
