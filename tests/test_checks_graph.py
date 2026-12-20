"""The checks runner on a small graph built by load.py: rebuilt dated names, counts by check and type, read-only opening."""

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from linkgraph.checks import graph_checks
from linkgraph.checks.entity import NameIndex
from linkgraph.store import Store
from linkgraph.store.temporal import CheckOutcome
from linkgraph.store.load import IssuerName, issuer_names, load

ISSUERS = {"nvidia": ("NVIDIA CORP", "0000000001"), "amd": ("ADVANCED MICRO DEVICES INC", "0000000002")}


def link(slot: str, counterparty: str, role: str, quote: str, status: str = "current") -> dict:
    anchor, year = slot.rsplit("_", 1)
    issuer, cik = ISSUERS[anchor]
    return {"slot": slot, "anchor": anchor, "business": anchor, "issuer": issuer, "issuer_cik": cik, "filing_date": f"{year}-02-20",
            "available_at": f"{year}-02-20T21:30:00+00:00", "counterparty": counterparty, "role": role, "status": status,
            "exposure": "", "quote": quote, "narrative_id": "n1", "source": "ex21" if role == "subsidiary" else "text",
            "source_check": True}


SLOTS = {
    "nvidia_2019": {"links": [link("nvidia_2019", "Dell Inc.", "customer", "Dell Inc. accounted for 12% of revenue."),
                              link("nvidia_2019", "NVIDIA Ltd", "subsidiary", "NVIDIA Ltd United Kingdom"),
                              link("nvidia_2019", "2019", "subsidiary", "2019")]},
    "amd_2019": {"links": [link("amd_2019", "NVIDIA", "competitor", "We compete with NVIDIA and Intel."),
                           link("amd_2019", "Intel", "competitor", "We compete with NVIDIA and Intel.", "proposed")]},
    "amd_2020": {"links": []},
}
ACCEPTANCE = {slot: f"{slot[-4:]}-02-20T21:00:00.000Z" for slot in SLOTS}
CIKS = {slot: ISSUERS[slot.rsplit("_", 1)[0]][1] for slot in SLOTS}


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        load(self.store, SLOTS, ACCEPTANCE, datetime(2026, 11, 28, tzinfo=timezone.utc))

    def test_names_rebuilt_from_the_graph_are_the_loaders(self):
        names = graph_checks.store_issuer_names(self.store.db, CIKS)
        self.assertEqual(set(names.names), set(issuer_names(SLOTS, ACCEPTANCE)))
        self.assertEqual({n.name for n in names.registrant("amd")}, {"ADVANCED MICRO DEVICES INC"})

    def test_counts_by_check_type_and_reason(self):
        report = graph_checks.run(self.store.db, graph_checks.store_issuer_names(self.store.db, CIKS))
        self.assertEqual(report["assertions"], 5)
        entity, temporal = report["checks"]["entity"], report["checks"]["temporal"]
        self.assertEqual(entity["owns"]["outcomes"], {"pass": 1, "fail": 1, "not_checked": 0})
        self.assertEqual(entity["owns"]["reasons"]["name_not_artefact fail name_is_bare_year"], 1)
        self.assertEqual(entity["competes_with"]["reasons"]["business_name_held_on_date pass matched_name_held_on_date"], 1)
        self.assertEqual(temporal["competes_with"]["outcomes"], {"pass": 0, "fail": 1, "not_checked": 1})
        self.assertEqual(temporal["owns"]["outcomes"], {"pass": 0, "fail": 0, "not_checked": 2})
        self.assertEqual(sorted((f["check"], f["counterparty"], tuple(f["reasons"])) for f in report["failures"]),
                         [("entity", "2019", ("name_is_bare_year",)), ("temporal", "Intel", ("rivalry_cannot_be_proposed",))])
        self.assertIn("rivalry_cannot_be_proposed", graph_checks.summary(report))

    def test_the_stored_semantic_verdicts_are_read(self):
        dell = self.store.db.execute("SELECT id FROM assertions WHERE raw_counterparty = 'Dell Inc.'").fetchone()[0]
        self.store.record_check_outcomes([CheckOutcome(dell, "semantic", "code-x", "pass", ("verdict supported", "kind company"),
                                                       model="m", prompt_version="p", checked_at="2026-11-28T00:00:00+00:00")])
        checks = graph_checks.run(self.store.db, None)["checks"]
        self.assertEqual(checks["temporal"]["supplies_to"]["outcomes"], {"pass": 1, "fail": 0, "not_checked": 0})
        self.assertEqual(checks["entity"]["supplies_to"]["reasons"]["counterparty_is_company pass counterparty_is_company"], 1)

    def test_without_names_their_rules_are_not_checked(self):
        report = graph_checks.run(self.store.db, None)
        self.assertEqual(report["checks"]["entity"]["supplies_to"]["outcomes"], {"pass": 0, "fail": 0, "not_checked": 1})
        self.assertEqual(report["checks"]["entity"]["supplies_to"]["reasons"]["resolution_reproduces not_checked no_dated_names"], 1)


