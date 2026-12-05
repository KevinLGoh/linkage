"""The candidate universe: the SIC seed and the registrants its links resolve to. Offline, on made-up histories and links."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linkgraph.annotation import universe


def history(cik, name, sic):
    return {"cik": cik, "name": name, "sic": sic, "sicDescription": f"code {sic}", "filings": {"recent": {}}}


HISTORIES = [history("0000000001", "CHIPCO INC", "3674"), history("0000000002", "OLDCHIP CORP", "3674"),
             history("0000000003", "TOOLMAKER INC", "3559"), history("0000000004", "PHONECO INC", "3663")]


def link(issuer_cik, issuer, counterparty, role, on="2015-02-01"):
    return {"issuer_cik": issuer_cik, "issuer": issuer, "counterparty": counterparty, "role": role, "filing_date": on}


LINKS = {
    "chipco_2015": {"links": [link("0000000001", "CHIPCO INC", "Toolmaker, Inc.", "supplier"),
                              link("0000000001", "CHIPCO INC", "Phoneco", "customer", "2014-02-01"),
                              link("0000000001", "CHIPCO INC", "Rival Semis", "competitor"),
                              link("0000000001", "CHIPCO INC", "Chipco Asia Pte", "subsidiary"),
                              link("0000000001", "CHIPCO INC", "Unknown Buyer", "customer")]},
    "oldchip_2010": {"links": [link("0000000002", "OLDCHIP CORP", "Chipco", "customer")]},
    # Not a seed issuer: its links add no one.
    "phoneco_2015": {"links": [link("0000000004", "PHONECO INC", "Glass Maker", "supplier")]},
}
RESOLVED = {("toolmaker",): ("0000000003", "TOOLMAKER INC"), ("phoneco",): ("0000000004", "PHONECO INC"),
            ("chipco",): ("0000000001", "CHIPCO INC"), ("glass", "maker"): ("0000000009", "GLASS MAKER")}


def resolve(key, entry):
    return RESOLVED.get(key, ("", ""))


class UniverseTest(unittest.TestCase):
    def setUp(self):
        self.words = mock.patch.object(universe, "words", lambda name: tuple(
            w for w in name.lower().replace(",", " ").replace(".", " ").split() if w not in ("inc", "corp")))
        self.words.start()
        self.addCleanup(self.words.stop)

    def test_the_seed_is_every_saved_registrant_with_the_seed_code(self):
        self.assertEqual(set(universe.seed(HISTORIES)), {"0000000001", "0000000002"})
        self.assertEqual(universe.SEED_SIC, "3674")

    def test_customers_and_suppliers_named_by_the_seed_that_resolve_join_it(self):
        found = universe.candidate_universe(HISTORIES, LINKS, resolve)
        rows = {r["cik"]: r for r in found["registrants"]}
        self.assertEqual(sorted(rows), ["0000000001", "0000000002", "0000000003", "0000000004"])
        self.assertEqual(rows["0000000003"]["why"], ["named as supplier by CHIPCO INC (0000000001)"])
        self.assertEqual((rows["0000000004"]["sic"], rows["0000000004"]["name"]), ("3663", "PHONECO INC"))
        self.assertEqual(rows["0000000001"]["why"], ["seed: SIC 3674", "named as customer by OLDCHIP CORP (0000000002)"])
        self.assertEqual((found["seed"], found["added"], found["unresolved_names"]), (2, 2, 1))

    def test_the_cli_writes_the_candidates_for_review(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "subs").mkdir()
            for h in HISTORIES:
                (root / "subs" / f"CIK{h['cik']}.json").write_text(json.dumps(h), encoding="utf-8")
            (root / "links.json").write_text(json.dumps(LINKS), encoding="utf-8")
            with mock.patch.object(universe, "sec_resolver", return_value=resolve), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(universe.main(["--links", str(root / "links.json"), "--submissions", str(root / "subs"),
                                                "--out", str(root / "out.json")]), 0)
            written = json.loads((root / "out.json").read_text(encoding="utf-8"))
        self.assertEqual(written["seed_sic"], "3674")
        self.assertEqual(len(written["registrants"]), 4)

    def test_another_sic_seeds_from_that_code_and_writes_its_own_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "subs").mkdir()
            for h in HISTORIES:
                (root / "subs" / f"CIK{h['cik']}.json").write_text(json.dumps(h), encoding="utf-8")
            (root / "links.json").write_text(json.dumps(LINKS), encoding="utf-8")
            with mock.patch.object(universe, "sec_resolver", return_value=resolve), \
                    mock.patch.object(universe, "ROOT", root), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(universe.main(["--links", str(root / "links.json"), "--submissions", str(root / "subs"),
                                                "--sic", "3663"]), 0)
            written = json.loads((root / "universe_candidates_sic3663.json").read_text(encoding="utf-8"))
        self.assertEqual(written["seed_sic"], "3663")
        self.assertEqual([r["cik"] for r in written["registrants"] if any(w.startswith("seed") for w in r["why"])],
                         ["0000000004"])

    def test_a_sic_that_is_not_four_digits_is_refused(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            universe.main(["--links", "links.json", "--sic", "36"])


if __name__ == "__main__":
    unittest.main()
