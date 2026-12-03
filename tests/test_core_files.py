import tempfile
import unittest
from pathlib import Path

from linkgraph.core.files import write_atomically


class WriteAtomicallyTest(unittest.TestCase):
    def test_writes_into_a_new_folder_and_leaves_no_partial_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "new" / "data.json"
            write_atomically(path, b"one")
            write_atomically(path, b"two")
            self.assertEqual((path.read_bytes(), sorted(p.name for p in path.parent.iterdir())), (b"two", ["data.json"]))


if __name__ == "__main__":
    unittest.main()
