import tempfile
import unittest
from pathlib import Path

from tests.smoke_imports import module_names


class ModuleNamesTest(unittest.TestCase):
    def test_files_in_folders_without_an_init_are_left_out(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "pkg"
            for path in ("__init__.py", "a.py", "sub/__init__.py", "sub/b.py", "data/run.py", "sub/data/run.py"):
                (package / path).parent.mkdir(parents=True, exist_ok=True)
                (package / path).write_text("")
            self.assertEqual(module_names(package), ["pkg", "pkg.a", "pkg.sub", "pkg.sub.b"])


if __name__ == "__main__":
    unittest.main()
