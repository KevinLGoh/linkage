"""Saving the SEC histories the resolution sheet needs, through the transport's patch seam, into a temporary directory. Every
registrant here is made up."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linkgraph.annotation import fetch_histories, resolve_semis
from linkgraph.core.errors import LinkgraphError
from linkgraph.sources.sec import transport

CORPUS = "0000000100"
ZEPHYR, QUILLON, ORBITAL_INC, ORBITAL_LTD, UNRELATED = "0000000201", "0000000202", "0000000203", "0000000204", "0000000205"
ZEPHYR_OUTSIDE, NIMBUS_PAST = "0000000301", "0000000302"
LOOKUP = [("CORPUS CO", CORPUS), ("ZEPHYR WIDGETS INC", ZEPHYR), ("QUILLON PARTS CORP", QUILLON), ("ORBITAL GADGETS INC", ORBITAL_INC),
          ("ORBITAL GADGETS LTD", ORBITAL_LTD), ("UNRELATED CORP", UNRELATED), ("ZEPHYR WIDGETS CO /XX/", ZEPHYR_OUTSIDE),
          ("NIMBUS DEVICES INC", NIMBUS_PAST)]
LISTED = (CORPUS, ZEPHYR, QUILLON, ORBITAL_INC, ORBITAL_LTD, UNRELATED)
MENTIONED = ("Zephyr Widgets", "Quillon Parts", "Orbital Gadgets", "Nimbus Devices")
AGENT = {"SEC_USER_AGENT": "Test Runner test@example.com"}


def history(cik: str, name: str) -> dict:
    return {"cik": cik, "name": name, "formerNames": [], "filings": {"recent": {"form": ["10-K"], "filingDate": ["2020-02-01"]}, "files": []}}


class Fixture(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.names = self.root / "names"
        (self.names / "submissions").mkdir(parents=True)
        for target, value in (("ROOT", self.root), ("NAMES", self.names)):
            patcher = mock.patch.object(resolve_semis, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        (self.root / resolve_semis.MANIFEST_NAME).write_text(json.dumps({"slots": {"s": {"cik": CORPUS}}}))
        (self.names / "cik-lookup-data.txt").write_text("".join(f"{n}:{c}:\n" for n, c in LOOKUP), encoding="latin-1")
        tickers = {str(i): {"cik_str": int(cik), "ticker": f"T{i}", "title": ""} for i, cik in enumerate(LISTED)}
        (self.names / "company_tickers.json").write_text(json.dumps(tickers))
        links = [{"counterparty": name, "role": "customer", "filing_date": "2021-03-01"} for name in MENTIONED]
        links.append({"counterparty": "Subco Holdings", "role": "subsidiary", "filing_date": "2021-03-01"})
        (self.root / "semis_all_links.json").write_text(json.dumps({"x_2021": {"links": links}}))
        self.save(QUILLON, history(QUILLON, "QUILLON PARTS CORP"))
        self.save(NIMBUS_PAST, history(NIMBUS_PAST, "NIMBUS DEVICES INC"))
        self.requested = []

    def save(self, cik, body):
        (self.names / "submissions" / f"CIK{cik}.json").write_text(json.dumps(body))

    def saved(self):
        return sorted(p.name for p in (self.names / "submissions").iterdir())

    def http_get(self, failing=(), bodies=None):
        def get(url, use_cache=True):
            transport.assert_sec_url(url)
            self.requested.append(url)
            cik = url.rsplit("CIK", 1)[1].removesuffix(".json")
            if cik in failing:
                raise LinkgraphError(f"Not found: {url}")
            return (bodies or {}).get(cik) or json.dumps(history(cik, "MADE UP")).encode()
        return get

    def run_main(self, *argv, environ=AGENT, get=None):
        out = io.StringIO()
        get = get or self.http_get()
        with mock.patch.object(transport, "http_get", get), mock.patch.dict(os.environ, environ, clear=True), \
                contextlib.redirect_stdout(out):
            code = fetch_histories.main(list(argv))
        return code, out.getvalue()


class ListTest(Fixture):
    def test_list_names_the_candidates_without_a_history_and_fetches_nothing(self):
        code, out = self.run_main("--list")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.requested, [])
        self.assertIn("4 names in semis_all_links.json; 5 candidate registrant(s), 3 without a saved history, for 2 name(s).", out)
        listed = [line.split()[0] for line in out.splitlines() if line.startswith("  ")]
        self.assertEqual(listed, [ZEPHYR, ORBITAL_INC, ORBITAL_LTD])
        self.assertIn("1 registrant(s) outside the candidate pool went by one of the names, 1 without a saved history", out)
        code, out = self.run_main("--list", "--outside")
        self.assertIn(f"  {ZEPHYR_OUTSIDE}  Zephyr Widgets", out)
        self.assertEqual(self.requested, [])

    def test_the_candidates_are_the_ones_eval_sheets_checks(self):
        from linkgraph.annotation import eval_sheets
        found = eval_sheets.all_mentions(json.loads((self.root / "semis_all_links.json").read_text()))
        _, record = eval_sheets.resolve_with_current_code(found)
        blocked = sorted({c for ciks in record["candidates_without_history"].values() for c in ciks})
        candidates, _ = fetch_histories.registrants(set(fetch_histories.names_in(self.root / "semis_all_links.json")))
        self.assertEqual(fetch_histories.without_history(candidates), blocked)


class FetchTest(Fixture):
    def test_fetch_saves_each_missing_history_and_reports_a_failure(self):
        before = (self.names / "submissions" / f"CIK{QUILLON}.json").read_bytes()
        code, out = self.run_main("--fetch", get=self.http_get(failing={ORBITAL_LTD}))
        self.assertEqual(code, 1, out)
        self.assertEqual(self.requested, [resolve_semis.SUBMISSIONS_URL.format(cik=c) for c in (ZEPHYR, ORBITAL_INC, ORBITAL_LTD)])
        self.assertEqual(self.saved(), [f"CIK{c}.json" for c in (ZEPHYR, QUILLON, ORBITAL_INC, NIMBUS_PAST)])
        self.assertEqual((self.names / "submissions" / f"CIK{QUILLON}.json").read_bytes(), before)
        self.assertIn("Saved 2 of 3 histories", out)
        self.assertIn(f"failed {ORBITAL_LTD}: Not found", out)
        self.assertEqual(json.loads((self.names / "submissions" / f"CIK{ZEPHYR}.json").read_text())["cik"], ZEPHYR)
        self.requested.clear()
        code, out = self.run_main("--list")
        self.assertIn("1 without a saved history", out)
        code, out = self.run_main("--fetch")
        self.assertEqual((code, self.requested), (0, [resolve_semis.SUBMISSIONS_URL.format(cik=ORBITAL_LTD)]))
        self.assertIn("0 without a saved history", self.run_main("--list")[1])

    def test_outside_fetches_the_registrants_outside_the_pool_too(self):
        code, out = self.run_main("--fetch", "--outside")
        self.assertEqual(code, 0, out)
        self.assertIn(resolve_semis.SUBMISSIONS_URL.format(cik=ZEPHYR_OUTSIDE), self.requested)
        self.assertIn(f"CIK{ZEPHYR_OUTSIDE}.json", self.saved())

    def test_a_body_that_is_not_the_registrants_history_is_not_saved(self):
        bodies = {ZEPHYR: b"[]", ORBITAL_INC: json.dumps(history("0000009999", "OTHER")).encode(), ORBITAL_LTD: b"<html>"}
        code, out = self.run_main("--fetch", get=self.http_get(bodies=bodies))
        self.assertEqual(code, 1)
        self.assertEqual(self.saved(), [f"CIK{QUILLON}.json", f"CIK{NIMBUS_PAST}.json"])
        self.assertIn("not a submission history", out)
        self.assertIn("the history of CIK 0000009999", out)
        self.assertIn("3 failed", out)

    def test_a_saved_history_is_never_overwritten(self):
        path = self.names / "submissions" / f"CIK{QUILLON}.json"
        before = path.read_bytes()
        with mock.patch.object(transport, "http_get", self.http_get()), self.assertRaises(FileExistsError):
            fetch_histories.save(QUILLON)
        self.assertEqual((path.read_bytes(), self.requested), (before, []))

    def test_fetch_needs_a_user_agent_before_any_request(self):
        code, out = self.run_main("--fetch", environ={})
        self.assertEqual((code, self.requested), (1, []))
        self.assertIn("SEC_USER_AGENT", out)


if __name__ == "__main__":
    unittest.main()
