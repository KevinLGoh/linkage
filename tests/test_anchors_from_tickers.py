"""An anchor file written from tickers, on a made-up copy of SEC's ticker list. Offline."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linkgraph.annotation import anchors_from_tickers as tool
from linkgraph.annotation.fetch_semis import ANCHORS, Anchor, load_anchors
from linkgraph.core.errors import LinkgraphError

LISTED = {"0": {"cik_str": 37996, "ticker": "F", "title": "FORD MOTOR CO"},
          "1": {"cik_str": 1467858, "ticker": "GM", "title": "General Motors Co"},
          "2": {"cik_str": 1067983, "ticker": "BRK-B", "title": "BERKSHIRE HATHAWAY INC"},
          "3": {"cik_str": 1652044, "ticker": "GOOGL", "title": "Alphabet Inc."},
          "4": {"cik_str": 1652044, "ticker": "GOOG", "title": "Alphabet Inc."},
          "5": {"cik_str": 1, "ticker": "BRK.B", "title": "SOMEONE ELSE"},
          "6": {"cik_str": int(ANCHORS[0].cik) + 1, "ticker": ANCHORS[0].key.upper(), "title": "A NEWER REGISTRANT"}}


class AnchorsTest(unittest.TestCase):
    def test_each_ticker_gives_a_key_a_padded_cik_and_the_title_in_the_order_given(self):
        found = tool.anchors_for(["gm", "F", "BRK-B", "F"], LISTED, "maker")
        self.assertEqual(found, (Anchor("gm", "maker", "0001467858", "General Motors Co"),
                                 Anchor("f", "maker", "0000037996", "FORD MOTOR CO"),
                                 Anchor("brk_b", "maker", "0001067983", "BERKSHIRE HATHAWAY INC")))

    def test_every_missing_ticker_is_named(self):
        with self.assertRaisesRegex(LinkgraphError, "ZZZ, QQQ"):
            tool.anchors_for(["F", "ZZZ", "QQQ"], LISTED)

    def test_two_tickers_of_one_registrant_or_one_key_are_refused(self):
        with self.assertRaisesRegex(LinkgraphError, "GOOGL and GOOG give the same registrant"):
            tool.anchors_for(["GOOGL", "GOOG"], LISTED)
        with self.assertRaisesRegex(LinkgraphError, "BRK-B and BRK.B give the same key"):
            tool.anchors_for(["BRK-B", "BRK.B"], LISTED)


class MainTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.tickers = self.root / "sec_names" / "company_tickers.json"
        self.tickers.parent.mkdir()
        self.tickers.write_text(json.dumps(LISTED), encoding="utf-8")
        for name, value in (("ROOT", self.root), ("TICKERS", self.tickers)):
            patch = mock.patch.object(tool, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = tool.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_the_file_written_is_one_load_anchors_reads(self):
        out = self.root / "cars.json"
        code, printed, _ = self.run_main("F", "GM", "--out", str(out), "--role", "maker")
        self.assertEqual(code, 0)
        self.assertEqual([a.key for a in load_anchors(out)], ["f", "gm"])
        self.assertIn("2 anchor(s) written", printed)

    def test_nothing_is_written_when_a_ticker_is_missing(self):
        out = self.root / "cars.json"
        code, _, err = self.run_main("F", "NOPE", "--out", str(out))
        self.assertEqual((code, out.exists()), (1, False))
        self.assertIn("Nothing written. not in SEC's ticker list: NOPE", err)

    def test_a_key_a_frozen_set_holds_under_another_cik_is_refused(self):
        out = self.root / "chips.json"
        code, _, err = self.run_main(ANCHORS[0].key, "--out", str(out))
        self.assertEqual((code, out.exists()), (1, False))
        self.assertIn("already", err)

    def test_a_key_another_corpus_holds_under_another_cik_is_refused(self):
        (self.root / "corpus_trucks_manifest.json").write_text(json.dumps(
            {"slots": {"f_2020": {"anchor": "f", "cik": "0000000009"}}}), encoding="utf-8")
        code, _, err = self.run_main("F", "--out", str(self.root / "cars.json"))
        self.assertEqual(code, 1)
        self.assertIn("f (0000037996, already 0000000009)", err)

    def test_an_unsaved_ticker_list_says_how_to_save_it(self):
        self.tickers.unlink()
        code, _, err = self.run_main("F", "--out", str(self.root / "cars.json"))
        self.assertEqual(code, 1)
        self.assertIn("resolve_semis --fetch", err)

    def test_an_existing_file_is_never_replaced(self):
        out = self.root / "cars.json"
        out.write_text("hand edits", encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            tool.main(["F", "--out", str(out)])
        self.assertEqual(out.read_text(encoding="utf-8"), "hand edits")

    def test_fetch_saves_the_list_first(self):
        fetched = []

        def http_get(url, use_cache=True):
            fetched.append(url)
            return json.dumps(LISTED).encode()
        self.tickers.unlink()
        from linkgraph.sources.sec import transport
        with mock.patch.object(transport, "http_get", http_get):
            code, _, _ = self.run_main("F", "--out", str(self.root / "cars.json"), "--fetch")
        self.assertEqual((code, fetched), (0, ["https://www.sec.gov/files/company_tickers.json"]))
        self.assertTrue(self.tickers.exists())


if __name__ == "__main__":
    unittest.main()
