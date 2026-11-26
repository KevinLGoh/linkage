"""Phase 0 prototype of the bitemporal relationship store (PLAN.md, Graph data model). Standard-library SQLite only.

One canonical relationship collects many assertions, each from one document. Documents and assertions are written once:
the database refuses to update or delete them, so a correction or termination is a new assertion. Every derived value
(status, last confirmation, evidence count, exposure) is computed at query time from the assertions whose document was
available by the cutoff, so a historical query cannot see later evidence."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")
MARKET_OPEN = time(9, 30)
# Annual filers confirm a link about once a year, so a link unconfirmed for longer than this is reported as stale.
STALE_AFTER = timedelta(days=456)
# Assumed delay from EDGAR acceptance to our being able to act on a filing.
PIPELINE_LATENCY = timedelta(minutes=30)
KINDS = ("asserts", "terminates", "corrects", "negates")

SCHEMA = """
CREATE TABLE relationships (
    id INTEGER PRIMARY KEY, source TEXT NOT NULL, target TEXT NOT NULL, type TEXT NOT NULL, scope TEXT NOT NULL DEFAULT '',
    UNIQUE (source, target, type, scope));
CREATE TABLE documents (
    id TEXT PRIMARY KEY, published_at TEXT NOT NULL, available_at TEXT NOT NULL, ingested_at TEXT NOT NULL,
    availability_observed INTEGER NOT NULL, CHECK (available_at >= published_at));
CREATE TABLE assertions (
    id INTEGER PRIMARY KEY, relationship_id INTEGER NOT NULL REFERENCES relationships(id),
    document_id TEXT NOT NULL REFERENCES documents(id), kind TEXT NOT NULL CHECK (kind IN ('asserts','terminates','corrects','negates')),
    valid_from TEXT, valid_to TEXT, exposure TEXT, quote TEXT NOT NULL, supersedes INTEGER REFERENCES assertions(id),
    CHECK ((kind = 'corrects') = (supersedes IS NOT NULL)));
CREATE TRIGGER documents_fixed_u BEFORE UPDATE ON documents BEGIN SELECT RAISE(ABORT, 'documents are written once'); END;
CREATE TRIGGER documents_fixed_d BEFORE DELETE ON documents BEGIN SELECT RAISE(ABORT, 'documents are written once'); END;
CREATE TRIGGER assertions_fixed_u BEFORE UPDATE ON assertions BEGIN SELECT RAISE(ABORT, 'assertions are written once'); END;
CREATE TRIGGER assertions_fixed_d BEFORE DELETE ON assertions BEGIN SELECT RAISE(ABORT, 'assertions are written once'); END;
"""


def _iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("times must carry a time zone")
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def available_from_acceptance(acceptance_utc: str, latency: timedelta = PIPELINE_LATENCY) -> datetime:
    """When a filing can first be acted on, from EDGAR's acceptanceDateTime. Its trailing Z is real UTC: read so, it gives
    all 69 filing dates of the semiconductor corpus under SEC's 5:30 p.m. ET rule, and read as Eastern time only 14."""
    accepted = datetime.fromisoformat(acceptance_utc.replace("Z", "+00:00"))
    return accepted + latency


def next_session_open(available_at: datetime) -> datetime:
    """The first market open strictly after the information is available: a conservative entry time. Weekends are skipped;
    exchange holidays are not, and wait for a trading calendar from the market data."""
    local = available_at.astimezone(EASTERN)
    day = local.date() if local.time() < MARKET_OPEN else local.date() + timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return datetime.combine(day, MARKET_OPEN, EASTERN)


@dataclass(frozen=True)
class State:
    """What was knowable about one relationship at a cutoff."""
    relationship_id: int
    cutoff: str
    status: str                       # unknown, active, stale, ended or conflicted
    valid_from: str | None = None
    valid_to: str | None = None
    last_confirmed_at: str | None = None
    evidence_count: int = 0
    exposures: tuple[tuple[int, str], ...] = ()
    claims: tuple[int, ...] = field(default=())


class Store:
    def __init__(self, path: str = ":memory:") -> None:
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        if not self.db.execute("SELECT 1 FROM sqlite_master WHERE name = 'assertions'").fetchone():
            self.db.executescript(SCHEMA)

    def relationship(self, source: str, target: str, type: str, scope: str = "") -> int:
        """The canonical relationship's id, created on first use. Direction is fixed by type: supplies_to runs from
        supplier to customer, owns from parent to subsidiary."""
        self.db.execute("INSERT OR IGNORE INTO relationships (source, target, type, scope) VALUES (?, ?, ?, ?)",
                        (source, target, type, scope))
        return self.db.execute("SELECT id FROM relationships WHERE source = ? AND target = ? AND type = ? AND scope = ?",
                               (source, target, type, scope)).fetchone()[0]

    def document(self, id: str, published_at: datetime, available_at: datetime, ingested_at: datetime,
                 availability_observed: bool) -> None:
        self.db.execute("INSERT INTO documents VALUES (?, ?, ?, ?, ?)",
                        (id, _iso(published_at), _iso(available_at), _iso(ingested_at), int(availability_observed)))

    def assert_(self, relationship_id: int, document_id: str, kind: str, quote: str, *, valid_from: str | None = None,
                valid_to: str | None = None, exposure: str | None = None, supersedes: int | None = None) -> int:
        cursor = self.db.execute(
            "INSERT INTO assertions (relationship_id, document_id, kind, valid_from, valid_to, exposure, quote, supersedes) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (relationship_id, document_id, kind, valid_from, valid_to, exposure, quote, supersedes))
        return int(cursor.lastrowid)

    def state(self, relationship_id: int, cutoff: datetime) -> State:
        at = _iso(cutoff)
        visible = self.db.execute(
            "SELECT a.*, d.published_at FROM assertions a JOIN documents d ON d.id = a.document_id "
            "WHERE a.relationship_id = ? AND d.available_at <= ? ORDER BY d.published_at, a.id", (relationship_id, at)).fetchall()
        replaced = {row["supersedes"] for row in visible if row["kind"] == "corrects"}
        claims = [row for row in visible if row["id"] not in replaced]
        if not claims:
            return State(relationship_id, at, "unknown")
        positive = [row for row in claims if row["kind"] in ("asserts", "corrects")]
        latest = claims[-1]
        last_confirmed = max((row["published_at"] for row in positive), default=None)
        exposures = tuple((row["id"], row["exposure"]) for row in positive if row["exposure"])
        common = dict(valid_from=min((r["valid_from"] for r in positive if r["valid_from"]), default=None),
                      last_confirmed_at=last_confirmed, evidence_count=len(positive), exposures=exposures,
                      claims=tuple(row["id"] for row in claims))
        if any(row["kind"] == "negates" for row in claims) and positive:
            return State(relationship_id, at, "conflicted", **common)
        if latest["kind"] == "terminates":
            return State(relationship_id, at, "ended", **{**common, "valid_to": latest["valid_to"]})
        if latest["kind"] == "negates":
            return State(relationship_id, at, "unknown", **common)
        stale = cutoff - datetime.fromisoformat(last_confirmed) > STALE_AFTER
        return State(relationship_id, at, "stale" if stale else "active", **common)

    def snapshot(self, cutoff: datetime) -> list[State]:
        """Every relationship as it was knowable at the cutoff, leaving out those with nothing visible yet."""
        ids = [row[0] for row in self.db.execute("SELECT id FROM relationships ORDER BY id")]
        return [s for s in (self.state(i, cutoff) for i in ids) if s.status != "unknown" or s.claims]