class ReadOnlyTest(unittest.TestCase):
    def test_main_reads_a_file_it_cannot_write_and_writes_its_report(self):
        with tempfile.TemporaryDirectory() as folder:
            path, out = Path(folder) / "graph.sqlite", Path(folder) / "report.json"
            store = Store(str(path))
            load(store, SLOTS, ACCEPTANCE, datetime(2026, 11, 28, tzinfo=timezone.utc))
            store.db.close()
            before = path.read_bytes()
            db = graph_checks.open_read_only(path)
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("CREATE TABLE written (x)")
            db.close()
            with redirect_stdout(io.StringIO()) as printed:
                self.assertEqual(graph_checks.main(["--db", str(path), "--out", str(out), "--annotation", folder]), 0)
            self.assertEqual(path.read_bytes(), before)
            self.assertIn("3 documents without a CIK", printed.getvalue())
            self.assertEqual(json.loads(out.read_text())["assertions"], 5)

    def test_a_missing_database_is_never_created(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(FileNotFoundError):
                graph_checks.open_read_only(Path(folder) / "absent.sqlite")
            self.assertFalse((Path(folder) / "absent.sqlite").exists())


class WriteTest(unittest.TestCase):
    """`--write` stores the outcomes the report counts, once per ruleset; the default stays read-only."""

    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.folder = Path(held.name)
        self.path = self.folder / "graph.sqlite"
        store = Store(str(self.path))
        load(store, SLOTS, ACCEPTANCE, datetime(2026, 11, 28, tzinfo=timezone.utc))
        store.db.close()

    def main(self, *extra: str) -> tuple[int, str]:
        with redirect_stdout(io.StringIO()) as printed, redirect_stderr(io.StringIO()) as errors:
            code = graph_checks.main(["--db", str(self.path), "--annotation", str(self.folder), *extra])
        return code, printed.getvalue() + errors.getvalue()

    def test_the_stored_outcomes_are_the_reported_ones(self):
        out = self.folder / "report.json"
        self.assertEqual(self.main("--write", "--out", str(out))[0], 0)
        report = json.loads(out.read_text())
        db = graph_checks.open_read_only(self.path)
        stored = graph_checks.stored_counts(db)
        self.assertEqual(set(stored), {"entity", "temporal"})
        for check, ruleset in graph_checks.RULESETS.items():
            self.assertEqual(stored[check][ruleset], {type: found["outcomes"] for type, found in report["checks"][check].items()})
        failures = {(f["assertion"], f["check"]): f["reasons"] for f in report["failures"]}
        self.assertEqual({(row[0], row[1]): json.loads(row[2]) for row in db.execute(
            "SELECT assertion_id, check_name, reasons FROM check_outcomes WHERE outcome = 'fail'")}, failures)
        digests = dict(db.execute("SELECT DISTINCT check_name, inputs_sha256 FROM check_outcomes").fetchall())
        self.assertEqual(len(digests["entity"]), 64)
        self.assertIsNone(digests["temporal"])
        db.close()
        store = Store(str(self.path))
        intel = store.db.execute("SELECT id FROM assertions WHERE raw_counterparty = 'Intel'").fetchone()[0]
        found = store.check_outcomes(datetime(2020, 1, 1, tzinfo=timezone.utc), assertion_id=intel)
        self.assertEqual([(o.check, o.ruleset, o.outcome) for o in found],
                         [("entity", "entity_v3", "pass"), ("temporal", "temporal_v2", "fail")])
        self.assertEqual(store.check_outcomes(datetime(2019, 1, 1, tzinfo=timezone.utc), assertion_id=intel), [])
        store.db.close()

    def test_a_second_write_of_the_same_rulesets_is_refused_and_writes_nothing(self):
        self.assertEqual(self.main("--write")[0], 0)
        before = self.path.read_bytes()
        code, printed = self.main("--write")
        self.assertEqual(code, 1)
        self.assertIn("already stored", printed)
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_new_ruleset_of_one_check_is_added_beside_the_old_outcomes(self):
        self.assertEqual(self.main("--write")[0], 0)
        db = graph_checks.open_read_only(self.path)
        entity_before = db.execute("SELECT * FROM check_outcomes WHERE check_name = 'entity' ORDER BY id").fetchall()
        db.close()
        with mock.patch.dict(graph_checks.RULESETS, {"temporal": "temporal_next"}):
            code, printed = self.main("--write")
        self.assertEqual(code, 0)
        self.assertIn("entity not written", printed)
        db = graph_checks.open_read_only(self.path)
        self.assertEqual(db.execute("SELECT * FROM check_outcomes WHERE check_name = 'entity' ORDER BY id").fetchall(),
                         entity_before)
        self.assertEqual(dict(db.execute("SELECT ruleset, COUNT(*) FROM check_outcomes WHERE check_name = 'temporal' "
                                         "GROUP BY 1").fetchall()), {"temporal_v2": 5, "temporal_next": 5})
        db.close()

    def test_the_names_digest_takes_open_and_closed_dates_of_one_name(self):
        names = NameIndex([IssuerName("acme", "ACME INC", None, "2015-01-01"), IssuerName("acme", "ACME INC", "2016-01-01")])
        again = NameIndex(list(reversed(names.names)))
        self.assertEqual(graph_checks.names_sha256(names), graph_checks.names_sha256(again))

    def test_writing_needs_the_dated_names_and_the_default_writes_nothing(self):
        before = self.path.read_bytes()
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            graph_checks.main(["--db", str(self.path), "--write", "--no-names"])
        self.assertEqual(self.main()[0], 0)
        self.assertEqual(self.path.read_bytes(), before)

    def test_writing_never_creates_a_database(self):
        with self.assertRaises(FileNotFoundError):
            graph_checks.open_for_writing(self.folder / "absent.sqlite")
        empty = self.folder / "empty.sqlite"
        sqlite3.connect(empty).close()
        with self.assertRaisesRegex(ValueError, "no graph"):
            graph_checks.open_for_writing(empty)


if __name__ == "__main__":
    unittest.main()
