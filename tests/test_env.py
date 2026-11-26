"""Reading settings from a .env file."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linkgraph.core.env import load_dotenv


class LoadDotenvTest(unittest.TestCase):
    def _file(self, text: str) -> Path:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "settings.env"
        path.write_text(text, encoding="utf-8")
        return path

    def test_sets_values_and_skips_comments(self):
        path = self._file('# a comment\n\nSEC_USER_AGENT="Name name@example.com"\nexport SEC_MAX_RPS=2\nNOT A SETTING\n'
                          "LINKGRAPH_CACHE='/tmp/x'\n")
        with mock.patch.dict(os.environ, {}, clear=True):
            load_dotenv(path)
            self.assertEqual(os.environ["SEC_USER_AGENT"], "Name name@example.com")
            self.assertEqual(os.environ["SEC_MAX_RPS"], "2")
            self.assertEqual(os.environ["LINKGRAPH_CACHE"], "/tmp/x")
            self.assertEqual(set(os.environ), {"SEC_USER_AGENT", "SEC_MAX_RPS", "LINKGRAPH_CACHE"})

    def test_environment_wins(self):
        path = self._file("SEC_MAX_RPS=2\n")
        with mock.patch.dict(os.environ, {"SEC_MAX_RPS": "7"}, clear=True):
            load_dotenv(path)
            self.assertEqual(os.environ["SEC_MAX_RPS"], "7")

    def test_first_file_wins(self):
        first, second = self._file("SEC_MAX_RPS=1\n"), self._file("SEC_MAX_RPS=3\nLINKGRAPH_CACHE_TTL=60\n")
        with mock.patch.dict(os.environ, {}, clear=True):
            load_dotenv(first, second)
            self.assertEqual(os.environ["SEC_MAX_RPS"], "1")
            self.assertEqual(os.environ["LINKGRAPH_CACHE_TTL"], "60")

    def test_missing_file_is_skipped(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            load_dotenv(Path("/nonexistent/.env"))
            self.assertEqual(dict(os.environ), {})


if __name__ == "__main__":
    unittest.main()
