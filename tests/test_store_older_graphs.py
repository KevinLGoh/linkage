"""A graph built by the schema committed before check outcomes and extraction identity were stored: every reader gets "none
stored", opening it changes nothing, and the writers add the new tables beside the old ones without a rebuild."""

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

from linkgraph.checks import graph_checks
from linkgraph.store import Store
from linkgraph.store.temporal import CheckOutcome, Extraction, extraction_identity, read_check_outcomes
from tests.test_checks_graph import ACCEPTANCE, SLOTS

# temporal.SCHEMA as committed before the new tables, copied so this test keeps an old graph however SCHEMA changes.
OLD_SCHEMA = """
CREATE TABLE relationships (
    id INTEGER PRIMARY KEY, source TEXT NOT NULL, target TEXT NOT NULL, type TEXT NOT NULL, scope TEXT NOT NULL DEFAULT '',
    UNIQUE (source, target, type, scope));
CREATE TABLE documents (
    id TEXT PRIMARY KEY, published_at TEXT NOT NULL, available_at TEXT NOT NULL, ingested_at TEXT NOT NULL,
    availability_observed INTEGER NOT NULL, CHECK (available_at >= published_at));
CREATE TABLE assertions (
    id INTEGER PRIMARY KEY, relationship_id INTEGER NOT NULL REFERENCES relationships(id),
    document_id TEXT NOT NULL REFERENCES documents(id), ordinal INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL CHECK (kind IN ('asserts','terminates','corrects','negates','proposes')),
    valid_from TEXT, valid_to TEXT, exposure TEXT, quote TEXT NOT NULL, supersedes INTEGER REFERENCES assertions(id),
    confidence REAL CHECK (confidence BETWEEN 0 AND 1),
    method TEXT CHECK (method IN ('text','table','xbrl','ex21','llm')), role TEXT, source_status TEXT,
    raw_issuer TEXT, raw_counterparty TEXT, narrative_id TEXT, jurisdiction TEXT, source_check INTEGER CHECK (source_check IN (0, 1)),
    CHECK ((kind = 'corrects') = (supersedes IS NOT NULL)));
CREATE INDEX assertions_relationship ON assertions (relationship_id);
CREATE INDEX documents_available ON documents (available_at);
CREATE TRIGGER documents_fixed_u BEFORE UPDATE ON documents BEGIN SELECT RAISE(ABORT, 'documents are written once'); END;
CREATE TRIGGER documents_fixed_d BEFORE DELETE ON documents BEGIN SELECT RAISE(ABORT, 'documents are written once'); END;
CREATE TRIGGER assertions_fixed_u BEFORE UPDATE ON assertions BEGIN SELECT RAISE(ABORT, 'assertions are written once'); END;
CREATE TRIGGER assertions_fixed_d BEFORE DELETE ON assertions BEGIN SELECT RAISE(ABORT, 'assertions are written once'); END;
"""
LATER = datetime(2030, 1, 1, tzinfo=timezone.utc)


class OlderGraphTest(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.folder = Path(held.name)
        self.path = self.folder / "old.sqlite"
        db = sqlite3.connect(self.path)
        db.executescript(OLD_SCHEMA)
        for slot in SLOTS:
            when = ACCEPTANCE[slot].replace(".000Z", "+00:00")
            db.execute("INSERT INTO documents VALUES (?, ?, ?, '2026-11-27T00:00:00+00:00', 0)", (slot, when, when))
        db.execute("INSERT INTO relationships (source, target, type) VALUES ('business:nvidia', 'name:dell', 'supplies_to')")
        db.execute("INSERT INTO assertions (relationship_id, document_id, kind, quote, method, role, source_status, raw_issuer, "
                   "raw_counterparty) VALUES (1, 'nvidia_2019', 'asserts', 'Dell Inc. accounted for 12% of revenue.', 'text', "
                   "'customer', 'current', 'NVIDIA CORP', 'Dell Inc.')")
        db.commit()
        db.close()
        self.before = self.path.read_bytes()

    def test_read_only_readers_find_nothing_stored(self):
        db = graph_checks.open_read_only(self.path)
        self.assertEqual(read_check_outcomes(db, LATER, assertion_id=1), [])
        self.assertEqual(read_check_outcomes(db, LATER, relationship_id=1), [])
        self.assertIsNone(extraction_identity(db))
        self.assertEqual(graph_checks.stored_counts(db), {})
        db.close()
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_opening_it_as_a_store_changes_nothing(self):
        store = Store(str(self.path))
        self.assertEqual(store.state(1, LATER).status, "stale")
        self.assertEqual(store.check_outcomes(LATER, relationship_id=1), [])
        self.assertIsNone(store.extraction_identity())
        store.db.close()
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_writers_add_the_new_tables_without_a_rebuild(self):
        store = Store(str(self.path))
        store.record_check_outcomes([CheckOutcome(1, "entity", "entity_v1", "pass", ("name_in_quote",),
                                                  checked_at="2026-11-28T00:00:00+00:00")])
        store.record_extraction("nvidia_2019", Extraction("rules", "0" * 64), datetime(2026, 11, 28, tzinfo=timezone.utc))
        store.db.commit()
        self.assertEqual([o.outcome for o in store.check_outcomes(LATER, assertion_id=1)], ["pass"])
        self.assertEqual(store.extraction_identity()["documents_without_identity"], 2)
        with self.assertRaisesRegex(sqlite3.DatabaseError, "written once"):
            store.db.execute("DELETE FROM assertions")
        store.db.close()

    def test_the_runner_writes_outcomes_into_it(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(graph_checks.main(["--db", str(self.path), "--annotation", str(self.folder), "--write"]), 0)
        db = graph_checks.open_read_only(self.path)
        self.assertEqual(json.loads(db.execute("SELECT reasons FROM check_outcomes WHERE check_name = 'entity'").fetchone()[0])[0],
                         "name_in_quote")
        self.assertEqual(db.execute("SELECT COUNT(*) FROM check_outcomes").fetchone()[0], 2)
        db.close()


if __name__ == "__main__":
    unittest.main()
